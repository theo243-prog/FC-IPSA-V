"""
La pièce cachée (branche `mini-jeux-credits`, 06/12/2026 ; vraiment cachée depuis la branche `piece-plus-cachee`, même jour, demandé par Théo :
« pas juste sur le site devant nos yeux »).

- Chaque jour (heure de Paris), à partir de APPEAR_HOUR (8 h), UNE pièce d'or est cachée À L'INTÉRIEUR d'un endroit qu'il faut ouvrir,
  le même pour tout le monde, tiré au hasard (hasard du système, jamais calculable depuis le code public) et enregistré (table
  `hidden_coins`, une ligne par jour). Sortes de cachettes (KINDS, avec leur poids) :
    · « viewer:Nom|rareté » : la carte EN GRAND ÉCRAN (bouton 🔍 de la fiche) d'une carte précise (vrai joueur ou fan) ;
    · « sheet:Nom|rareté »  : la FICHE d'une carte précise ;
    · « profile:pseudo »    : le PROFIL d'un joueur du site (vrai compte qui a des cartes) ;
    · « help:onglet »       : la fenêtre d'AIDE (bouton ?) d'un onglet ;
    · « window:nom »        : une fenêtre ouverte par un bouton (Nouveautés, historique des crédits, Pass, historique des saisons, Mes stats 1v1).
- INDICES (HINT_HOURS : 12 h, 16 h, 20 h) : de plus en plus précis (sorte d'endroit, puis rareté et poste / initiale du pseudo / onglet,
  puis initiale du joueur ou longueur du pseudo), dans /me et sur la ligne de l'onglet Packs.
- Le PREMIER qui la touche la gagne. Elle vaut de MOINS en moins à chaque indice (VALUES, depuis le 07/12/2026, demandé par Théo) :
  300 crédits avant le 1er indice, 200 après le 1er, 100 après le 2e, 50 après le dernier (avant : 10 à 8 h, +6 par heure, 100 au plus).
- Le site ne reçoit RIEN sur l'endroit : quand on ouvre une fiche, une carte en grand, un profil, une aide ou une fenêtre, il demande
  au serveur (POST /coin/check) si la pièce est là, dans une limite d'endroits fouillés (voir CHECKS_BASE, rechargée à chaque indice).
  Le serveur vérifie l'endroit au moment de la prise.
- Trouvée : crédits (« Pièce cachée » dans l'historique), message du chat avec l'endroit, l'heure et le gain. Un compte de test peut la
  toucher pour essayer : il ne gagne rien et la pièce reste en place.
- Admin : GET /admin/hidden-coin (pièce du jour, endroit, indices, historique), POST /admin/hidden-coin-settings {paused?, move?}.
"""
import hashlib
import json
import random
import secrets
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import Column, DateTime, Integer, String, UniqueConstraint, func, update
from sqlalchemy.orm import Session

from . import chat, credit_log, game_logic
from .common import require_admin
from .database import Base, get_db
from .models import AppSetting, Card, OwnedCard, Player, User
from .security import get_current_user

router = APIRouter()

APPEAR_HOUR = 8
VALUES = (300, 200, 100, 50)                   # valeur selon le nombre d'indices déjà donnés (0, 1, 2, 3)
HINT_HOURS = (12, 16, 20)                      # un indice de plus à ces heures-là
SETTING = "hidden_coin"
KINDS = [("viewer", 35), ("sheet", 25), ("profile", 20), ("help", 10), ("window", 10)]
CARD_TIERS = ("commune", "rare", "epique", "legendaire", "speciale")      # cartes qui existent pour tous (ni secrète, ni édition à venir…)
HELPS = {"pack": "Packs", "collection": "Collection", "marche": "Marché", "shop": "Shop", "classement": "Classement", "actualite": "Actualité", "duels": "Matchs 1v1"}
WINDOWS = {"changelog": "les Nouveautés (📜)", "credits": "l'historique de tes crédits (💰)", "pass": "le Pass de saison",
           "seasons": "l'historique des saisons 1v1", "mystats": "« Mes stats 1v1 »"}
