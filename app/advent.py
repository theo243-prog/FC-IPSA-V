"""
Calendrier de l'avent (branche calendrier-avent, 30/11/2026, demandé par Théo) : du 1er au 25 décembre (heure de Paris), une case par jour,
la même pour tous, que le joueur ouvre lui-même (bloc « 🎄 Calendrier de l'avent » de l'onglet Packs). Le cadeau est versé tout de suite.

- RATTRAPAGE (décidé par Théo) : une case d'un jour passé peut encore s'ouvrir jusqu'à la fin du calendrier ; jamais une case à venir.
  Chaque case ne s'ouvre qu'une fois par compte (table `advent_claims`, unique par joueur, année et jour).
- Cadeaux (REWARDS, jour → cadeau) : crédits (historique « Calendrier de l'avent »), packs rangés dans les jetons (classique, match, rare,
  ultra), Poppers et gel de fatigue ajoutés au stock du joueur, et le 24 un pack d'édition limitée de la saison (l'édition du thème du Pass
  de décembre, Noël ; rangé dans la réserve de l'onglet Packs, edition_packs ; sans carte de cette édition : un pack rare à la place).
  Le 25 : pack ultra ; le titre « Lutin du club » (TITLE_ID) à ceux qui ont ouvert les 25 cases.
- Dates : réglage app_settings SETTING {start "AAAA-MM-JJ"} (défaut DEFAULT_START), DAYS = 25 cases ; plus rien après la fin.
- Notification à tous les abonnés chaque matin à partir de NOTIFY_HOUR (8 h), une fois par jour (verrou job_runs).
- Admin : GET /admin/advent (réglage, ouvertures par jour), POST /admin/advent-settings {start}, POST /admin/advent-open {pseudo, day}
  (ouvre une case pour un compte, même à l'avance, pour essayer).
"""
import json
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import Column, DateTime, Integer, String, UniqueConstraint
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import credit_log, game_logic, push
from .common import require_admin
from .database import Base, get_db
from .models import AppSetting, Card, JobRun, Tier, User
from .security import get_current_user

router = APIRouter()
SETTING = "advent"
DEFAULT_START = "2026-12-01"
DAYS = 25
NOTIFY_HOUR = 8
TITLE_PREFIX = "avent-"
TITLE_NAME = "Lutin du club"
EDITION_SIZE = 3                       # cartes du pack d'édition du 24

# Cadeau de chaque jour : credits, pack (+ count), poppers, gel, edition (pack d'édition de la saison)
REWARDS = {
    1: {"credits": 30},
    2: {"pack": "classique"},
    3: {"gel": 1},
    4: {"credits": 30},
    5: {"pack": "match"},
    6: {"pack": "classique", "count": 2},
    7: {"pack": "rare"},
    8: {"credits": 40},
    9: {"poppers": 1},
    10: {"pack": "match"},
    11: {"credits": 50},
    12: {"pack": "rare"},
    13: {"pack": "classique", "count": 2},
    14: {"poppers": 1},
    15: {"credits": 50},
    16: {"pack": "classique", "count": 2},
    17: {"pack": "match"},
    18: {"gel": 1},
    19: {"credits": 40},
    20: {"pack": "rare"},
    21: {"poppers": 1},
    22: {"pack": "match", "count": 2},
    23: {"credits": 60},
    24: {"edition": EDITION_SIZE},
    25: {"pack": "ultra"},
}
PACK_NAMES = {"classique": "pack classique", "match": "pack match", "rare": "pack rare", "epique": "pack épique", "ultra": "pack ultra"}


class AdventClaim(Base):
    """Une case ouverte par un joueur."""
    __tablename__ = "advent_claims"
    __table_args__ = (UniqueConstraint("user_id", "year", "day", name="uq_advent_claim"),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String, nullable=False, index=True)
    year = Column(Integer, nullable=False)
    day = Column(Integer, nullable=False)
    reward_json = Column(String, nullable=True)            # ce qui a été versé
    opened_at = Column(DateTime, default=datetime.utcnow)


