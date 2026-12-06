"""
Le Loup reprend du buzz (branche `loup-buzz`, 06/12/2026, demandé par Théo). Aucun effet sur la puissance des équipes ni sur le résultat :
le Loup reste une source de crédits, avec des moments rares et visibles.

- 🌕 NUITS DE PLEINE LUNE : le jour (heure de Paris) où tombe la vraie pleine lune (calcul astronomique, `full_moon_instant`, à quelques
  minutes près), le Loup rapporte ×FULL_MOON_FACTOR crédits par match et son plafond du jour est multiplié d'autant ; il hurle
  HOWL_MOON_FACTOR fois plus souvent. Annonce la veille à partir de EVE_HOUR (18 h) et le jour même à partir de DAY_HOUR (8 h) :
  notification à tous et message du chat, une seule fois (verrous job_runs « loup_moon_eve » / « loup_moon_day »).
- 🐺 LE HURLEMENT : après un match où il rapporte des crédits, le Loup a une petite chance de hurler (HOWL_CHANCE selon sa rareté,
  + HOWL_LEVEL_BONUS par niveau) : le joueur gagne un lot (HOWL_PRIZES : HOWL_CREDITS crédits ou un pack match), au plus
  HOWL_DAILY_MAX par jour (compteur du jour « loup_howls »). Annonce dans le chat (pas pour un compte de test), notification personnelle,
  ligne dans le récit (`mascot.howl`), son du loup sur le site. Chaque hurlement est noté (table `loup_howls`).
- 🏟️ HORS DU 1v1 : le Loup rapporte aussi ses crédits au défi du club et au tournoi (match réellement joué), dans le même plafond du jour
  (compteur « loup_credits »), sans la fenêtre des 10 premiers matchs 1v1 (le club est limité à ses essais, le tournoi à un match par tour).
- 🐾 LA MEUTE : compteurs à vie `loup_matches` (matchs joués avec un Loup, tous modes ; l'historique est repris une fois au démarrage,
  verrou « loup_matches_backfill ») et `loup_howls`, lus par les succès « Meute » et « Hurleur » (profiles.LADDERS).
- Admin : GET /admin/loup (prochaines pleines lunes, réglage, derniers hurlements), POST /admin/loup-settings {paused?, extra_day?, remove_day?}
  (pause des pleines lunes ; un jour de pleine lune en plus, par ex. pour essayer).
"""
import json
import math
import random
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import Column, DateTime, Integer, String
from sqlalchemy.orm import Session

from . import credit_log, game_logic, push
from .common import require_admin
from .database import Base, get_db
from .models import AppSetting, JobRun, User

router = APIRouter()

FULL_MOON_FACTOR = 3                       # pleine lune : crédits du Loup ×3 et plafond du jour ×3
HOWL_MOON_FACTOR = 2                       # pleine lune : le Loup hurle deux fois plus souvent
HOWL_CHANCE = {"commune": 0.02, "rare": 0.03, "halloween": 0.03, "noel": 0.03, "epique": 0.04, "secrete": 0.04, "saison": 0.05, "legendaire": 0.05}
for _slot in game_logic.CUSTOM_EDITION_SLOTS:                          # éditions ed1–ed12 : comme Halloween et Noël
    HOWL_CHANCE[_slot] = HOWL_CHANCE["halloween"]
HOWL_LEVEL_BONUS = 0.005                   # +0,5 point de chance par niveau du Loup (niveau 5 : +2,5)
HOWL_DAILY_MAX = 2                         # au plus 2 hurlements par jour et par joueur
HOWL_CREDITS = 50
HOWL_PRIZES = [("credits", 2), ("match", 1)]          # 2 chances sur 3 : 50 crédits ; 1 sur 3 : un pack match
EVE_HOUR, DAY_HOUR = 18, 8
SETTING = "loup"
BACKFILL_JOB = "loup_matches_backfill"
MODES = {"1v1": "match 1v1", "club": "défi du club", "tournoi": "tournoi"}

MOON_OVERRIDE = None                       # tests : None = le vrai calendrier ; True / False = pleine lune forcée ou non
HOWL_ENABLED = True                        # tests : False = jamais de hurlement
RNG = random.Random()


class LoupHowl(Base):
    """Chaque hurlement du Loup (pour l'administration)."""
    __tablename__ = "loup_howls"
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String, nullable=False, index=True)
    at = Column(DateTime, nullable=False, default=datetime.utcnow)
    mode = Column(String, nullable=False)
    prize = Column(String, nullable=False)                # « credits » ou « match »
    full_moon = Column(Integer, nullable=False, default=0)


