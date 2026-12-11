"""
Profil public, succès (badges) et vitrine.

- SUCCÈS : des séries de niveaux (Bronze, Argent, Or, Diamant, Légende). Chaque niveau atteint est gagné UNE SEULE FOIS, pour
  toujours (même si on revend des cartes ensuite), et rapporte quelques crédits. Les succès sont vérifiés automatiquement :
  rien à déclencher à la main. Les compteurs (packs ouverts, doublons vendus…) sont tenus ici ; les autres valeurs (collection,
  matchs 1v1…) sont calculées à partir du jeu lui-même, donc elles comptent aussi ce qui s'est passé avant l'arrivée des succès.
- VITRINE : jusqu'à 3 cartes choisies par le joueur, montrées sur son profil. À défaut, ses 3 cartes les plus rares.
- PROFIL PUBLIC : ce que n'importe qui peut voir d'un joueur (collection en pourcentage, matchs 1v1, succès, vitrine).

Tout est réglable en haut du fichier (LADDERS, LEVEL_REWARD).
"""
import json
from datetime import datetime
from typing import List

from pydantic import BaseModel
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text, and_, func, or_
from sqlalchemy.orm import joinedload

from . import credit_log
from .database import Base
from .models import Card, Duel, OwnedCard, Tier, User
from . import game_logic

# ------------------------------------------------------------------ réglages
LEVEL_NAMES = {
    2: ["Or", "Légende"],
    3: ["Bronze", "Argent", "Or"],
    4: ["Bronze", "Argent", "Or", "Diamant"],
    5: ["Bronze", "Argent", "Or", "Diamant", "Légende"],
}
LEVEL_REWARD = {"Bronze": 5, "Argent": 10, "Or": 20, "Diamant": 35, "Légende": 60, "Mythique": 100}     # crédits offerts à l'obtention du niveau (novembre 2026, avant 3 / 5 / 10 / 25 / 50)
# « Mythique » (11/12/2026, branche stats-art-succes-neige, demandé par Théo) : un niveau AU-DELÀ du dernier, ajouté aux succès que beaucoup
# avaient finis (6e niveau des succès à 5 niveaux, 3e des succès à 2 niveaux, voir « names »). Les noms des niveaux déjà gagnés ne changent jamais.

