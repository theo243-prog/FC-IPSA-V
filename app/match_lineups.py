"""
Compo des matchs réels à venir (branche `compo-match`, 02/12/2026, demandé par Théo).

L'admin publie la composition d'un match à venir (`UpcomingMatch.lineup_json`) : une formation (ex. 4-4-2), 11 titulaires
dans l'ordre gardien, défense, milieu, attaque (de gauche à droite), un banc et un capitaine facultatif. Le site l'affiche
dans l'onglet Actualité (terrain vu de haut, puis le banc).

- Un nom qui correspond à un vrai joueur du jeu (`card_kind == "joueur"`, sans tenir compte des majuscules) est relié à sa
  fiche par son identifiant : son nom et sa photo suivent un renommage. Les autres noms sont des RENFORTS externes : affichés
  avec leur nom et un badge, sans carte, rien n'est créé.
- La compo part avec le match à venir quand le résultat est enregistré (la ligne `upcoming_matches` est supprimée) ;
  le formulaire « Enregistrer un match joué » de l'admin se pré-remplit avec ses joueurs (sans les renforts).
"""
import json
import re
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .database import get_db
from .models import Player, UpcomingMatch
from .common import require_admin
from . import game_logic, chat, push

router = APIRouter()

FORMATIONS = ("4-4-2", "4-3-3", "4-2-3-1", "3-5-2", "3-4-3", "5-3-2", "4-1-4-1", "4-5-1", "5-4-1")    # proposées dans l'admin
STARTERS = 11
MAX_BENCH = 12
MAX_NAME = 40


class LineupRequest(BaseModel):
    upcoming_id: str
    formation: str = "4-4-2"
    starters: List[str] = []          # 11 noms : gardien, puis défense, milieu, attaque (de gauche à droite)
    bench: List[str] = []             # remplaçants
    captain: Optional[str] = None     # un des titulaires (facultatif)
    announce: bool = False            # notification à tous et message du chat
    remove: bool = False              # retirer la compo de ce match


def formation_lines(formation: str) -> List[int]:
    """« 4-2-3-1 » → [4, 2, 3, 1] ; 10 joueurs de champ au total, 2 à 5 lignes."""
    f = (formation or "").strip()
    if not re.fullmatch(r"\d(-\d){1,4}", f):
        raise ValueError("Formation invalide : écris-la comme 4-4-2 ou 4-2-3-1")
    lines = [int(x) for x in f.split("-")]
    if sum(lines) != STARTERS - 1 or min(lines) < 1:
        raise ValueError("La formation %s doit compter 10 joueurs de champ (plus le gardien)" % f)
    return lines


def _clean(name: str) -> str:
    return re.sub(r"\s+", " ", str(name or "")).strip()


def _real_players(db: Session) -> dict:
    """Nom en minuscules → fiche, pour les vrais joueurs du jeu seulement."""
    return {p.name.strip().lower(): p for p in db.query(Player).all() if game_logic.card_kind(p) == "joueur"}


def build(db: Session, payload: LineupRequest) -> dict:
    """Vérifie la compo et la met sous la forme enregistrée. ValueError avec un message en français si elle est invalide."""
    formation = (payload.formation or "").strip()
    formation_lines(formation)
    starters = [_clean(n) for n in payload.starters if _clean(n)]
    bench = [_clean(n) for n in payload.bench if _clean(n)]
    if len(starters) != STARTERS:
        raise ValueError("Il faut exactement %d titulaires (tu en as mis %d)" % (STARTERS, len(starters)))
    if len(bench) > MAX_BENCH:
        raise ValueError("%d remplaçants au plus" % MAX_BENCH)
    seen = set()
    for n in starters + bench:
        if len(n) > MAX_NAME:
            raise ValueError("Nom trop long (%d caractères au plus) : %s" % (MAX_NAME, n))
        if n.lower() in seen:
            raise ValueError("%s est mis deux fois" % n)
        seen.add(n.lower())
    captain = _clean(payload.captain)
    if captain and captain.lower() not in {n.lower() for n in starters}:
        raise ValueError("Le capitaine doit être un des titulaires")
    real = _real_players(db)

    def entry(n):
        p = real.get(n.lower())
        return {"name": p.name if p else n, "player_id": p.id if p else None}

    st = [entry(n) for n in starters]
    cap_name = next((e["name"] for e in st if e["name"].lower() == captain.lower()), None) if captain else None
    return {"formation": formation, "starters": st, "bench": [entry(n) for n in bench], "captain": cap_name}