class SettingsRequest(BaseModel):
    start: str


class AdminOpenRequest(BaseModel):
    pseudo: str
    day: int


def _today() -> date:
    return game_logic.today_paris()                        # (remplaçable dans les tests)


def start_date(db: Session) -> date:
    row = db.get(AppSetting, SETTING)
    try:
        return date.fromisoformat(json.loads(row.value)["start"]) if row is not None else date.fromisoformat(DEFAULT_START)
    except (ValueError, KeyError, TypeError):
        return date.fromisoformat(DEFAULT_START)


def current_day(db: Session) -> int:
    """Le numéro de la case du jour (1 à DAYS), 0 avant le début, DAYS + 1 après la fin."""
    n = (_today() - start_date(db)).days + 1
    return 0 if n < 1 else min(n, DAYS + 1)


def label(reward: dict) -> str:
    if reward.get("credits"):
        return "%d crédits" % reward["credits"]
    if reward.get("pack"):
        n = int(reward.get("count", 1))
        return ("%d %ss" % (n, PACK_NAMES[reward["pack"]])) if n > 1 else "1 " + PACK_NAMES[reward["pack"]]
    if reward.get("poppers"):
        return "💊 %d Poppers" % reward["poppers"]
    if reward.get("gel"):
        from . import fatigue_gel
        return "🧊 Gel de fatigue (%d matchs)" % (fatigue_gel.MATCHES * reward["gel"])
    if reward.get("edition"):
        return "🃏 Pack d'édition limitée (%d cartes)" % reward["edition"]
    return "?"


def _edition_of_season(db: Session) -> str:
    from . import battlepass, pass_catalog
    s = start_date(db)
    ed = pass_catalog.THEMES.get(battlepass.theme_for(db, "%04d-%02d" % (s.year, s.month)), {}).get("edition")
    return ed or "noel"


def _counter_add(db: Session, user_id: str, key: str, n: int) -> None:
    from .profiles import UserCounter
    row = db.query(UserCounter).filter_by(user_id=user_id, key=key).first()
    if row is None:
        db.add(UserCounter(user_id=user_id, key=key, value=n))
    else:
        row.value = max(0, row.value) + n


def _give(db: Session, user: User, day: int) -> dict:
    """Verse le cadeau de la case (sans commit). Renvoie ce qui a été donné."""
    r, out = REWARDS[day], {"label": label(REWARDS[day])}
    if r.get("credits"):
        credit_log.add(user, int(r["credits"]), "Calendrier de l'avent", "case %d" % day)
        out["credits"] = int(r["credits"])
    if r.get("pack"):
        ps, field, n = user.pack_state, game_logic.PACK_TYPES[r["pack"]]["token_field"], int(r.get("count", 1))
        setattr(ps, field, (getattr(ps, field, 0) or 0) + n)
        out["pack"], out["count"] = r["pack"], n
    if r.get("poppers"):
        from . import poppers
        _counter_add(db, user.id, poppers.LEFT_KEY, int(r["poppers"]))
        out["poppers"] = int(r["poppers"])
    if r.get("gel"):
        from . import fatigue_gel
        _counter_add(db, user.id, fatigue_gel.LEFT_KEY, fatigue_gel.MATCHES * int(r["gel"]))
        out["gel_matches"] = fatigue_gel.MATCHES * int(r["gel"])
    if r.get("edition"):
        from . import edition_packs
        ed = _edition_of_season(db)
        try:
            has_cards = db.query(Card).filter(Card.tier == Tier(ed)).first() is not None
        except ValueError:
            has_cards = False
        if has_cards:
            edition_packs.grant(db, user, ed, int(r["edition"]), season="avent-%d" % start_date(db).year)
            out["edition"], out["size"] = ed, int(r["edition"])
        else:                                                  # pas de carte de l'édition : un pack rare à la place
            user.pack_state.rare_pack_tokens = (user.pack_state.rare_pack_tokens or 0) + 1
            out["pack"], out["count"], out["label"] = "rare", 1, "1 pack rare (à la place du pack d'édition)"
    return out


