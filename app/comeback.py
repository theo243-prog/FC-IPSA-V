"""
Faire revenir les joueurs (branche `retour-et-notifs`, 09/12/2026, demandé par Théo).

- Bonus de retour : à la PREMIÈRE visite (/me) après `AWAY_DAYS` = 7 jours ou plus sans venir (jours de Paris), le joueur reçoit un
  pack `COMEBACK_PACK` (ultra, en jeton) et une fenêtre « Content de te revoir » ; au plus une fois tous les `COOLDOWN_DAYS` = 30 jours
  (pour qu'on ne s'absente pas exprès). Compteurs `user_counters` : « last_visit_day » (jour de Paris, en nombre ordinal),
  « comeback_last_day » (jour du dernier bonus), « comeback_unseen » (jours d'absence à montrer, 0 = rien). Chaque bonus est noté
  (table `comeback_grants`). Au démarrage, une seule fois (verrou job_runs « comeback_backfill »), le dernier jour de visite des comptes
  est repris de leur dernière connexion connue (`user_sessions.last_seen`, sinon la création du compte) : les joueurs déjà partis sont
  bien reconnus à leur retour. Un compte de test ne reçoit rien.
- Notifications : le PREMIER abonnement réussi d'un compte (`POST /push/subscribe`) donne un pack `PUSH_PACK` (rare, en jeton), une seule
  fois par compte (compteur « push_reward »).
- Source d'inscription : `?src=affiche` dans l'adresse du site est envoyé à la création du compte et noté (compteur « signup_src:<src> ») :
  l'administration voit combien de comptes viennent de l'affiche (QR code).
"""
import re
from datetime import date, datetime

from fastapi import APIRouter, Depends
from sqlalchemy import Column, DateTime, Integer, String, func
from sqlalchemy.orm import Session

from . import game_logic
from .common import require_admin
from .database import Base, get_db
from .models import JobRun, User, gen_id
from .security import get_current_user

router = APIRouter()
AWAY_DAYS = 7                 # absent depuis 7 jours ou plus : bonus de retour
COOLDOWN_DAYS = 30            # au plus un bonus de retour tous les 30 jours
COMEBACK_PACK = "ultra"
PUSH_PACK = "rare"
LAST_KEY, GRANT_KEY, UNSEEN_KEY, PUSH_KEY = "last_visit_day", "comeback_last_day", "comeback_unseen", "push_reward"
SRC_PREFIX = "signup_src:"
BACKFILL_JOB = "comeback_backfill"


class ComebackGrant(Base):
    __tablename__ = "comeback_grants"
    id = Column(String, primary_key=True, default=gen_id)
    user_id = Column(String, nullable=False, index=True)
    at = Column(DateTime, nullable=False, default=datetime.utcnow)
    days_away = Column(Integer, nullable=False)
    pack = Column(String, nullable=False)


def _counter(db: Session, user_id: str, key: str):
    from .profiles import UserCounter
    return db.query(UserCounter).filter_by(user_id=user_id, key=key).first()


def _set(db: Session, user_id: str, key: str, value: int) -> None:
    from .profiles import UserCounter
    row = _counter(db, user_id, key)
    if row is None:
        db.add(UserCounter(user_id=user_id, key=key, value=int(value)))
    else:
        row.value = int(value)


def _give_pack(user: User, pack: str) -> None:
    ps, field = user.pack_state, game_logic.PACK_TYPES[pack]["token_field"]
    setattr(ps, field, (getattr(ps, field, 0) or 0) + 1)


def visit(db: Session, user: User, today: date = None) -> None:
    """À chaque /me : note le jour de visite et verse le bonus de retour s'il est dû (commit si quelque chose change)."""
    today = today or game_logic.today_paris()
    t = today.toordinal()
    last = _counter(db, user.id, LAST_KEY)
    if last is not None and last.value == t:
        return                                                   # déjà vu aujourd'hui : rien à faire (cas le plus fréquent)
    if last is not None and t - last.value >= AWAY_DAYS and not user.is_test and user.pack_state is not None:
        g = _counter(db, user.id, GRANT_KEY)
        if g is None or t - g.value >= COOLDOWN_DAYS:
            away = t - last.value
            _give_pack(user, COMEBACK_PACK)
            _set(db, user.id, GRANT_KEY, t); _set(db, user.id, UNSEEN_KEY, away)
            db.add(ComebackGrant(user_id=user.id, days_away=away, pack=COMEBACK_PACK))
            from . import inbox
            inbox.add(db, user.id, "comeback", "👋 Content de te revoir !",
                      "Tu n'étais pas venu depuis %d jours : un pack ultra t'attend dans l'onglet Packs." % away, url="/#pack")
    _set(db, user.id, LAST_KEY, t)
    db.commit()


def safe_visit(db: Session, user: User) -> None:
    try:
        visit(db, user)
    except Exception:
        db.rollback()


def state(db: Session, user: User) -> dict:
    """Pour /me : bonus de retour à montrer (jours d'absence, 0 = rien) et récompense des notifications déjà prise ?"""
    u = _counter(db, user.id, UNSEEN_KEY); p = _counter(db, user.id, PUSH_KEY)
    return {"unseen": u.value if u is not None else 0, "pack": COMEBACK_PACK, "away_days": AWAY_DAYS,
            "push_reward": {"given": p is not None and p.value > 0, "pack": PUSH_PACK}}


