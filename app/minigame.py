"""
Mini-jeu du jour : il remplace un des trois défis quotidiens (voir missions.py : « Joue au mini-jeu du jour »).
Un jeu par jour et par joueur, qui alterne : jours pairs = TIRS AU BUT, jours impairs = QUIZ FOOT ; depuis WHOIS_FROM, trois jeux
tournent (QUI EST-CE ?, quiz, tirs au but). Il rapporte des points de Pass (10 par bonne réponse ou but, 50 au maximum) ;
la mission du jour se récupère ensuite comme les autres (crédits). Tout se joue côté serveur (la bonne réponse n'est jamais envoyée avant qu'on ait répondu).
"""
import base64
import json
import random
from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import Column, Integer, String, Text
from sqlalchemy.orm import Session

from .database import Base, get_db
from .models import User
from .security import get_current_user
from .common import require_admin
from .models import Player
from . import game_logic, missions, battlepass, quiz_bank, credit_log

router = APIRouter()
ROUNDS, POINTS_EACH = 5, 10
RNG = random.SystemRandom()                  # (remplacé dans les tests)
# Le but a 6 zones (3 colonnes x 2 rangées), numérotées 0 1 2 (en haut : gauche, centre, droite) et 3 4 5 (en bas : gauche, centre, droite).
ZONES = ["en haut à gauche", "en haut au centre", "en haut à droite", "en bas à gauche", "en bas au centre", "en bas à droite"]
KEEPER_REPEAT = 0.35       # le gardien a 35 % de chances de replonger dans la zone de ton tir précédent (sinon : au hasard parmi les 6)
FINGER_SAVE = 0.30         # s'il plonge dans une zone VOISINE de ton tir (à côté ou au-dessus/en dessous, pas en diagonale) : 30 % d'arrêt « du bout des doigts »
MISS_TOP, MISS_BOTTOM = 0.12, 0.06          # tir hors cadre / sur le poteau : 12 % en haut, 6 % en bas
# => environ 6 tirs sur 10 sont des buts ; un tir dans la zone exacte du gardien est toujours arrêté.