# Une ligne par succès : identifiant, titre, icône, explication, mesure, unité, objectifs de chaque niveau.
# « master_at » : le niveau qui donne le titre « maître » (cosmetics.MASTER_TITLES) quand un succès a reçu un niveau de plus après coup
# (novembre 2026) : le titre reste à l'ancien dernier niveau, personne ne perd un titre déjà équipé. Sans « master_at » : le dernier niveau.
# Ne jamais retirer un niveau ni changer l'ordre : les niveaux gagnés sont enregistrés par numéro (user_badges).
# Décembre 2026 (branche stats-art-succes-neige) : paliers AJOUTÉS À LA FIN de succès déjà très complétés (jamais de rééquilibrage) ;
# « names » : noms des niveaux d'un succès qui ne suivent pas LEVEL_NAMES (un succès à 2 niveaux Or / Légende garde ses noms et reçoit
# « Mythique ») ; « base_at » : le niveau du titre de base quand il ne suit pas la règle (cosmetics._title_catalog), pour ne retirer aucun titre.
LADDERS = [
    {"id": "collection", "title": "Collectionneur", "icon": "📚", "metric": "collection", "unit": "% de la collection", "desc": "Possède une part de toutes les cartes du jeu.", "goals": [10, 25, 50, 75, 100]},
    {"id": "packs", "title": "Ouvreur de packs", "icon": "📦", "metric": "packs", "unit": "packs ouverts", "desc": "Ouvre des packs.", "goals": [10, 50, 150, 500, 1500, 3000], "master_at": 4},
    {"id": "secretes", "title": "Chasseur de secrètes", "icon": "🔮", "metric": "secretes", "unit": "cartes secrètes", "desc": "Débloque des cartes secrètes.", "goals": [1, 5, 10, 20, 30], "master_at": 4},
    {"id": "epiques", "title": "Amateur d'épiques", "icon": "💜", "metric": "epiques", "unit": "cartes épiques", "desc": "Possède des cartes épiques différentes.", "goals": [1, 5, 10, 15], "master_at": 3},
    {"id": "legendaires", "title": "Légendes", "icon": "👑", "metric": "legendaires", "unit": "cartes légendaires", "desc": "Possède des cartes légendaires différentes.", "goals": [1, 3, 6], "names": ["Or", "Légende", "Mythique"], "base_at": 1, "master_at": 2},
    {"id": "editions", "title": "Éditions limitées", "icon": "🎃", "metric": "editions", "unit": "cartes d'édition", "desc": "Possède des cartes d'éditions limitées (Halloween, Noël…).", "goals": [1, 5, 15], "names": ["Or", "Légende", "Mythique"], "base_at": 1, "master_at": 2},
    {"id": "series", "title": "Séries complètes", "icon": "🧩", "metric": "series", "unit": "raretés complètes", "desc": "Possède TOUTES les cartes d'une rareté.", "goals": [1, 3, 5, 7], "master_at": 3},
    {"id": "variete", "title": "Éventail de raretés", "icon": "🌈", "metric": "variete", "unit": "raretés possédées", "desc": "Possède au moins une carte de plusieurs raretés différentes.", "goals": [3, 5, 7, 9, 11], "master_at": 3},
    {"id": "matchs", "title": "Joueur 1v1", "icon": "⚽", "metric": "duel_played", "unit": "matchs 1v1 joués", "desc": "Joue des matchs 1v1.", "goals": [1, 10, 50, 150, 500, 1000], "master_at": 4},
    {"id": "victoires", "title": "Vainqueur", "icon": "🏆", "metric": "duel_won", "unit": "victoires en 1v1", "desc": "Gagne des matchs 1v1.", "goals": [1, 10, 30, 100, 300, 600], "master_at": 4},
    {"id": "serie", "title": "Assidu", "icon": "🔥", "metric": "best_streak", "unit": "jours d'affilée", "desc": "Récupère ta récompense de connexion plusieurs jours de suite.", "goals": [3, 7, 14, 30, 60], "master_at": 4},
    {"id": "missions", "title": "Missionnaire", "icon": "🎯", "metric": "bonus_days", "unit": "journées complètes", "desc": "Termine et récupère les 3 missions du jour (bonus).", "goals": [1, 7, 30]},
    {"id": "marche", "title": "Commerçant", "icon": "🛒", "metric": "market", "unit": "opérations au marché", "desc": "Achète ou mets en vente des cartes au marché.", "goals": [1, 10, 30, 75, 150], "master_at": 3},
    {"id": "doublons", "title": "Recycleur", "icon": "♻️", "metric": "sell_dupes", "unit": "doublons vendus", "desc": "Revends des doublons.", "goals": [10, 50, 200, 1000, 3000], "master_at": 3},
    # --- novembre 2026 : de quoi jouer à court, moyen et long terme ---
    {"id": "evolution", "title": "Évolution", "icon": "⬆️", "metric": "level_sum", "unit": "niveaux sur tes cartes", "desc": "Fais évoluer tes cartes (total des niveaux de tes cartes évoluées).", "goals": [1, 10, 30, 75, 150]},
    {"id": "niveau_max", "title": "Au sommet", "icon": "🌟", "metric": "max_level_cards", "unit": "cartes au niveau 5", "desc": "Monte des cartes au niveau maximal (5).", "goals": [1, 5, 20, 50]},
    {"id": "pronos", "title": "Pronostiqueur", "icon": "📊", "metric": "pronos", "unit": "pronostics", "desc": "Pronostique le score des vrais matchs du club.", "goals": [1, 3, 5, 10], "master_at": 3},
    {"id": "scores_exacts", "title": "Devin", "icon": "🧿", "metric": "exact", "unit": "scores exacts", "desc": "Trouve le score exact d'un vrai match du club.", "goals": [1, 2, 3]},
    {"id": "minijeu", "title": "Mini-jeu", "icon": "🎮", "metric": "minigame_days", "unit": "jours de mini-jeu", "desc": "Joue au mini-jeu du jour (quiz ou tirs au but).", "goals": [1, 10, 50, 150]},
    {"id": "electeur", "title": "Électeur", "icon": "🗳️", "metric": "motm_votes", "unit": "votes", "desc": "Vote pour l'homme du match après un match officiel.", "goals": [1, 3, 5]},
    {"id": "club", "title": "Tombeur du club", "icon": "🏟️", "metric": "club_wins", "unit": "victoires contre le club", "desc": "Bats l'équipe du club (défi du club, tous niveaux).", "goals": [5, 25, 100, 300]},
    {"id": "club_difficile", "title": "Club Difficile", "icon": "🔴", "metric": "club_hard", "unit": "victoires en Difficile", "desc": "Bats l'équipe du club au niveau Difficile.", "goals": [1, 10, 30, 75, 150], "master_at": 3},
    {"id": "encheres", "title": "Enchérisseur", "icon": "🔨", "metric": "auctions_won", "unit": "enchères gagnées", "desc": "Remporte des enchères (joueurs ou club).", "goals": [1, 5, 20]},
    {"id": "echanges", "title": "Échangeur", "icon": "🤝", "metric": "swaps", "unit": "échanges", "desc": "Échange des cartes avec d'autres joueurs.", "goals": [1, 10, 30]},
    {"id": "tournoi", "title": "Tournoi", "icon": "🎖️", "metric": "tourney_wins", "unit": "matchs de tournoi gagnés", "desc": "Gagne des matchs au tournoi du mois.", "goals": [1, 5, 15, 30]},
    {"id": "stars", "title": "Stars", "icon": "⭐", "metric": "speciales", "unit": "cartes spéciales", "desc": "Possède des cartes spéciales différentes (les stars du 1v1).", "goals": [1, 5, 15, 25], "master_at": 3},
    {"id": "completion", "title": "Complétion du jeu", "icon": "💯", "metric": "game_completion", "unit": "% du jeu", "desc": "Toutes les cartes, et celles qui évoluent au niveau 5.", "goals": [10, 25, 50, 75, 100]},
    {"id": "pass", "title": "Pass terminés", "icon": "🎫", "metric": "pass_completed", "unit": "Pass terminés", "desc": "Atteins le niveau 30 du Pass de saison.", "goals": [1, 3, 5]},
    {"id": "podiums", "title": "Podiums de saison", "icon": "🥇", "metric": "podiums", "unit": "podiums", "desc": "Finis dans les 3 premiers d'une saison 1v1.", "goals": [1, 3, 5]},
    {"id": "numerotees", "title": "Pièces uniques", "icon": "🔢", "metric": "numbered", "unit": "cartes numérotées", "desc": "Possède des cartes numérotées à tirage limité (Édition Noire…).", "goals": [1, 3, 10, 20], "master_at": 3},
    # --- décembre 2026 : le Loup (module loup, branche loup-buzz) ---
    {"id": "meute", "title": "Meute", "icon": "🐺", "metric": "loup_matches", "unit": "matchs avec un Loup", "desc": "Joue des matchs avec un Loup (1v1, défi du club, tournoi).", "goals": [10, 50, 150, 400, 1000], "master_at": 4},
    {"id": "hurleur", "title": "Hurleur", "icon": "🌕", "metric": "loup_howls", "unit": "hurlements", "desc": "Fais hurler ton Loup après un match (plus souvent les nuits de pleine lune).", "goals": [1, 5, 15]},
    # --- 11/12/2026 (branche stats-art-succes-neige, demandé par Théo) : 8 nouveaux succès, qui comptent le passé ---
    {"id": "art", "title": "Galeriste", "icon": "🎨", "metric": "art_cards", "unit": "cartes Art", "desc": "Possède des cartes Art différentes (les pièces de ton puzzle Art).", "goals": [1, 5, 10, 20]},
    {"id": "gratteur", "title": "Gratteur", "icon": "🎟️", "metric": "scratched", "unit": "tickets grattés", "desc": "Gratte les tickets gagnés après tes matchs 1v1.", "goals": [5, 25, 100, 250]},
    {"id": "avent", "title": "Calendrier de l'avent", "icon": "🎄", "metric": "advent_days", "unit": "cases ouvertes", "desc": "Ouvre les cases du calendrier de l'avent.", "goals": [5, 12, 25]},
    {"id": "pieces", "title": "Chasseur de pièces", "icon": "🪙", "metric": "coins_found", "unit": "pièces trouvées", "desc": "Trouve la pièce cachée du jour avant tout le monde.", "goals": [1, 3, 10]},
    {"id": "drafteur", "title": "Drafteur", "icon": "🎲", "metric": "draft_played", "unit": "parties de draft", "desc": "Joue des parties de draft.", "goals": [1, 10, 30, 75]},
    {"id": "bavard", "title": "Bavard", "icon": "💬", "metric": "chat_messages", "unit": "messages", "desc": "Écris des messages dans le chat.", "goals": [5, 25, 100]},
    {"id": "parrain", "title": "Parrain", "icon": "🤝", "metric": "referrals", "unit": "filleuls", "desc": "Fais venir des amis avec ton code de parrainage.", "goals": [1, 3]},
    {"id": "grimpeur", "title": "Grimpeur", "icon": "🧗", "metric": "divisions_up", "unit": "divisions gagnées", "desc": "Monte de division en 1v1, à partir de l'Or (chaque division compte une fois par saison).", "goals": [1, 5, 15, 30]},
]
SHOWCASE_MAX = 3
# Pour la vitrine automatique : les raretés de la plus précieuse à la plus commune.
TIER_VALUE_ORDER = ["numerotee", "art", "saison", "legendaire", "secrete", "speciale", "epique", "ed12", "ed11", "ed10", "ed9", "ed8", "ed7", "ed6", "ed5", "ed4", "ed3", "ed2", "ed1", "halloween", "noel", "gold", "rare", "communaute", "commune"]


