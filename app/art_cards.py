"""
Cartes Art (branche `cartes-art`, 04/12/2026, demandé par Théo) : une illustration artistique de chaque joueur du club,
la carte la plus rare du jeu (plus rare que la légendaire).

- Rareté `art` (`Tier.art`), UNE carte par vrai joueur ou fan (`KINDS`, fans ajoutés le même jour à la demande de Théo), créée seulement quand son image existe :
  « Photo d'un joueur » avec la rareté « art » (`game_logic.set_tier_photo`), puis `sync` crée la carte. Sans image : pas de
  carte, jamais tirée. Retirer l'image retire la carte du tirage (les exemplaires déjà gagnés restent).
- Carte de COLLECTION : ne joue nulle part (1v1, tournoi, défi du club, draft), pas de note, pas de niveau. Se vend, s'échange,
  part aux enchères. Hors du % de collection et de la complétion (`game_logic.hidden_collection_tiers`).
- Tirage : chaque carte tirée dans un pack (gratuit, shop, match, ultra, packs joueur ; pas les packs d'édition du Pass) a
  1 chance sur `one_in` (défaut `ONE_IN` = 400 depuis le 09/12/2026, avant 1000 ; réglable sans déploiement) d'être remplacée par l'Art
  d'un joueur tiré au hasard parmi ceux qui ont une image. Événement « art_week » (onglet Événements) : chance ×`WEEK_FACTOR` (= 2).
- Première Art garantie (branche `art-premiere-garantie`, 09/12/2026, demandé par Théo : à 1 sur 1000, la moitié des joueurs
  n'en aurait eu aucune) : tant qu'un joueur n'a jamais tiré ni possédé d'Art, chaque pack ouvert avec accès compte
  (`user_counters` « art_pity ») ; au `PITY_PACKS` = 40e, la 1re carte du pack est forcément un Art. Ensuite, le hasard seul.
  Repère : une légendaire sort à 1 carte sur ~670 dans le pack classique, 1 sur ~330 dans le pack match.
- Fonction en essai `art` (`features.FEATURES`) : sans accès, jamais tirée, cachée de la collection (ni case « ? ») et des
  échanges ; pas d'annonce dans le chat tant qu'elle n'est pas ouverte à tous.
- Chaque Art tiré est noté (`art_draws`) et annoncé dans le chat (« 🎨 X a tiré l'Art de Y ! ») une fois la fonction ouverte à tous.
- Puzzle Art (branche `puzzle-art`, 09/12/2026, demandé par Théo) : `GET /art/puzzle?pseudo=` (compte connecté avec accès) = une pièce
  par carte Art du tirage, dans un ORDRE FIXE (`ORDER_SETTING`, app_settings) : les premières par ordre alphabétique, puis chaque
  nouvelle Art À LA FIN (le puzzle grandit sans que les pièces déjà posées bougent). Une pièce pas possédée ne dit rien (ni nom, ni image).
- Images en .webp : au démarrage, une seule fois (verrou job_runs `WEBP_LOCK`), l'image « art » des joueurs de `WEBP_READY`
  passe de « /photos/x-art.png|jpeg » à « /photos/x-art.webp » (fichiers faits par outils/convertir_art_webp.py ; 80 Mo → 6 Mo).
"""
import json
import random
import re
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import Column, DateTime, Integer, String, func
from sqlalchemy.orm import Session

from .database import Base, get_db
from .models import AppSetting, Card, OwnedCard, Player, Tier, User, gen_id
from .common import require_admin, optional_user
from . import game_logic, features

router = APIRouter()

FEATURE = "art"
ONE_IN = 400               # 1 chance sur 400 par carte tirée (≈ 110 Arts du 10 au 31/12/2026 d'après la sauvegarde ; 1000 avant le 09/12/2026)
PITY_PACKS = 40            # première Art garantie au plus tard au 40e pack ouvert sans en avoir jamais eu
PITY_KEY = "art_pity"      # user_counters : packs ouverts (avec accès) sans avoir jamais eu d'Art
WEEK_FACTOR = 2            # événement « art_week » : chance doublée
KINDS = ("joueur", "fan")    # qui peut avoir sa carte Art (ni mascotte, ni équipement, ni carte de collection)
SETTING = "art_cards"      # app_settings : {"one_in": N}
RNG = random.Random()      # remplacé dans les tests
ORDER_SETTING = "art_puzzle_order"   # app_settings : liste des identifiants des cartes Art, dans l'ordre du puzzle
WEBP_LOCK = "art_webp_2026_12"        # job_runs : images Art passées en .webp (une seule fois)
WEBP_READY = {"alexi", "arthur", "brice", "clement", "come", "eliott", "emrys", "eva", "fleur", "gaetan", "ilan", "leo", "lucas", "mael",
              "marco", "martin", "matheo", "mathieu", "mathys", "matteo", "nath", "nico", "soel", "theo", "thibaud", "tim", "vincent", "yann"}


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


