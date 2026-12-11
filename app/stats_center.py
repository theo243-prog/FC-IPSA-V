"""
Centre de stats individuel (branche centre-stats, 11/12/2026, demandé par Théo) : bouton « 📈 Statistiques » du profil d'un joueur,
une fenêtre avec des graphes (dessinés par le site en SVG). Tout est calculé à partir des données existantes, sans table à part.

Route `GET /users/{pseudo}/stats-center?scope=season|30d|all` (compte connecté ; inconnu 404 ; période inconnue 400).
- Visible par tous les comptes connectés (comme le profil) : vue d'ensemble et radar, courbe d'Elo, victoires / nuls / défaites par mois,
  divisions des saisons passées, collection (raretés, niveaux, doublons, cartes les plus rares), autres modes (club, tournoi, draft,
  pronostics, votes).
- Seulement pour SOI (`me` vrai, sinon ces clés valent None) : stats 1v1 détaillées (buts par match, formations, tactiques, adversaires,
  cartes, buteurs, passeurs, heures de jeu : décidé avec Théo, « Mes stats 1v1 » reste privé), économie (historique des crédits, au plus
  90 jours car `credit_log` n'en garde pas plus), packs ouverts par jour (lus dans `credit_log`, donc depuis le 22/11/2026), régularité
  (grille des jours actifs), Pass et mini-jeu.
Pas une règle de jeu : pas de Nouveautés. Vérifié par tests/test_centre_stats.py.
"""
import json
from collections import defaultdict
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from .database import get_db
from .models import Duel, User, OwnedCard, Card, Tier
from .security import get_current_user
from . import profiles, divisions, seasons, game_logic, duel_stats

router = APIRouter()
SCOPES = ("season", "30d", "all")
MAX_POINTS = 300          # points de la courbe d'Elo au plus (les plus récents)
GOALS_LAST = 40           # buts pour / contre des N derniers matchs
HEAT_DAYS = 91            # grille de régularité : 13 semaines
RAREST = 6                # cartes les plus rares de la collection


def _paris(dt):
    from .weekly import to_paris
    return to_paris(dt)


def _since(scope: str):
    if scope == "season":
        return seasons.bounds(seasons.current_key())[0]
    if scope == "30d":
        return datetime.utcnow() - timedelta(days=30)
    return None


def _safe(db, f, default=None):
    """Chaque bloc est protégé : une table absente ou une erreur donne une section vide, jamais une page qui plante."""
    try:
        with db.begin_nested():
            return f()
    except Exception:
        return default