# ------------------------------------------------------------------ base de données
class UserCounter(Base):
    """Compteurs à vie d'un joueur (packs ouverts, doublons vendus, meilleure série…)."""
    __tablename__ = "user_counters"
    user_id = Column(String, ForeignKey("users.id"), primary_key=True)
    key = Column(String, primary_key=True)
    value = Column(Integer, nullable=False, default=0)


class UserBadge(Base):
    """Un niveau de succès obtenu. `seen` passe à vrai quand le joueur a vu l'annonce."""
    __tablename__ = "user_badges"
    user_id = Column(String, ForeignKey("users.id"), primary_key=True)
    badge_id = Column(String, primary_key=True)
    level = Column(Integer, primary_key=True)
    earned_at = Column(DateTime, default=datetime.utcnow)
    seen = Column(Boolean, nullable=False, default=False)


class UserProfile(Base):
    """La vitrine d'un joueur : jusqu'à 3 cartes choisies, en JSON."""
    __tablename__ = "user_profiles"
    user_id = Column(String, ForeignKey("users.id"), primary_key=True)
    showcase = Column(Text, nullable=False, default="[]")


class ShowcaseRequest(BaseModel):
    card_ids: List[str]


# ------------------------------------------------------------------ compteurs
def bump(db, user, key: str, n: int = 1, maximum: bool = False) -> None:
    """Ajoute n à un compteur (ou, avec maximum=True, garde la plus grande valeur). Ne fait jamais échouer l'appelant."""
    try:
        with db.begin_nested():
            row = db.query(UserCounter).filter_by(user_id=user.id, key=key).first()
            if row is None:
                db.add(UserCounter(user_id=user.id, key=key, value=max(0, int(n))))
            else:
                row.value = max(row.value, int(n)) if maximum else row.value + int(n)
    except Exception:
        pass


