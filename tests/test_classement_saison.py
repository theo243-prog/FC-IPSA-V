"""
Test : le classement 1v1 (/duel/board) compte les matchs, victoires, nuls, défaites et la différence de buts de la SAISON EN COURS
seulement (depuis minuit le 1er du mois, heure de Paris), comme l'Elo (branche classement-saison, 01/12/2026).
Lancé par tests/run_tests.py.
"""
from datetime import datetime, timedelta
from fastapi.testclient import TestClient
from app.main import app
from app.database import SessionLocal
from app import seasons
from app.models import User, Duel
c = TestClient(app); FAILS = []
def ok(cond, msg):
    print(("  OK   " if cond else "  ÉCHEC ") + msg)
    if not cond: FAILS.append(msg)
db = SessionLocal()
for p in ("saisa", "saisb", "saisold"):
    c.post("/auth/register", json={"pseudo": p, "password": "test1234"})
U = lambda p: (db.expire_all(), db.query(User).filter_by(pseudo=p).first())[1]
start = seasons.bounds(seasons.current_key())[0]
def duel(a, b, sa, sb, when):
    db.add(Duel(challenger_id=U(a).id, defender_id=U(b).id, stake=0, formation_challenger="1-2-1", formation_defender="1-2-1",
                score_challenger=sa, score_defender=sb, elo_challenger_before=1000, elo_defender_before=1000,
                elo_challenger_after=1000, elo_defender_after=1000, created_at=when))
    db.commit()
# mois d'avant : 3 matchs (dont un juste avant minuit) ; ce mois-ci : 2 matchs
duel("saisa", "saisb", 5, 0, start - timedelta(days=10))
duel("saisa", "saisb", 4, 1, start - timedelta(days=2))
duel("saisa", "saisold", 3, 0, start - timedelta(seconds=30))
duel("saisa", "saisb", 1, 2, start + timedelta(seconds=30))
duel("saisb", "saisa", 2, 2, start + timedelta(minutes=5))

rows = {r["pseudo"]: r for r in c.get("/duel/board").json()}
a, b = rows.get("saisa"), rows.get("saisb")
ok(a and a["played"] == 2 and a["wins"] == 0 and a["losses"] == 1 and a["draws"] == 1, "saisa : seulement les 2 matchs du mois (0 V, 1 D, 1 N) %s" % (a and {k: a[k] for k in ("played", "wins", "losses", "draws")}))
ok(a and a["goal_diff"] == -1 and b and b["goal_diff"] == 1, "différence de buts du mois seulement (−1 / +1)")
ok(b and b["played"] == 2 and b["wins"] == 1, "saisb : 2 matchs, 1 victoire")
ok("saisold" not in rows, "un joueur qui n'a joué que le mois d'avant n'apparaît plus (repart de 0)")
ok(c.get("/duel/board").status_code == 200, "route publique")

print()
print("RÉSULTAT :", "TOUT EST VERT" if not FAILS else "%d ÉCHEC(S)" % len(FAILS))
raise SystemExit(1 if FAILS else 0)
