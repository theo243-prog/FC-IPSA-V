"""
La pièce cachée (branche `mini-jeux-credits`, 06/12/2026, demandé par Théo).

- Chaque jour (heure de Paris), à partir de APPEAR_HOUR (8 h), UNE pièce d'or est cachée quelque part sur le site, au même endroit
  pour tout le monde. L'endroit est tiré au hasard (hasard du système, jamais calculable depuis le code public) parmi SPOTS et
  enregistré (table `hidden_coins`, une ligne par jour).
- Le PREMIER qui la touche la gagne. Elle vaut de plus en plus au fil de la journée : VALUE_START à 8 h, + VALUE_PER_HOUR par heure
  (calculé à la minute), VALUE_MAX au plus (100 crédits à 23 h). Celui qui la voit peut donc attendre… au risque qu'un autre la prenne.
- Le site ne reçoit jamais l'endroit en clair : seulement une empreinte (sha256 du sel du jour et de l'endroit). Chaque cachette du site
  calcule son empreinte et n'affiche la pièce que si elle correspond. Le serveur vérifie l'endroit au moment de la prise.
- Trouvée : crédits (« Pièce cachée » dans l'historique), message du chat avec l'endroit, l'heure et le gain. Un compte de test peut la
  toucher pour essayer : il ne gagne rien et la pièce reste en place.
- Admin : GET /admin/hidden-coin (pièce du jour, endroit, historique), POST /admin/hidden-coin-settings {paused?, move?}.
"""
import hashlib
import json
import os
import random
import secrets
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import Column, DateTime, Integer, String, update
from sqlalchemy.orm import Session

from . import chat, credit_log
from .common import require_admin
from .database import Base, get_db
from .models import AppSetting, User
from .security import get_current_user

router = APIRouter()

APPEAR_HOUR = 8
VALUE_START, VALUE_PER_HOUR, VALUE_MAX = 10, 6, 100
SETTING = "hidden_coin"
# Les cachettes (identifiant : ce qu'on écrit dans le chat une fois trouvée). Le site a la même liste (COIN_SPOTS dans index.html).
SPOTS = {
    "brand": "sous le logo du club",
    "pack-actions": "sous le bouton d'ouverture des packs",
    "pack-hero": "derrière le pack officiel",
    "coll-intro": "dans le texte de la collection",
    "coll-tools": "dans les outils de la collection",
    "market-auction": "dans « Mettre une carte aux enchères »",
    "market-offers": "dans « Offres d'achat pour tes cartes »",
    "market-myoffers": "dans « Mes offres d'achat »",
    "market-swaps": "dans les échanges de cartes",
    "market-history": "dans l'historique des échanges",
    "shop": "en haut du shop",
    "classement": "en haut du classement",
    "tournoi-rules": "dans les règles du tournoi",
    "chat": "dans le chat du club",
    "news-upcoming": "dans les prochains matchs",
    "news-prono": "dans les pronostics",
    "news-stats": "dans les stats des joueurs",
    "duel-proposals": "dans la liste des défis 1v1",
    "duel-club": "dans le défi du club",
    "duel-board": "dans le classement Elo",
    "duel-history": "dans les derniers matchs 1v1",
    "footer": "en bas de la page",
}
RNG = random.SystemRandom()                    # (remplaçable dans les tests)


class HiddenCoin(Base):
    __tablename__ = "hidden_coins"
    day = Column(String, primary_key=True)              # « AAAA-MM-JJ » (Paris)
    spot = Column(String, nullable=False)
    salt = Column(String, nullable=False)
    found_by = Column(String, nullable=True)            # identifiant du joueur (vide : pas encore trouvée)
    found_pseudo = Column(String, nullable=True)
    found_at = Column(DateTime, nullable=True)          # heure de Paris
    credits = Column(Integer, nullable=True)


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
    """Valeur de la pièce à une heure de Paris (0 avant APPEAR_HOUR)."""
    if t.hour < APPEAR_HOUR:
        return 0
    hours = (t.hour - APPEAR_HOUR) + t.minute / 60
    return min(VALUE_MAX, VALUE_START + int(hours * VALUE_PER_HOUR))