def _counter(db, user_id: str, key: str) -> int:
    row = db.query(UserCounter).filter_by(user_id=user_id, key=key).first()
    return int(row.value) if row else 0


# ------------------------------------------------------------------ mesures
def _tier_counts(db, user_id: str):
    """(cartes possédées par rareté, cartes existantes par rareté). Les cartes « Saison » (récompense du podium) et les exemplaires numérotés ne comptent pas :
    elles ne peuvent pas se collectionner, donc elles n'entrent ni dans le pourcentage ni dans les séries complètes."""
    hidden = {t.value for t in game_logic.hidden_collection_tiers(db)}      # (trophées, numérotées, cartes communauté en essai)
    total = {t.value: n for t, n in db.query(Card.tier, func.count(Card.id)).group_by(Card.tier).all() if t.value not in hidden}
    owned = {t.value: n for t, n in db.query(Card.tier, func.count(Card.id))
             .join(OwnedCard, OwnedCard.card_id == Card.id)
             .filter(OwnedCard.user_id == user_id, OwnedCard.quantity > 0).group_by(Card.tier).all() if t.value not in hidden}
    return owned, total


def duel_stats(db, user_id: str) -> dict:
    mine = or_(Duel.challenger_id == user_id, Duel.defender_id == user_id)
    played = db.query(Duel).filter(mine).count()
    won = db.query(Duel).filter(or_(and_(Duel.challenger_id == user_id, Duel.score_challenger > Duel.score_defender),
                                    and_(Duel.defender_id == user_id, Duel.score_defender > Duel.score_challenger))).count()
    lost = db.query(Duel).filter(or_(and_(Duel.challenger_id == user_id, Duel.score_challenger < Duel.score_defender),
                                     and_(Duel.defender_id == user_id, Duel.score_defender < Duel.score_challenger))).count()
    return {"played": played, "won": won, "drawn": played - won - lost, "lost": lost,
            "win_rate": round(100 * won / played) if played else None}


