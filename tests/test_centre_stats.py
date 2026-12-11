"""
Test (branche centre-stats, 11/12/2026, demandé par Théo) : le centre de stats du profil. GET /users/{pseudo}/stats-center renvoie
les sections publiques à tout compte connecté (vue d'ensemble, Elo, collection, autres modes) et les sections privées (1v1 détaillé,
crédits, activité, Pass) seulement au joueur lui-même. Lancé par tests/run_tests.py.
"""
from datetime import datetime, timedelta
from fastapi.testclient import TestClient
from app.main import app
from app.database import SessionLocal
from app.models import User, Duel, Card, OwnedCard
from app import credit_log
c = TestClient(app); FAILS = []
def ok(cond, msg):
    print(("  OK   " if cond else "  ÉCHEC ") + msg)
    if not cond: FAILS.append(msg)
db = SessionLocal()
H = {p: {"Authorization": "Bearer " + c.post("/auth/register", json={"pseudo": p, "password": "test1234"}).json()["token"]} for p in ("cs1", "cs2")}
U = lambda p: (db.expire_all(), db.query(User).filter_by(pseudo=p).first())[1]
a, b = U("cs1"), U("cs2")
now = datetime.utcnow()
for i, (s1, s2) in enumerate([(2, 0), (1, 1), (0, 3), (4, 1)]):
    db.add(Duel(challenger_id=a.id, defender_id=b.id, stake=0, formation_challenger="1-2-1", formation_defender="2-1-1",
                score_challenger=s1, score_defender=s2, elo_challenger_before=1000 + 10 * i, elo_defender_before=1000,
                elo_challenger_after=1010 + 10 * i, elo_defender_after=990, created_at=now - timedelta(hours=10 - i), tactic_challenger="pressing"))
card = db.query(Card).first()
db.add(OwnedCard(user_id=a.id, card_id=card.id, quantity=3))
credit_log.add(a, 25, "Crédits d'un pack", "Pack gratuit")
credit_log.add(a, -10, "Shop", "Pack classique")
db.commit()

print("1) ACCÈS")
ok(c.get("/users/cs1/stats-center").status_code == 401, "sans compte : refusé")
ok(c.get("/users/inconnu/stats-center", headers=H["cs1"]).status_code == 404, "pseudo inconnu : 404")
ok(c.get("/users/cs1/stats-center?scope=year", headers=H["cs1"]).status_code == 400, "période inconnue : 400")

print("2) MES STATS")
r = c.get("/users/cs1/stats-center", headers=H["cs1"]); d = r.json()
ok(r.status_code == 200 and d["me"] is True, "mon centre de stats")
ok(len(d["overview"]["radar"]["axes"]) == 6 and all(0 <= x["value"] <= 100 for x in d["overview"]["radar"]["axes"]), "radar à 6 axes entre 0 et 100 (comparé aux joueurs actifs depuis le 11/12/2026)")
ok(len(d["duel"]["elo_points"]) == 5 and d["duel"]["elo_points"][-1]["elo"] == 1040, "courbe d'Elo : départ + 4 matchs")
mo = d["duel"]["months"]
ok(sum(x["wins"] for x in mo) == 2 and sum(x["draws"] for x in mo) == 1 and sum(x["losses"] for x in mo) == 1, "V / N / D par mois")
ok(len(d["duel"]["divisions"]) == 8, "les 8 divisions pour le fond de la courbe")
dp = d["duel_private"]
ok(dp and dp["played"] == 4 and len(dp["goals"]) == 4 and sum(dp["hours"]) == 4, "1v1 détaillé : buts par match et heures de jeu")
ok(dp["opponents"][0]["pseudo"] == "cs2" and dp["formations"][0]["id"] == "1-2-1", "adversaires et formations")
eco = d["economy"]
ok(eco and eco["gains_total"] >= 25 and eco["spent_total"] >= 10, "économie : gains et dépenses")
ok(eco["packs_days"] and eco["packs_days"][-1]["by"].get("Pack gratuit") == 1, "packs ouverts par jour (historique des crédits)")
ok(d["activity"] and len(d["activity"]["days"]) == 91 and d["activity"]["active"] >= 1, "grille de régularité de 13 semaines")
col = d["collection"]
ok(col["duplicates"] >= 2 and col["tiers"], "collection : doublons et raretés")
ok(any(x["card_id"] == card.id for x in col["rarest"]), "cartes les plus rares de ma collection")
ok(d["progress"] is not None and "pass" in d["progress"], "Pass et mini-jeu")
ok(set(d["modes"]) >= {"club", "tournament", "draft", "prono", "motm_votes"}, "autres modes")

print("3) LE PROFIL D'UN AUTRE")
d2 = c.get("/users/cs1/stats-center", headers=H["cs2"]).json()
ok(d2["me"] is False, "pas mon profil")
ok(d2["duel_private"] is None and d2["economy"] is None and d2["activity"] is None and d2["progress"] is None, "jamais ses crédits, son activité ni son 1v1 détaillé")
ok(len(d2["duel"]["elo_points"]) == 5 and d2["collection"] and d2["overview"], "la partie publique reste visible")

print("4) PÉRIODES")
for s in ("season", "30d", "all"):
    ok(c.get("/users/cs1/stats-center?scope=" + s, headers=H["cs1"]).status_code == 200, "période %s" % s)

print()
print("RÉSULTAT :", "TOUT EST VERT" if not FAILS else "%d ÉCHEC(S)" % len(FAILS))
raise SystemExit(1 if FAILS else 0)
