"""
Questionnaire des cartes Art (branche `questionnaire-art`, 07/12/2026, demandé par Théo).

- Théo dessine lui-même l'illustration de chaque joueur : pour s'inspirer, chaque membre du club donne 2 ou 3 centres d'intérêt
  (ce qu'il veut voir sur sa carte). Bandeau en haut du site tant que le joueur n'a pas répondu (et que le questionnaire est ouvert).
- Une réponse par compte (modifiable) : le joueur choisit SON nom dans la liste des vrais joueurs et des fans (art_cards.KINDS),
  puis écrit un texte libre (TEXT_MIN à TEXT_MAX caractères). Plusieurs comptes peuvent choisir le même nom : l'admin voit tout.
- Ouvert par défaut ; l'admin le ferme quand il a tout (réglage app_settings « art_survey » {open}). Pas une règle de jeu : pas de Nouveautés.
"""
import json
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import Column, DateTime, String, Text
from sqlalchemy.orm import Session

from . import game_logic
from .common import require_admin
from .database import Base, get_db
from .models import AppSetting, Player, User
from .security import get_current_user

router = APIRouter()
SETTING = "art_survey"
KINDS = ("joueur", "fan")                      # comme les cartes Art (art_cards.KINDS)
TEXT_MIN, TEXT_MAX = 5, 500


class ArtSurveyAnswer(Base):
    # Table « art_survey_replies » : la première version (« art_survey_answers ») avait un player_id en nombre entier alors que
    # Player.id est un texte ; PostgreSQL refusait chaque réponse (erreur 500, « Failed to fetch » sur le site). Elle reste en base, vide et inutilisée.
    __tablename__ = "art_survey_replies"
    user_id = Column(String, primary_key=True)             # une réponse par compte
    player_id = Column(String, nullable=False)             # la fiche choisie (Player.id ; son nom suit un renommage)
    text = Column(Text, nullable=False)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)


def settings(db: Session) -> dict:
    row = db.get(AppSetting, SETTING)
    try:
        st = json.loads(row.value) if row and row.value else {}
    except Exception:
        st = {}
    return {"open": bool(st.get("open", True))}


def people(db: Session) -> list:
    """Les noms proposés : vrais joueurs et fans, A → Z."""
    return sorted((p for p in db.query(Player).all() if game_logic.card_kind(p) in KINDS), key=lambda p: p.name.lower())


def state(db: Session, user: User) -> dict:
    """Pour /me : questionnaire ouvert ? déjà répondu ?"""
    a = db.get(ArtSurveyAnswer, user.id)
    return {"open": settings(db)["open"], "answered": a is not None}


@router.get("/art-survey")
def get_survey(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    a = db.get(ArtSurveyAnswer, user.id); p = db.get(Player, a.player_id) if a else None
    return {"open": settings(db)["open"], "names": [p.name for p in people(db)], "text_min": TEXT_MIN, "text_max": TEXT_MAX,
            "mine": {"player": p.name if p else None, "text": a.text} if a else None}


class AnswerRequest(BaseModel):
    player_name: str = Field(min_length=1, max_length=80)
    text: str = Field(max_length=2000)


@router.post("/art-survey")
def answer(payload: AnswerRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if not settings(db)["open"]:
        raise HTTPException(status_code=400, detail="Le questionnaire est fermé")
    by_name = {p.name.lower(): p for p in people(db)}
    p = by_name.get(payload.player_name.strip().lower())
    if p is None:
        raise HTTPException(status_code=400, detail="Choisis ton nom dans la liste")
    text = payload.text.strip()
    if not TEXT_MIN <= len(text) <= TEXT_MAX:
        raise HTTPException(status_code=400, detail="Écris tes centres d'intérêt (%d à %d caractères)" % (TEXT_MIN, TEXT_MAX))
    now = datetime.utcnow(); a = db.get(ArtSurveyAnswer, user.id)
    if a is None:
        db.add(ArtSurveyAnswer(user_id=user.id, player_id=p.id, text=text, created_at=now, updated_at=now))
    else:
        a.player_id = p.id; a.text = text; a.updated_at = now
    db.commit()
    return {"status": "ok", "player": p.name, "text": text}


@router.get("/admin/art-survey", dependencies=[Depends(require_admin)])
def admin_survey(db: Session = Depends(get_db)):
    """Toutes les réponses, par nom ; et les joueurs / fans qui n'ont encore aucune réponse."""
    rows = db.query(ArtSurveyAnswer).order_by(ArtSurveyAnswer.updated_at.desc()).all()
    users = {u.id: u.pseudo for u in db.query(User).filter(User.id.in_([r.user_id for r in rows])).all()} if rows else {}
    ps = {p.id: p for p in people(db)}
    answers = sorted(({"player": ps[r.player_id].name if r.player_id in ps else "?", "pseudo": users.get(r.user_id, "?"), "text": r.text,
                       "date": r.updated_at.strftime("%Y-%m-%d %H:%M")} for r in rows), key=lambda x: x["player"].lower())
    done = {r.player_id for r in rows}
    return {"settings": settings(db), "count": len(rows), "answers": answers,
            "missing": [p.name for p in ps.values() if p.id not in done and game_logic.card_kind(p) == "joueur"],
            "missing_fans": [p.name for p in ps.values() if p.id not in done and game_logic.card_kind(p) == "fan"]}


class SurveySettings(BaseModel):
    open: bool


@router.post("/admin/art-survey-settings", dependencies=[Depends(require_admin)])
def admin_survey_settings(payload: SurveySettings, db: Session = Depends(get_db)):
    row = db.get(AppSetting, SETTING); value = json.dumps({"open": bool(payload.open)})
    if row is None:
        db.add(AppSetting(key=SETTING, value=value))
    else:
        row.value = value
    db.commit()
    return {"status": "ok", "settings": settings(db)}


def on_user_deleted(db: Session, user_id: str) -> None:
    db.query(ArtSurveyAnswer).filter_by(user_id=user_id).delete(synchronize_session=False)