def metrics(db, user) -> dict:
    owned, total = _tier_counts(db, user.id)
    total_cards = sum(total.values())
    owned_cards = sum(owned.values())
    duels = duel_stats(db, user.id)
    return {
        "collection": round(100 * owned_cards / total_cards, 1) if total_cards else 0.0,
        "packs": _counter(db, user.id, "open_packs"),
        "secretes": owned.get("secrete", 0),
        "epiques": owned.get("epique", 0),
        "legendaires": owned.get("legendaire", 0),
        "editions": sum(owned.get(k, 0) for k in game_logic.EDITION_TIERS),
        "series": sum(1 for t, n in total.items() if n > 0 and owned.get(t, 0) >= n),
        "variete": sum(1 for n in owned.values() if n > 0),
        "duel_played": duels["played"], "duel_won": duels["won"],
        "best_streak": _counter(db, user.id, "best_streak"),
        "bonus_days": _counter(db, user.id, "bonus_days"),
        "market": _counter(db, user.id, "market_buy") + _counter(db, user.id, "market_list"),
        "sell_dupes": _counter(db, user.id, "sell_dupes"),
        "loup_matches": _counter(db, user.id, "loup_matches"),
        "loup_howls": _counter(db, user.id, "loup_howls"),
        **_more_metrics(db, user, owned),
    }


def _more_metrics(db, user, owned) -> dict:
    """Mesures des succès de novembre 2026, calculées à partir du jeu (elles comptent ce qui a été fait avant leur arrivée).
    Chaque mesure est protégée : une table absente ou une erreur donne 0, jamais une page qui plante."""
    from . import card_levels, prono, minigame, motm, club, swaps, offers, club_auctions, tournament, battlepass, seasons
    def safe(f):
        try:
            with db.begin_nested():
                return f() or 0
        except Exception:
            return 0
    CL = card_levels.CardLevel
    return {
        "level_sum": safe(lambda: db.query(func.sum(CL.level)).filter(CL.user_id == user.id).scalar()),
        "max_level_cards": safe(lambda: db.query(CL).filter(CL.user_id == user.id, CL.level >= card_levels.MAX_LEVEL).count()),
        "pronos": safe(lambda: db.query(prono.PronoBet).filter(prono.PronoBet.user_id == user.id).count()),
        "exact": safe(lambda: db.query(prono.PronoBet).filter(prono.PronoBet.user_id == user.id, prono.PronoBet.exact == 1).count()),
        "minigame_days": safe(lambda: db.query(minigame.MinigameRun).filter(minigame.MinigameRun.user_id == user.id).count()),
        "motm_votes": safe(lambda: db.query(motm.MotmBallot).filter(motm.MotmBallot.user_id == user.id).count()),
        "club_wins": safe(lambda: db.query(club.ClubMatch).filter(club.ClubMatch.user_id == user.id, club.ClubMatch.result == "victoire", club.ClubMatch.counted == True).count()),      # noqa: E712
        "club_hard": safe(lambda: db.query(club.ClubMatch).filter(club.ClubMatch.user_id == user.id, club.ClubMatch.result == "victoire", club.ClubMatch.level == "difficile", club.ClubMatch.counted == True).count()),      # noqa: E712
        "auctions_won": safe(lambda: db.query(offers.Trade).filter(offers.Trade.buyer_id == user.id, offers.Trade.kind == "enchère").count()
                             + db.query(club_auctions.ClubAuctionLot).filter(club_auctions.ClubAuctionLot.winner_id == user.id, club_auctions.ClubAuctionLot.status == "won").count()),
        "swaps": safe(lambda: db.query(swaps.CardSwap).filter(swaps.CardSwap.status == "accepted", or_(swaps.CardSwap.proposer_id == user.id, swaps.CardSwap.target_id == user.id)).count()),
        "tourney_wins": safe(lambda: db.query(tournament.TournamentMatch).filter(tournament.TournamentMatch.winner_id == user.id, tournament.TournamentMatch.via == "play").count()),
        "speciales": owned.get("speciale", 0),
        "game_completion": safe(lambda: card_levels.game_completion(db, [user.id]).get(user.id, 0.0)),
        "pass_completed": safe(lambda: db.query(battlepass.PassProgress).filter(battlepass.PassProgress.user_id == user.id, battlepass.PassProgress.completed == 1).count()),
        "podiums": safe(lambda: db.query(seasons.SeasonResult).filter(seasons.SeasonResult.user_id == user.id).count()),
        "numbered": safe(lambda: db.query(OwnedCard).join(Card, Card.id == OwnedCard.card_id).filter(OwnedCard.user_id == user.id, OwnedCard.quantity > 0, Card.tier == Tier.numerotee).count()),
        **_december_metrics(db, user, safe),
    }