def _load(u: UpcomingMatch) -> Optional[dict]:
    try:
        return json.loads(u.lineup_json) if u.lineup_json else None
    except (TypeError, ValueError):
        return None


def public(db: Session, u: UpcomingMatch, players: dict = None) -> Optional[dict]:
    """La compo telle que le site l'affiche : nom ACTUEL et photo des joueurs du jeu, `renfort` pour les autres."""
    data = _load(u)
    if not data:
        return None
    if players is None:
        ids = [e.get("player_id") for e in data.get("starters", []) + data.get("bench", []) if e.get("player_id")]
        players = {p.id: p for p in db.query(Player).filter(Player.id.in_(ids)).all()} if ids else {}

    def out(e):
        p = players.get(e.get("player_id")) if e.get("player_id") else None
        if p:
            return {"name": p.name, "renfort": False, "photo_url": game_logic.photo_for(p, "commune"), "poste": p.poste,
                    "captain": e.get("player_id") == data.get("captain_id") or (not data.get("captain_id") and e.get("name") == data.get("captain"))}
        return {"name": e.get("name"), "renfort": True, "photo_url": None, "poste": None, "captain": e.get("name") == data.get("captain")}

    try:
        lines = formation_lines(data.get("formation"))
    except ValueError:
        lines = []
    return {"formation": data.get("formation"), "lines": lines, "starters": [out(e) for e in data.get("starters", [])],
            "bench": [out(e) for e in data.get("bench", [])], "updated_at": data.get("updated_at")}


def presents(db: Session, u: UpcomingMatch, players: dict = None) -> List[str]:
    """Joueurs du jeu de la compo (titulaires puis banc, sans les renforts), nom actuel : pré-remplit « Joueurs présents »."""
    L = public(db, u, players)
    return [p["name"] for p in L["starters"] + L["bench"] if not p["renfort"]] if L else []


@router.post("/admin/upcoming-lineup", dependencies=[Depends(require_admin)])
def admin_set_lineup(payload: LineupRequest, db: Session = Depends(get_db)):
    u = db.get(UpcomingMatch, payload.upcoming_id)
    if not u:
        raise HTTPException(status_code=404, detail="Match à venir introuvable")
    label = "%s (%s)" % (u.opponent, u.date.date().isoformat())
    if payload.remove:
        u.lineup_json = None
        db.commit()
        return {"status": "ok", "match": label, "removed": True}
    try:
        data = build(db, payload)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    data["captain_id"] = next((e["player_id"] for e in data["starters"] if data["captain"] and e["name"] == data["captain"]), None)
    data["updated_at"] = datetime.utcnow().isoformat(timespec="seconds")
    u.lineup_json = json.dumps(data, ensure_ascii=False)
    renforts = [e["name"] for e in data["starters"] + data["bench"] if not e["player_id"]]
    if payload.announce:
        chat.add_event(db, "📋 La compo contre %s est sortie : onglet Actualité !" % u.opponent)
    db.commit()
    if payload.announce:
        push.safe(db, push.notify_all, "cards", "📋 La compo est sortie", "FC IPSA V — %s : découvre les titulaires et le banc." % u.opponent, url="/#actualite", tag="compo")
    return {"status": "ok", "match": label, "formation": data["formation"], "renforts": renforts,
            "joueurs_du_jeu": len(data["starters"]) + len(data["bench"]) - len(renforts), "announced": bool(payload.announce)}