TIER_LABELS = {"commune": "commune", "rare": "rare", "epique": "épique", "legendaire": "légendaire", "speciale": "spéciale"}
RNG = random.SystemRandom()                    # (remplaçable dans les tests)
# Anti-triche (branche piece-anti-triche, 07/12/2026) : le navigateur ne sait RIEN de la cachette. À chaque ouverture d'un endroit,
# il demande au serveur (POST /coin/check) ; un endroit fouillé compte une fois par jour, dans une limite par compte, par adresse et par minute.
# Avant, /me envoyait l'empreinte sha256 « sel:cachette » : avec quelques centaines d'endroits possibles, un script la retrouvait en une seconde.
# La limite du jour se RECHARGE à chaque indice (décidé avec Théo : un joueur qui ouvre toutes ses cartes à la suite ne doit pas être bloqué ;
# avant midi, quand la pièce vaut le plus, un script ne peut pas tout essayer ; après les indices, il reste peu d'endroits possibles).
CHECKS_BASE, CHECKS_PER_HINT = 150, 100        # par compte : 150 avant le 1er indice, puis +100 à chaque indice (250, 350, 450)
CHECKS_IP_BASE, CHECKS_IP_PER_HINT = 250, 150  # par adresse, tous comptes confondus (plusieurs comptes sur le même appareil)
CHECKS_PER_MINUTE = 30                         # par compte (une fiche toutes les 2 secondes)
MIN_ACCOUNT_HOURS = 24                         # un compte plus jeune ne peut pas trouver la pièce (comptes créés pour fouiller)


class HiddenCoin(Base):
    __tablename__ = "hidden_coins"
    day = Column(String, primary_key=True)              # « AAAA-MM-JJ » (Paris)
    spot = Column(String, nullable=False)               # ex. « viewer:Mathis|rare », « profile:bob », « help:marche »
    salt = Column(String, nullable=False)
    found_by = Column(String, nullable=True)            # identifiant du joueur (vide : pas encore trouvée)
    found_pseudo = Column(String, nullable=True)
    found_at = Column(DateTime, nullable=True)          # heure de Paris
    credits = Column(Integer, nullable=True)