def _december_metrics(db, user, safe) -> dict:
    """Mesures des succès du 11/12/2026 (Galeriste, Gratteur, Calendrier de l'avent, Chasseur de pièces, Drafteur, Bavard, Parrain,
    Grimpeur), lues dans les tables des modules : elles comptent ce qui a été fait avant."""
    from . import art_cards, scratch, advent, hidden_coin, draft, referral, divisions
    return {
        "art_cards": safe(lambda: art_cards.owned_counts(db, [user.id])[0].get(user.id, 0) if art_cards.allowed(db, user) else 0),
        "scratched": safe(lambda: db.query(scratch.ScratchTicket).filter(scratch.ScratchTicket.user_id == user.id, scratch.ScratchTicket.scratched_at.isnot(None)).count()),
        "advent_days": safe(lambda: db.query(advent.AdventClaim).filter(advent.AdventClaim.user_id == user.id).count()),
        "coins_found": safe(lambda: db.query(hidden_coin.HiddenCoin).filter(hidden_coin.HiddenCoin.found_by == user.id).count()),
        "draft_played": safe(lambda: db.query(func.sum(draft.DraftRating.played)).filter(draft.DraftRating.user_id == user.id).scalar()),
        "chat_messages": _counter(db, user.id, "chat_messages"),
        "referrals": safe(lambda: db.query(referral.Referral).filter(referral.Referral.referrer_id == user.id).count()),
        "divisions_up": safe(lambda: db.query(divisions.DivisionReached).filter(divisions.DivisionReached.user_id == user.id, divisions.DivisionReached.division.in_(divisions.IDS[divisions.RANK["or"]:])).count()),
    }


def total_levels() -> int:
    """Le nombre de niveaux de succès qui existent (affiché « x / 47 » dans le classement)."""
    return sum(len(l["goals"]) for l in LADDERS)


def level_names(ladder: dict) -> list:
    """Les noms des niveaux d'un succès : « names » s'il en a, sinon LEVEL_NAMES, et « Mythique » au-delà du 5e niveau."""
    if ladder.get("names"):
        return list(ladder["names"])
    n = len(ladder["goals"])
    return LEVEL_NAMES[n] if n in LEVEL_NAMES else LEVEL_NAMES[5] + ["Mythique"] * (n - 5)


def _levels(ladder: dict) -> list:
    names = level_names(ladder)
    return [{"n": i + 1, "name": names[i], "goal": g, "reward": LEVEL_REWARD[names[i]]} for i, g in enumerate(ladder["goals"])]