# ------------------------------------------------------------------ la lune
def full_moon_instant(k: int) -> datetime:
    """La k-ième pleine lune après celle de janvier 2000 (k = 0), en UTC (Meeus, chapitre 49 : quelques minutes près)."""
    k = k + 0.5
    T = k / 1236.85
    rad = math.radians
    jde = 2451550.09766 + 29.530588861 * k + 0.00015437 * T * T - 0.000000150 * T ** 3
    E = 1 - 0.002516 * T - 0.0000074 * T * T
    M = rad(2.5534 + 29.10535670 * k - 0.0000014 * T * T)
    Mp = rad(201.5643 + 385.81693528 * k + 0.0107582 * T * T)
    F = rad(160.7108 + 390.67050284 * k - 0.0016118 * T * T)
    Om = rad(124.7746 - 1.56375588 * k + 0.0020672 * T * T)
    jde += (-0.40614 * math.sin(Mp) + 0.17302 * E * math.sin(M) + 0.01614 * math.sin(2 * Mp) + 0.01043 * math.sin(2 * F)
            + 0.00734 * E * math.sin(Mp - M) - 0.00515 * E * math.sin(Mp + M) + 0.00209 * E * E * math.sin(2 * M)
            - 0.00111 * math.sin(Mp - 2 * F) - 0.00057 * math.sin(Mp + 2 * F) + 0.00056 * E * math.sin(2 * Mp + M)
            - 0.00042 * math.sin(3 * Mp) + 0.00042 * E * math.sin(M + 2 * F) + 0.00038 * E * math.sin(M - 2 * F)
            - 0.00024 * E * math.sin(2 * Mp - M) - 0.00017 * math.sin(Om))
    return datetime(1970, 1, 1) + timedelta(days=jde - 2440587.5 - 69 / 86400)       # (temps terrestre → UTC, environ 69 s)


def _paris_day(dt_utc: datetime) -> date:
    from . import weekly
    return weekly.to_paris(dt_utc).date()


def astro_full_moon_days(start: date, end: date) -> list:
    """Les jours (Paris) de pleine lune entre start et end inclus."""
    k = int(math.floor((start - date(2000, 1, 21)).days / 29.530588861)) - 1
    out = []
    while True:
        d = _paris_day(full_moon_instant(k))
        if d > end:
            return out
        if d >= start:
            out.append(d)
        k += 1


def settings(db: Session) -> dict:
    row = db.get(AppSetting, SETTING)
    try:
        s = json.loads(row.value) if row is not None else {}
    except ValueError:
        s = {}
    return {"paused": bool(s.get("paused")), "extra_days": sorted(set(s.get("extra_days") or []))}


def _save(db: Session, s: dict) -> None:
    row = db.get(AppSetting, SETTING)
    if row is None:
        row = AppSetting(key=SETTING, value="{}"); db.add(row)
    row.value = json.dumps(s)


def is_full_moon(db: Session, day: date = None) -> bool:
    if MOON_OVERRIDE is not None:
        return bool(MOON_OVERRIDE)
    day = day or game_logic.today_paris()
    s = settings(db)
    if s["paused"]:
        return False
    return day.isoformat() in s["extra_days"] or bool(astro_full_moon_days(day, day))


def next_full_moon(db: Session, after: date = None) -> date:
    """Le prochain jour de pleine lune (aujourd'hui compris)."""
    after = after or game_logic.today_paris()
    s = settings(db)
    if s["paused"]:
        return None
    days = astro_full_moon_days(after, after + timedelta(days=31)) + [date.fromisoformat(x) for x in s["extra_days"] if x >= after.isoformat()]
    return min(days) if days else None


def state(db: Session) -> dict:
    """Pour /me : la pleine lune d'aujourd'hui, de demain et la prochaine."""
    today = game_logic.today_paris()
    nxt = next_full_moon(db, today)
    return {"full_moon": is_full_moon(db, today), "tomorrow": is_full_moon(db, today + timedelta(days=1)),
            "next_full_moon": nxt.isoformat() if nxt else None, "factor": FULL_MOON_FACTOR, "howl_factor": HOWL_MOON_FACTOR}


# ------------------------------------------------------------------ crédits et hurlement
def credits_per_match(card, level: int) -> int:
    return game_logic.LOUP_CREDITS_BY_TIER.get(card.tier.value, 0) + game_logic.LOUP_LEVEL_CREDITS[level]


def daily_cap(level: int, moon: bool) -> int:
    return (game_logic.LOUP_DAILY_CAP + game_logic.LOUP_LEVEL_DAILY_CAP[level]) * (FULL_MOON_FACTOR if moon else 1)


def howl_chance(card, level: int, moon: bool) -> float:
    return (HOWL_CHANCE.get(card.tier.value, 0.0) + HOWL_LEVEL_BONUS * level) * (HOWL_MOON_FACTOR if moon else 1)