# ------------------------------------------------------------------ radar comparé aux autres joueurs
# Branche radar-relatif (11/12/2026, demandé par Théo) : chaque critère n'est plus noté sur un repère fixe mais par rapport aux JOUEURS
# ACTIFS du site (vrais comptes venus dans les REF_DAYS derniers jours) : note = part des autres joueurs actifs que l'on dépasse
# (égalité : la moitié), sur 100 ; une valeur à 0 vaut 0 (n'avoir rien fait ne rapporte rien). Note d'un axe = moyenne de ses critères.
# Les critères datés suivent la période choisie (saison, 30 jours, tout) ; les autres comptent tout l'historique (`dated` faux).
# Calcul de tout le site gardé en mémoire (`_CACHE`, par période) : refait quand quelqu'un ouvre ses statistiques et que le calcul a plus
# de CACHE_SECONDS, et une fois par jour par la tâche de fond (`tick`) ; jamais les chiffres d'un autre joueur, seulement ta place.
REF_DAYS = 30
CACHE_SECONDS = 300
ACTIVE_DAYS_MAX = 90           # (« Jours actifs » sur « Tout » : l'historique des crédits n'en garde pas plus)
MIN_DUELS_FOR_PCT = 10         # % de victoires compté à partir de 10 matchs 1v1 sur la période
_CACHE = {}
AXES = [
    ("competiteur", "Compétiteur", "Les matchs 1v1 : combien tu en joues, combien tu en gagnes, et ton meilleur Elo.",
     [("duels", "Matchs 1v1 joués", "", True), ("win_pct", "Victoires en 1v1 (dès 10 matchs)", " %", True), ("best_elo", "Meilleur Elo", "", True)]),
    ("collectionneur", "Collectionneur", "Ta collection : la part des cartes, la complétion du jeu et tes cartes Art.",
     [("collection", "Cartes différentes", "", False), ("game_pct", "Complétion du jeu", " %", False), ("art", "Cartes Art", "", False)]),
    ("marchand", "Marchand", "Ce que tu fais avec les autres joueurs : marché, échanges, enchères gagnées.",
     [("market", "Ventes et achats au marché", "", True), ("swaps", "Échanges", "", True), ("auctions", "Enchères gagnées", "", True)]),
    ("fidele", "Fidèle", "Ta régularité : les jours où tu es venu jouer, ta plus longue série de connexion et tes Pass terminés.",
     [("active_days", "Jours actifs", " jours", True), ("best_streak", "Meilleure série de connexion", " jours", False), ("pass_done", "Pass terminés", "", False)]),
    ("stratege", "Stratège", "Les matchs où il faut bien composer son équipe : défi du club et tournoi.",
     [("club_wins", "Victoires contre le club", "", True), ("club_hard", "Victoires contre le club Difficile", "", True), ("tourney_wins", "Matchs de tournoi gagnés", "", True)]),
    ("devin", "Devin", "Ton flair : pronostics des vrais matchs, mini-jeux du jour et votes de l'homme du match.",
     [("pronos", "Pronostics", "", True), ("minigame", "Jours de mini-jeu", "", True), ("motm", "Votes homme du match", "", True)]),
]


def _count_by(q) -> dict:
    return {uid: n or 0 for uid, n in q.all()}