def safe_state(db: Session, user: User):
    try:
        return state(db, user)
    except Exception:
        db.rollback()
        return None


@router.post("/comeback/seen")
def comeback_seen(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _set(db, user.id, UNSEEN_KEY, 0)
    db.commit()
    return {"status": "ok"}


def push_reward(db: Session, user: User):
    """Premier abonnement aux notifications du compte : un pack rare (sans commit). Renvoie le pack donné, ou None."""
    if user.is_test or user.pack_state is None:
        return None
    row = _counter(db, user.id, PUSH_KEY)
    if row is not None and row.value > 0:
        return None
    _give_pack(user, PUSH_PACK)
    _set(db, user.id, PUSH_KEY, 1)
    from . import inbox
    inbox.add(db, user.id, "push_reward", "🔔 Notifications activées", "Merci ! Un pack rare t'attend dans l'onglet Packs.", url="/#pack")
    return PUSH_PACK


def clean_src(src) -> str:
    """La source d'inscription (ex. « affiche ») : minuscules, lettres, chiffres et tirets, 20 caractères au plus ; vide sinon."""
    s = re.sub(r"[^a-z0-9-]", "", (src or "").strip().lower())[:20]
    return s


def note_signup(db: Session, user: User, src) -> None:
    s = clean_src(src)
    if s:
        _set(db, user.id, SRC_PREFIX + s, 1)


def backfill(db: Session) -> int:
    """Une seule fois : le dernier jour de visite de chaque compte, repris de sa dernière connexion connue."""
    from .sessions import UserSession
    from .profiles import UserCounter
    if db.get(JobRun, BACKFILL_JOB) is not None:
        return 0
    db.add(JobRun(name=BACKFILL_JOB, last_run_at=datetime.utcnow()))
    db.flush()                                          # (deux démarrages en même temps : le second échoue ici et ne fait rien)
    seen = dict(db.query(UserSession.user_id, func.max(UserSession.last_seen)).group_by(UserSession.user_id).all())
    has = {r[0] for r in db.query(UserCounter.user_id).filter_by(key=LAST_KEY).all()}
    n = 0
    for u in db.query(User).all():
        if u.id in has:
            continue
        when = seen.get(u.id) or u.created_at or datetime.utcnow()
        db.add(UserCounter(user_id=u.id, key=LAST_KEY, value=game_logic.today_paris(when).toordinal())); n += 1
    db.commit()
    return n


def run_backfill(session_factory) -> None:
    db = session_factory()
    try:
        n = backfill(db)
        if n:
            print("Bonus de retour : dernier jour de visite repris pour %d comptes" % n)
    except Exception as exc:
        db.rollback()
        print("Bonus de retour : reprise ignorée :", exc)
    finally:
        db.close()


@router.get("/admin/comeback", dependencies=[Depends(require_admin)])
def admin_comeback(db: Session = Depends(get_db)):
    """Bonus de retour versés, abonnés aux notifications, comptes venus par une source (affiche…)."""
    from .profiles import UserCounter
    from .models import PushSubscription
    users = {u.id: u for u in db.query(User).all()}
    today = game_logic.today_paris().toordinal()
    grants = db.query(ComebackGrant).order_by(ComebackGrant.at.desc()).limit(50).all()
    away = []
    for r in db.query(UserCounter).filter_by(key=LAST_KEY).all():
        u = users.get(r.user_id)
        if u is not None and not u.is_test and today - r.value >= AWAY_DAYS:
            away.append({"pseudo": u.pseudo, "days": today - r.value, "last": date.fromordinal(r.value).isoformat()})
    sources = {}
    for r in db.query(UserCounter).filter(UserCounter.key.like(SRC_PREFIX + "%")).all():
        u = users.get(r.user_id)
        if u is not None:
            sources.setdefault(r.key[len(SRC_PREFIX):], []).append({"pseudo": u.pseudo, "created": u.created_at.strftime("%Y-%m-%d") if u.created_at else None})
    subs = {s.user_id for s in db.query(PushSubscription).all()}
    return {"away_days": AWAY_DAYS, "cooldown_days": COOLDOWN_DAYS, "comeback_pack": COMEBACK_PACK, "push_pack": PUSH_PACK,
            "grants": [{"pseudo": users[g.user_id].pseudo if g.user_id in users else "?", "date": g.at.strftime("%Y-%m-%d %H:%M"),
                        "days_away": g.days_away} for g in grants],
            "away_now": sorted(away, key=lambda x: -x["days"]),
            "push_subscribers": sorted(users[i].pseudo for i in subs if i in users),
            "push_rewards": db.query(UserCounter).filter_by(key=PUSH_KEY).filter(UserCounter.value > 0).count(),
            "sources": {k: {"count": len(v), "accounts": v} for k, v in sources.items()}}


def on_user_deleted(db: Session, user_id: str) -> None:
    db.query(ComebackGrant).filter_by(user_id=user_id).delete(synchronize_session=False)