class CoinCheck(Base):
    """Un endroit fouillé par un joueur un jour donné (gardé quelques jours, pour les limites et l'administration)."""
    __tablename__ = "hidden_coin_checks"
    __table_args__ = (UniqueConstraint("day", "user_id", "spot", name="uq_coin_check"),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    day = Column(String, nullable=False, index=True)
    user_id = Column(String, nullable=False, index=True)
    ip = Column(String, nullable=True)
    spot = Column(String, nullable=False)
    at = Column(DateTime, nullable=False)              # heure de Paris


def now_paris() -> datetime:
    from .prono import now_paris as _np               # FC_FAKE_NOW dans les tests
    return _np()


def settings(db: Session) -> dict:
    row = db.get(AppSetting, SETTING)
    try:
        return json.loads(row.value) if row and row.value else {}
    except Exception:
        return {}


def value_at(t: datetime) -> int:
    """Valeur de la pièce à une heure de Paris (0 avant APPEAR_HOUR) : elle baisse à chaque indice donné."""
    if t.hour < APPEAR_HOUR:
        return 0
    return VALUES[min(sum(1 for h in HINT_HOURS if t.hour >= h), len(VALUES) - 1)]


def fingerprint(salt: str, spot: str) -> str:
    return hashlib.sha256((salt + ":" + spot).encode("utf-8")).hexdigest()


# --- Tirage de la cachette ---
def _card_targets(db: Session) -> list:
    rows = db.query(Card, Player).join(Player, Card.player_id == Player.id).all()
    out = []
    for card, p in rows:
        tier = card.tier.value if hasattr(card.tier, "value") else str(card.tier)
        if tier in CARD_TIERS and game_logic.card_kind(p) in ("joueur", "fan"):
            out.append((p.name, tier))
    return sorted(set(out))


def _profile_targets(db: Session) -> list:
    owners = {uid for (uid,) in db.query(OwnedCard.user_id).distinct().all()}
    return sorted(u.pseudo for u in db.query(User).all() if not u.is_test and u.id in owners)


def draw_spot(db: Session, avoid: str = None) -> str:
    """Une cachette au hasard (jamais `avoid`). Une sorte sans cible possible est sautée."""
    for _ in range(20):
        kind = RNG.choices([k for k, _ in KINDS], weights=[w for _, w in KINDS])[0]
        if kind in ("viewer", "sheet"):
            pool = ["%s:%s|%s" % (kind, n, t) for n, t in _card_targets(db)]
        elif kind == "profile":
            pool = ["profile:" + p for p in _profile_targets(db)]
        elif kind == "help":
            pool = ["help:" + k for k in HELPS]
        else:
            pool = ["window:" + k for k in WINDOWS]
        pool = [s for s in pool if s != avoid]
        if pool:
            return RNG.choice(pool)
    return "window:changelog"


def is_valid(spot: str) -> bool:
    """Une cachette au format actuel (les toutes premières pièces étaient posées sur la page, sans « : »)."""
    return ":" in (spot or "")


# --- Descriptions et indices ---
def _poste_label(db: Session, name: str) -> str:
    p = db.query(Player).filter(Player.name == name).first()
    if p is None:
        return "joueur"
    if game_logic.card_kind(p) == "fan":
        return "fan"
    poste = (p.poste or "").upper()
    return {"GB": "gardien", "DEF": "défenseur", "MIL": "milieu", "MC": "milieu", "ATT": "attaquant"}.get(poste, "joueur")


def describe(spot: str) -> str:
    """Où était la pièce, en clair (annonce du chat, une fois trouvée)."""
    kind, _, target = (spot or "").partition(":")
    if kind in ("viewer", "sheet"):
        name, _, tier = target.partition("|")
        return ("dans la carte %s de %s en grand écran" if kind == "viewer" else "dans la fiche de la carte %s de %s") % (TIER_LABELS.get(tier, tier), name)
    if kind == "profile":
        return "dans le profil de %s" % target
    if kind == "help":
        return "dans l'aide de l'onglet %s" % HELPS.get(target, target)
    if kind == "window":
        return "dans " + WINDOWS.get(target, target)
    return "sur le site"


def hints_for(db: Session, spot: str) -> list:
    """Les 3 indices, du plus vague au plus précis."""
    kind, _, target = (spot or "").partition(":")
    if kind in ("viewer", "sheet"):
        name, _, tier = target.partition("|")
        first = "Elle est dans une carte affichée en grand écran (bouton 🔍 d'une fiche)." if kind == "viewer" else "Elle est dans la fiche d'une carte (touche une carte)."
        return [first, "C'est une carte %s d'un %s." % (TIER_LABELS.get(tier, tier), _poste_label(db, name)),
                "Son nom commence par « %s »." % name[:1].upper()]
    if kind == "profile":
        return ["Elle est dans le profil d'un joueur du site (touche un pseudo).", "Son pseudo commence par « %s »." % target[:1].upper(),
                "Son pseudo fait %d caractères et finit par « %s »." % (len(target), target[-1:])]
    if kind == "help":
        return ["Elle est dans une fenêtre d'aide (bouton « ? Aide »).", "C'est l'aide d'un onglet dont le nom commence par « %s »." % HELPS.get(target, target)[:1],
                "C'est l'aide de l'onglet %s." % HELPS.get(target, target)]
    return ["Elle est dans une fenêtre qu'on ouvre avec un bouton (pas un onglet).", "Une fenêtre en haut du site, ou dans l'onglet Packs ou 1v1.",
            "C'est " + WINDOWS.get(target, target) + "."]


def hints_now(db: Session, spot: str, t: datetime) -> list:
    return [h for h, at in zip(hints_for(db, spot), HINT_HOURS) if t.hour >= at]


def today_coin(db: Session, create: bool = True):
    """La pièce du jour (créée au premier accès après APPEAR_HOUR), ou None (pas encore l'heure, ou en pause)."""
    t = now_paris()
    if t.hour < APPEAR_HOUR or settings(db).get("paused"):
        return None
    day = t.date().isoformat(); row = db.get(HiddenCoin, day)
    if row is not None and not row.found_by and not is_valid(row.spot):          # pièce d'un ancien format : on la recache
        row.spot = draw_spot(db); row.salt = secrets.token_hex(8); db.commit()
    if row is None and create:
        row = HiddenCoin(day=day, spot=draw_spot(db), salt=secrets.token_hex(8)); db.add(row)
        try:
            db.commit()
        except Exception:
            db.rollback(); row = db.get(HiddenCoin, day)            # un autre appel l'a créée en même temps
    return row


def state(db: Session) -> dict:
    """Pour /me : rien sur la cachette (seul le serveur la connaît), la valeur et les indices déjà donnés."""
    t = now_paris(); row = today_coin(db)
    if row is None:
        return {"active": False, "appear_hour": APPEAR_HOUR, "paused": bool(settings(db).get("paused"))}
    out = {"active": True, "day": row.day, "appear_hour": APPEAR_HOUR, "value": value_at(t), "max": VALUES[0], "min": VALUES[-1]}
    if row.found_by:
        out["found"] = {"pseudo": row.found_pseudo, "at": row.found_at.strftime("%H:%M") if row.found_at else None,
                        "credits": row.credits, "where": describe(row.spot)}
    else:
        out["hints"] = hints_now(db, row.spot, t)
        nxt = [h for h in HINT_HOURS if h > t.hour]
        out["next_hint_hour"] = nxt[0] if nxt else None
        out["next_value"] = value_at(t.replace(hour=nxt[0], minute=0)) if nxt else None   # ce qu'elle vaudra au prochain indice
    return out


class ClaimRequest(BaseModel):
    spot: str = Field(min_length=1, max_length=200)


def _client_ip(request: Request) -> str:
    try:
        from .admin_attempts import client_ip
        return client_ip(request)
    except Exception:
        return "?"


def check_limits(t: datetime) -> tuple:
    """(limite par compte, limite par adresse) à cette heure : elles grandissent à chaque indice donné."""
    n = sum(1 for h in HINT_HOURS if t.hour >= h)
    return CHECKS_BASE + n * CHECKS_PER_HINT, CHECKS_IP_BASE + n * CHECKS_IP_PER_HINT


def _old_enough(user: User) -> bool:
    return user.created_at is None or datetime.utcnow() - user.created_at >= timedelta(hours=MIN_ACCOUNT_HOURS)


_PURGED = {"day": None}


def _purge(db: Session, day: str) -> None:
    """Une fois par jour : on oublie les fouilles de plus de 7 jours."""
    if _PURGED["day"] == day:
        return
    old = (datetime.fromisoformat(day) - timedelta(days=7)).date().isoformat()
    db.query(CoinCheck).filter(CoinCheck.day < old).delete(synchronize_session=False); _PURGED["day"] = day


@router.post("/coin/check")
def check(payload: ClaimRequest, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Le joueur vient d'ouvrir un endroit : la pièce est-elle ici ? Seul le serveur connaît la cachette."""
    row = today_coin(db)
    if row is None or row.found_by or not _old_enough(user):
        return {"here": False}
    t = now_paris()
    seen = db.query(CoinCheck).filter_by(day=row.day, user_id=user.id, spot=payload.spot).first()
    if seen is None:
        per_user, per_ip = check_limits(t); nxt = [h for h in HINT_HOURS if h > t.hour]
        mine = db.query(func.count(CoinCheck.id)).filter_by(day=row.day, user_id=user.id)
        if mine.scalar() >= per_user:
            raise HTTPException(status_code=429, detail="Tu as déjà fouillé %d endroits aujourd'hui : la pièce ne se montrera plus à toi %s." % (per_user, ("avant le prochain indice (%d h)" % nxt[0]) if nxt else "avant demain"))
        if mine.filter(CoinCheck.at >= t - timedelta(minutes=1)).scalar() >= CHECKS_PER_MINUTE:
            raise HTTPException(status_code=429, detail="Doucement ! Trop d'endroits fouillés en une minute.")
        ip = _client_ip(request)
        if ip != "?" and db.query(func.count(CoinCheck.id)).filter_by(day=row.day, ip=ip).scalar() >= per_ip:
            raise HTTPException(status_code=429, detail="Trop d'endroits fouillés depuis cet appareil aujourd'hui.")
        _purge(db, row.day)
        db.add(CoinCheck(day=row.day, user_id=user.id, ip=ip, spot=payload.spot, at=t)); db.commit()
    if payload.spot != row.spot:
        return {"here": False}
    h = fingerprint(row.salt, row.spot)                # place de la pièce dans l'endroit (la même pour tous)
    return {"here": True, "left": 4 + int(h[:2], 16) % 86, "top": 8 + int(h[2:4], 16) % 80}


@router.post("/coin/claim")
def claim(payload: ClaimRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    row = today_coin(db)
    if row is None:
        raise HTTPException(status_code=400, detail="Pas de pièce cachée en ce moment (elle apparaît à %d h)" % APPEAR_HOUR)
    if row.found_by:
        raise HTTPException(status_code=409, detail="Trop tard ! %s l'a trouvée à %s." % (row.found_pseudo, row.found_at.strftime("%H:%M") if row.found_at else "?"))
    if payload.spot != row.spot or db.query(CoinCheck).filter_by(day=row.day, user_id=user.id, spot=row.spot).first() is None:
        raise HTTPException(status_code=400, detail="Pas de pièce ici")       # il faut l'avoir vue en ouvrant l'endroit (/coin/check)
    t = now_paris(); value = value_at(t); where = describe(row.spot)
    if user.is_test:                                   # compte de test : pour essayer, sans rien prendre aux joueurs
        return {"status": "test", "credits": 0, "value": value, "where": where, "message": "Compte de test : la pièce reste en place pour les joueurs."}
    res = db.execute(update(HiddenCoin).where(HiddenCoin.day == row.day, HiddenCoin.found_by.is_(None))
                     .values(found_by=user.id, found_pseudo=user.pseudo, found_at=t, credits=value))
    if res.rowcount != 1:                              # quelqu'un l'a prise une fraction de seconde avant
        db.rollback(); db.refresh(row)
        raise HTTPException(status_code=409, detail="Trop tard ! %s l'a trouvée juste avant toi." % (row.found_pseudo or "Quelqu'un"))
    credit_log.add(user, value, "Pièce cachée", "trouvée %s à %s" % (where, t.strftime("%H:%M")))
    chat.add_event(db, "🪙 %s a trouvé la pièce cachée %s à %s : +%d crédits ! Prochaine pièce demain à %d h." % (user.pseudo, where, t.strftime("%Hh%M"), value, APPEAR_HOUR), user)
    db.commit()
    return {"status": "ok", "credits": value, "where": where, "at": t.strftime("%H:%M"), "balance": user.credits}


class CoinSettings(BaseModel):
    paused: bool = None
    move: bool = False                  # recache la pièce du jour ailleurs (si personne ne l'a trouvée)


@router.get("/admin/hidden-coin", dependencies=[Depends(require_admin)])
def admin_coin(db: Session = Depends(get_db)):
    row = today_coin(db); t = now_paris()
    rows = db.query(HiddenCoin).order_by(HiddenCoin.day.desc()).limit(30).all()
    return {"settings": settings(db), "now": t.strftime("%Y-%m-%d %H:%M"), "value_now": value_at(t), "hint_hours": list(HINT_HOURS),
            "today": ({"day": row.day, "spot": row.spot, "where": describe(row.spot), "hints": hints_for(db, row.spot), "found_by": row.found_pseudo,
                       "found_at": row.found_at.strftime("%H:%M") if row.found_at else None, "credits": row.credits} if row else None),
            "checks_today": _checks_today(db, row.day if row else t.date().isoformat()),
            "history": [{"day": r.day, "where": describe(r.spot), "found_by": r.found_pseudo,
                         "found_at": r.found_at.strftime("%H:%M") if r.found_at else None, "credits": r.credits} for r in rows]}


def _checks_today(db: Session, day: str) -> list:
    """Les comptes qui ont fouillé le plus d'endroits aujourd'hui (pour repérer un tricheur)."""
    rows = (db.query(CoinCheck.user_id, func.count(CoinCheck.id), func.count(func.distinct(CoinCheck.ip))).filter_by(day=day)
            .group_by(CoinCheck.user_id).order_by(func.count(CoinCheck.id).desc()).limit(15).all())
    names = {u.id: u.pseudo for u in db.query(User).filter(User.id.in_([r[0] for r in rows])).all()} if rows else {}
    return [{"pseudo": names.get(uid, "?"), "checks": n, "ips": ips} for uid, n, ips in rows]


@router.post("/admin/hidden-coin-settings", dependencies=[Depends(require_admin)])
def admin_coin_settings(payload: CoinSettings, db: Session = Depends(get_db)):
    st = settings(db)
    if payload.paused is not None:
        st["paused"] = bool(payload.paused)
    row = db.get(AppSetting, SETTING)
    if row is None:
        db.add(AppSetting(key=SETTING, value=json.dumps(st)))
    else:
        row.value = json.dumps(st)
    db.commit()
    moved = None
    if payload.move:
        coin = today_coin(db)
        if coin is None:
            raise HTTPException(status_code=400, detail="Pas de pièce aujourd'hui (avant %d h, ou en pause)" % APPEAR_HOUR)
        if coin.found_by:
            raise HTTPException(status_code=400, detail="La pièce du jour a déjà été trouvée par %s" % coin.found_pseudo)
        coin.spot = draw_spot(db, avoid=coin.spot); coin.salt = secrets.token_hex(8); db.commit()
        moved = describe(coin.spot)
    return {"status": "ok", "settings": st, "moved_to": moved}


def on_user_deleted(db: Session, user_id: str) -> None:
    db.query(CoinCheck).filter_by(user_id=user_id).delete(synchronize_session=False)
    db.query(HiddenCoin).filter_by(found_by=user_id).update({"found_by": "(compte supprimé)"}, synchronize_session=False)       # la pièce reste prise
    try:                                            # la pièce du jour était dans son profil : on la recache ailleurs
        u = db.get(User, user_id)
        row = today_coin(db, create=False)
        if u is not None and row is not None and not row.found_by and row.spot == "profile:" + u.pseudo:
            row.spot = draw_spot(db, avoid=row.spot); row.salt = secrets.token_hex(8)
    except Exception:
        pass