def site_values(db: Session, scope: str) -> dict:
    """Les valeurs de chaque critère pour TOUS les vrais comptes, en quelques requêtes groupées : {critère: {utilisateur: valeur}},
    et `ref` = les joueurs actifs (base de comparaison)."""
    from . import card_levels, club, tournament, prono, minigame, motm, offers, swaps, club_auctions, battlepass, credit_log, art_cards
    from .profiles import UserCounter
    since = _since(scope)
    users = [u for (u,) in db.query(User.id).filter(User.is_test == False).all()]      # noqa: E712
    ids = set(users)
    out = defaultdict(dict)
    def put(crit, mapping):
        for uid, v in mapping.items():
            if uid in ids:
                out[crit][uid] = out[crit].get(uid, 0) + (v or 0)
    def dated(q, col):
        return q.filter(col >= since) if since is not None else q
    # matchs 1v1, victoires, meilleur Elo
    played, wins, best = defaultdict(int), defaultdict(int), defaultdict(int)
    for c, d, sc, sd, ec, ed in dated(db.query(Duel.challenger_id, Duel.defender_id, Duel.score_challenger, Duel.score_defender,
                                               Duel.elo_challenger_after, Duel.elo_defender_after), Duel.created_at).all():
        played[c] += 1; played[d] += 1
        wins[c] += sc > sd; wins[d] += sd > sc
        best[c] = max(best[c], ec or 0); best[d] = max(best[d], ed or 0)
    put("duels", played); put("best_elo", best)
    put("win_pct", {u: round(100 * wins[u] / n) for u, n in played.items() if n >= MIN_DUELS_FOR_PCT})
    # collection (même liste de cartes que le % de collection), complétion du jeu, Art
    hidden = game_logic.hidden_collection_tiers(db)
    put("collection", _count_by(db.query(OwnedCard.user_id, func.count(OwnedCard.card_id)).join(Card, Card.id == OwnedCard.card_id)
                                .filter(OwnedCard.quantity > 0, Card.tier.notin_(hidden)).group_by(OwnedCard.user_id)))
    put("game_pct", _safe(db, lambda: card_levels.game_completion(db, users), {}))
    put("art", _safe(db, lambda: art_cards.owned_counts(db, users)[0] if art_cards.allowed(db) else {}, {}))
    # marché (hors enchères), échanges, enchères gagnées (joueurs et club)
    T = offers.Trade
    put("market", _count_by(dated(db.query(T.seller_id, func.count(T.id)), T.created_at).filter(T.kind != "enchère").group_by(T.seller_id)))
    put("market", _count_by(dated(db.query(T.buyer_id, func.count(T.id)), T.created_at).filter(T.kind != "enchère").group_by(T.buyer_id)))
    put("auctions", _count_by(dated(db.query(T.buyer_id, func.count(T.id)), T.created_at).filter(T.kind == "enchère").group_by(T.buyer_id)))
    L = club_auctions.ClubAuctionLot
    put("auctions", _count_by(dated(db.query(L.winner_id, func.count(L.auction_id)), L.settled_at).filter(L.status == "won").group_by(L.winner_id)))
    S = swaps.CardSwap
    for col in (S.proposer_id, S.target_id):
        put("swaps", _count_by(dated(db.query(col, func.count(S.id)), S.resolved_at).filter(S.status == "accepted").group_by(col)))
    # jours actifs (crédits, matchs 1v1, mini-jeu), série de connexion, Pass terminés
    start = since if since is not None else datetime.utcnow() - timedelta(days=ACTIVE_DAYS_MAX)
    days = defaultdict(set)
    for uid, at in db.query(credit_log.CreditLog.user_id, credit_log.CreditLog.at).filter(credit_log.CreditLog.at >= start).all():
        days[uid].add(_paris(at).date().isoformat())
    for c, d, at in db.query(Duel.challenger_id, Duel.defender_id, Duel.created_at).filter(Duel.created_at >= start).all():
        k = _paris(at).date().isoformat(); days[c].add(k); days[d].add(k)
    first = _paris(start).date().isoformat()
    for uid, day in db.query(minigame.MinigameRun.user_id, minigame.MinigameRun.day).filter(minigame.MinigameRun.day >= first).all():
        days[uid].add(day)
    put("active_days", {u: len(s) for u, s in days.items()})
    put("best_streak", _count_by(db.query(UserCounter.user_id, UserCounter.value).filter(UserCounter.key == "best_streak")))
    put("pass_done", _count_by(db.query(battlepass.PassProgress.user_id, func.count()).filter(battlepass.PassProgress.completed == 1).group_by(battlepass.PassProgress.user_id)))
    # défi du club et tournoi
    C = club.ClubMatch
    base = dated(db.query(C.user_id, func.count(C.id)), C.created_at).filter(C.result == "victoire", C.counted == True)      # noqa: E712
    put("club_wins", _count_by(base.group_by(C.user_id)))
    put("club_hard", _count_by(base.filter(C.level == "difficile").group_by(C.user_id)))
    TM = tournament.TournamentMatch
    put("tourney_wins", _count_by(dated(db.query(TM.winner_id, func.count(TM.id)), TM.decided_at).filter(TM.via == "play").group_by(TM.winner_id)))
    # pronostics, mini-jeu, votes
    put("pronos", _count_by(dated(db.query(prono.PronoBet.user_id, func.count(prono.PronoBet.id)), prono.PronoBet.created_at).group_by(prono.PronoBet.user_id)))
    mq = db.query(minigame.MinigameRun.user_id, func.count())
    if since is not None:
        mq = mq.filter(minigame.MinigameRun.day >= _paris(since).date().isoformat())
    put("minigame", _count_by(mq.group_by(minigame.MinigameRun.user_id)))
    put("motm", _count_by(dated(db.query(motm.MotmBallot.user_id, func.count()), motm.MotmBallot.updated_at).group_by(motm.MotmBallot.user_id)))
    # joueurs actifs : venus dans les REF_DAYS derniers jours (sinon, s'il n'y a pas encore de compteur, ceux qui ont une carte)
    today = game_logic.today_paris().toordinal()
    ref = {u for (u,) in db.query(UserCounter.user_id).filter(UserCounter.key == "last_visit_day", UserCounter.value >= today - REF_DAYS).all() if u in ids}
    if not ref:
        ref = {u for u in out["collection"] if out["collection"][u] > 0}
    return {"values": {k: dict(v) for k, v in out.items()}, "ref": ref, "art": bool(out.get("art")) or _safe(db, lambda: art_cards.allowed(db), False)}


