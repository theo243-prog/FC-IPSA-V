"""
Comptes « toutes les cartes » (branche toutes-les-cartes, 30/11/2026, demandé par Théo) : un compte choisi dans l'administration possède
d'office au moins un exemplaire de CHAQUE carte du jeu, et reçoit tout de suite chaque nouvelle carte (au plus une minute après, par la
tâche de fond, et à chaque /me de ce compte). Pour un compte d'administration ou de test (voir les cartes, les essayer en match).

- Réglage app_settings SETTING (« all_cards_accounts ») : liste des identifiants des comptes. Admin : GET /admin/all-cards,
  POST /admin/all-cards {pseudo, enabled}.
- Jamais donné (EXCLUDED_TIERS) : les cartes « saison » (trophées, Prisme, Couronne noire : une récompense ou une pièce unique au monde) et les
  exemplaires numérotés (Édition Noire… : un nombre fixe d'exemplaires, chacun à un seul détenteur). Une édition limitée pas encore
  commencée n'est donnée qu'à son ouverture (« si une nouvelle sort »).
- On complète seulement : une carte déjà possédée garde sa quantité ; une carte vendue ou échangée revient au passage suivant.
  Rien n'est annoncé (ni chat, ni notification).
"""
import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from . import game_logic
from .common import require_admin
from .database import get_db
from .models import AppSetting, Card, OwnedCard, Tier, User

router = APIRouter()
SETTING = "all_cards_accounts"
EXCLUDED_TIERS = {Tier.saison, Tier.numerotee}


class AllCardsRequest(BaseModel):
    pseudo: str
    enabled: bool = True


def account_ids(db: Session) -> list:
    row = db.get(AppSetting, SETTING)
    try:
        return [str(x) for x in (json.loads(row.value) if row is not None else []) or []]
    except (ValueError, TypeError):
        return []


def _save(db: Session, ids: list) -> None:
    row = db.get(AppSetting, SETTING)
    value = json.dumps(sorted(set(ids)))
    if row is None:
        db.add(AppSetting(key=SETTING, value=value))
    else:
        row.value = value


def sync_user(db: Session, user: User) -> int:
    """Donne à ce compte un exemplaire de chaque carte du jeu qu'il n'a pas (sans commit). Renvoie le nombre de cartes données."""
    upcoming = {k for k in game_logic.EDITION_TIERS if game_logic.edition_status(db, k) == "upcoming"}
    owned = {o.card_id: o for o in db.query(OwnedCard).filter_by(user_id=user.id).all()}
    given = 0
    for card in db.query(Card).all():
        if card.tier in EXCLUDED_TIERS or card.tier.value in upcoming:
            continue
        o = owned.get(card.id)
        if o is None:
            db.add(OwnedCard(user_id=user.id, card_id=card.id, quantity=1))
            given += 1
        elif (o.quantity or 0) < 1:
            o.quantity = 1
            given += 1
    return given


def check_user(db: Session, user: User) -> int:
    """Appelé par /me : complète la collection si ce compte est un compte « toutes les cartes ». Sans commit."""
    if user is None or str(user.id) not in account_ids(db):
        return 0
    return sync_user(db, user)


def tick(db: Session) -> None:
    """Tâche de fond : chaque compte de la liste reçoit les cartes sorties depuis le dernier passage."""
    ids = account_ids(db)
    if not ids:
        return
    for user in db.query(User).filter(User.id.in_(ids)).all():
        sync_user(db, user)
    db.commit()


def on_user_deleted(db: Session, user_id) -> None:
    ids = account_ids(db)
    if str(user_id) in ids:
        _save(db, [i for i in ids if i != str(user_id)])


@router.get("/admin/all-cards", dependencies=[Depends(require_admin)])
def admin_all_cards(db: Session = Depends(get_db)):
    ids = account_ids(db)
    users = db.query(User).filter(User.id.in_(ids)).all() if ids else []
    return {"accounts": [{"pseudo": u.pseudo, "is_test": bool(getattr(u, "is_test", False))} for u in sorted(users, key=lambda u: u.pseudo.lower())]}


@router.post("/admin/all-cards", dependencies=[Depends(require_admin)])
def admin_set_all_cards(payload: AllCardsRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter_by(pseudo=(payload.pseudo or "").strip()).first()
    if user is None:
        raise HTTPException(status_code=404, detail="Utilisateur introuvable (pseudo exact)")
    ids = [i for i in account_ids(db) if i != str(user.id)]
    given = 0
    if payload.enabled:
        ids.append(str(user.id))
        given = sync_user(db, user)
    _save(db, ids)
    db.commit()
    return {"status": "ok", "pseudo": user.pseudo, "enabled": payload.enabled, "cards_given": given,
            "is_test": bool(getattr(user, "is_test", False))}
