"""
Test (branche radar-relatif, 11/12/2026, demandé par Théo) : le radar du centre de stats compare chaque joueur aux JOUEURS ACTIFS du site
(venus dans les 30 derniers jours) : note d'un critère = part des autres joueurs actifs qu'il dépasse (égalité : la moitié), 0 s'il n'a
rien fait ; il suit la période choisie pour les critères datés ; le calcul est gardé en mémoire et refait à l'ouverture (s'il a plus de
5 minutes) ou une fois par jour. Lancé par tests/run_tests.py.
"""
from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from app.main import app
from app.database import SessionLocal
from app import stats_center as SC, game_logic as GL
from app.models import User, Duel
from app.profiles import UserCounter
c = TestClient(app); FAILS = []
def ok(cond, msg):
    print(("  OK   " if cond else "  ÉCHEC ") + msg)
    if not cond: FAILS.append(msg)
db = SessionLocal()
names = ["ra1", "ra2", "ra3", "ra4", "ra5"]
H = {p: {"Authorization": "Bearer " + c.post("/auth/register", json={"pseudo": p, "password": "test1234"}).json()["token"]} for p in names + ["raOld"]}
U = lambda p: (db.expire_all(), db.query(User).filter_by(pseudo=p).first())[1]
ids = {p: U(p).id for p in names + ["raOld"]}
today = GL.today_paris().toordinal()
for p in names + ["raOld"]:                                    # « venu » aujourd'hui, sauf raOld (il y a 60 jours)
    row = db.query(UserCounter).filter_by(user_id=ids[p], key="last_visit_day").first()
    v = today if p != "raOld" else today - 60
    if row: row.value = v
    else: db.add(UserCounter(user_id=ids[p], key="last_visit_day", value=v))
now = datetime.utcnow()
def duel(a, b, when, s=(1, 0)):
    db.add(Duel(challenger_id=ids[a], defender_id=ids[b], stake=0, formation_challenger="1-2-1", formation_defender="2-1-1",
                score_challenger=s[0], score_defender=s[1], elo_challenger_before=1000, elo_defender_before=1000,
                elo_challenger_after=1010, elo_defender_after=990, created_at=when))
# matchs 1v1 : ra1 40 (dont 30 anciens), ra2 20 récents, ra3 10 récents, ra4 0, ra5 0 ; raOld 100 (inactif)
for i in range(30): duel("ra1", "raOld", now - timedelta(days=60 + i / 10))
for i in range(10): duel("ra1", "raOld", now - timedelta(hours=1 + i))
for i in range(20): duel("ra2", "raOld", now - timedelta(hours=2 + i))
for i in range(10): duel("ra3", "raOld", now - timedelta(hours=3 + i))
db.commit()
SC._CACHE.clear()

print("1) JOUEURS ACTIFS ET NOTE RELATIVE")
r = SC.radar(db, U("ra1"), "all")
ref = SC._CACHE["all"]["ref"]
ok(ids["raOld"] not in ref and all(ids[p] in ref for p in names), "joueurs actifs : venus dans les 30 derniers jours (pas raOld)")
duels = lambda r: next(p for a in r["axes"] for p in a["parts"] if p["key"] == "duels")
d1 = duels(r)
ok(d1["value"] == 40 and d1["rank"] == 1 and d1["score"] == 100, "ra1 : 40 matchs, 1er des actifs = 100 (raOld et ses 100 matchs ne comptent pas dans la comparaison)")
d3 = duels(SC.radar(db, U("ra3"), "all"))
ok(d3["value"] == 10 and d3["rank"] == 3, "ra3 : 10 matchs, 3e")
others = [v for u, v in ((u, SC._CACHE["all"]["values"].get("duels", {}).get(u, 0)) for u in ref) if u != ids["ra3"]]
ok(d3["score"] == round(100 * (sum(o < 10 for o in others) + 0.5 * sum(o == 10 for o in others)) / len(others)) and 0 < d3["score"] < 100,
   "ra3 : part des autres actifs qu'il dépasse (%s)" % d3["score"])
d4 = duels(SC.radar(db, U("ra4"), "all"))
ok(d4["value"] == 0 and d4["score"] == 0 and d4["rank"] is None, "ra4 : aucun match = 0 (même si d'autres sont aussi à 0)")
ok(r["active"] >= 5, "nombre de joueurs actifs renvoyé")

print("2) LA PÉRIODE")
SC._CACHE.clear()
d1m = duels(SC.radar(db, U("ra1"), "30d"))
d2m = duels(SC.radar(db, U("ra2"), "30d"))
ok(d1m["value"] == 10 and d2m["value"] == 20 and d2m["rank"] == 1 and d1m["rank"] == 2, "30 jours : ra2 (20 récents) passe devant ra1 (10 récents)")
part = lambda r, k: next(p for a in r["axes"] for p in a["parts"] if p["key"] == k)
ok(part(SC.radar(db, U("ra1"), "30d"), "collection")["dated"] is False, "la collection compte tout l'historique (∞)")

print("3) EN MÉMOIRE")
at = SC._CACHE["30d"]["at"]
duel("ra4", "raOld", now - timedelta(minutes=5)); db.commit()
ok(duels(SC.radar(db, U("ra4"), "30d"))["value"] == 0 and SC._CACHE["30d"]["at"] == at, "calcul récent : gardé tel quel (pas de recalcul à chaque clic)")
SC._CACHE["30d"]["at"] = at - timedelta(seconds=SC.CACHE_SECONDS + 1)
ok(duels(SC.radar(db, U("ra4"), "30d"))["value"] == 1, "calcul de plus de 5 minutes : refait à l'ouverture des statistiques")
SC._CACHE.clear(); real = SC._paris; SC._paris = lambda dt: real(dt).replace(hour=6)
SC.tick(db)
ok(all(s in SC._CACHE for s in SC.SCOPES), "tâche du jour (dès 5 h) : les trois périodes recalculées")
at = SC._CACHE["all"]["at"]; SC.tick(db)
ok(SC._CACHE["all"]["at"] == at, "une seule fois par jour")
SC._paris = real

print("4) PAR LA ROUTE")
d = c.get("/users/ra2/stats-center?scope=30d", headers=H["ra1"]).json()["overview"]["radar"]
ok(len(d["axes"]) == 6 and d["scope"] == "30d" and all("how" in a and "parts" in a for a in d["axes"]), "la route renvoie les 6 axes, la période et les explications")
ok(all(set(p) >= {"value", "score", "rank", "total"} for a in d["axes"] for p in a["parts"]), "chaque critère : valeur, note, place, nombre de joueurs (jamais les chiffres des autres)")

print()
print("TOUT EST VERT" if not FAILS else "%d ÉCHEC(S)" % len(FAILS))
if FAILS:
    raise SystemExit(1)