# ------------------------------------------------------------------ attribution des succès
def check(db, user) -> list:
    """Donne les niveaux de succès atteints et pas encore gagnés (avec leurs crédits). Renvoie les nouveaux niveaux."""
    m = metrics(db, user)
    have = {(b.badge_id, b.level) for b in db.query(UserBadge).filter_by(user_id=user.id).all()}
    new, big = [], None
    for ladder in LADDERS:
        value = m[ladder["metric"]]
        for lv in _levels(ladder):
            if value >= lv["goal"] and (ladder["id"], lv["n"]) not in have:
                db.add(UserBadge(user_id=user.id, badge_id=ladder["id"], level=lv["n"], earned_at=datetime.utcnow(), seen=False))
                credit_log.add(user, lv["reward"], "Succès", "%s (%s)" % (ladder.get("title"), lv["name"]))
                if lv["name"] in ("Diamant", "Légende"):          # annonce dans le chat : une seule par vérification (voir plus bas)
                    big = (ladder["title"], lv["name"])
                new.append({"id": ladder["id"], "title": ladder["title"], "icon": ladder["icon"], "level": lv["n"], "level_name": lv["name"], "reward": lv["reward"]})
    if big is not None:                          # (plusieurs gros niveaux d'un coup, ex. à l'arrivée de nouveaux succès : un seul message)
        from . import chat
        more = sum(1 for x in new if x["level_name"] in ("Diamant", "Légende")) - 1
        chat.add_event(db, "🏅 %s a obtenu « %s » niveau %s%s !" % (user.pseudo, big[0], big[1], (" (et %d autre%s)" % (more, "s" if more > 1 else "")) if more > 0 else ""), user)
    if new:
        db.commit()
    return new


def safe_unseen(db, user) -> list:
    """Les niveaux gagnés dont l'annonce n'a pas encore été vue (après vérification). Ne fait jamais échouer l'appelant."""
    try:
        check(db, user)
        from . import secret_achievements
        try:
            secret_achievements.check(db, user)                 # succès secrets (en essai), au plus toutes les 2 minutes
        except Exception:
            db.rollback()
        by_id = {l["id"]: l for l in LADDERS}
        out = []
        for b in db.query(UserBadge).filter_by(user_id=user.id, seen=False).order_by(UserBadge.earned_at).all():
            lad = by_id.get(b.badge_id)
            if lad:
                lv = _levels(lad)[b.level - 1]
                out.append({"id": b.badge_id, "title": lad["title"], "icon": lad["icon"], "level": b.level, "level_name": lv["name"], "reward": lv["reward"]})
        return out + secret_achievements.unseen(db, user)
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        return []


def mark_seen(db, user) -> None:
    db.query(UserBadge).filter_by(user_id=user.id, seen=False).update({"seen": True})
    from . import secret_achievements
    secret_achievements.mark_seen(db, user)
    db.commit()


def badges_out(db, user, award: bool = True) -> list:
    """Tous les succès d'un joueur avec leur avancement. (award=False : simple consultation, rien n'est attribué.)"""
    if award:
        check(db, user)
    m = metrics(db, user)
    earned = {(b.badge_id, b.level): b.earned_at for b in db.query(UserBadge).filter_by(user_id=user.id).all()}
    out = []
    for ladder in LADDERS:
        levels = [{**lv, "earned": (ladder["id"], lv["n"]) in earned,
                   "earned_at": earned[(ladder["id"], lv["n"])].date().isoformat() if (ladder["id"], lv["n"]) in earned else None} for lv in _levels(ladder)]
        got = [lv for lv in levels if lv["earned"]]
        nxt = next((lv for lv in levels if not lv["earned"]), None)
        out.append({"id": ladder["id"], "title": ladder["title"], "icon": ladder["icon"], "desc": ladder["desc"], "unit": ladder["unit"],
                    "value": m[ladder["metric"]], "levels": levels, "level": len(got), "level_name": got[-1]["name"] if got else None,
                    "next_goal": nxt["goal"] if nxt else None})
    return out


# ------------------------------------------------------------------ vitrine
def _showcase_ids(db, user) -> list:
    row = db.query(UserProfile).filter_by(user_id=user.id).first()
    try:
        ids = json.loads(row.showcase) if row else []
    except Exception:
        ids = []
    return ids if isinstance(ids, list) else []


