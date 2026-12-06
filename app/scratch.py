"""
Tickets à gratter (branche `mini-jeux-credits`, 06/12/2026, demandé par Théo).

- Après chaque match 1v1 réellement joué, CHAQUE joueur du match reçoit un ticket, au plus DAILY_MAX par jour (compteur du jour
  « scratch_tickets », Paris). Les tickets non grattés se gardent (table `scratch_tickets`).
- Le résultat est tiré à la remise du ticket (PRIZES) et n'est envoyé au site qu'au grattage (POST /tickets/{id}/scratch).
  6 cases : 3 symboles identiques = le lot de ce symbole ; sinon perdu (jamais 3 fois le même symbole sur un ticket perdant).
- Espérance ~6,6 crédits par ticket (~33 crédits par jour au plus en moyenne). Crédits notés « Ticket à gratter ».
- Routes : GET /tickets, POST /tickets/{id}/scratch ; /me renvoie `tickets` {unscratched, today, daily_max}.
"""
import json
import random
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import Column, DateTime, Integer, String, Text, update
from sqlalchemy.orm import Session

from . import credit_log, missions
from .database import Base, get_db
from .models import User
from .security import get_current_user

router = APIRouter()

DAILY_MAX = 5
CELLS = 6
# (symbole, crédits, poids sur 1000) ; le reste (LOSE_WEIGHT) : perdu
PRIZES = [("💎", 100, 10), ("👑", 50, 30), ("⚽", 20, 80), ("🐺", 10, 150), ("🍀", 5, 200)]
LOSE_WEIGHT = 1000 - sum(w for _, _, w in PRIZES)
RNG = random.SystemRandom()                    # (remplaçable dans les tests)
DAY_KEY = "scratch_tickets"


class ScratchTicket(Base):
    __tablename__ = "scratch_tickets"
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String, nullable=False, index=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    source = Column(String, nullable=False, default="1v1")
    cells = Column(Text, nullable=False)          # JSON : les 6 symboles
    prize = Column(Integer, nullable=False, default=0)
    scratched_at = Column(DateTime, nullable=True)


def expected_value() -> float:
    return sum(c * w for _, c, w in PRIZES) / 1000


def draw(rng=None) -> tuple:
    """(cases, crédits) d'un nouveau ticket."""
    rng = rng or RNG; symbols = [s for s, _, _ in PRIZES]
    x = rng.randrange(1000); acc = 0; win = None
    for s, c, w in PRIZES:
        acc += w
        if x < acc:
            win = (s, c); break
    if win:
        others = [s for s in symbols if s != win[0]]
        rng.shuffle(others); rest = others[:CELLS - 3]                    # 3 autres symboles, tous différents (aucun autre triplé)
        cells = [win[0]] * 3 + rest; rng.shuffle(cells)
        return cells, win[1]
    pool = symbols * 2; rng.shuffle(pool)                                 # perdu : chaque symbole au plus 2 fois
    cells = pool[:CELLS]
    return cells, 0


def grant(db: Session, user: User, source: str = "1v1") -> bool:
    """Donne un ticket au joueur s'il n'a pas atteint DAILY_MAX aujourd'hui. Ne fait pas de commit."""
    if user is None or missions.daily_count(db, user, DAY_KEY) >= DAILY_MAX:
        return False
    cells, prize = draw()
    db.add(ScratchTicket(user_id=user.id, source=source, cells=json.dumps(cells, ensure_ascii=False), prize=prize))
    missions.daily_add(db, user, DAY_KEY, 1)
    return True


def state(db: Session, user: User) -> dict:
    n = db.query(ScratchTicket).filter(ScratchTicket.user_id == user.id, ScratchTicket.scratched_at.is_(None)).count()
    return {"unscratched": n, "today": missions.daily_count(db, user, DAY_KEY), "daily_max": DAILY_MAX}


@router.get("/tickets")
def list_tickets(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    todo = db.query(ScratchTicket).filter(ScratchTicket.user_id == user.id, ScratchTicket.scratched_at.is_(None)).order_by(ScratchTicket.id).all()
    done = db.query(ScratchTicket).filter(ScratchTicket.user_id == user.id, ScratchTicket.scratched_at.isnot(None)).order_by(ScratchTicket.id.desc()).limit(10).all()
    return {**state(db, user), "tickets": [{"id": t.id, "created_at": t.created_at.isoformat() + "Z", "source": t.source} for t in todo],
            "recent": [{"id": t.id, "cells": json.loads(t.cells), "prize": t.prize, "scratched_at": t.scratched_at.isoformat() + "Z"} for t in done],
            "prizes": [{"symbol": s, "credits": c} for s, c, _ in PRIZES]}


@router.post("/tickets/{ticket_id}/scratch")
def scratch_ticket(ticket_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    t = db.get(ScratchTicket, ticket_id)
    if t is None or t.user_id != user.id:
        raise HTTPException(status_code=404, detail="Ticket introuvable")
    res = db.execute(update(ScratchTicket).where(ScratchTicket.id == t.id, ScratchTicket.scratched_at.is_(None)).values(scratched_at=datetime.utcnow()))
    if res.rowcount != 1:
        db.rollback()
        raise HTTPException(status_code=400, detail="Ce ticket est déjà gratté")
    if t.prize:
        credit_log.add(user, t.prize, "Ticket à gratter")
    db.commit()
    return {"id": t.id, "cells": json.loads(t.cells), "prize": t.prize, "balance": user.credits, **state(db, user)}


def on_user_deleted(db: Session, user_id: str) -> None:
    db.query(ScratchTicket).filter_by(user_id=user_id).delete()
