"""
Suspensions après un carton (branche suspensions-cartons, 11/12/2026, demandé par Théo) : quand un joueur du club prend un carton dans
un vrai match, TOUTES ses cartes (toutes raretés, sa fiche Player) sont suspendues en match 1v1 :
- carton jaune : DURATIONS["jaune"] = 1 jour ; carton rouge : DURATIONS["rouge"] = 3 jours ;
- à partir du moment où le match est ENREGISTRÉ sur le site (POST /admin/record-match), pas de la date du match ;
- plusieurs cartons : la fin la plus lointaine compte (un jaune et un rouge dans le même match : 3 jours).

1v1 seulement (duel_engine.create_proposal et play_proposal) : impossible de publier un défi ou d'en relever un avec une carte suspendue ;
un défi déjà publié dont une carte est devenue suspendue est annulé (mise rendue) quand quelqu'un veut le relever. Le tournoi et le
défi du club restent possibles ; le draft (cartes tirées au hasard, à personne) n'est pas touché.

Table card_suspensions (une ligne par carton) ; heures de Paris sans fuseau (club_auctions.paris_now, FC_FAKE_NOW dans les tests).
Supprimer le match (POST /admin/delete-match) retire ses suspensions. Annonce dans le chat à l'enregistrement.
Admin : GET /admin/suspensions, POST /admin/suspension-lift {player_name} (lève toutes les suspensions en cours de ce joueur).
"""
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import Column, String, DateTime
from sqlalchemy.orm import Session

from .common import require_admin
from .database import Base, get_db
from .models import Player, gen_id

router = APIRouter()
DURATIONS = {"jaune": timedelta(days=1), "rouge": timedelta(days=3)}
LABELS = {"jaune": "carton jaune", "rouge": "carton rouge"}
ICONS = {"jaune": "🟨", "rouge": "🟥"}
DAYS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]


class CardSuspension(Base):
    __tablename__ = "card_suspensions"
    id = Column(String, primary_key=True, default=gen_id)
    player_id = Column(String, nullable=False, index=True)          # la personne du club (toutes ses cartes)
    match_id = Column(String, nullable=True, index=True)            # le match réel du carton (supprimé avec lui)
    kind = Column(String, nullable=False)                           # « jaune » ou « rouge »
    starts_at = Column(DateTime, nullable=False)                    # heure de Paris : enregistrement du match sur le site
    ends_at = Column(DateTime, nullable=False)


class LiftRequest(BaseModel):
    player_name: str


def now_paris() -> datetime:
    from .club_auctions import paris_now                             # (FC_FAKE_NOW dans les tests)
    return paris_now()


def label_until(dt: datetime) -> str:
    """« samedi 14/12 à 18h05 »."""
    return "%s %02d/%02d à %dh%02d" % (DAYS[dt.weekday()], dt.day, dt.month, dt.hour, dt.minute)


def record(db: Session, match_id: str, yellow: list, red: list, now: datetime = None, start: datetime = None) -> list:
    """Crée les suspensions des cartons d'un match qu'on vient d'enregistrer (sans valider la transaction) et
    annonce chaque joueur suspendu dans le chat. Renvoie [{player, kind, ends_at}] (une ligne par joueur).
    `start` (rattrapage) : heure d'enregistrement du match ; un carton dont le délai est déjà fini est ignoré."""
    now = now or now_paris()
    start = start or now
    per_player = {}                                                  # un joueur : son carton le plus grave du match
    for kind, names in (("jaune", yellow or []), ("rouge", red or [])):
        for name in names:
            player = db.query(Player).filter_by(name=name).first()
            if not player or start + DURATIONS[kind] <= now:
                continue
            db.add(CardSuspension(player_id=player.id, match_id=match_id, kind=kind, starts_at=start, ends_at=start + DURATIONS[kind]))
            if kind == "rouge" or player.id not in per_player:
                per_player[player.id] = (player, kind)
    db.flush()
    out = []
    ends = active(db, now)
    for player, kind in per_player.values():
        end = ends.get(player.id, {}).get("ends_at") or start + DURATIONS[kind]
        days = DURATIONS[kind].days
        out.append({"player": player.name, "kind": kind, "ends_at": end.isoformat()})
        try:
            from . import chat
            chat.add_event(db, "%s %s a pris un %s : ses cartes sont suspendues en match 1v1 pendant %d jour%s (jusqu'au %s). Le tournoi et le défi du club restent possibles."
                           % (ICONS[kind], player.name, LABELS[kind], days, "s" if days > 1 else "", label_until(end)))
        except Exception:
            pass
    return out