def cached_values(db: Session, scope: str, refresh: bool = True) -> dict:
    """Le calcul de tout le site pour une période, gardé en mémoire (refait s'il a plus de CACHE_SECONDS et que refresh est vrai)."""
    hit = _CACHE.get(scope)
    if hit is None or (refresh and (datetime.utcnow() - hit["at"]).total_seconds() > CACHE_SECONDS):
        hit = {"at": datetime.utcnow(), **site_values(db, scope)}
        _CACHE[scope] = hit
    return hit


def tick(db: Session) -> None:
    """Tâche de fond : une fois par jour (heure de Paris, dès 5 h), le calcul des trois périodes est refait."""
    now = _paris(datetime.utcnow())
    if now.hour < 5 or _CACHE.get("_day") == now.date():
        return
    _CACHE["_day"] = now.date()
    for scope in SCOPES:
        _CACHE.pop(scope, None)
        cached_values(db, scope)


def _rank(value, others: list) -> dict:
    """Note d'un critère par rapport aux autres joueurs actifs : part de ceux qu'on dépasse (égalité : la moitié) ; 0 si la valeur est 0."""
    total = len(others) + 1
    above = sum(1 for o in others if o > value)
    if not value or value <= 0:
        return {"score": 0, "rank": None, "total": total}
    if not others:
        return {"score": 100, "rank": 1, "total": total}
    below = sum(1 for o in others if o < value); equal = sum(1 for o in others if o == value)
    return {"score": round(100 * (below + 0.5 * equal) / len(others)), "rank": above + 1, "total": total}


def radar(db: Session, user: User, scope: str = "all") -> dict:
    """Profil de joueur en 6 axes (0 à 100), comparé aux joueurs actifs du site. Renvoie {axes, active, scope}."""
    data = cached_values(db, scope)
    vals, ref = data["values"], data["ref"]
    axes = []
    for aid, label, how, crits in AXES:
        parts = []
        for key, clabel, unit, is_dated in crits:
            if key == "art" and not data.get("art"):
                continue                                   # (cartes Art pas encore ouvertes à tous : ce critère n'existe pas)
            col = vals.get(key, {})
            mine = col.get(user.id, 0)
            others = [col.get(u, 0) for u in ref if u != user.id]
            parts.append({"key": key, "label": clabel, "unit": unit, "dated": is_dated, "value": mine, **_rank(mine, others)})
        axes.append({"id": aid, "label": label, "how": how, "parts": parts,
                     "value": round(sum(p["score"] for p in parts) / len(parts)) if parts else 0})
    return {"axes": axes, "active": len(ref | {user.id}), "scope": scope, "computed_at": data["at"].isoformat() + "Z"}


def _duels(db, user, since):
    q = db.query(Duel).filter(or_(Duel.challenger_id == user.id, Duel.defender_id == user.id))
    if since is not None:
        q = q.filter(Duel.created_at >= since)
    return q.order_by(Duel.created_at, Duel.id).all()


def _side(d, user):
    if d.challenger_id == user.id:
        return d.score_challenger, d.score_defender, d.elo_challenger_before, d.elo_challenger_after
    return d.score_defender, d.score_challenger, d.elo_defender_before, d.elo_defender_after