def showcase_cards(db, user):
    """(cartes de la vitrine, vitrine_automatique). Les cartes que le joueur ne possède plus en sont retirées."""
    owned = {o.card_id for o in db.query(OwnedCard).filter(OwnedCard.user_id == user.id, OwnedCard.quantity > 0).all()}
    chosen = [i for i in _showcase_ids(db, user) if i in owned][:SHOWCASE_MAX]
    if chosen:
        cards = {c.id: c for c in db.query(Card).filter(Card.id.in_(chosen)).all()}
        return [cards[i] for i in chosen if i in cards], False
    cards = db.query(Card).options(joinedload(Card.player)).filter(Card.id.in_(owned)).all() if owned else []      # (joueurs chargés avec les cartes : une seule requête)
    rank = {t: i for i, t in enumerate(TIER_VALUE_ORDER)}
    cards.sort(key=lambda c: (rank.get(c.tier.value, 99), c.player.name))
    return cards[:SHOWCASE_MAX], True


def set_showcase(db, user, card_ids: list) -> None:
    ids = list(dict.fromkeys(card_ids))             # sans doublons, dans l'ordre choisi
    if len(ids) > SHOWCASE_MAX:
        raise ValueError("Ta vitrine peut contenir %d cartes au maximum" % SHOWCASE_MAX)
    owned = {o.card_id for o in db.query(OwnedCard).filter(OwnedCard.user_id == user.id, OwnedCard.quantity > 0).all()}
    if any(i not in owned for i in ids):
        raise ValueError("Tu ne peux mettre en vitrine que des cartes que tu possèdes")
    row = db.query(UserProfile).filter_by(user_id=user.id).first()
    if row is None:
        row = UserProfile(user_id=user.id)
        db.add(row)
    row.showcase = json.dumps(ids)
    db.commit()


# ------------------------------------------------------------------ profil public
def profile_out(db, user, rank=None) -> dict:
    """Ce que n'importe qui peut voir d'un joueur. Aucun nom de carte que le joueur n'a pas, aucun crédit."""
    owned, total = _tier_counts(db, user.id)
    total_cards = sum(total.values())
    owned_cards = sum(owned.values())
    upcoming = {k for k in game_logic.EDITION_TIERS if game_logic.edition_status(db, k) == "upcoming"}
    tiers = [{"tier": t, "owned": owned.get(t, 0), "total": total[t]} for t in TIER_VALUE_ORDER[::-1] if t in total and (t not in upcoming or owned.get(t, 0) > 0)]
    art = _art_tier(db, user)                           # cartes Art (11/12/2026) : une rareté visible sur le profil, hors du % de collection
    if art:
        at = next((i + 1 for i, x in enumerate(tiers) if x["tier"] == "legendaire"), len(tiers))
        tiers.insert(at, art)
    levels = badges_out(db, user, award=False)         # consulter le profil de quelqu'un ne lui attribue rien
    earned_levels = sum(b["level"] for b in levels)
    all_levels = sum(len(b["levels"]) for b in levels)
    top = [{"id": b["id"], "title": b["title"], "icon": b["icon"], "level": b["level"], "level_name": b["level_name"]} for b in levels if b["level"]]
    duels = duel_stats(db, user.id)
    return {
        "pseudo": user.pseudo, "member_since": user.created_at.date().isoformat() if user.created_at else None,
        "completion_pct": round(100 * owned_cards / total_cards, 1) if total_cards else 0.0, "cards_owned": owned_cards, "cards_total": total_cards,
        "rank": rank, "elo": user.elo, "duels": duels, "tiers": tiers,
        "packs_opened": _counter(db, user.id, "open_packs"), "best_streak": _counter(db, user.id, "best_streak"),
        "badges": {"earned": earned_levels, "total": all_levels, "top": top},
        "secrets": _secrets_count(db, user),            # succès secrets : seulement le nombre trouvé (None sans accès pendant l'essai)
    }


def _art_tier(db, user):
    """{tier: "art", owned, total} une fois les cartes Art ouvertes à tous (None sinon, ou sans carte Art dans le tirage)."""
    try:
        from . import art_cards
        if not art_cards.allowed(db):
            return None
        have, total = art_cards.owned_counts(db, [user.id])
        return {"tier": "art", "owned": have.get(user.id, 0), "total": total, "outside_pct": True} if total else None
    except Exception:
        return None


def _secrets_count(db, user):
    from . import secret_achievements
    try:
        return secret_achievements.summary(db, user, full=False) if secret_achievements.has_access(db, user) else None
    except Exception:
        return None
