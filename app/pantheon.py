"""
Panthéon (12/11/2026, branche pantheon) : la mémoire du jeu et du club, calculée à partir de ce qui est déjà enregistré (aucune table à part).
EN ESSAI : fonction cachée aux joueurs sauf aux comptes choisis (features « pantheon »), à sortir plus tard avec une grosse mise à jour.

- Palmarès des saisons 1v1 : le podium de chaque saison terminée (season_results), la plus récente d'abord.
- Palmarès des tournois : vainqueur, finaliste et demi-finalistes de chaque tournoi terminé.
- Légendes du club (vrais joueurs) : meilleurs buteurs, passeurs, hommes du match et matchs joués (statistiques des vrais matchs),
  et la plus large victoire du club.
- Records du jeu : plus large victoire 1v1, le plus de buts d'une équipe dans un match, le plus de victoires dans une saison,
  plus longue série de victoires et sans défaite, plus gros retournement (mené de 2 buts ou plus), le plus de matchs 1v1, Elo le plus haut jamais atteint
  (à n'importe quel moment, même en cours de saison), meilleur Elo de fin de saison,
  le plus de packs ouverts, la vente la plus chère au marché, l'enchère du club la plus chère, le plus de victoires contre le club Difficile.
  Les comptes de test ne détiennent jamais un record. Un record sans donnée n'est pas montré.
- Cartes les plus fortes (branche club-niveaux-top-cartes, 04/12/2026, demandé par Théo) : la note d'une carte chez son propriétaire
  (note de la carte + bonus de SON niveau, ex. une rare niveau 5 = 85 + 15 = 100), sans la forme. Une ligne par carte et par note, avec tous
  ses propriétaires à cette note (une légendaire à 90 possédée par 12 joueurs = une ligne). Seulement les vrais joueurs (card_kind « joueur »)
  qui ont une note ; jamais un compte de test. Une secrète que le visiteur ne possède pas est masquée (nom, photo). Le Panthéon montre
  les 3 premières (`strongest`), GET /pantheon/strongest-cards le top 100.
- Jamais la lanterne rouge (surprise de fin de saison) ni rien de caché (secrètes non débloquées, éditions à venir).
"""
import json

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from .database import get_db
from .models import Card, Duel, Match, OwnedCard, Player, User
from .security import get_current_user
from . import card_levels, features, game_logic, seasons

router = APIRouter()
TOP = 5
STRONGEST_TOP = 100                  # lignes du classement complet des cartes les plus fortes
STRONGEST_PREVIEW = 3                # cartes montrées dans le Panthéon
NO_NOTE_TIERS = {"art", "numerotee", "saison"}       # pas de note (Art, numérotées, trophées)


def _real_users(db: Session) -> dict:
    return {u.id: u for u in db.query(User).filter(User.is_test == False).all()}       # noqa: E712


def season_podiums(db: Session) -> list:
    rows = db.query(seasons.SeasonResult).order_by(seasons.SeasonResult.season.desc(), seasons.SeasonResult.rank).all()
    out, by = [], {}
    for r in rows:
        if r.season not in by:
            by[r.season] = {"season": r.season, "label": seasons.label_of(r.season), "podium": []}
            out.append(by[r.season])
        by[r.season]["podium"].append({"rank": r.rank, "pseudo": r.pseudo, "elo": r.elo, "matches": r.matches, "wins": r.wins})
    return out


def tournament_winners(db: Session) -> list:
    from .tournament import Tournament, TournamentEntry
    users = {u.id: u.pseudo for u in db.query(User).all()}
    out = []
    for t in db.query(Tournament).filter(Tournament.status == "finished").order_by(Tournament.month_key.desc()).all():
        entries = db.query(TournamentEntry).filter_by(tournament_id=t.id).all()
        nm = lambda p: [users[e.user_id] for e in entries if e.place == p and e.user_id in users]
        out.append({"month": t.month_key, "label": seasons.label_of(t.month_key), "players": len(entries),
                    "champion": (nm(1) or [None])[0], "finalist": (nm(2) or [None])[0], "semifinalists": nm(3)})
    return out