def duel_public(db, user, since) -> dict:
    duels = _duels(db, user, since)
    points, months = [], {}
    for d in duels:
        mine, theirs, before, after = _side(d, user)
        if not points:
            points.append({"t": d.created_at.isoformat(), "elo": before})
        points.append({"t": d.created_at.isoformat(), "elo": after, "r": duel_stats._result(mine, theirs)})
        key = _paris(d.created_at).strftime("%Y-%m")
        mo = months.setdefault(key, {"month": key, "label": seasons.label_of(key), "wins": 0, "draws": 0, "losses": 0})
        mo[{"V": "wins", "N": "draws", "D": "losses"}[duel_stats._result(mine, theirs)]] += 1
    if len(points) > MAX_POINTS:            # (11/12/2026 : couper aux 300 derniers rendait « Saison », « 30 jours » et « Tout » identiques pour un
        step = (len(points) - 1) / (MAX_POINTS - 1)    # joueur de plus de 300 matchs ; on garde des points répartis sur TOUTE la période, le premier et le dernier compris)
        points = [points[round(i * step)] for i in range(MAX_POINTS)]
    wins = sum(m["wins"] for m in months.values()); draws = sum(m["draws"] for m in months.values()); losses = sum(m["losses"] for m in months.values())
    return {
        "elo_points": points,
        "period": {"played": wins + draws + losses, "won": wins, "drawn": draws, "lost": losses,       # bilan de la PÉRIODE choisie (vue d'ensemble)
                   "win_rate": round(100 * wins / (wins + draws + losses)) if wins + draws + losses else None},
        "divisions": [{"id": i, "name": n, "icon": ic, "from": f} for i, n, ic, f in divisions.DIVISIONS],
        "months": [months[k] for k in sorted(months)],
        "division_history": _safe(db, lambda: divisions.history(db, user.id), []),
    }


def duel_private(db, user, since) -> dict:
    duels = _duels(db, user, since)
    goals, hours = [], [0] * 24
    for d in duels:
        mine, theirs, _, _ = _side(d, user)
        goals.append({"for": mine, "against": theirs, "t": d.created_at.isoformat()})
        hours[_paris(d.created_at).hour] += 1
    base = duel_stats.stats_for(db, user, "all", since=since)
    return {**{k: base[k] for k in ("played", "wins", "draws", "losses", "goals_for", "goals_against", "goal_diff", "win_pct",
                                    "best_streak", "current_streak", "biggest_win", "opponents", "top_cards", "scorers", "assists",
                                    "formations", "tactics")},
            "goals": goals[-GOALS_LAST:], "hours": hours}


def collection(db, user, prof) -> dict:
    from . import card_levels, ownership
    lv = defaultdict(int)
    for row in db.query(card_levels.CardLevel).filter(card_levels.CardLevel.user_id == user.id, card_levels.CardLevel.level > 0).all():
        lv[row.level] += 1
    owned = db.query(OwnedCard, Card).join(Card, Card.id == OwnedCard.card_id).filter(OwnedCard.user_id == user.id, OwnedCard.quantity > 0).all()
    dupes = value = 0
    for o, c in owned:
        if o.quantity > 1 and c.tier != Tier.saison:
            dupes += o.quantity - 1
            value += (o.quantity - 1) * game_logic.DUPLICATE_SELL_VALUE.get(c.tier.value, 0)
    rarest = []
    st = _safe(db, lambda: ownership.stats(db))
    if st and st["total"]:
        rows = [(st["owners"].get(c.id, 1), c) for _, c in owned if c.tier != Tier.saison]
        rows.sort(key=lambda x: (x[0], -game_logic.TIER_ORDER.index(x[1].tier.value) if x[1].tier.value in game_logic.TIER_ORDER else 0, x[1].player.name.lower()))
        rarest = [{"card_id": c.id, "name": c.player.name, "tier": c.tier.value, "owners": n, "total": st["total"],
                   "pct": max(1, int(100 * n / st["total"]))} for n, c in rows[:RAREST]]
    return {"tiers": prof["tiers"], "levels": [{"level": i, "count": lv.get(i, 0)} for i in range(1, card_levels.MAX_LEVEL + 1)],
            "duplicates": dupes, "duplicates_value": value, "rarest": rarest,
            "completion_pct": prof["completion_pct"], "cards_owned": prof["cards_owned"], "cards_total": prof["cards_total"]}