def backfill(db: Session, now: datetime = None) -> list:
    """Rattrapage (11/12/2026 : un carton rouge enregistré la veille de la mise en ligne ne suspendait personne) : les matchs
    déjà enregistrés, sans aucune ligne de suspension, dont un carton est encore dans son délai (compté depuis l'enregistrement
    du match sur le site, `Match.created_at`, sinon la date du match) suspendent leurs joueurs, avec l'annonce du chat.
    Appelé au démarrage et par la tâche de fond ; sans effet une fois fait (le match a ses lignes, même levées par l'admin)."""
    import json
    from .models import Match
    from .weekly import to_paris
    now = now or now_paris()
    longest = max(DURATIONS.values())
    done = {m for (m,) in db.query(CardSuspension.match_id).filter(CardSuspension.match_id.isnot(None)).distinct().all()}
    out = []
    for match in db.query(Match).filter((Match.red_json.isnot(None)) | (Match.yellow_json.isnot(None))).all():
        if match.id in done:
            continue
        start = to_paris(match.created_at) if match.created_at else match.date
        if start is None or start + longest <= now or start > now:
            continue
        try:
            yellow = json.loads(match.yellow_json or "[]") or []
            red = json.loads(match.red_json or "[]") or []
        except Exception:
            continue
        if yellow or red:
            out += record(db, match.id, yellow, red, now=now, start=start)
    if out:
        db.commit()
    return out


def active(db: Session, now: datetime = None) -> dict:
    """Suspensions en cours : {player_id: {"ends_at", "kind"}} (la fin la plus lointaine ; « rouge » si un rouge est en cours)."""
    now = now or now_paris()
    out = {}
    for row in db.query(CardSuspension).filter(CardSuspension.ends_at > now).all():
        cur = out.get(row.player_id)
        if cur is None or row.ends_at > cur["ends_at"]:
            out[row.player_id] = {"ends_at": row.ends_at, "kind": row.kind if cur is None or row.kind == "rouge" else cur["kind"]}
        elif row.kind == "rouge":
            cur["kind"] = "rouge"
    return out


def public(db: Session, now: datetime = None) -> list:
    """Pour le site (/me et GET /suspensions) : [{player_name, kind, ends_at}], la fin la plus proche d'abord."""
    rows = active(db, now)
    names = {p.id: p.name for p in db.query(Player).filter(Player.id.in_(list(rows))).all()} if rows else {}
    out = [{"player_name": names[pid], "kind": r["kind"], "ends_at": r["ends_at"].isoformat()} for pid, r in rows.items() if pid in names]
    return sorted(out, key=lambda r: r["ends_at"])


def blocking(db: Session, cards, now: datetime = None):
    """La première carte suspendue d'une liste de Card (None sinon) : (card, {"ends_at", "kind"})."""
    rows = active(db, now)
    if not rows:
        return None
    for card in cards:
        if card is not None and card.player_id in rows:
            return card, rows[card.player_id]
    return None


def message(card, info) -> str:
    return "%s est suspendu (%s) jusqu'au %s : ses cartes ne peuvent pas jouer en match 1v1 (le tournoi et le défi du club restent possibles)." % (
        card.player.name, LABELS.get(info["kind"], "carton"), label_until(info["ends_at"]))


def remove_for_match(db: Session, match_id: str) -> int:
    """Le match est supprimé : ses suspensions aussi (sans valider la transaction)."""
    return db.query(CardSuspension).filter_by(match_id=match_id).delete(synchronize_session=False)


@router.get("/suspensions")
def get_suspensions(db: Session = Depends(get_db)):
    """Joueurs du club suspendus en 1v1 en ce moment (public : les cartons sont déjà dans les stats des joueurs)."""
    return {"items": public(db), "durations_days": {k: v.days for k, v in DURATIONS.items()}}


@router.get("/admin/suspensions", dependencies=[Depends(require_admin)])
def admin_suspensions(db: Session = Depends(get_db)):
    """Suspensions en cours et les 50 dernières (avec le joueur, le carton, les dates)."""
    now = now_paris()
    names = {p.id: p.name for p in db.query(Player).all()}
    rows = db.query(CardSuspension).order_by(CardSuspension.starts_at.desc()).limit(50).all()
    return {"now": now.isoformat(), "active": public(db, now),
            "recent": [{"player_name": names.get(r.player_id, "?"), "kind": r.kind, "match_id": r.match_id,
                        "starts_at": r.starts_at.isoformat(), "ends_at": r.ends_at.isoformat(), "active": r.ends_at > now} for r in rows]}


@router.post("/admin/suspension-lift", dependencies=[Depends(require_admin)])
def admin_suspension_lift(payload: LiftRequest, db: Session = Depends(get_db)):
    """Lève tout de suite les suspensions en cours d'un joueur (ex. carton enregistré par erreur)."""
    player = db.query(Player).filter_by(name=payload.player_name.strip()).first()
    if not player:
        raise HTTPException(status_code=404, detail="Joueur introuvable : " + payload.player_name)
    now = now_paris()
    rows = db.query(CardSuspension).filter(CardSuspension.player_id == player.id, CardSuspension.ends_at > now).all()
    for r in rows:
        r.ends_at = now
    db.commit()
    return {"status": "ok", "player_name": player.name, "lifted": len(rows)}