def club_legends(db: Session) -> dict:
    people = [p for p in db.query(Player).all() if game_logic.card_kind(p) == "joueur"]
    top = lambda attr: [{"player": p.name, "count": getattr(p, attr)} for p in sorted(people, key=lambda p: (-getattr(p, attr), p.name.lower())) if getattr(p, attr) > 0][:TOP]
    best = None
    for m in db.query(Match).all():
        diff = m.score_us - m.score_them
        if diff > 0 and (best is None or (diff, m.score_us) > (best.score_us - best.score_them, best.score_us)):
            best = m
    return {"scorers": top("buts"), "assists": top("passes_decisives"), "motm": top("homme_du_match_count"), "matches": top("matches_joues"),
            "biggest_win": {"opponent": best.opponent, "score_us": best.score_us, "score_them": best.score_them, "date": best.date.date().isoformat()} if best else None}


def _record(rid, label, value, holders, detail=None, date=None, shared_detail=None):
    """Un record. `holders` : TOUS les pseudos à égalité pour la 1re place (branche titres-notifs-saisons, 01/12/2026, demandé par Théo ;
    avant, l'ordre alphabétique ou le premier à l'avoir atteint départageait). Plusieurs détenteurs : `holder` les réunit (ordre
    alphabétique), `tied` est vrai, et le détail propre à un seul joueur (adversaire, date) est remplacé par `shared_detail`."""
    hs = sorted(set([holders] if isinstance(holders, str) else holders), key=str.lower)
    if len(hs) > 1:
        detail, date = shared_detail, None
    return {"id": rid, "label": label, "value": value, "holder": ", ".join(hs), "holders": hs, "tied": len(hs) > 1, "detail": detail, "date": date}


def _best(items, score):
    """Les éléments qui ont le meilleur score (dans l'ordre d'origine) ; [] si aucun."""
    if not items:
        return []
    top = max(score(i) for i in items)
    return [i for i in items if score(i) == top]