def economy(db, user, since) -> dict:
    from . import credit_log, offers
    q = db.query(credit_log.CreditLog).filter(credit_log.CreditLog.user_id == user.id)
    if since is not None:
        q = q.filter(credit_log.CreditLog.at >= since)
    rows = q.order_by(credit_log.CreditLog.at, credit_log.CreditLog.id).all()
    days, gains_by, spent_by, packs = {}, defaultdict(int), defaultdict(int), {}
    for r in rows:
        day = _paris(r.at).date().isoformat()
        d = days.setdefault(day, {"day": day, "gains": 0, "spent": 0, "balance": None})
        if r.delta >= 0:
            d["gains"] += r.delta; gains_by[r.label] += r.delta
        else:
            d["spent"] += -r.delta; spent_by[r.label] += -r.delta
        if r.balance is not None:
            d["balance"] = r.balance
        if r.label == "Crédits d'un pack":
            p = packs.setdefault(day, {"day": day, "total": 0, "by": defaultdict(int)})
            p["total"] += 1; p["by"][r.detail or "Pack"] += 1
    top = lambda m: [{"label": k, "value": v} for k, v in sorted(m.items(), key=lambda kv: -kv[1])]
    tq = db.query(offers.Trade)
    if since is not None:
        tq = tq.filter(offers.Trade.created_at >= since)
    sold = tq.filter(offers.Trade.seller_id == user.id).all()
    bought = tq.filter(offers.Trade.buyer_id == user.id).all()
    return {
        "credits": user.credits, "days": [days[k] for k in sorted(days)],
        "gains_total": sum(gains_by.values()), "spent_total": sum(spent_by.values()),
        "gains_by": top(gains_by), "spent_by": top(spent_by),
        "market": {"sold": len(sold), "sold_credits": sum(t.price for t in sold), "bought": len(bought), "bought_credits": sum(t.price for t in bought)},
        "packs_days": [{"day": k, "total": v["total"], "by": dict(v["by"])} for k, v in sorted(packs.items())],
        "since": rows[0].at.isoformat() if rows else None,
    }


def activity(db, user) -> dict:
    """Grille de régularité des HEAT_DAYS derniers jours (Paris) : nombre d'actions (mouvements de crédits, matchs 1v1, mini-jeu)."""
    from . import credit_log, minigame
    start = datetime.utcnow() - timedelta(days=HEAT_DAYS + 1)
    count = defaultdict(int)
    for (at,) in db.query(credit_log.CreditLog.at).filter(credit_log.CreditLog.user_id == user.id, credit_log.CreditLog.at >= start).all():
        count[_paris(at).date().isoformat()] += 1
    for d in _duels(db, user, start):
        count[_paris(d.created_at).date().isoformat()] += 1
    for (day,) in db.query(minigame.MinigameRun.day).filter(minigame.MinigameRun.user_id == user.id).all():
        count[day] += 1
    today = _paris(datetime.utcnow()).date()
    cells = [{"day": (today - timedelta(days=i)).isoformat(), "n": count.get((today - timedelta(days=i)).isoformat(), 0)} for i in range(HEAT_DAYS - 1, -1, -1)]
    return {"days": cells, "active": sum(1 for c in cells if c["n"])}