def pay(db: Session, player: User, card, mode: str, howls: dict = None) -> int:
    """Verse les crédits du Loup pour un match joué (le compteur des matchs 1v1 du jour est tenu par l'appelant).
    Plafond du jour commun à tous les modes. Avec `howls` (dict), tire aussi le hurlement et y range le lot : {pseudo: lot}.
    Ne valide pas la transaction."""
    from . import card_levels, missions, profiles
    profiles.bump(db, player, "loup_matches")
    lvl = card_levels.level_of(db, player.id, card.id)
    moon = is_full_moon(db)
    per = credits_per_match(card, lvl) * (FULL_MOON_FACTOR if moon else 1)
    n = min(per, max(0, daily_cap(lvl, moon) - missions.daily_count(db, player, "loup_credits")))
    if n > 0:
        credit_log.add(player, n, "Loup" + (" (pleine lune)" if moon else ""), MODES.get(mode, mode))
        missions.daily_add(db, player, "loup_credits", n)
    if howls is not None:
        prize = howl(db, player, card, lvl, moon, mode)
        if prize:
            howls[player.pseudo] = prize
    return n


def howl(db: Session, player: User, card, lvl: int, moon: bool, mode: str):
    """Le tirage du hurlement ; renvoie le lot {kind, credits?, label, full_moon} ou None."""
    from . import missions, profiles, chat
    if not HOWL_ENABLED or missions.daily_count(db, player, "loup_howls") >= HOWL_DAILY_MAX:
        return None
    if RNG.random() >= howl_chance(card, lvl, moon):
        return None
    kind = RNG.choices([k for k, _ in HOWL_PRIZES], weights=[w for _, w in HOWL_PRIZES])[0]
    if kind == "credits":
        credit_log.add(player, HOWL_CREDITS, "Hurlement du Loup", MODES.get(mode, mode))
        label = "+%d crédits" % HOWL_CREDITS
    else:
        player.pack_state.match_pack_tokens += 1
        label = "un pack match"
    missions.daily_add(db, player, "loup_howls")
    profiles.bump(db, player, "loup_howls")
    db.add(LoupHowl(user_id=player.id, mode=mode, prize=kind, full_moon=1 if moon else 0))
    moon_txt = " sous la pleine lune 🌕" if moon else ""
    if not player.is_test:
        chat.add_event(db, "🐺 AOUUUH ! Le Loup de %s a hurlé%s : %s !" % (player.pseudo, moon_txt, label), player)
    try:
        push.enqueue(db, player.id, "duels", "🐺 Ton Loup a hurlé !", "Pendant ton %s%s : %s." % (MODES.get(mode, mode), moon_txt, label),
                     url="/#pack" if kind == "match" else "/#duel", tag="loup-howl")
    except Exception:
        pass
    return {"kind": kind, "credits": HOWL_CREDITS if kind == "credits" else 0, "label": label, "full_moon": moon}


# ------------------------------------------------------------------ annonces
def _once(db: Session, name: str, slot: date) -> bool:
    """Vrai la première fois pour ce créneau (verrou job_runs), puis faux."""
    s = datetime.combine(slot, datetime.min.time())
    row = db.get(JobRun, name)
    if row is not None and row.last_slot == s:
        return False
    if row is None:
        row = JobRun(name=name); db.add(row)
    row.last_slot, row.last_run_at = s, datetime.utcnow()
    db.commit()
    return True


def tick(db: Session) -> None:
    """La veille d'une pleine lune (18 h) et le jour même (8 h) : notification à tous et message du chat."""
    from . import chat, weekly
    now = weekly.to_paris(datetime.utcnow()); today = now.date(); hour = now.hour
    if hour >= DAY_HOUR and is_full_moon(db, today) and _once(db, "loup_moon_day", today):
        txt = "🌕 Nuit de pleine lune ! Aujourd'hui, ton Loup rapporte ×%d crédits et hurle %d fois plus souvent." % (FULL_MOON_FACTOR, HOWL_MOON_FACTOR)
        chat.post_event(db, txt)
        push.safe(db, push.notify_all, "duels", "🌕 Pleine lune", txt[2:], url="/#duel", tag="loup-moon")
    tomorrow = today + timedelta(days=1)
    if hour >= EVE_HOUR and is_full_moon(db, tomorrow) and _once(db, "loup_moon_eve", tomorrow):
        txt = "🌕 Demain, nuit de pleine lune : ton Loup rapportera ×%d crédits et hurlera %d fois plus souvent. Sors tes Loups !" % (FULL_MOON_FACTOR, HOWL_MOON_FACTOR)
        chat.post_event(db, txt)
        push.safe(db, push.notify_all, "duels", "🌕 Pleine lune demain", txt[2:], url="/#duel", tag="loup-moon")


