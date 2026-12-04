"""
Échange de cartes entre joueurs : une carte contre une carte, sans crédits.

Depuis le 26/11/2026 (branche echange-libre), TOUTE carte s'échange, dernier exemplaire compris, des deux côtés (avant : seulement des
doublons). Le niveau suit la carte comme au marché (card_levels.copy_leaving / copy_arriving) : un doublon part en copie normale, un
dernier exemplaire part avec son niveau, celui qui la reçoit garde son meilleur niveau. Une proposition reste ouverte 7 jours ; les
cartes sont vérifiées à nouveau au moment où elle est acceptée. Les trophées de saison et les exemplaires numérotés ne s'échangent
jamais ; les cartes communauté en essai ne sont montrées qu'à ceux qui y ont accès.

Plusieurs exemplaires d'un coup (30/11/2026, branche echange-quantites, demandé par Théo) : give_qty × une carte contre want_qty × une autre
(ex. 5 X contre 5 Y), de 1 à MAX_QTY chacun, en une seule proposition. Vérifié à la proposition et à l'acceptation (il faut avoir le nombre).
Le niveau part seulement si TOUS les exemplaires de la carte partent (sinon ce sont des copies normales, la copie évoluée reste).
Anciennes propositions : give_qty / want_qty vides = 1.
"""
from datetime import datetime, timedelta
from typing import List

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import Column, DateTime, Integer, String
from sqlalchemy.orm import Session

from .database import Base, get_db
from .models import Card, OwnedCard, Tier, User, gen_id
from .security import get_current_user
from . import game_logic, push

router = APIRouter()
MAX_OPEN, EXPIRES_DAYS = 5, 7
MAX_QTY = 99                     # exemplaires au plus d'une même carte dans un échange


class CardSwap(Base):
    """Une proposition d'échange (sans clés étrangères : nettoyage à la main à la suppression d'un compte)."""
    __tablename__ = "card_swaps"
    id = Column(String, primary_key=True, default=gen_id)
    proposer_id = Column(String, nullable=False, index=True)
    target_id = Column(String, nullable=False, index=True)
    give_card_id = Column(String, nullable=False)      # la carte que le proposeur donne
    want_card_id = Column(String, nullable=False)      # la carte qu'il demande en retour
    give_qty = Column(Integer, nullable=True, default=1)    # exemplaires donnés (vide = 1, anciennes propositions)
    want_qty = Column(Integer, nullable=True, default=1)    # exemplaires demandés
    status = Column(String, nullable=False, default="open")     # open / accepted / declined / cancelled / expired
    created_at = Column(DateTime, default=datetime.utcnow)
    resolved_at = Column(DateTime, nullable=True)


class SwapRequest(BaseModel):
    to: str
    give_card_id: str
    want_card_id: str
    give_qty: int = 1
    want_qty: int = 1


def _n(v) -> int:
    return max(1, int(v or 1))


def _tradeable(card: Card) -> bool:
    return card.tier not in (Tier.saison, Tier.numerotee) and game_logic.card_kind(card.player) not in ("trophee", "numerotee")      # trophées et exemplaires numérotés : jamais échangés


def _qty(db: Session, user_id: str, card_id: str) -> int:
    o = db.query(OwnedCard).filter_by(user_id=user_id, card_id=card_id).first()
    return o.quantity if o else 0


def _cout(card: Card) -> dict:
    from .main import card_out
    c = card_out(card)
    return {"id": c["id"], "player_name": c["player_name"], "tier": c["tier"], "poste": c.get("poste"), "player_photo_url": c.get("player_photo_url"), "display_name": c.get("display_name") or c["player_name"]}


TIER_NAMES = {"commune": "Commune", "rare": "Rare", "epique": "Épique", "legendaire": "Légendaire", "secrete": "Secrète", "speciale": "Spéciale", "gold": "Gold", "halloween": "Halloween", "noel": "Noël"}


def _named(card: Card, qty: int = 1) -> str:
    return "%s%s (%s)" % ("%d× " % qty if qty > 1 else "", _cout(card)["display_name"], TIER_NAMES.get(card.tier.value, card.tier.value))