def owned_counts(db: Session, user_ids=None) -> tuple:
    """({utilisateur: cartes Art du tirage possédées}, nombre de cartes Art du tirage) : colonne « Puzzle Art » du classement, profil, succès."""
    ids = [c.id for c in pool(db)]
    if not ids:
        return {}, 0
    q = db.query(OwnedCard.user_id, func.count(OwnedCard.card_id)).filter(OwnedCard.quantity > 0, OwnedCard.card_id.in_(ids))
    if user_ids is not None:
        q = q.filter(OwnedCard.user_id.in_(list(user_ids)))
    return {u: n for u, n in q.group_by(OwnedCard.user_id).all()}, len(ids)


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
    state = {"force": False}
    try:
        if not has_had_art(db, user):                   # première Art garantie : ce pack compte
            from . import profiles
            profiles.bump(db, user, PITY_KEY)
            state["force"] = profiles._counter(db, user.id, PITY_KEY) >= PITY_PACKS
    except Exception:
        pass

    def draw(taken: set):
        forced, state["force"] = state["force"], False
        if not forced and RNG.random() >= p:
            return None
        free = [c for c in cards if c.id not in taken]
        return RNG.choice(free) if free else None
    return draw


def has_had_art(db: Session, user) -> bool:
    """Le joueur a-t-il déjà tiré une carte Art, ou en possède-t-il une (achat, échange) ?"""
    if db.query(ArtDraw.id).filter_by(user_id=user.id).first() is not None:
        return True
    return db.query(OwnedCard.id).join(Card).filter(OwnedCard.user_id == user.id, Card.tier == Tier.art, OwnedCard.quantity > 0).first() is not None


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


# ------------------------------------------------------------------ puzzle
def puzzle_order(db: Session) -> list:
    """Les cartes Art du tirage dans l'ordre du puzzle ; une nouvelle carte s'ajoute à la fin (enregistré, sans commit)."""
    cards = pool(db)
    row = db.get(AppSetting, ORDER_SETTING)
    try:
        saved = [str(x) for x in (json.loads(row.value) if row is not None else [])]
    except (TypeError, ValueError):
        saved = []
    known = set(saved)
    new = sorted((c for c in cards if c.id not in known), key=lambda c: c.player.name.lower())
    if new:
        saved += [c.id for c in new]
        if row is None:
            db.add(AppSetting(key=ORDER_SETTING, value=json.dumps(saved)))
        else:
            row.value = json.dumps(saved)
        db.flush()
    by_id = {c.id: c for c in cards}
    return [by_id[i] for i in saved if i in by_id]


@router.get("/art/puzzle")
def puzzle(pseudo: Optional[str] = None, db: Session = Depends(get_db), user=Depends(optional_user)):
    """Le puzzle Art d'un joueur (le sien sans pseudo). Une pièce manquante n'envoie ni nom ni image."""
    if user is None:
        raise HTTPException(status_code=401, detail="Connecte-toi pour voir le puzzle")
    features.require(db, user, FEATURE)
    target = user
    if pseudo and pseudo != user.pseudo:
        target = db.query(User).filter(User.pseudo == pseudo).first()
        if target is None:
            raise HTTPException(status_code=404, detail="Joueur introuvable")
    order = puzzle_order(db)
    db.commit()
    ids = [c.id for c in order]
    have = {cid for (cid,) in db.query(OwnedCard.card_id).filter(OwnedCard.user_id == target.id, OwnedCard.quantity > 0, OwnedCard.card_id.in_(ids)).all()} if ids else set()
    pieces = [{"owned": True, "card_id": c.id, "name": c.player.name, "photo": game_logic.tier_photos(c.player).get("art")} if c.id in have else {"owned": False}
              for c in order]
    return {"pseudo": target.pseudo, "mine": target.id == user.id, "owned": len(have), "total": len(order), "pieces": pieces}


