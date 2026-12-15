"""
Banque des joueurs (branche banque, 14/12/2026, demandé par Théo) : les joueurs prêtent leurs crédits à un POT COMMUN, d'autres y empruntent
et remboursent avec des intérêts, qui reviennent aux prêteurs. Aucun crédit n'est créé : on n'emprunte que ce que les joueurs ont déposé.

- PRÊTER : un dépôt achète des PARTS du pot au prix du moment. Valeur du pot = crédits disponibles + prêts en cours (principal + intérêts
  COURUS heure par heure, moins ce qui est déjà remboursé) : celui qui arrive en cours de prêt paie ses parts plus cher (pas de gain
  « attrapé » juste avant un remboursement). Retrait quand on veut, dans la limite des crédits disponibles. Une perte (dette d'un compte
  supprimé, dette effacée par l'admin) est partagée entre les prêteurs, au prorata. Pas de dépôt avec un prêt en cours.
- EMPRUNTER : un seul prêt à la fois, `LOANS` : court 24 h à 3 %, moyen 3 jours à 7 %, long 7 jours à 15 % (intérêt fixé à l'emprunt, pas
  réduit par un remboursement anticipé). Au plus ce que le pot a de disponible ET ce que le joueur a gagné DANS LE JEU les `CAP_DAYS` = 7
  derniers jours (historique des crédits, sans marché, enchères, échanges, mises, remboursements ni banque : un second compte ne peut pas
  gonfler son plafond). Jamais pour un compte de test.
- REMBOURSER : à la main (tout ou partie), et AUTOMATIQUEMENT : pendant le prêt, `AUTO_SHARE` = 50 % de chaque gain de crédits part au pot
  (écouteur before_flush, mouvements « Banque : … » exclus). À l'échéance, ce que le joueur a est pris (jusqu'à ce qui reste dû) ; le reste
  devient une DETTE (statut « late ») : 100 % des gains suivants la remboursent. Le pot ne reçoit que ce qui est vraiment payé : aucun crédit
  n'est créé par un solde négatif. Le site affiche alors un solde négatif (crédits − dette).
- Un retrait de prêteur qui a un prêt en cours rembourse d'abord ce prêt.
- Fonction en essai « banque » (features) : routes refusées (403) sans accès. Tout passe par l'historique des crédits (libellés « Banque : … »).
"""
import math
from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import Column, DateTime, Float, Integer, String, event, inspect as sa_inspect
from sqlalchemy.orm import Session

from . import credit_log, features
from .common import require_admin
from .database import Base, get_db
from .models import User, gen_id
from .security import get_current_user

router = APIRouter()
FEATURE = "banque"
LOANS = {                                    # durées proposées : (libellé, heures, taux)
    "court": {"label": "Court", "emoji": "⚡", "hours": 24, "rate": 0.03},
    "moyen": {"label": "Moyen", "emoji": "📅", "hours": 72, "rate": 0.07},
    "long": {"label": "Long", "emoji": "🗓️", "hours": 168, "rate": 0.15},
}
AUTO_SHARE = 0.5                             # part de chaque gain qui rembourse pendant le prêt
LATE_SHARE = 1.0                             # après l'échéance : tout gain rembourse la dette
MIN_LOAN = 10                                # crédits empruntés au moins
CAP_DAYS = 7                                 # plafond d'emprunt : gains du jeu de ces derniers jours
REMIND_SHARE = 0.25                          # rappel quand il reste 25 % du délai
LABEL = "Banque"                             # préfixe des mouvements de crédits de la banque (jamais remboursés automatiquement)
# Gains qui ne comptent PAS dans le plafond d'emprunt (crédits venus d'autres joueurs, remboursements, banque) : début ou morceau du libellé
NOT_GAME_START = ("banque", "vente", "achat", "enchère", "offre", "mise", "victoire 1v1 (mises)", "administration", "correction", "autre")
NOT_GAME_PART = ("rembours", "rendu")


class BankState(Base):
    """Le pot commun (une seule ligne, id = 1)."""
    __tablename__ = "bank_state"
    id = Column(Integer, primary_key=True)
    cash = Column(Integer, nullable=False, default=0)        # crédits disponibles dans le pot
    parts = Column(Float, nullable=False, default=0.0)       # total des parts des prêteurs