def _opened(db: Session, user_id: str, year: int) -> set:
    return {r.day for r in db.query(AdventClaim).filter_by(user_id=user_id, year=year).all()}


def open_day(db: Session, user: User, day: int, force: bool = False) -> dict:
    """Ouvre la case `day` (sans commit). force : l'admin, même à l'avance ou après la fin. Lève HTTPException si ce n'est pas possible."""
    if day not in REWARDS:
        raise HTTPException(status_code=400, detail="Case inconnue (1 à %d)" % DAYS)
    cur, year = current_day(db), start_date(db).year
    if not force:
        if cur == 0:
            raise HTTPException(status_code=400, detail="Le calendrier de l'avent n'a pas encore commencé")
        if cur > DAYS:
            raise HTTPException(status_code=400, detail="Le calendrier de l'avent est terminé")
        if day > cur:
            raise HTTPException(status_code=400, detail="Patience : cette case s'ouvre le %d" % day)
    if db.query(AdventClaim).filter_by(user_id=user.id, year=year, day=day).first():
        raise HTTPException(status_code=400, detail="Tu as déjà ouvert cette case")
    db.refresh(user, with_for_update=True)
    try:
        with db.begin_nested():
            db.add(AdventClaim(user_id=user.id, year=year, day=day)); db.flush()    # (unique : deux clics en même temps, un seul passe)
    except IntegrityError:
        raise HTTPException(status_code=400, detail="Tu as déjà ouvert cette case")
    out = _give(db, user, day)
    db.query(AdventClaim).filter_by(user_id=user.id, year=year, day=day).update({"reward_json": json.dumps(out, ensure_ascii=False)})
    done = len(_opened(db, user.id, year))
    out.update({"day": day, "opened": done, "complete": done >= DAYS, "title": TITLE_NAME if done >= DAYS else None})
    return out


def state(db: Session, user: User) -> dict:
    """Pour le site et /me : la case du jour, ce qui est ouvert, ce qui reste à ouvrir (rattrapage compris)."""
    cur, s = current_day(db), start_date(db)
    if cur == 0 or cur > DAYS:
        return {"active": False, "day": cur, "start": s.isoformat(), "days": DAYS}
    opened = _opened(db, user.id, s.year)
    rows = {r.day: r for r in db.query(AdventClaim).filter_by(user_id=user.id, year=s.year).all()}
    cases = []
    for d in range(1, DAYS + 1):
        c = {"day": d, "state": "opened" if d in opened else ("ready" if d <= cur else "locked")}
        if d in opened or d <= cur:
            c["label"] = label(REWARDS[d])                      # le cadeau n'est montré qu'une fois la case disponible
        if d in rows and rows[d].reward_json:
            try:
                c["label"] = json.loads(rows[d].reward_json).get("label") or c.get("label")
            except ValueError:
                pass
        cases.append(c)
    todo = sum(1 for c in cases if c["state"] == "ready")
    return {"active": True, "day": cur, "start": s.isoformat(), "days": DAYS, "cases": cases, "todo": todo,
            "opened": len(opened), "title": TITLE_NAME, "complete": len(opened) >= DAYS}


def titles(db: Session, user_id: str) -> list:
    """Le titre « Lutin du club » de chaque calendrier complet : [(id, nom)]."""
    out = []
    years = sorted({r.year for r in db.query(AdventClaim.year).filter_by(user_id=user_id).all()})
    for y in years:
        if db.query(AdventClaim).filter_by(user_id=user_id, year=y).count() >= DAYS:
            out.append((TITLE_PREFIX + str(y), TITLE_NAME if y == 2026 else "%s %d" % (TITLE_NAME, y)))
    return out