def pass_and_games(db, user, since) -> dict:
    from . import battlepass, minigame
    rows = db.query(battlepass.PassProgress).filter(battlepass.PassProgress.user_id == user.id).order_by(battlepass.PassProgress.season).all()
    runs = db.query(minigame.MinigameRun).filter(minigame.MinigameRun.user_id == user.id).all()
    if since is not None:
        first = _paris(since).date().isoformat()
        runs = [r for r in runs if r.day >= first]
    kinds = defaultdict(lambda: {"days": 0, "score": 0})
    for r in runs:
        kinds[r.kind]["days"] += 1; kinds[r.kind]["score"] += r.score or 0
    return {"pass": [{"season": r.season, "label": seasons.label_of(r.season), "points": r.points, "level": min(30, (r.points or 0) // 100),
                      "premium": bool(r.premium), "completed": bool(r.completed)} for r in rows],
            "minigame": {"days": len(runs), "score": sum(r.score or 0 for r in runs), "by_kind": [{"kind": k, **v} for k, v in sorted(kinds.items())]}}


def modes(db, user) -> dict:
    from . import club, tournament, draft, prono, motm
    out = {}
    def _club():
        lv = {k: {"level": k, "wins": 0, "played": 0} for k in ("facile", "normal", "difficile")}
        for m in db.query(club.ClubMatch).filter(club.ClubMatch.user_id == user.id, club.ClubMatch.counted == True).all():      # noqa: E712
            b = lv.setdefault(m.level, {"level": m.level, "wins": 0, "played": 0}); b["played"] += 1; b["wins"] += m.result == "victoire"
        return list(lv.values())
    out["club"] = _safe(db, _club, [])
    def _tourney():
        TM = tournament.TournamentMatch
        ms = db.query(TM).filter(or_(TM.p1_id == user.id, TM.p2_id == user.id), TM.state == "done", TM.via == "play").all()
        return {"played": len(ms), "wins": sum(1 for m in ms if m.winner_id == user.id), "best_round": max((m.round for m in ms), default=None)}
    out["tournament"] = _safe(db, _tourney)
    out["draft"] = _safe(db, lambda: [{"season": r.season, "label": seasons.label_of(r.season), "elo": r.elo, "played": r.played,
                                       "wins": r.wins, "draws": r.draws, "losses": r.losses}
                                      for r in db.query(draft.DraftRating).filter(draft.DraftRating.user_id == user.id).order_by(draft.DraftRating.season).all()], [])
    def _prono():
        bets = db.query(prono.PronoBet).filter(prono.PronoBet.user_id == user.id).all()
        done = [b for b in bets if b.status != "open"]
        return {"bets": len(bets), "exact": sum(1 for b in bets if b.exact), "won": sum(1 for b in done if b.status == "won"),
                "lost": sum(1 for b in done if b.status == "lost"), "net": sum((b.payout or 0) - b.stake for b in done)}
    out["prono"] = _safe(db, _prono)
    out["motm_votes"] = _safe(db, lambda: db.query(motm.MotmBallot).filter(motm.MotmBallot.user_id == user.id).count(), 0)
    return out


def build(db: Session, user: User, viewer: User, scope: str = "all") -> dict:
    since = _since(scope)
    me = viewer.id == user.id
    prof = profiles.profile_out(db, user)
    dv = divisions.division_of(user.elo or 1000)
    from . import card_levels
    days = (datetime.utcnow() - user.created_at).days if user.created_at else None
    overview = {
        "elo": user.elo, "division": {k: dv[k] for k in ("id", "name", "icon")},
        "duels": prof["duels"], "completion_pct": prof["completion_pct"],
        "game_completion_pct": _safe(db, lambda: card_levels.game_completion(db, [user.id]).get(user.id, 0.0), 0.0),
        "packs_opened": prof["packs_opened"], "best_streak": prof["best_streak"], "badges": prof["badges"]["earned"],
        "badges_total": prof["badges"]["total"], "member_since": prof["member_since"], "days": days,
        "radar": _safe(db, lambda: radar(db, user, scope), {"axes": [], "active": 0, "scope": scope}),
    }
    return {
        "pseudo": user.pseudo, "me": me, "scope": scope,
        "season_label": seasons.label_of(seasons.current_key()),
        "overview": overview,
        "duel": duel_public(db, user, since),
        "duel_private": _safe(db, lambda: duel_private(db, user, since)) if me else None,
        "collection": _safe(db, lambda: collection(db, user, prof)),
        "economy": _safe(db, lambda: economy(db, user, since)) if me else None,
        "activity": _safe(db, lambda: activity(db, user)) if me else None,
        "progress": _safe(db, lambda: pass_and_games(db, user, since)) if me else None,
        "modes": modes(db, user),
    }


@router.get("/users/{pseudo}/stats-center")
def stats_center(pseudo: str, scope: str = "all", viewer: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Centre de stats d'un joueur (graphes du profil). Les crédits, l'activité et les stats 1v1 détaillées ne sont renvoyés qu'à soi."""
    if scope not in SCOPES:
        raise HTTPException(status_code=400, detail="Période inconnue (season, 30d ou all)")
    user = db.query(User).filter_by(pseudo=pseudo).first()
    if not user:
        raise HTTPException(status_code=404, detail="Utilisateur introuvable")
    return build(db, user, viewer, scope)
