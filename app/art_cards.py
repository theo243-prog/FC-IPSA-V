"""
Cartes Art (branche `cartes-art`, 04/12/2026, demandé par Théo) : une illustration artistique de chaque joueur du club,
la carte la plus rare du jeu (plus rare que la légendaire).

- Rareté `art` (`Tier.art`), UNE carte par vrai joueur ou fan (`KINDS`, fans ajoutés le même jour à la demande de Théo), créée seulement quand son image existe :
  « Photo d'un joueur » avec la rareté « art » (`game_logic.set_tier_photo`), puis `sync` crée la carte. Sans image : pas de
  carte, jamais tirée. Retirer l'image retire la carte du tirage (les exemplaires déjà gagnés restent).
- Carte de COLLECTION : ne joue nulle part (1v1, tournoi, défi du club, draft), pas de note, pas de niveau. Se vend, s'échange,
  part aux enchères. Hors du % de collection et de la complétion (`game_logic.hidden_collection_tiers`).
- Tirage : chaque carte tirée dans un pack (gratuit, shop, match, ultra, packs joueur ; pas les packs d'édition du Pass) a
  1 chance sur `one_in` (défaut `ONE_IN` = 1000, réglable sans déploiement) d'être remplacée par l'Art d'un joueur tiré au hasard
  parmi ceux qui ont une image. Événement « art_week » (onglet Événements) : chance ×`WEEK_FACTOR` (= 2).
  Repère : une légendaire sort à 1 carte sur ~670 dans le pack classique, 1 sur ~330 dans le pack match.
- Fonction en essai `art` (`features.FEATURES`) : sans accès, jamais tirée, cachée de la collection (ni case « ? ») et des
  échanges ; pas d'annonce dans le chat tant qu'elle n'est pas ouverte à tous.
- Chaque Art tiré est noté (`art_draws`) et annoncé dans le chat (« 🎨 X a tiré l'Art de Y ! ») une fois la fonction ouverte à tous.
"""
import json
import random
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import Column, DateTime, Integer, String
from sqlalchemy.orm import Session

from .database import Base, get_db
from .models import AppSetting, Card, OwnedCard, Player, Tier, User, gen_id
from .common import require_admin
from . import game_logic, features

router = APIRouter()

FEATURE = "art"
ONE_IN = 1000              # 1 chance sur 1000 par carte tirée (≈ 27 Arts par mois pour ~8 500 packs)
WEEK_FACTOR = 2            # événement « art_week » : chance doublée
KINDS = ("joueur", "fan")    # qui peut avoir sa carte Art (ni mascotte, ni équipement, ni carte de collection)
SETTING = "art_cards"      # app_settings : {"one_in": N}
RNG = random.Random()      # remplacé dans les tests