def game_records(db: Session) -> list:
    real = _real_users(db)
    out = []
    P = lambda uid: real[uid].pseudo
    duels = [d for d in db.query(Duel).order_by(Duel.created_at, Duel.id).all() if d.challenger_id in real and d.defender_id in real]
    # plus large victoire 1v1
    wins_list = [d for d in duels if d.score_challenger != d.score_defender]
    tied = _best(wins_list, lambda d: (abs(d.score_challenger - d.score_defender), max(d.score_challenger, d.score_defender)))
    if tied:
        winner = lambda d: (d.challenger_id, d.defender_id) if d.score_challenger > d.score_defender else (d.defender_id, d.challenger_id)
        d = tied[0]; w, l = winner(d)
        sw, sl = max(d.score_challenger, d.score_defender), min(d.score_challenger, d.score_defender)
        out.append(_record("biggest_1v1", "Plus large victoire en 1v1", "%d-%d" % (sw, sl), [P(winner(x)[0]) for x in tied], "contre " + P(l), d.created_at.date().isoformat()))
    # plus longue série de victoires et plus de matchs
    run, best_run, played = {}, {}, {}
    for d in duels:
        for uid, mine, theirs in ((d.challenger_id, d.score_challenger, d.score_defender), (d.defender_id, d.score_defender, d.score_challenger)):
            played[uid] = played.get(uid, 0) + 1
            run[uid] = run.get(uid, 0) + 1 if mine > theirs else 0
            if run[uid] > best_run.get(uid, (0, None))[0]:
                best_run[uid] = (run[uid], d.created_at)
    tied = sorted(_best(list(best_run.items()), lambda kv: kv[1][0]), key=lambda kv: kv[1][1])
    if tied:
        n, when = tied[0][1]
        out.append(_record("streak_1v1", "Plus longue série de victoires en 1v1", "%d victoires" % n, [P(u) for u, _ in tied], None, when.date().isoformat()))
    tied = _best(list(played.items()), lambda kv: kv[1])
    if tied:
        out.append(_record("matches_1v1", "Le plus de matchs 1v1 joués", "%d matchs" % tied[0][1], [P(u) for u, _ in tied]))
    month = lambda d: seasons.key_of(game_logic.today_paris(d.created_at))
    de = lambda lbl: ("d'" if lbl[0] in "aeiou" else "de ") + lbl
    # le plus de buts marqués par une équipe dans un match 1v1
    goals = [(mine, theirs, uid, oid, d.created_at) for d in duels
             for uid, mine, theirs, oid in ((d.challenger_id, d.score_challenger, d.score_defender, d.defender_id), (d.defender_id, d.score_defender, d.score_challenger, d.challenger_id)) if mine > 0]
    tied = _best(goals, lambda g: g[0])
    if tied:
        top = tied[0]
        out.append(_record("goals_match", "Le plus de buts dans un match 1v1", "%d buts" % top[0], [P(g[2]) for g in tied], "%d-%d contre %s" % (top[0], top[1], P(top[3])), top[4].date().isoformat()))
    # le plus de victoires dans une seule saison
    wins = {}
    for d in duels:
        if d.score_challenger != d.score_defender:
            w = d.challenger_id if d.score_challenger > d.score_defender else d.defender_id
            wins[(w, month(d))] = wins.get((w, month(d)), 0) + 1
    tied = sorted(_best(list(wins.items()), lambda kv: kv[1]), key=lambda kv: kv[0][1])       # (la saison la plus ancienne d'abord)
    if tied:
        (uid, key), n = tied[0]
        seasons_tied = sorted({k for (_, k), _ in tied})
        out.append(_record("wins_season", "Le plus de victoires dans une saison", "%d victoires" % n, [P(u) for (u, _), _ in tied], "saison " + de(seasons.label_of(key)),
                           shared_detail=("saison " + de(seasons.label_of(key))) if len(seasons_tied) == 1 else None))
    # la plus longue série sans défaite (victoires et nuls)
    run, best = {}, {}
    for d in duels:
        for uid, mine, theirs in ((d.challenger_id, d.score_challenger, d.score_defender), (d.defender_id, d.score_defender, d.score_challenger)):
            run[uid] = run.get(uid, 0) + 1 if mine >= theirs else 0
            if run[uid] > best.get(uid, (0, None))[0]:
                best[uid] = (run[uid], d.created_at)
    tied = sorted(_best(list(best.items()), lambda kv: kv[1][0]), key=lambda kv: kv[1][1])
    if tied:
        n, when = tied[0][1]
        out.append(_record("unbeaten_1v1", "Plus longue série sans défaite en 1v1", "%d matchs" % n, [P(u) for u, _ in tied], "victoires et nuls", when.date().isoformat(), shared_detail="victoires et nuls"))
    # le plus gros retournement : gagner après avoir été mené d'au moins 2 buts (d'après le récit minute par minute)
    comebacks = []
    for d in duels:
        if d.score_challenger == d.score_defender or not d.events_json:
            continue
        try:
            events = json.loads(d.events_json)
        except ValueError:
            continue
        win_c = d.score_challenger > d.score_defender
        worst, at = 0, None                                   # le plus gros retard du futur vainqueur pendant le match
        for ev in events:
            if ev.get("kind") == "goal" and ev.get("score"):
                a, b = ev["score"]
                lag = (b - a) if win_c else (a - b)
                if lag > worst:
                    worst, at = lag, (a, b)
        if worst >= 2:
            w, l = (d.challenger_id, d.defender_id) if win_c else (d.defender_id, d.challenger_id)
            lag_score = "%d-%d" % ((at[0], at[1]) if win_c else (at[1], at[0]))
            final = "%d-%d" % ((d.score_challenger, d.score_defender) if win_c else (d.score_defender, d.score_challenger))
            comebacks.append((worst, w, l, lag_score, final, d.created_at))
    tied = _best(comebacks, lambda c: c[0])
    if tied:
        cb = tied[0]
        out.append(_record("comeback_1v1", "Le plus gros retournement en 1v1", "mené de %d buts" % cb[0], [P(c[1]) for c in tied],
                           "mené %s, gagne %s contre %s" % (cb[3], cb[4], P(cb[2])), cb[5].date().isoformat()))
    # Elo le plus haut jamais atteint, à n'importe quel moment d'une saison (après un match 1v1) ; l'Elo de fin de saison compte aussi
    # (matchs effacés par un ménage 1v1)
    peaks = [(elo, uid, d.created_at, seasons.key_of(game_logic.today_paris(d.created_at)), True) for d in duels
             for uid, elo in ((d.challenger_id, d.elo_challenger_after), (d.defender_id, d.elo_defender_after)) if elo is not None]
    peaks += [(r.elo, r.user_id, None, r.season, False) for r in db.query(seasons.SeasonResult).order_by(seasons.SeasonResult.season).all() if r.user_id in real]
    tied = _best(peaks, lambda p: p[0])
    if tied:
        pk = tied[0]                                          # (le premier à l'avoir atteint, pour le détail d'un détenteur seul)
        lbl = seasons.label_of(pk[3])
        out.append(_record("peak_elo", "Elo le plus haut jamais atteint", "%d" % pk[0], [P(p[1]) for p in tied],
                           ("en cours de saison " if pk[4] else "à la fin de la saison ") + de(lbl), pk[2].date().isoformat() if pk[2] else None))
    # meilleur Elo de fin de saison
    tied = _best(db.query(seasons.SeasonResult).order_by(seasons.SeasonResult.season).all(), lambda r: r.elo)
    if tied:
        sr = tied[0]
        out.append(_record("season_elo", "Meilleur Elo de fin de saison", "%d" % sr.elo, [r.pseudo for r in tied], "saison " + de(seasons.label_of(sr.season))))
    # le plus de saisons sur le podium, le plus de titres de champion
    res = [r for r in db.query(seasons.SeasonResult).all() if r.user_id in real]
    for rid, label, rows, unit in (("podiums", "Le plus de saisons sur le podium", res, "podium"), ("titles", "Le plus de titres de champion de saison", [r for r in res if r.rank == 1], "titre")):
        cnt = {}
        for r in rows:
            cnt[r.user_id] = cnt.get(r.user_id, 0) + 1
        tied = _best(list(cnt.items()), lambda kv: kv[1])
        if tied:
            n = tied[0][1]
            out.append(_record(rid, label, "%d %s%s" % (n, unit, "s" if n > 1 else ""), [P(u) for u, _ in tied]))
    # la plus grosse collection et la meilleure complétion du jeu (mêmes calculs que le classement)
    from .models import OwnedCard, Tier
    total = db.query(Card).filter(Card.tier.notin_(game_logic.hidden_collection_tiers(db))).count()
    if total:
        owned = dict(db.query(OwnedCard.user_id, func.count(OwnedCard.card_id)).join(Card, Card.id == OwnedCard.card_id)
                     .filter(OwnedCard.quantity > 0, Card.tier.notin_(game_logic.hidden_collection_tiers(db))).group_by(OwnedCard.user_id).all())
        owned = {u: n for u, n in owned.items() if u in real and n > 0}
        tied = _best(list(owned.items()), lambda kv: kv[1])
        if tied:
            n = tied[0][1]
            out.append(_record("collection", "La plus grosse collection", "%s %%" % ("%.1f" % (100 * n / total)).replace(".", ","), [P(u) for u, _ in tied],
                               "%d cartes sur %d" % (n, total), shared_detail="%d cartes sur %d" % (n, total)))
        from . import card_levels
        comp = {u: v for u, v in card_levels.game_completion(db, list(owned)).items() if v > 0}
        tied = _best(list(comp.items()), lambda kv: round(kv[1], 6))
        if tied:
            out.append(_record("completion", "La meilleure complétion du jeu", "%s %%" % ("%.1f" % tied[0][1]).replace(".", ","), [P(u) for u, _ in tied],
                               "cartes et niveaux", shared_detail="cartes et niveaux"))
    # le plus de packs ouverts
    from .profiles import UserCounter
    tied = _best([r for r in db.query(UserCounter).filter_by(key="open_packs").all() if r.user_id in real and r.value > 0], lambda r: r.value)
    if tied:
        out.append(_record("packs", "Le plus de packs ouverts", "%d packs" % tied[0].value, [P(r.user_id) for r in tied]))
    # la vente la plus chère au marché (annonces, offres d'achat, enchères des joueurs)
    from .offers import Trade
    tied = _best([t for t in db.query(Trade).order_by(Trade.created_at).all() if t.price and t.price > 0], lambda t: t.price)
    if tied:
        t = tied[0]
        card = db.get(Card, t.card_id)
        out.append(_record("top_sale", "Vente la plus chère au marché", "%d crédits" % t.price, [x.buyer_pseudo for x in tied],
                           ("%s (%s), vendue par %s" % (card.player.name, t.card_tier, t.seller_pseudo)) if card else "vendue par " + t.seller_pseudo, t.created_at.date().isoformat()))
    # l'enchère du club la plus chère
    from .club_auctions import ClubAuctionLot
    tied = _best([l for l in db.query(ClubAuctionLot).filter_by(status="won").all() if l.price and l.winner_pseudo], lambda l: l.price)
    if tied:
        card = db.get(Card, tied[0].card_id)
        out.append(_record("top_club_auction", "Enchère du club la plus chère", "%d crédits" % tied[0].price, [l.winner_pseudo for l in tied], card.player.name if card else None))
    # le plus de victoires contre le club Difficile
    from . import club
    tied = _best([r for r in club.ranking(db, limit=1000) if r["difficile"] > 0], lambda r: r["difficile"])
    if tied:
        out.append(_record("club_hard", "Le plus de victoires contre le club Difficile", "%d victoires" % tied[0]["difficile"], [r["pseudo"] for r in tied]))
    return out