def title_label(title_id: str):
    if not title_id or not str(title_id).startswith(TITLE_PREFIX):
        return None
    y = str(title_id)[len(TITLE_PREFIX):]
    return TITLE_NAME if y == "2026" else "%s %s" % (TITLE_NAME, y)


def all_title_labels() -> dict:
    return {TITLE_PREFIX + str(y): title_label(TITLE_PREFIX + str(y)) for y in range(2026, 2036)}


def tick(db: Session) -> None:
    """Chaque matin (NOTIFY_HOUR, Paris) pendant le calendrier : une notification à tous les abonnés, une seule fois par jour."""
    from . import weekly
    cur = current_day(db)
    if cur < 1 or cur > DAYS or weekly.to_paris(datetime.utcnow()).hour < NOTIFY_HOUR:
        return
    name = "advent_notify"
    slot = datetime.combine(_today(), datetime.min.time())
    row = db.get(JobRun, name)
    if row is not None and row.last_slot == slot:
        return
    if row is None:
        row = JobRun(name=name); db.add(row)
    row.last_slot, row.last_run_at = slot, datetime.utcnow()
    db.commit()
    body = "Case %d : %s. Ouvre-la dans l'onglet Packs !" % (cur, label(REWARDS[cur])) if cur < DAYS else "Dernière case : ton cadeau de Noël t'attend dans l'onglet Packs !"
    push.safe(db, push.notify_all, "cards", "🎄 Calendrier de l'avent", body, url="/#packs", tag="advent")


def on_user_deleted(db: Session, user_id: str) -> None:
    db.query(AdventClaim).filter_by(user_id=user_id).delete()


@router.get("/advent")
def get_advent(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return state(db, user)


@router.post("/advent/open/{day}")
def post_open(day: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    out = open_day(db, user, day)
    db.commit()
    return {"status": "ok", **out, "credits_total": user.credits}


@router.get("/admin/advent", dependencies=[Depends(require_admin)])
def admin_advent(db: Session = Depends(get_db)):
    s = start_date(db)
    per_day = {d: db.query(AdventClaim).filter_by(year=s.year, day=d).count() for d in range(1, DAYS + 1)}
    return {"start": s.isoformat(), "end": (s + timedelta(days=DAYS - 1)).isoformat(), "today": current_day(db),
            "opened_per_day": per_day, "complete": sum(1 for u in {r.user_id for r in db.query(AdventClaim).filter_by(year=s.year).all()}
                                                        if db.query(AdventClaim).filter_by(user_id=u, year=s.year).count() >= DAYS),
            "rewards": {d: label(r) for d, r in REWARDS.items()}}


@router.post("/admin/advent-settings", dependencies=[Depends(require_admin)])
def admin_advent_settings(payload: SettingsRequest, db: Session = Depends(get_db)):
    try:
        s = date.fromisoformat((payload.start or "").strip())
    except ValueError:
        raise HTTPException(status_code=400, detail="Date au format AAAA-MM-JJ")
    row = db.get(AppSetting, SETTING)
    value = json.dumps({"start": s.isoformat()})
    if row is None:
        db.add(AppSetting(key=SETTING, value=value))
    else:
        row.value = value
    db.commit()
    return {"status": "ok", "start": s.isoformat(), "end": (s + timedelta(days=DAYS - 1)).isoformat()}


@router.post("/admin/advent-open", dependencies=[Depends(require_admin)])
def admin_advent_open(payload: AdminOpenRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter_by(pseudo=(payload.pseudo or "").strip()).first()
    if user is None:
        raise HTTPException(status_code=404, detail="Utilisateur introuvable (pseudo exact)")
    out = open_day(db, user, int(payload.day), force=True)
    db.commit()
    return {"status": "ok", "pseudo": user.pseudo, **out}