class ArtDraw(Base):
    """Un Art tiré dans un pack (statistiques de l'admin)."""
    __tablename__ = "art_draws"
    id = Column(String, primary_key=True, default=gen_id)
    user_id = Column(String, nullable=False, index=True)
    card_id = Column(String, nullable=False)
    pack = Column(String, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


# ------------------------------------------------------------------ réglages
def one_in(db: Session) -> int:
    row = db.get(AppSetting, SETTING)
    try:
        v = int((json.loads(row.value) or {}).get("one_in")) if row is not None else ONE_IN
    except (TypeError, ValueError):
        v = ONE_IN
    return max(1, v)


def week_active(db: Session) -> bool:
    from . import events
    try:
        return bool(events.active(db, "art_week"))
    except Exception:
        return False


def chance(db: Session) -> float:
    """Chance qu'une carte tirée soit un Art (événement « semaine Art » compris)."""
    return min(1.0, (WEEK_FACTOR if week_active(db) else 1) / one_in(db))


def allowed(db: Session, user=None) -> bool:
    """Le joueur peut-il tirer et voir les cartes Art ? Sans joueur : la fonction est-elle ouverte à tous ?"""
    if user is None:
        return bool(features.get(db, FEATURE)["public"])
    return features.has_access(db, user, FEATURE)


# ------------------------------------------------------------------ cartes
def has_image(player: Player) -> bool:
    return bool(game_logic.tier_photos(player).get("art"))


def sync(db: Session) -> int:
    """Crée la carte Art de chaque vrai joueur qui a une image « art » (sans commit). Renvoie le nombre de cartes créées."""
    db.flush()                                              # (la session ne se vide pas toute seule : l'image qui vient d'être posée doit être vue)
    have = {pid for (pid,) in db.query(Card.player_id).filter(Card.tier == Tier.art).all()}
    n = 0
    for p in db.query(Player).filter(Player.tier_photos.isnot(None)).all():
        if p.id not in have and has_image(p) and game_logic.card_kind(p) in KINDS:
            db.add(Card(player_id=p.id, tier=Tier.art, vitesse=0, tir=0)); n += 1
    if n:
        db.flush()
    return n


def pool(db: Session) -> list:
    """Les cartes Art qu'on peut tirer : celles dont l'image existe."""
    return [c for c in db.query(Card).filter(Card.tier == Tier.art).all() if has_image(c.player)]


def drawer(db: Session, user) -> Optional[callable]:
    """Pour un pack : une fonction `draw(taken)` qui renvoie un Art (ou None, cas le plus fréquent). None si le joueur
    n'y a pas accès ou qu'aucun Art n'existe (rien n'est tiré au hasard dans ce cas)."""
    try:
        if not allowed(db, user):
            return None
        cards = pool(db)
        if not cards:
            return None
        p = chance(db)
    except Exception:
        return None

    def draw(taken: set):
        if RNG.random() >= p:
            return None
        free = [c for c in cards if c.id not in taken]
        return RNG.choice(free) if free else None
    return draw


def record(db: Session, user: User, cards: list, pack: str) -> None:
    """Note les Arts tirés et les annonce dans le chat (sans commit ; rien d'annoncé pendant l'essai ni pour un compte de test)."""
    from . import chat
    for c in cards:
        db.add(ArtDraw(user_id=user.id, card_id=c.id, pack=pack))
        if allowed(db) and not getattr(user, "is_test", False):
            chat.add_event(db, "🎨 %s a tiré l'Art de %s ! Une des cartes les plus rares du jeu." % (user.pseudo, c.player.name), user=user)


def on_user_deleted(db: Session, user_id: str) -> None:
    db.query(ArtDraw).filter_by(user_id=user_id).delete(synchronize_session=False)


def tick(db: Session) -> None:
    if sync(db):
        db.commit()


# ------------------------------------------------------------------ administration
class ArtSettings(BaseModel):
    one_in: int = Field(ge=10, le=1000000)


@router.post("/admin/art-settings", dependencies=[Depends(require_admin)])
def admin_settings(payload: ArtSettings, db: Session = Depends(get_db)):
    row = db.get(AppSetting, SETTING)
    value = json.dumps({"one_in": payload.one_in})
    if row is None:
        db.add(AppSetting(key=SETTING, value=value))
    else:
        row.value = value
    db.commit()
    return {"status": "ok", "one_in": payload.one_in, "chance_pct": round(100 / payload.one_in, 3)}


@router.get("/admin/art", dependencies=[Depends(require_admin)])
def admin_view(db: Session = Depends(get_db)):
    sync(db); db.commit()
    owners = {}
    for o in db.query(OwnedCard).join(Card).filter(Card.tier == Tier.art, OwnedCard.quantity > 0).all():
        owners.setdefault(o.card_id, []).append("%s ×%d" % (o.user.pseudo, o.quantity) if o.quantity > 1 else o.user.pseudo)
    drawn = {}
    for d in db.query(ArtDraw).all():
        drawn[d.card_id] = drawn.get(d.card_id, 0) + 1
    real = sorted((p for p in db.query(Player).all() if game_logic.card_kind(p) in KINDS and not p.unique_card), key=lambda p: (game_logic.card_kind(p) != "joueur", p.name.lower()))
    cards = {c.player_id: c for c in db.query(Card).filter(Card.tier == Tier.art).all()}
    rows = [{"joueur": p.name + (" (fan)" if game_logic.card_kind(p) == "fan" else ""), "image": game_logic.tier_photos(p).get("art") or "— (pas encore)", "tirée": drawn.get(cards[p.id].id, 0) if p.id in cards else 0,
             "détenteurs": ", ".join(owners.get(cards[p.id].id, [])) if p.id in cards else ""} for p in real]
    s = features.get(db, FEATURE)
    return {"one_in": one_in(db), "semaine_art": week_active(db), "chance_actuelle": "1 sur %d" % round(1 / chance(db)),
            "ouvert_a_tous": bool(s["public"]), "comptes_essai": s["allowed"],
            "avec_image": sum(1 for p in real if has_image(p)), "joueurs": len(real), "tirages": sum(drawn.values()), "cartes": rows}