# ------------------------------------------------------------------ lancement (branche `art-lancement`, 10/12/2026, demandé par Théo)
# À la première visite après l'ouverture (accès « art »), le site joue une fois le puzzle COMPLET (toutes les illustrations, pour donner
# envie), visible une dizaine de secondes, puis les pièces que le joueur n'a pas s'effacent en cases noires. Seulement les images :
# jamais de nom (le joueur les découvre en les tirant). Vu une fois par compte (user_counters « art_launch_seen »).
LAUNCH_KEY = "art_launch_seen"


def launch_state(db: Session, user) -> Optional[dict]:
    """{show: True} si l'animation de lancement reste à montrer à ce compte (None sinon)."""
    from . import profiles
    if user is None or not allowed(db, user) or profiles._counter(db, user.id, LAUNCH_KEY) > 0 or not pool(db):
        return None
    return {"show": True}


def safe_launch_state(db: Session, user) -> Optional[dict]:
    try:
        return launch_state(db, user)
    except Exception:
        db.rollback()
        return None


@router.get("/art/launch")
def launch(db: Session = Depends(get_db), user=Depends(optional_user)):
    """Le puzzle complet du lancement : l'image de chaque pièce (sans nom) et celles que le joueur a déjà."""
    if user is None:
        raise HTTPException(status_code=401, detail="Connecte-toi pour voir le puzzle")
    features.require(db, user, FEATURE)
    order = puzzle_order(db)
    db.commit()
    ids = [c.id for c in order]
    have = {cid for (cid,) in db.query(OwnedCard.card_id).filter(OwnedCard.user_id == user.id, OwnedCard.quantity > 0, OwnedCard.card_id.in_(ids)).all()} if ids else set()
    pieces = [{"photo": game_logic.tier_photos(c.player).get("art"), "owned": c.id in have} for c in order]
    return {"total": len(order), "owned": len(have), "one_in": one_in(db), "pity_packs": PITY_PACKS, "pieces": pieces}


@router.post("/art/launch/seen")
def launch_seen(db: Session = Depends(get_db), user=Depends(optional_user)):
    from . import profiles
    if user is None:
        raise HTTPException(status_code=401, detail="Connecte-toi")
    profiles.bump(db, user, LAUNCH_KEY, 1, maximum=True)        # (deux appareils en même temps : reste à 1)
    db.commit()
    return {"status": "ok"}


class LaunchReset(BaseModel):
    pseudo: str


@router.post("/admin/art-launch-reset", dependencies=[Depends(require_admin)])
def admin_launch_reset(payload: LaunchReset, db: Session = Depends(get_db)):
    """Rejoue l'animation de lancement pour un compte (à sa prochaine visite)."""
    from .profiles import UserCounter
    u = db.query(User).filter(User.pseudo == payload.pseudo).first()
    if u is None:
        raise HTTPException(status_code=404, detail="Joueur introuvable")
    db.query(UserCounter).filter_by(user_id=u.id, key=LAUNCH_KEY).delete(synchronize_session=False)
    db.commit()
    return {"status": "ok", "pseudo": u.pseudo}


def webp_once(db: Session) -> int:
    """Une seule fois par base : les images Art déjà converties passent en .webp. Renvoie le nombre d'images changées."""
    from .models import JobRun
    if db.get(JobRun, WEBP_LOCK) is not None:
        return 0
    db.add(JobRun(name=WEBP_LOCK, last_run_at=datetime.utcnow()))
    n = 0
    for p in db.query(Player).filter(Player.tier_photos.isnot(None)).all():
        m = re.fullmatch(r"/photos/([a-z]+)-art\.(png|jpe?g)", game_logic.tier_photos(p).get("art") or "", re.I)
        if m and m.group(1).lower() in WEBP_READY:
            game_logic.set_tier_photo(p, "art", "/photos/%s-art.webp" % m.group(1)); n += 1
    db.commit()
    return n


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
    return {"one_in": one_in(db), "semaine_art": week_active(db), "chance_actuelle": "1 sur %d" % round(1 / chance(db)), "premiere_garantie_au_pack": PITY_PACKS,
            "ouvert_a_tous": bool(s["public"]), "comptes_essai": s["allowed"],
            "avec_image": sum(1 for p in real if has_image(p)), "joueurs": len(real), "tirages": sum(drawn.values()), "cartes": rows}