def fingerprint(salt: str, spot: str) -> str:
    return hashlib.sha256((salt + ":" + spot).encode("utf-8")).hexdigest()


def today_coin(db: Session, create: bool = True):
    """La pièce du jour (créée au premier accès après APPEAR_HOUR), ou None (pas encore l'heure, ou en pause)."""
    t = now_paris()
    if t.hour < APPEAR_HOUR or settings(db).get("paused"):
        return None
    day = t.date().isoformat(); row = db.get(HiddenCoin, day)
    if row is None and create:
        row = HiddenCoin(day=day, spot=RNG.choice(sorted(SPOTS)), salt=secrets.token_hex(8)); db.add(row)
        try:
            db.commit()
        except Exception:
            db.rollback(); row = db.get(HiddenCoin, day)            # un autre appel l'a créée en même temps
    return row


def state(db: Session) -> dict:
    """Pour /me : de quoi afficher la pièce (empreinte seulement, jamais l'endroit tant qu'elle n'est pas trouvée)."""
    t = now_paris(); row = today_coin(db)
    if row is None:
        return {"active": False, "appear_hour": APPEAR_HOUR, "paused": bool(settings(db).get("paused"))}
    out = {"active": True, "day": row.day, "appear_hour": APPEAR_HOUR, "value": value_at(t), "per_hour": VALUE_PER_HOUR, "max": VALUE_MAX}
    if row.found_by:
        out["found"] = {"pseudo": row.found_pseudo, "at": row.found_at.strftime("%H:%M") if row.found_at else None,
                        "credits": row.credits, "where": SPOTS.get(row.spot, row.spot)}
    else:
        out["h"] = fingerprint(row.salt, row.spot); out["s"] = row.salt
    return out


class ClaimRequest(BaseModel):
    spot: str = Field(min_length=1, max_length=40)


@router.post("/coin/claim")
def claim(payload: ClaimRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    row = today_coin(db)
    if row is None:
        raise HTTPException(status_code=400, detail="Pas de pièce cachée en ce moment (elle apparaît à %d h)" % APPEAR_HOUR)
    if row.found_by:
        raise HTTPException(status_code=409, detail="Trop tard ! %s l'a trouvée à %s." % (row.found_pseudo, row.found_at.strftime("%H:%M") if row.found_at else "?"))
    if payload.spot != row.spot:
        raise HTTPException(status_code=400, detail="Pas de pièce ici")
    t = now_paris(); value = value_at(t); where = SPOTS.get(row.spot, row.spot)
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
    move: bool = False                  # déplace la pièce du jour (si personne ne l'a trouvée)


@router.get("/admin/hidden-coin", dependencies=[Depends(require_admin)])
def admin_coin(db: Session = Depends(get_db)):
    row = today_coin(db); t = now_paris()
    rows = db.query(HiddenCoin).order_by(HiddenCoin.day.desc()).limit(30).all()
    return {"settings": settings(db), "now": t.strftime("%Y-%m-%d %H:%M"), "value_now": value_at(t), "spots": SPOTS,
            "today": ({"day": row.day, "spot": row.spot, "where": SPOTS.get(row.spot), "found_by": row.found_pseudo,
                       "found_at": row.found_at.strftime("%H:%M") if row.found_at else None, "credits": row.credits} if row else None),
            "history": [{"day": r.day, "where": SPOTS.get(r.spot, r.spot), "found_by": r.found_pseudo,
                         "found_at": r.found_at.strftime("%H:%M") if r.found_at else None, "credits": r.credits} for r in rows]}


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
        coin.spot = RNG.choice(sorted(s for s in SPOTS if s != coin.spot)); coin.salt = secrets.token_hex(8); db.commit()
        moved = SPOTS[coin.spot]
    return {"status": "ok", "settings": st, "moved_to": moved}


def on_user_deleted(db: Session, user_id: str) -> None:
    db.query(HiddenCoin).filter_by(found_by=user_id).update({"found_by": "(compte supprimé)"}, synchronize_session=False)       # la pièce reste prise