def _expire(db: Session) -> None:
    limit = datetime.utcnow() - timedelta(days=EXPIRES_DAYS)
    for s in db.query(CardSwap).filter(CardSwap.status == "open", CardSwap.created_at < limit).all():
        s.status, s.resolved_at = "expired", datetime.utcnow()
    db.commit()


def _row(db: Session, s: CardSwap, names: dict) -> dict:
    give, want = db.get(Card, s.give_card_id), db.get(Card, s.want_card_id)
    return {"id": s.id, "from": names.get(s.proposer_id, "?"), "to": names.get(s.target_id, "?"), "give": _cout(give) if give else None, "want": _cout(want) if want else None,
            "give_qty": _n(s.give_qty), "want_qty": _n(s.want_qty), "status": s.status, "created_at": s.created_at.isoformat(), "resolved_at": s.resolved_at.isoformat() if s.resolved_at else None}


@router.get("/swaps/doubles/{pseudo}")
def player_doubles(pseudo: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Les doublons d'un joueur : ce qu'on peut lui demander en échange."""
    target = db.query(User).filter_by(pseudo=pseudo).first()
    if target is None:
        raise HTTPException(status_code=404, detail="Joueur introuvable")
    rows = db.query(OwnedCard).filter(OwnedCard.user_id == target.id, OwnedCard.quantity >= 2).all()
    return [{**_cout(o.card), "quantity": o.quantity} for o in rows if _tradeable(o.card)]


def _hidden_tiers(db: Session, user: User) -> set:
    hidden = {Tier.saison, Tier.numerotee}
    if not game_logic.community_allowed(db, user):
        hidden.add(Tier.communaute)                    # cartes communauté en essai : cachées à qui n'y a pas accès
    from . import art_cards
    if not art_cards.allowed(db, user):
        hidden.add(Tier.art)                           # cartes Art en essai : cachées à qui n'y a pas accès
    return hidden


@router.get("/swaps/cards/{pseudo}")
def player_cards(pseudo: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Les cartes d'un joueur qu'on peut lui demander en échange (toutes, dernier exemplaire compris, depuis le 26/11/2026)."""
    target = db.query(User).filter_by(pseudo=pseudo).first()
    if target is None:
        raise HTTPException(status_code=404, detail="Joueur introuvable")
    hidden = _hidden_tiers(db, user)
    rows = db.query(OwnedCard).filter(OwnedCard.user_id == target.id, OwnedCard.quantity >= 1).all()
    return [{**_cout(o.card), "quantity": o.quantity} for o in rows if o.card is not None and o.card.tier not in hidden and _tradeable(o.card)]


@router.get("/swaps/compare/{pseudo}")
def compare_collections(pseudo: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Comparer sa collection avec celle d'un joueur (22/11/2026, branche comparer-collections) : ses cartes qui me manquent, mes cartes
    qui lui manquent (de quoi proposer un échange en un clic ; depuis le 26/11/2026 toutes les cartes, plus seulement les doublons),
    et des nombres (cartes en commun, que lui seul a, que moi seul ai). Une carte qu'aucun des deux n'a n'apparaît jamais.
    Cartes communauté en essai : cachées à qui n'y a pas accès."""
    target = db.query(User).filter_by(pseudo=pseudo).first()
    if target is None:
        raise HTTPException(status_code=404, detail="Joueur introuvable")
    if target.id == user.id:
        raise HTTPException(status_code=400, detail="Choisis un autre joueur pour comparer vos collections")
    hidden = _hidden_tiers(db, user)
    mine = {o.card_id: o for o in db.query(OwnedCard).filter(OwnedCard.user_id == user.id, OwnedCard.quantity >= 1).all()}
    theirs = {o.card_id: o for o in db.query(OwnedCard).filter(OwnedCard.user_id == target.id, OwnedCard.quantity >= 1).all()}
    ok = lambda o: o.card is not None and o.card.tier not in hidden
    mine = {k: o for k, o in mine.items() if ok(o)}
    theirs = {k: o for k, o in theirs.items() if ok(o)}
    rank = {t: i for i, t in enumerate(game_logic.TIER_ORDER)}
    order = lambda o: (-rank.get(o.card.tier.value, 0), (o.card.player.name if o.card.player else "").lower())      # rareté la plus haute d'abord, puis A → Z
    for_me = sorted((o for k, o in theirs.items() if k not in mine and _tradeable(o.card)), key=order)
    for_them = sorted((o for k, o in mine.items() if k not in theirs and _tradeable(o.card)), key=order)
    return {"pseudo": target.pseudo,
            "common": len(mine.keys() & theirs.keys()), "only_me": len(mine.keys() - theirs.keys()), "only_them": len(theirs.keys() - mine.keys()),
            "their_cards_i_lack": [{**_cout(o.card), "quantity": o.quantity} for o in for_me],
            "my_cards_they_lack": [{**_cout(o.card), "quantity": o.quantity} for o in for_them],
            "open_swaps": db.query(CardSwap).filter_by(proposer_id=user.id, status="open").count(), "max_open": MAX_OPEN}


@router.get("/swaps")
def my_swaps(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Mes propositions reçues et envoyées, plus les derniers échanges réalisés au club."""
    _expire(db)
    names = {u.id: u.pseudo for u in db.query(User).all()}
    incoming = db.query(CardSwap).filter_by(target_id=user.id, status="open").order_by(CardSwap.created_at.desc()).all()
    outgoing = db.query(CardSwap).filter_by(proposer_id=user.id, status="open").order_by(CardSwap.created_at.desc()).all()
    recent = db.query(CardSwap).filter_by(status="accepted").order_by(CardSwap.resolved_at.desc()).limit(10).all()
    return {"incoming": [_row(db, s, names) for s in incoming], "outgoing": [_row(db, s, names) for s in outgoing], "recent": [_row(db, s, names) for s in recent]}


@router.post("/swaps")
def propose_swap(payload: SwapRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _expire(db)
    target = db.query(User).filter_by(pseudo=payload.to).first()
    if target is None:
        raise HTTPException(status_code=404, detail="Joueur introuvable")
    if target.id == user.id:
        raise HTTPException(status_code=400, detail="Tu ne peux pas échanger avec toi-même")
    give, want = db.get(Card, payload.give_card_id), db.get(Card, payload.want_card_id)
    if give is None or want is None:
        raise HTTPException(status_code=404, detail="Carte introuvable")
    if not (_tradeable(give) and _tradeable(want)):
        raise HTTPException(status_code=400, detail="Les trophées de saison et les cartes numérotées ne s'échangent pas")
    if give.id == want.id:
        raise HTTPException(status_code=400, detail="Propose deux cartes différentes")
    gq, wq = int(payload.give_qty or 0), int(payload.want_qty or 0)
    if not (1 <= gq <= MAX_QTY and 1 <= wq <= MAX_QTY):
        raise HTTPException(status_code=400, detail="Choisis entre 1 et %d exemplaires de chaque carte" % MAX_QTY)
    hidden = _hidden_tiers(db, user)
    if give.tier in hidden or want.tier in hidden:
        raise HTTPException(status_code=404, detail="Carte introuvable")
    if _qty(db, user.id, give.id) < 1:
        raise HTTPException(status_code=400, detail="Tu n'as pas cette carte")
    if _qty(db, target.id, want.id) < 1:
        raise HTTPException(status_code=400, detail="%s n'a pas cette carte : choisis parmi ses cartes" % target.pseudo)
    if _qty(db, user.id, give.id) < gq:
        raise HTTPException(status_code=400, detail="Tu n'en as que %d exemplaire(s)" % _qty(db, user.id, give.id))
    if _qty(db, target.id, want.id) < wq:
        raise HTTPException(status_code=400, detail="%s n'en a que %d exemplaire(s)" % (target.pseudo, _qty(db, target.id, want.id)))
    if db.query(CardSwap).filter_by(proposer_id=user.id, status="open").count() >= MAX_OPEN:
        raise HTTPException(status_code=400, detail="Tu as déjà %d propositions ouvertes : annule-en une d'abord" % MAX_OPEN)
    if any(_n(o.give_qty) == gq and _n(o.want_qty) == wq for o in db.query(CardSwap).filter_by(proposer_id=user.id, target_id=target.id, give_card_id=give.id, want_card_id=want.id, status="open").all()):
        raise HTTPException(status_code=400, detail="Cette proposition existe déjà")
    s = CardSwap(proposer_id=user.id, target_id=target.id, give_card_id=give.id, want_card_id=want.id, give_qty=gq, want_qty=wq); db.add(s); db.commit()
    push.safe(db, lambda d: push.enqueue(d, target.id, "market", "%s te propose un échange 🔁" % user.pseudo, "%s contre %s. Réponds dans l'onglet Marché." % (_named(give, gq), _named(want, wq)), url="/#marche", tag="swap"))
    return {"status": "ok", "id": s.id}


def _mine_open(db: Session, swap_id: str, user_id: str, role: str) -> CardSwap:
    s = db.get(CardSwap, swap_id)
    if s is None or getattr(s, role) != user_id:
        raise HTTPException(status_code=404, detail="Proposition introuvable")
    if s.status != "open":
        raise HTTPException(status_code=400, detail="Cette proposition n'est plus ouverte")
    return s


@router.post("/swaps/{swap_id}/accept")
def accept_swap(swap_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _expire(db)
    s = _mine_open(db, swap_id, user.id, "target_id")
    proposer = db.get(User, s.proposer_id)
    give, want = db.get(Card, s.give_card_id), db.get(Card, s.want_card_id)
    if proposer is None or give is None or want is None:
        s.status, s.resolved_at = "cancelled", datetime.utcnow(); db.commit()
        raise HTTPException(status_code=400, detail="Cet échange n'est plus possible")
    gq, wq = _n(s.give_qty), _n(s.want_qty)
    q_give, q_want = _qty(db, proposer.id, give.id), _qty(db, user.id, want.id)
    if q_give < gq:
        raise HTTPException(status_code=400, detail="%s n'a plus %s : l'échange n'est plus possible" % (proposer.pseudo, "cette carte" if gq == 1 else "%d exemplaires de cette carte" % gq))
    if q_want < wq:
        raise HTTPException(status_code=400, detail="Tu n'as plus %s : l'échange n'est plus possible" % ("cette carte" if wq == 1 else "%d exemplaires de cette carte" % wq))
    from . import card_levels                          # le niveau suit la carte, comme au marché : il part seulement avec le dernier exemplaire
    lvl_give = card_levels.copy_leaving(db, proposer.id, give.id, q_give - gq + 1, False)
    lvl_want = card_levels.copy_leaving(db, user.id, want.id, q_want - wq + 1, False)
    game_logic.get_or_create_owned(db, proposer, give).quantity -= gq
    game_logic.get_or_create_owned(db, user, want).quantity -= wq
    game_logic.get_or_create_owned(db, proposer, want).quantity += wq
    game_logic.get_or_create_owned(db, user, give).quantity += gq
    card_levels.copy_arriving(db, proposer.id, want.id, lvl_want)
    card_levels.copy_arriving(db, user.id, give.id, lvl_give)
    s.status, s.resolved_at = "accepted", datetime.utcnow()
    from . import battlepass, chat
    battlepass.add_points(db, proposer, "swap", 15, battlepass.DAILY_CAPS["swap"]); battlepass.add_points(db, user, "swap", 15, battlepass.DAILY_CAPS["swap"])      # Pass de saison
    chat.add_event(db, "🔁 %s et %s ont échangé des cartes : %s contre %s" % (proposer.pseudo, user.pseudo, _named(give, gq), _named(want, wq)), also=(proposer, user))
    db.commit()
    push.safe(db, lambda d: push.enqueue(d, proposer.id, "market", "Échange accepté 🔁", "%s a accepté ton échange." % user.pseudo, url="/#marche", tag="swap"))
    return {"status": "ok", "gave": _cout(want), "got": _cout(give), "gave_qty": wq, "got_qty": gq}


@router.post("/swaps/{swap_id}/decline")
def decline_swap(swap_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    s = _mine_open(db, swap_id, user.id, "target_id")
    s.status, s.resolved_at = "declined", datetime.utcnow(); db.commit()
    return {"status": "ok"}


@router.delete("/swaps/{swap_id}")
def cancel_swap(swap_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    s = _mine_open(db, swap_id, user.id, "proposer_id")
    s.status, s.resolved_at = "cancelled", datetime.utcnow(); db.commit()
    return {"status": "ok"}