# ------------------------------------------------------------------ la meute : reprise de l'historique
def backfill(db: Session) -> int:
    """Compte une seule fois les matchs déjà joués avec un Loup (1v1, défi du club, tournoi) dans le compteur « loup_matches »."""
    from .models import Duel
    from .club import ClubMatch
    from .tournament import TournamentMatch
    from .profiles import UserCounter
    if db.get(JobRun, BACKFILL_JOB) is not None:
        return 0
    db.add(JobRun(name=BACKFILL_JOB, last_run_at=datetime.utcnow()))
    db.flush()                                          # (deux démarrages en même temps : le second échoue ici et ne fait rien)
    counts = {}
    def has(lu, side):
        return bool((lu.get(side) or {}).get("mascot"))
    def read(text):
        try:
            return json.loads(text) if text else {}
        except ValueError:
            return {}
    for d in db.query(Duel.challenger_id, Duel.defender_id, Duel.lineups_json).all():
        lu = read(d[2])
        for uid, side in ((d[0], "challenger"), (d[1], "defender")):
            if uid and has(lu, side): counts[uid] = counts.get(uid, 0) + 1
    for uid, text in db.query(ClubMatch.user_id, ClubMatch.lineups_json).all():
        if uid and has(read(text), "challenger"): counts[uid] = counts.get(uid, 0) + 1
    for p1, p2, text in db.query(TournamentMatch.p1_id, TournamentMatch.p2_id, TournamentMatch.lineups_json).filter(TournamentMatch.via == "play").all():
        lu = read(text)
        for uid, side in ((p1, "challenger"), (p2, "defender")):
            if uid and has(lu, side): counts[uid] = counts.get(uid, 0) + 1
    for uid, n in counts.items():
        row = db.query(UserCounter).filter_by(user_id=uid, key="loup_matches").first()
        if row is None:
            db.add(UserCounter(user_id=uid, key="loup_matches", value=n))
        else:
            row.value += n
    db.query(JobRun).filter_by(name=BACKFILL_JOB).update({"last_report": json.dumps({"users": len(counts), "matches": sum(counts.values())})})
    db.commit()
    return sum(counts.values())


def run_backfill(session_factory) -> None:
    db = session_factory()
    try:
        backfill(db)
    except Exception as exc:
        db.rollback()
        print("Loup : reprise de l'historique ignorée :", exc)
    finally:
        db.close()


def on_user_deleted(db: Session, user_id: str) -> None:
    db.query(LoupHowl).filter_by(user_id=user_id).delete()


# ------------------------------------------------------------------ administration
class LoupSettingsRequest(BaseModel):
    paused: bool = None
    extra_day: str = None                 # « AAAA-MM-JJ » : un jour de pleine lune en plus
    remove_day: str = None


@router.get("/admin/loup", dependencies=[Depends(require_admin)])
def admin_loup(db: Session = Depends(get_db)):
    today = game_logic.today_paris()
    users = {u.id: u.pseudo for u in db.query(User.id, User.pseudo).all()}
    last = db.query(LoupHowl).order_by(LoupHowl.id.desc()).limit(30).all()
    return {"settings": settings(db), "today_full_moon": is_full_moon(db, today),
            "next_full_moons": [d.isoformat() for d in astro_full_moon_days(today, today + timedelta(days=200))],
            "howls_total": db.query(LoupHowl).count(),
            "last_howls": [{"pseudo": users.get(h.user_id, "?"), "at": h.at.isoformat(), "mode": h.mode, "prize": h.prize, "full_moon": bool(h.full_moon)} for h in last],
            "rules": {"full_moon_factor": FULL_MOON_FACTOR, "howl_chance": HOWL_CHANCE, "howl_level_bonus": HOWL_LEVEL_BONUS,
                      "howl_moon_factor": HOWL_MOON_FACTOR, "howl_daily_max": HOWL_DAILY_MAX, "howl_credits": HOWL_CREDITS}}


@router.post("/admin/loup-settings", dependencies=[Depends(require_admin)])
def admin_loup_settings(payload: LoupSettingsRequest, db: Session = Depends(get_db)):
    from fastapi import HTTPException
    s = settings(db)
    if payload.paused is not None:
        s["paused"] = bool(payload.paused)
    for field, add in ((payload.extra_day, True), (payload.remove_day, False)):
        if field:
            try:
                d = date.fromisoformat(field.strip()).isoformat()
            except ValueError:
                raise HTTPException(status_code=400, detail="Date invalide : AAAA-MM-JJ")
            s["extra_days"] = sorted(set(s["extra_days"]) | {d}) if add else [x for x in s["extra_days"] if x != d]
    _save(db, s); db.commit()
    return {"status": "ok", "settings": settings(db)}