def strongest_cards(db: Session, viewer: User = None, limit: int = STRONGEST_TOP) -> list:
    """Les cartes les plus fortes du jeu : [{rank, note, level, owners, card, hidden}], une ligne par carte et par note, les plus fortes d'abord
    (puis le plus de propriétaires, puis le nom). `card` : la carte comme le site la reçoit, note et niveau compris (None si masquée)."""
    from .common import card_out
    users = _real_users(db)
    rows = (db.query(OwnedCard.user_id, OwnedCard.card_id).join(Card, Card.id == OwnedCard.card_id)
            .filter(OwnedCard.quantity > 0, Card.tier.notin_(list(NO_NOTE_TIERS))).all())
    rows = [(uid, cid) for uid, cid in rows if uid in users]
    cards = {c.id: c for c in db.query(Card).filter(Card.id.in_({cid for _, cid in rows})).all()} if rows else {}
    cards = {k: c for k, c in cards.items() if game_logic.card_kind(c.player) == "joueur"}
    levels = {(r.user_id, r.card_id): r.level for r in db.query(card_levels.CardLevel).filter(card_levels.CardLevel.level > 0).all()}
    base = {k: game_logic.card_note(c.player, c.tier.value, c) for k, c in cards.items()}
    groups = {}                                    # (carte, niveau) -> propriétaires
    for uid, cid in rows:
        if cid in cards:
            groups.setdefault((cid, levels.get((uid, cid), 0)), []).append(users[uid].pseudo)
    mine = set()
    if viewer is not None:
        mine = {cid for (cid,) in db.query(OwnedCard.card_id).filter(OwnedCard.user_id == viewer.id, OwnedCard.quantity > 0).all()}
    items = sorted(groups.items(), key=lambda kv: (-(base[kv[0][0]] + card_levels.note_bonus(kv[0][1])), -len(kv[1]), cards[kv[0][0]].player.name.lower(), -kv[0][1]))
    out = []
    for i, ((cid, lvl), owners) in enumerate(items[:max(0, limit)]):
        c = cards[cid]
        hidden = c.tier.value == "secrete" and cid not in mine          # une secrète ne se dévoile pas à qui ne l'a pas
        row = None
        if not hidden:
            row = card_out(c)
            if row.get("display_note"):
                row = {**row, "display_note": {**row["display_note"], "value": base[cid] + card_levels.note_bonus(lvl)}, "base_note": base[cid]}
            row = {**row, "level": lvl, "quantity": 1}
        out.append({"rank": i + 1, "note": base[cid] + card_levels.note_bonus(lvl), "level": lvl, "tier": c.tier.value,
                    "owners": sorted(owners, key=str.lower), "card": row, "hidden": hidden})
    return out


def build(db: Session, viewer: User = None) -> dict:
    return {"seasons": season_podiums(db), "tournaments": tournament_winners(db), "club": club_legends(db), "records": game_records(db),
            "strongest": strongest_cards(db, viewer, STRONGEST_PREVIEW)}


@router.get("/pantheon")
def get_pantheon(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Le Panthéon : palmarès des saisons et des tournois, légendes du club, records du jeu (fonction en essai : comptes choisis seulement)."""
    features.require(db, user, "pantheon", "Le Panthéon n'est pas encore ouvert")
    return build(db, user)


@router.get("/pantheon/strongest-cards")
def get_strongest_cards(limit: int = Query(STRONGEST_TOP, ge=1, le=STRONGEST_TOP), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Le top 100 des cartes les plus fortes du jeu (note avec le niveau) et leurs propriétaires."""
    features.require(db, user, "pantheon", "Le Panthéon n'est pas encore ouvert")
    return {"items": strongest_cards(db, user, limit), "top": STRONGEST_TOP}