def adjacent(a: int, b: int) -> bool:
    """Deux zones voisines : même rangée et colonnes côte à côte, ou même colonne et rangées différentes."""
    return (a // 3 == b // 3 and abs(a % 3 - b % 3) == 1) or (a % 3 == b % 3 and a // 3 != b // 3)

# (question, bonne réponse, deux mauvaises, explication). Les 41 questions d'origine, faciles ; les moyennes et les difficiles sont dans quiz_bank.py.
BANK_EASY = [
    ("Quel pays a gagné la Coupe du monde 2018 ?", "La France", ["La Croatie", "La Belgique"], "Les Bleus ont battu la Croatie 4-2 en finale, à Moscou."),
    ("Quel pays a gagné la Coupe du monde 2022 ?", "L'Argentine", ["La France", "La Croatie"], "L'Argentine a battu la France aux tirs au but après un 3-3."),
    ("Dans quel pays s'est jouée la Coupe du monde 2022 ?", "Au Qatar", ["En Russie", "Au Brésil"], "C'était la première Coupe du monde organisée au Qatar."),
    ("Quel pays a gagné la Coupe du monde 2014 ?", "L'Allemagne", ["L'Argentine", "Les Pays-Bas"], "L'Allemagne a battu l'Argentine 1-0 en prolongation."),
    ("Quel pays a gagné la Coupe du monde 2006 ?", "L'Italie", ["La France", "L'Allemagne"], "L'Italie a gagné aux tirs au but contre la France."),
    ("Quel pays a gagné la Coupe du monde 2002 ?", "Le Brésil", ["L'Allemagne", "La Turquie"], "Ronaldo a marqué deux buts en finale contre l'Allemagne."),
    ("Quel pays a organisé la Coupe du monde 1998 ?", "La France", ["L'Italie", "Les États-Unis"], "La France a gagné à domicile, au Stade de France."),
    ("Quels pays organisent la Coupe du monde 2026 ?", "États-Unis, Canada et Mexique", ["Espagne, Portugal et Maroc", "Chine, Japon et Corée du Sud"], "C'est la première Coupe du monde à trois pays hôtes."),
    ("Qui a gagné l'Euro 2016 ?", "Le Portugal", ["La France", "L'Allemagne"], "Le Portugal a battu la France 1-0 en prolongation."),
    ("Qui a gagné l'Euro 2024 ?", "L'Espagne", ["L'Angleterre", "La France"], "L'Espagne a battu l'Angleterre 2-1 en finale."),
    ("Qui a marqué la célèbre « main de Dieu » en 1986 ?", "Diego Maradona", ["Pelé", "Michel Platini"], "C'était contre l'Angleterre, en quart de finale."),
    ("Qui a marqué 13 buts en une seule Coupe du monde (1958) ?", "Just Fontaine", ["Pelé", "Gerd Müller"], "Un record toujours inégalé, établi par un Français."),
    ("Qui est le meilleur buteur de l'histoire des Coupes du monde (16 buts) ?", "Miroslav Klose", ["Lionel Messi", "Pelé"], "Klose a marqué 16 buts en quatre Coupes du monde."),
    ("Combien de Coupes du monde Pelé a-t-il gagnées en tant que joueur ?", "3", ["2", "4"], "En 1958, 1962 et 1970."),
    ("Qui a marqué un doublé de la tête en finale de la Coupe du monde 1998 ?", "Zinédine Zidane", ["Thierry Henry", "Didier Deschamps"], "La France a battu le Brésil 3-0."),
    ("Combien de buts Kylian Mbappé a-t-il marqués en finale de la Coupe du monde 2022 ?", "3", ["1", "2"], "Un triplé, mais l'Argentine a gagné aux tirs au but."),
    ("Quel joueur a reçu le Ballon d'or 2018 ?", "Luka Modrić", ["Cristiano Ronaldo", "Antoine Griezmann"], "Modrić avait emmené la Croatie en finale du Mondial."),
    ("Quel joueur a reçu le Ballon d'or 2022 ?", "Karim Benzema", ["Lionel Messi", "Kylian Mbappé"], "Benzema avait gagné la Ligue des champions avec le Real Madrid."),
    ("Quel joueur a reçu le Ballon d'or 2023 ?", "Lionel Messi", ["Erling Haaland", "Kylian Mbappé"], "Messi avait gagné la Coupe du monde 2022."),
    ("Qui est le meilleur buteur de l'histoire de la Ligue des champions ?", "Cristiano Ronaldo", ["Lionel Messi", "Robert Lewandowski"], "Ronaldo a dépassé les 130 buts dans la compétition."),
    ("Quel club a gagné le plus de Ligues des champions ?", "Le Real Madrid", ["L'AC Milan", "Liverpool"], "Le Real Madrid est le recordman de la compétition."),
    ("Quel club français a gagné la Ligue des champions en 1993 ?", "L'Olympique de Marseille", ["Le PSG", "L'AS Monaco"], "L'OM a battu l'AC Milan 1-0."),
    ("Dans quel stade joue le FC Barcelone ?", "Le Camp Nou", ["Santiago Bernabéu", "Anfield"], "Le Camp Nou est l'un des plus grands stades d'Europe."),
    ("Quel club joue à Anfield ?", "Liverpool", ["Manchester United", "Chelsea"], "Anfield est le stade de Liverpool."),
    ("Quel club joue à Old Trafford ?", "Manchester United", ["Manchester City", "Arsenal"], "Old Trafford, surnommé « le Théâtre des rêves »."),
    ("Quel club joue au Parc des Princes ?", "Le Paris Saint-Germain", ["L'Olympique de Marseille", "L'Olympique Lyonnais"], "Le Parc des Princes est le stade du PSG."),
    ("Quel club joue au Stade Vélodrome ?", "L'Olympique de Marseille", ["Le Paris Saint-Germain", "L'AS Monaco"], "Le Vélodrome est le stade de l'OM."),
    ("Quel est le surnom de l'équipe de France ?", "Les Bleus", ["Les Rouges", "Les Diables"], "Les Diables rouges, eux, sont les Belges."),
    ("Quel est le surnom de l'équipe du Brésil ?", "La Seleção", ["La Roja", "La Nazionale"], "La Roja est l'Espagne, la Nazionale l'Italie."),
    ("De quelle couleur est le maillot traditionnel des Pays-Bas ?", "Orange", ["Bleu", "Rouge"], "On les surnomme les « Oranje »."),
    ("Dans quel pays se joue la Bundesliga ?", "L'Allemagne", ["L'Autriche", "Les Pays-Bas"], "La Bundesliga est le championnat d'Allemagne."),
    ("Dans quel pays se joue la Serie A ?", "L'Italie", ["L'Espagne", "L'Allemagne"], "La Serie A est le championnat d'Italie."),
    ("De quel pays vient Erling Haaland ?", "La Norvège", ["La Suède", "Le Danemark"], "Haaland est norvégien."),
    ("À quelle distance du but est tiré un penalty ?", "11 mètres", ["9 mètres", "13 mètres"], "Le point de penalty est à 11 mètres de la ligne de but."),
    ("Combien de joueurs par équipe sur le terrain, gardien compris ?", "11", ["10", "12"], "Onze joueurs par équipe."),
    ("Combien dure un match réglementaire ?", "90 minutes", ["80 minutes", "100 minutes"], "Deux mi-temps de 45 minutes."),
    ("Combien de cartons jaunes dans un même match entraînent une expulsion ?", "2", ["1", "3"], "Le deuxième carton jaune devient un carton rouge."),
    ("Quelle est la hauteur réglementaire d'un but ?", "2,44 m", ["2,00 m", "3,00 m"], "Un but fait 7,32 m de large et 2,44 m de haut."),
    ("Que se passe-t-il quand un joueur est signalé hors-jeu ?", "Coup franc indirect pour l'adversaire", ["Penalty", "Carton jaune"], "Le hors-jeu n'est pas une faute sanctionnée par un carton."),
    ("Quel numéro porte traditionnellement le gardien de but ?", "Le 1", ["Le 9", "Le 10"], "Le 9 est souvent l'avant-centre, le 10 le meneur de jeu."),
    ("Qui a donné un coup de tête à Materazzi en finale 2006 ?", "Zinédine Zidane", ["Patrick Vieira", "Franck Ribéry"], "Zidane a été expulsé lors de son dernier match en professionnel."),
]


BANK_MEDIUM, BANK_HARD = quiz_bank.MEDIUM, quiz_bank.HARD
BANK = BANK_EASY + BANK_MEDIUM + BANK_HARD                 # 100 questions en tout
MIX = (("facile", BANK_EASY, 2), ("moyen", BANK_MEDIUM, 2), ("difficile", BANK_HARD, 1))      # chaque quiz : 2 faciles, 2 moyennes, 1 difficile
MIX_FROM = "2026-11-12"                                    # avant cette date : l'ancien tirage (5 faciles), pour ne pas changer un quiz commencé


class MinigameRun(Base):
    __tablename__ = "minigame_runs"
    user_id = Column(String, primary_key=True)
    day = Column(String, primary_key=True)            # « AAAA-MM-JJ »
    kind = Column(String, nullable=False)
    state = Column(Text, nullable=False, default="{}")
    score = Column(Integer, nullable=False, default=0)
    finished = Column(Integer, nullable=False, default=0)


# --- Qui est-ce ? (branche mini-jeux-credits, 06/12/2026, demandé par Théo) ---
# 5 photos de vrais joueurs du club, les mêmes pour tous ce jour-là ; la photo est pixelisée (très au 1er essai, moins ensuite) ;
# 3 essais par photo. Trouvée : 10 points de Pass (comme les autres jeux) et des crédits selon l'essai : WHOIS_CREDITS (1er, 2e, 3e).
WHOIS_FROM = "2026-12-07"            # à partir de ce jour, les 3 jeux tournent : Qui est-ce ?, quiz, tirs au but (avant : quiz / tirs au but un jour sur deux, inchangé)
WHOIS_TRIES = 3
WHOIS_CREDITS = (6, 4, 2)           # crédits pour une photo trouvée au 1er, 2e ou 3e essai (30 au plus par jour)
WHOIS_MIN_PEOPLE = 8                # moins de joueurs avec une photo : le jeu du jour redevient le quiz


def _today() -> str:
    return game_logic.today_paris().isoformat()


def kind_for(day: str) -> str:
    """Le jeu prévu ce jour-là. Avant WHOIS_FROM : tirs au but les jours pairs, quiz les impairs (ne jamais changer un jour passé).
    Ensuite : Qui est-ce ?, quiz, tirs au but, à tour de rôle."""
    if day < WHOIS_FROM:
        return "penalty" if date.fromisoformat(day).toordinal() % 2 == 0 else "quiz"
    return ("whois", "quiz", "penalty")[(date.fromisoformat(day) - date.fromisoformat(WHOIS_FROM)).days % 3]


WHOIS_PHOTO_FROM = "2026-12-08"        # à partir de ce jour, un joueur peut sortir s'il a une photo sur sa carte commune (avant : sa photo générale seulement)


def whois_people(db: Session, day: str = None) -> list:
    """Les vrais joueurs (card_kind « joueur ») qui ont une photo, triés par nom (tirage stable).
    Avant WHOIS_PHOTO_FROM : photo générale non vide (ne jamais changer le tirage d'un jour passé) ; ensuite : la photo montrée (`whois_photo`)."""
    old = (day or _today()) < WHOIS_PHOTO_FROM
    out = [p for p in db.query(Player).all() if game_logic.card_kind(p) == "joueur" and ((p.photo_url or "").strip() if old else whois_photo(p))]
    return sorted(out, key=lambda p: (p.name.lower(), p.id))


def whois_photo(p) -> str:
    """La photo montrée pour un joueur : celle de sa carte commune (celle que tout le monde voit dans le jeu), sinon sa photo générale.
    (Bug du 07/12/2026 : la photo générale de Maël pointait vers un ancien fichier « mael.webp » qui n'existe plus, ses cartes
    avaient leur propre photo par rareté et s'affichaient bien, le Qui est-ce ? restait vide.)"""
    return (game_logic.photo_for(p, "commune") or "").strip() if p is not None else ""


def whois_names(db: Session) -> list:
    """La liste des noms proposés pour répondre : tous les vrais joueurs (avec ou sans photo), dans l'ordre alphabétique."""
    return sorted({p.name for p in db.query(Player).all() if game_logic.card_kind(p) == "joueur"}, key=str.lower)


def whois_pick(db: Session, day: str) -> list:
    """Les 5 joueurs du jour (identifiants), les mêmes pour tout le monde. Vide s'il n'y a pas assez de joueurs avec une photo."""
    people = whois_people(db, day)
    if len(people) < max(WHOIS_MIN_PEOPLE, ROUNDS):
        return []
    return [p.id for p in random.Random("whois-" + day).sample(people, ROUNDS)]


def day_kind(db: Session, day: str) -> str:
    """Le jeu du jour pour CE serveur : Qui est-ce ? redevient le quiz s'il n'y a pas assez de photos."""
    k = kind_for(day)
    return "quiz" if k == "whois" and not whois_pick(db, day) else k


def _hide(path: str) -> str:
    """Le chemin de la photo n'est pas écrit en clair dans la réponse (le nom du fichier est souvent le prénom)."""
    return base64.b64encode(path[::-1].encode("utf-8")).decode("ascii")


def questions_for(day: str) -> list:
    """Les 5 questions du jour (les mêmes pour tout le monde), avec l'ordre des réponses mélangé de façon fixe.
    Depuis MIX_FROM : 2 faciles, 2 moyennes puis 1 difficile (MIX) ; avant : 5 faciles (l'ancien tirage, inchangé)."""
    r = random.Random("quiz-" + day)
    if day < MIX_FROM:
        picks = [(p, "facile") for p in r.sample(BANK_EASY, ROUNDS)]
    else:
        picks = [(p, label) for label, bank, n in MIX for p in r.sample(bank, n)]
    out = []
    for i, ((q, good, bad, why), level) in enumerate(picks):
        choices = [good] + list(bad); random.Random("%s-%d" % (day, i)).shuffle(choices)
        out.append({"q": q, "choices": choices, "answer": choices.index(good), "why": why, "difficulty": level})
    return out


def _new_state(db: Session, kind: str, day: str) -> dict:
    st = {"answers": [], "shots": []}
    if kind == "whois":
        st["people"] = whois_pick(db, day); st["rounds"] = [{"tries": [], "found": False, "credits": 0} for _ in st["people"]]
    return st


def _run(db: Session, user: User, create: bool = False):
    day = _today(); run = db.get(MinigameRun, (user.id, day))
    if run is None and create:
        kind = day_kind(db, day)
        run = MinigameRun(user_id=user.id, day=day, kind=kind, state=json.dumps(_new_state(db, kind, day))); db.add(run); db.flush()
    return day, run


TITLES = {"quiz": "Quiz foot", "penalty": "Tirs au but", "whois": "Qui est-ce ?"}


def _whois_current(st: dict):
    """Indice de la photo en cours (ni trouvée, ni à court d'essais), ou None si les 5 sont jouées."""
    for i, r in enumerate(st.get("rounds") or []):
        if not r["found"] and len(r["tries"]) < WHOIS_TRIES:
            return i
    return None


def _whois_view(db: Session, st: dict, out: dict) -> None:
    people = {p.id: p for p in db.query(Player).filter(Player.id.in_(st.get("people") or [])).all()} if db is not None else {}
    done = []
    cur = _whois_current(st)
    for i, r in enumerate(st.get("rounds") or []):
        if i == cur:
            break
        p = people.get(st["people"][i])
        done.append({"name": p.name if p else "?", "photo_url": whois_photo(p) or None, "found": r["found"], "tries": r["tries"], "credits": r.get("credits", 0)})
    out["photos"] = done; out["tries_max"] = WHOIS_TRIES; out["credits_by_try"] = list(WHOIS_CREDITS)
    out["credits_won"] = sum(r.get("credits", 0) for r in st.get("rounds") or [])
    if cur is not None and not out["finished"]:
        p = people.get(st["people"][cur]); r = st["rounds"][cur]
        out["photo"] = {"index": cur, "tries": r["tries"], "tries_left": WHOIS_TRIES - len(r["tries"]), "level": len(r["tries"]),
                        "img": _hide(whois_photo(p)) if p else "", "credits_now": WHOIS_CREDITS[min(len(r["tries"]), WHOIS_TRIES - 1)]}
        out["names"] = whois_names(db)


def _view(day: str, run, db: Session = None) -> dict:
    kind = run.kind if run else (day_kind(db, day) if db is not None else kind_for(day)); st = json.loads(run.state) if run else {"answers": [], "shots": []}
    out = {"day": day, "kind": kind, "title": TITLES.get(kind, "Mini-jeu"), "rounds": ROUNDS, "started": run is not None, "finished": bool(run and run.finished),
           "score": run.score if run else 0, "pass_points": min(ROUNDS * POINTS_EACH, (run.score if run else 0) * POINTS_EACH) if run and run.finished else 0, "points_each": POINTS_EACH}
    if kind == "whois":
        if run is None:
            st = _new_state(db, kind, day) if db is not None else st
        _whois_view(db, st, out); out["max_credits"] = WHOIS_CREDITS[0] * ROUNDS
    elif kind == "quiz":
        qs = questions_for(day); n = len(st["answers"]); out["answers"] = [{"correct": a["correct"], "choice": a["choice"], "answer": qs[i]["answer"], "why": qs[i]["why"]} for i, a in enumerate(st["answers"])]
        if not out["finished"] and n < ROUNDS:
            out["question"] = {"index": n, "text": qs[n]["q"], "choices": qs[n]["choices"], "difficulty": qs[n]["difficulty"]}
    else:
        out["shots"] = st["shots"]
        if not out["finished"]:
            out["remaining"] = ROUNDS - len(st["shots"])
    return out


def _finish(db: Session, user: User, run) -> None:
    run.finished = 1
    battlepass.add_points(db, user, "minigame", run.score * POINTS_EACH, cap=ROUNDS * POINTS_EACH)
    db.commit()
    missions.safe_record(db, user, "minigame")


@router.get("/minigame")
def get_minigame(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    day, run = _run(db, user)
    return _view(day, run, db)


class AnswerRequest(BaseModel):
    choice: int = Field(ge=0, le=2)


class ShootRequest(BaseModel):
    zone: int = Field(ge=0, le=5)


@router.post("/minigame/answer")
def answer(payload: AnswerRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    day, run = _run(db, user, create=True)
    if run.kind != "quiz":
        raise HTTPException(status_code=400, detail="Le mini-jeu du jour n'est pas le quiz")
    if run.finished:
        raise HTTPException(status_code=400, detail="Tu as déjà terminé le mini-jeu du jour : reviens demain !")
    st = json.loads(run.state); qs = questions_for(day); i = len(st["answers"]); good = payload.choice == qs[i]["answer"]
    st["answers"].append({"choice": payload.choice, "correct": good}); run.state = json.dumps(st); run.score += 1 if good else 0
    if len(st["answers"]) >= ROUNDS:
        _finish(db, user, run)
    else:
        db.commit()
    return {"correct": good, "answer": qs[i]["answer"], "why": qs[i]["why"], **_view(day, run, db)}


@router.post("/minigame/shoot")
def shoot(payload: ShootRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    day, run = _run(db, user, create=True)
    if run.kind != "penalty":
        raise HTTPException(status_code=400, detail="Le mini-jeu du jour n'est pas la séance de tirs au but")
    if run.finished:
        raise HTTPException(status_code=400, detail="Tu as déjà terminé le mini-jeu du jour : reviens demain !")
    st = json.loads(run.state); prev = st["shots"][-1]["zone"] if st["shots"] else None
    keeper = prev if (prev is not None and RNG.random() < KEEPER_REPEAT) else RNG.randrange(6)       # le gardien devine un peu : il a tendance à replonger là où tu as tiré
    missed = RNG.random() < (MISS_TOP if payload.zone < 3 else MISS_BOTTOM)                           # tir hors cadre ou sur le poteau
    finger = (not missed) and keeper != payload.zone and adjacent(keeper, payload.zone) and RNG.random() < FINGER_SAVE
    goal = (not missed) and keeper != payload.zone and not finger
    st["shots"].append({"zone": payload.zone, "keeper": keeper, "goal": goal, "missed": missed, "finger": finger}); run.state = json.dumps(st); run.score += 1 if goal else 0
    if len(st["shots"]) >= ROUNDS:
        _finish(db, user, run)
    else:
        db.commit()
    return {"goal": goal, "missed": missed, "finger": finger, "keeper": keeper, "zone_name": ZONES[payload.zone], "keeper_name": ZONES[keeper], **_view(day, run, db)}


class GuessRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)


@router.post("/minigame/guess")
def guess(payload: GuessRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Qui est-ce ? : un essai sur la photo en cours. Un nom qui n'est pas dans la liste ne coûte pas d'essai (400)."""
    day, run = _run(db, user, create=True)
    if run.kind != "whois":
        raise HTTPException(status_code=400, detail="Le mini-jeu du jour n'est pas « Qui est-ce ? »")
    if run.finished:
        raise HTTPException(status_code=400, detail="Tu as déjà terminé le mini-jeu du jour : reviens demain !")
    st = json.loads(run.state); i = _whois_current(st)
    names = {n.lower(): n for n in whois_names(db)}; name = names.get(payload.name.strip().lower())
    if name is None:
        raise HTTPException(status_code=400, detail="Choisis un nom dans la liste des joueurs")
    r = st["rounds"][i]
    if name in r["tries"]:
        raise HTTPException(status_code=400, detail="Tu as déjà essayé ce nom pour cette photo")
    p = db.get(Player, st["people"][i]); good = p is not None and p.name.lower() == name.lower()
    credits = 0
    if good:
        credits = WHOIS_CREDITS[min(len(r["tries"]), WHOIS_TRIES - 1)]; r["found"] = True; r["credits"] = credits; run.score += 1
        credit_log.add(user, credits, "Qui est-ce ?", "%s trouvé au %s essai" % (p.name, "1er" if not r["tries"] else "%de" % (len(r["tries"]) + 1)))
    r["tries"].append(name); run.state = json.dumps(st)
    over = good or len(r["tries"]) >= WHOIS_TRIES
    if _whois_current(st) is None:
        _finish(db, user, run)
    else:
        db.commit()
    return {"correct": good, "round_over": over, "answer": (p.name if p else "?") if over else None, "photo_url": (whois_photo(p) or None) if over else None,
            "credits": credits, **_view(day, run, db)}


class SetGameRequest(BaseModel):
    pseudo: str
    kind: str = Field(pattern="^(penalty|quiz|whois)$")


@router.post("/admin/minigame-set", dependencies=[Depends(require_admin)])
def admin_set_game(payload: SetGameRequest, db: Session = Depends(get_db)):
    """Pour TESTER : donne à un joueur le mini-jeu de ton choix (tirs au but ou quiz) pour aujourd'hui, à zéro, même s'il a déjà joué. Les points de Pass du jour restent plafonnés."""
    user = db.query(User).filter_by(pseudo=payload.pseudo).first()
    if user is None:
        raise HTTPException(status_code=404, detail="Utilisateur introuvable")
    day = _today()
    if payload.kind == "whois" and not whois_pick(db, day):
        raise HTTPException(status_code=400, detail="Pas assez de vrais joueurs avec une photo (%d au moins) pour « Qui est-ce ? »" % WHOIS_MIN_PEOPLE)
    db.query(MinigameRun).filter_by(user_id=user.id, day=day).delete()
    db.add(MinigameRun(user_id=user.id, day=day, kind=payload.kind, state=json.dumps(_new_state(db, payload.kind, day)))); db.commit()
    return {"status": "ok", "pseudo": user.pseudo, "kind": payload.kind, "day": day}


@router.get("/admin/whois", dependencies=[Depends(require_admin)])
def admin_whois(db: Session = Depends(get_db)):
    """Qui est-ce ? : les joueurs qui peuvent sortir (vrais joueurs avec une photo), le jeu des prochains jours et les 5 photos du jour."""
    day = _today(); people = whois_people(db, day); by_id = {p.id: p for p in people}
    nxt = [{"day": d, "kind": day_kind(db, d)} for d in ((date.fromisoformat(day).toordinal() + k) for k in range(6)) for d in [date.fromordinal(d).isoformat()]]
    return {"day": day, "kind": day_kind(db, day), "eligible": len(people), "min_people": WHOIS_MIN_PEOPLE,
            "people": [{"name": p.name, "photo_url": whois_photo(p)} for p in people],
            "today": [by_id[i].name for i in whois_pick(db, day) if i in by_id], "next_days": nxt}


def on_user_deleted(db: Session, user_id: str) -> None:
    db.query(MinigameRun).filter_by(user_id=user_id).delete()