class BankShare(Base):
    """Les parts d'un prêteur."""
    __tablename__ = "bank_shares"
    user_id = Column(String, primary_key=True)
    parts = Column(Float, nullable=False, default=0.0)
    invested = Column(Integer, nullable=False, default=0)    # déposé − retiré (pour afficher le gain)
    updated_at = Column(DateTime, default=datetime.utcnow)


class BankLoan(Base):
    """Un prêt : actif (avant l'échéance), late (dette après l'échéance), paid (soldé), lost (perdu : compte supprimé, effacé par l'admin)."""
    __tablename__ = "bank_loans"
    id = Column(String, primary_key=True, default=gen_id)
    user_id = Column(String, nullable=False, index=True)
    kind = Column(String(10), nullable=False)
    principal = Column(Integer, nullable=False)
    interest = Column(Integer, nullable=False)
    paid = Column(Integer, nullable=False, default=0)
    status = Column(String(10), nullable=False, default="active", index=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    due_at = Column(DateTime, nullable=False)
    closed_at = Column(DateTime, nullable=True)
    reminded = Column(Integer, nullable=False, default=0)


OPEN = ("active", "late")


class AmountRequest(BaseModel):
    amount: int = 0                          # 0 : tout (retrait du maximum, remboursement complet)


class BorrowRequest(BaseModel):
    amount: int
    kind: str = "court"


class ForgiveRequest(BaseModel):
    loan_id: str


# ------------------------------------------------------------------ calculs
def due(loan: BankLoan) -> int:
    return int(loan.principal) + int(loan.interest)


def remaining(loan: BankLoan) -> int:
    return max(0, due(loan) - int(loan.paid or 0))


def accrued(loan: BankLoan, now: Optional[datetime] = None) -> float:
    """Ce que le prêt vaut déjà pour le pot : le principal + les intérêts courus (au prorata du temps), moins ce qui est remboursé."""
    now = now or datetime.utcnow()
    total = (loan.due_at - loan.created_at).total_seconds() or 1
    frac = min(1.0, max(0.0, (now - loan.created_at).total_seconds() / total))
    return loan.principal + loan.interest * frac - (loan.paid or 0)


def state_row(db: Session, lock: bool = False) -> BankState:
    q = db.query(BankState).filter_by(id=1)
    row = (q.with_for_update() if lock else q).first()
    if row is None:
        row = BankState(id=1, cash=0, parts=0.0); db.add(row); db.flush()
    return row


def pool_value(db: Session, st: Optional[BankState] = None, now: Optional[datetime] = None) -> float:
    st = st or state_row(db)
    return (st.cash or 0) + sum(accrued(l, now) for l in db.query(BankLoan).filter(BankLoan.status.in_(OPEN)).all())


def open_loan(db: Session, user_id: str, lock: bool = False) -> Optional[BankLoan]:
    q = db.query(BankLoan).filter(BankLoan.user_id == user_id, BankLoan.status.in_(OPEN))
    return (q.with_for_update() if lock else q).first()


def is_game_gain(label: str) -> bool:
    low = (label or "").lower()
    return not low.startswith(NOT_GAME_START) and not any(p in low for p in NOT_GAME_PART)


def game_gains(db: Session, user_id: str, now: Optional[datetime] = None) -> int:
    """Crédits gagnés DANS LE JEU ces CAP_DAYS derniers jours (plafond d'emprunt)."""
    since = (now or datetime.utcnow()) - timedelta(days=CAP_DAYS)
    rows = db.query(credit_log.CreditLog.label, credit_log.CreditLog.delta).filter(
        credit_log.CreditLog.user_id == user_id, credit_log.CreditLog.at >= since, credit_log.CreditLog.delta > 0).all()
    return int(sum(d for label, d in rows if is_game_gain(label)))


def _add_cash(st: BankState, amount: int) -> None:
    st.cash = (st.cash or 0) + int(amount)


def _close_if_paid(loan: BankLoan) -> bool:
    if remaining(loan) <= 0 and loan.status in OPEN:
        loan.status, loan.closed_at = "paid", datetime.utcnow()
        return True
    return False


# ------------------------------------------------------------------ remboursement automatique sur les gains
def _bank_flush(session, flush_context, instances):
    """Pendant un prêt, une part de chaque gain de crédits rembourse automatiquement (avant l'écriture de l'historique)."""
    try:
        users = {u for u in list(session.dirty) + list(session.info.get(credit_log._PENDING, set()) or ()) if isinstance(u, User)}
        gains = {}
        for u in users:
            if u.id is None or u in session.deleted:
                continue
            hist = sa_inspect(u).attrs.credits.history
            if not (hist.added and hist.deleted and hist.added[0] is not None and hist.deleted[0] is not None):
                continue
            real = int(hist.added[0]) - int(hist.deleted[0])
            notes = u.__dict__.get(credit_log._NOTES) or []
            g = sum(a for a, label, _ in notes if a > 0 and not str(label).startswith(LABEL))
            rest = real - sum(a for a, _, _ in notes)
            if rest > 0:
                g += rest                                     # gain sans libellé (« Autre »)
            if g > 0:
                gains[u] = g
        if not gains:
            return
        with session.no_autoflush:
            loans = {l.user_id: l for l in session.query(BankLoan).filter(BankLoan.user_id.in_([u.id for u in gains]), BankLoan.status.in_(OPEN)).all()}
            if not loans:
                return
            st = session.query(BankState).filter_by(id=1).first()
            for u, g in gains.items():
                loan = loans.get(u.id)
                if loan is None or st is None:
                    continue
                share = LATE_SHARE if loan.status == "late" else AUTO_SHARE
                x = min(int(math.floor(g * share)), remaining(loan), max(0, int(u.credits or 0)))
                if x <= 0:
                    continue
                credit_log.add(u, -x, LABEL + " : remboursement", "auto : %d %% du gain" % round(share * 100))
                loan.paid = (loan.paid or 0) + x
                _add_cash(st, x)
                _close_if_paid(loan)
    except Exception:
        pass


event.listen(Session, "before_flush", _bank_flush, insert=True)   # avant l'historique des crédits, qui note alors le remboursement


# ------------------------------------------------------------------ état
def loan_out(loan: Optional[BankLoan], now: Optional[datetime] = None) -> Optional[dict]:
    if loan is None:
        return None
    now = now or datetime.utcnow()
    spec = LOANS.get(loan.kind, {})
    return {"id": loan.id, "kind": loan.kind, "label": spec.get("label"), "emoji": spec.get("emoji"), "rate": spec.get("rate"),
            "principal": loan.principal, "interest": loan.interest, "due": due(loan), "paid": loan.paid or 0, "remaining": remaining(loan),
            "status": loan.status, "created_at": loan.created_at.isoformat(), "due_at": loan.due_at.isoformat(),
            "seconds_left": max(0, int((loan.due_at - now).total_seconds())), "auto_share": LATE_SHARE if loan.status == "late" else AUTO_SHARE}


def me_state(db: Session, user: User) -> Optional[dict]:
    """Pour /me : le prêt en cours (badge de l'en-tête, solde affiché) ; None sans accès."""
    try:
        if not features.has_access(db, user, FEATURE):
            return None
        loan = open_loan(db, user.id)
        out = {"loan": loan_out(loan), "deposit": None}
        share = db.get(BankShare, user.id)
        if share is not None and (share.parts or 0) > 0:                  # ce que vaut sa part du pot (bandeau du site)
            st = state_row(db)
            value = (share.parts / st.parts * pool_value(db, st)) if st.parts > 0 else 0.0
            out["deposit"] = {"value": int(math.floor(value)), "invested": int(share.invested or 0),
                              "gain": int(math.floor(value - (share.invested or 0)))}
        if loan is not None and loan.status == "late":
            out["display_balance"] = int(user.credits or 0) - remaining(loan)
        return out
    except Exception:
        return None


def full_state(db: Session, user: User) -> dict:
    now = datetime.utcnow()
    st = state_row(db)
    value = pool_value(db, st, now)
    share = db.get(BankShare, user.id)
    my_value = (share.parts / st.parts * value) if share and st.parts > 0 else 0.0
    loan = open_loan(db, user.id)
    gains7 = game_gains(db, user.id, now)
    month = now - timedelta(days=30)
    earned = 0
    for l in db.query(BankLoan).filter(BankLoan.created_at >= month).all():
        earned += max(0, min(int(l.paid or 0) - l.principal, l.interest))   # intérêts vraiment payés au pot
    lent = sum(remaining(l) for l in db.query(BankLoan).filter(BankLoan.status.in_(OPEN)).all())
    can_borrow = loan is None and not getattr(user, "is_test", False)
    max_borrow = max(0, min(int(st.cash or 0), gains7)) if can_borrow else 0
    return {
        "pool": {"cash": int(st.cash or 0), "value": round(value), "lent": lent,
                 "lenders": db.query(BankShare).filter(BankShare.parts > 0).count(), "interest_30d": earned},
        "me": {"value": round(my_value, 1), "invested": share.invested if share else 0, "gain": round(my_value - (share.invested if share else 0), 1),
               "withdrawable": int(min(math.floor(my_value), int(st.cash or 0))), "can_deposit": loan is None},
        "loan": loan_out(loan, now),
        "borrow": {"allowed": can_borrow, "max": max_borrow, "game_gains_7d": gains7, "min": MIN_LOAN, "cap_days": CAP_DAYS,
                   "reason": None if can_borrow else ("Un compte de test n'emprunte pas" if getattr(user, "is_test", False) else "Tu as déjà un prêt en cours")},
        "offers": [{"kind": k, **v} for k, v in LOANS.items()],
        "auto_share": AUTO_SHARE,
        "credits": int(user.credits or 0),
    }


# ------------------------------------------------------------------ routes
def _access(db: Session, user: User) -> None:
    features.require(db, user, FEATURE, "La banque n'est pas encore ouverte")


@router.get("/bank")
def get_bank(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _access(db, user)
    out = full_state(db, user)
    db.commit()
    return out


@router.post("/bank/deposit")
def deposit(payload: AmountRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _access(db, user)
    db.refresh(user, with_for_update=True)
    amount = int(payload.amount or 0)
    if amount < 1:
        raise HTTPException(status_code=400, detail="Indique combien de crédits tu veux prêter")
    if open_loan(db, user.id) is not None:
        raise HTTPException(status_code=400, detail="Rembourse d'abord ton prêt avant de prêter à la banque")
    if (user.credits or 0) < amount:
        raise HTTPException(status_code=400, detail="Pas assez de crédits (tu en as %d)" % (user.credits or 0))
    st = state_row(db, lock=True)
    value = pool_value(db, st)
    if st.parts > 0 and value <= 0:                                  # pot vidé par des pertes : les anciennes parts ne valent plus rien
        for s in db.query(BankShare).all():
            s.parts = 0.0
        st.parts = 0.0
    new_parts = amount * st.parts / value if st.parts > 0 else float(amount)
    share = db.get(BankShare, user.id)
    if share is None:
        share = BankShare(user_id=user.id, parts=0.0, invested=0); db.add(share)
    share.parts = (share.parts or 0.0) + new_parts
    share.invested = (share.invested or 0) + amount
    share.updated_at = datetime.utcnow()
    st.parts = (st.parts or 0.0) + new_parts
    credit_log.add(user, -amount, LABEL + " : dépôt", "prêté au pot commun")
    _add_cash(st, amount)
    db.commit()
    return {"status": "ok", "deposited": amount, **full_state(db, user)}


@router.post("/bank/withdraw")
def withdraw(payload: AmountRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _access(db, user)
    db.refresh(user, with_for_update=True)
    st = state_row(db, lock=True)
    share = db.get(BankShare, user.id)
    if share is None or share.parts <= 0 or st.parts <= 0:
        raise HTTPException(status_code=400, detail="Tu n'as rien prêté à la banque")
    value = pool_value(db, st)
    mine = share.parts / st.parts * value
    can = int(min(math.floor(mine), int(st.cash or 0)))
    amount = int(payload.amount or 0) or can
    if amount < 1 or can < 1:
        raise HTTPException(status_code=400, detail="Rien à retirer pour l'instant : tout est prêté, attends les remboursements")
    if amount > can:
        raise HTTPException(status_code=400, detail="Tu peux retirer %d crédits au plus pour l'instant" % can)
    burn = min(share.parts, amount * st.parts / value) if value > 0 else share.parts
    if amount >= math.floor(mine):
        burn = share.parts                                           # tout retiré : plus aucune part (pas de poussière)
    share.parts -= burn
    st.parts = max(0.0, st.parts - burn)
    share.invested = max(0, (share.invested or 0) - amount) if share.parts > 1e-9 else 0
    share.updated_at = datetime.utcnow()
    _add_cash(st, -amount)
    credit_log.add(user, amount, LABEL + " : retrait", "repris du pot commun")
    repaid = 0
    loan = open_loan(db, user.id, lock=True)
    if loan is not None:                                             # un retrait rembourse d'abord le prêt en cours
        repaid = min(amount, remaining(loan))
        credit_log.add(user, -repaid, LABEL + " : remboursement", "avec ton retrait")
        loan.paid = (loan.paid or 0) + repaid
        _add_cash(st, repaid)
        _close_if_paid(loan)
    db.commit()
    return {"status": "ok", "withdrawn": amount, "repaid": repaid, **full_state(db, user)}


@router.post("/bank/borrow")
def borrow(payload: BorrowRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _access(db, user)
    if getattr(user, "is_test", False):
        raise HTTPException(status_code=400, detail="Un compte de test n'emprunte pas")
    spec = LOANS.get(payload.kind)
    if spec is None:
        raise HTTPException(status_code=400, detail="Durée de prêt inconnue")
    db.refresh(user, with_for_update=True)
    if open_loan(db, user.id, lock=True) is not None:
        raise HTTPException(status_code=400, detail="Tu as déjà un prêt en cours : rembourse-le d'abord")
    amount = int(payload.amount or 0)
    if amount < MIN_LOAN:
        raise HTTPException(status_code=400, detail="On emprunte %d crédits au moins" % MIN_LOAN)
    st = state_row(db, lock=True)
    cap = game_gains(db, user.id)
    if amount > cap:
        raise HTTPException(status_code=400, detail="Tu peux emprunter au plus ce que tu as gagné dans le jeu ces %d derniers jours : %d crédits" % (CAP_DAYS, cap))
    if amount > (st.cash or 0):
        raise HTTPException(status_code=400, detail="La banque n'a que %d crédits disponibles" % (st.cash or 0))
    now = datetime.utcnow()
    loan = BankLoan(user_id=user.id, kind=payload.kind, principal=amount, interest=int(math.ceil(amount * spec["rate"])), paid=0,
                    status="active", created_at=now, due_at=now + timedelta(hours=spec["hours"]))
    db.add(loan)
    _add_cash(st, -amount)
    credit_log.add(user, amount, LABEL + " : emprunt", "prêt %s, %d à rendre" % (spec["label"].lower(), due(loan)))
    db.commit()
    return {"status": "ok", "loan": loan_out(loan), **full_state(db, user)}


@router.post("/bank/repay")
def repay(payload: AmountRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _access(db, user)
    db.refresh(user, with_for_update=True)
    loan = open_loan(db, user.id, lock=True)
    if loan is None:
        raise HTTPException(status_code=400, detail="Tu n'as pas de prêt en cours")
    rest = remaining(loan)
    amount = int(payload.amount or 0) or rest
    amount = min(amount, rest)
    if amount < 1:
        raise HTTPException(status_code=400, detail="Indique combien tu rembourses")
    if (user.credits or 0) < amount:
        raise HTTPException(status_code=400, detail="Pas assez de crédits (tu en as %d)" % (user.credits or 0))
    st = state_row(db, lock=True)
    credit_log.add(user, -amount, LABEL + " : remboursement", "à la main")
    loan.paid = (loan.paid or 0) + amount
    _add_cash(st, amount)
    done = _close_if_paid(loan)
    db.commit()
    return {"status": "ok", "repaid": amount, "closed": done, **full_state(db, user)}


# ------------------------------------------------------------------ tâche de fond
def tick(db: Session, now: Optional[datetime] = None) -> int:
    """Échéances (ce que le joueur a est pris, le reste devient une dette) et rappels. Renvoie le nombre de prêts traités."""
    from . import push
    now = now or datetime.utcnow()
    n = 0
    for loan in db.query(BankLoan).filter(BankLoan.status == "active").all():
        user = db.get(User, loan.user_id)
        if user is None:
            continue
        if loan.due_at <= now:
            st = state_row(db, lock=True)
            x = min(max(0, int(user.credits or 0)), remaining(loan))
            if x > 0:
                credit_log.add(user, -x, LABEL + " : remboursement", "échéance du prêt")
                loan.paid = (loan.paid or 0) + x
                _add_cash(st, x)
            if not _close_if_paid(loan):
                loan.status = "late"
                push.enqueue(db, user.id, "bank", "🏦 Prêt arrivé à échéance",
                             "Il te reste %d crédits à rembourser : tous tes prochains gains iront à la banque jusqu'au bout." % remaining(loan), url="/#shop")
            else:
                push.enqueue(db, user.id, "bank", "🏦 Prêt remboursé", "Ton prêt est soldé à son échéance.", url="/#shop")
            n += 1
        elif not loan.reminded and (loan.due_at - now) <= (loan.due_at - loan.created_at) * REMIND_SHARE:
            loan.reminded = 1
            hours = max(1, int((loan.due_at - now).total_seconds() // 3600))
            push.enqueue(db, user.id, "bank", "🏦 Ton prêt arrive à échéance",
                         "Plus que %d h : il te reste %d crédits à rembourser (sinon ils seront pris sur ton solde)." % (hours, remaining(loan)), url="/#shop")
            n += 1
    db.commit()
    return n


# ------------------------------------------------------------------ compte supprimé
def on_user_deleted(db: Session, user_id: str) -> None:
    """Sa dette devient une perte partagée (le prêt disparaît) ; sa part de prêteur sort du pot (dans la limite des crédits disponibles)."""
    db.query(BankLoan).filter(BankLoan.user_id == user_id).delete(synchronize_session=False)
    share = db.get(BankShare, user_id)
    if share is not None:
        st = state_row(db)
        if share.parts > 0 and st.parts > 0:
            value = pool_value(db, st)
            _add_cash(st, -int(min(math.floor(share.parts / st.parts * value), int(st.cash or 0))))
            st.parts = max(0.0, st.parts - share.parts)
        db.delete(share)


# ------------------------------------------------------------------ administration
@router.get("/admin/bank", dependencies=[Depends(require_admin)])
def admin_bank(db: Session = Depends(get_db)):
    st = state_row(db)
    value = pool_value(db, st)
    pseudo = {u.id: u.pseudo for u in db.query(User).all()}
    shares = [{"pseudo": pseudo.get(s.user_id, "?"), "parts": round(s.parts, 2), "invested": s.invested,
               "value": round(s.parts / st.parts * value, 1) if st.parts > 0 else 0} for s in db.query(BankShare).filter(BankShare.parts > 0).all()]
    loans = [{**loan_out(l), "pseudo": pseudo.get(l.user_id, "?")} for l in db.query(BankLoan).order_by(BankLoan.created_at.desc()).limit(200).all()]
    db.commit()
    return {"cash": int(st.cash or 0), "parts": round(st.parts, 4), "value": round(value, 1), "shares": shares, "loans": loans}


@router.post("/admin/bank-forgive", dependencies=[Depends(require_admin)])
def admin_forgive(payload: ForgiveRequest, db: Session = Depends(get_db)):
    """Efface la dette d'un prêt (perte partagée entre les prêteurs)."""
    loan = db.get(BankLoan, payload.loan_id)
    if loan is None or loan.status not in OPEN:
        raise HTTPException(status_code=404, detail="Prêt en cours introuvable")
    lost = remaining(loan)
    loan.status, loan.closed_at = "lost", datetime.utcnow()
    db.commit()
    return {"status": "ok", "lost": lost}
