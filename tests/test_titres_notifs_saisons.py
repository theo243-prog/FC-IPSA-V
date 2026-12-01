"""
Test (branche titres-notifs-saisons, 01/12/2026, demandé par Théo) :
- la notification « ton défi a été joué » donne l'Elo gagné ou perdu, et ne parle jamais d'un pack quand le joueur a déjà gagné ses 10 packs du jour ;
- le classement COMPLET d'une saison terminée (`GET /duel/seasons/{key}/standings`), pas seulement le podium.
(Les égalités du Panthéon sont vérifiées par test_pantheon.)
Lancé par tests/run_tests.py.
"""
from datetime import timedelta
from fastapi.testclient import TestClient
from app.main import app
from app.database import SessionLocal
from app import seasons, push
from app.inbox import UserNotice
from app.models import User, Duel
c = TestClient(app); FAILS = []
def ok(cond, msg):
    print(("  OK   " if cond else "  ÉCHEC ") + msg)
    if not cond: FAILS.append(msg)
db = SessionLocal()
for p in ("tnsa", "tnsb", "tnsc"):
    c.post("/auth/register", json={"pseudo": p, "password": "test1234"})
U = lambda p: (db.expire_all(), db.query(User).filter_by(pseudo=p).first())[1]

print("1) NOTIFICATION DU RÉSULTAT")
def last_body(p):
    n = db.query(UserNotice).filter_by(user_id=U(p).id).order_by(UserNotice.id.desc()).first()
    return (n.title + " | " + n.body) if n else ""
base = {"challenger": "tnsb", "defender": "tnsa", "score_challenger": 0, "score_defender": 2, "stake": 10, "result": "défaite",
        "elo_defender_before": 1000, "elo_defender_after": 1020, "credits_instead": {}, "pack_none_to": [], "duel_pack_cap": 10}
push.notify_duel_played(db, dict(base)); db.commit()
b = last_body("tnsa")
ok("victoire 2–0" in b and "un pack match" in b and "Elo 1000 → 1020 (+20)" in b, "victoire : pack match et Elo gagné (+20) — " + b)
push.notify_duel_played(db, {**base, "result": "victoire", "score_challenger": 3, "score_defender": 1, "elo_defender_after": 984}); db.commit()
b = last_body("tnsa")
ok("pack classique" in b and "Elo 1000 → 984 (−16)" in b, "défaite : pack classique et Elo perdu (−16) — " + b)
push.notify_duel_played(db, {**base, "pack_none_to": ["tnsa"], "credits_instead": {"tnsa": 7}}); db.commit()
b = last_body("tnsa")
ok("pack" not in b.replace("packs du jour", "") and "+7 crédits" in b and "Elo" in b, "10 packs déjà gagnés : crédits à la place, jamais « un pack match » — " + b)
push.notify_duel_played(db, {**base, "result": "nul", "score_challenger": 1, "score_defender": 1, "elo_defender_after": 1002, "pack_none_to": ["tnsa"]}); db.commit()
b = last_body("tnsa")
ok("pack classique" not in b and "pas de pack" in b and "(+2)" in b, "nul au-delà des 150 crédits du jour : « pas de pack », pas de pack classique annoncé — " + b)

print("2) CLASSEMENT COMPLET D'UNE SAISON TERMINÉE")
cur = seasons.current_key()
y, m = map(int, cur.split("-")); prev = "%d-%02d" % ((y, m - 1) if m > 1 else (y - 1, 12))
start = seasons.bounds(prev)[0]
def duel(a, b, sa, sb, ea, eb, k):
    db.add(Duel(challenger_id=U(a).id, defender_id=U(b).id, stake=0, formation_challenger="1-2-1", formation_defender="1-2-1",
                score_challenger=sa, score_defender=sb, elo_challenger_before=1000, elo_defender_before=1000,
                elo_challenger_after=ea, elo_defender_after=eb, created_at=start + timedelta(hours=k)))
    db.commit()
for k in range(5):
    duel("tnsa", "tnsb", 2, 0, 1000 + 20 * (k + 1), 1000 - 16 * (k + 1), k + 1)
duel("tnsc", "tnsa", 1, 1, 1001, 1099, 10)
r = c.get("/duel/seasons/%s/standings" % prev)
ok(r.status_code == 200, "route publique : 200")
rows = {x["pseudo"]: x for x in r.json()["standings"]}
ok(set(rows) >= {"tnsa", "tnsb", "tnsc"}, "tous les joueurs de la saison, pas seulement le podium")
a, bb, cc = rows["tnsa"], rows["tnsb"], rows["tnsc"]
ok(a["elo"] == 1099 and a["matches"] == 6 and a["wins"] == 5 and a["draws"] == 1 and a["goal_diff"] == 10 and a["eligible"], "tnsa : Elo de fin 1099, 6 matchs, 5 V, 1 N, +10, classé")
ok(bb["losses"] == 5 and bb["goal_diff"] == -10 and bb["eligible"], "tnsb : 5 défaites, −10")
ok(cc["matches"] == 1 and not cc["eligible"], "tnsc : 1 match, pas classé (moins de 5 matchs) mais dans la liste")
ok(a["rank"] < cc["rank"] < bb["rank"] or a["rank"] < bb["rank"], "classés par Elo")
ok("user_id" not in a and a.get("division") and "medal" in a, "ni identifiant ; division et médaille (vide sans podium officiel)")
ok(c.get("/duel/seasons/%s/standings" % cur).status_code == 404, "la saison en cours : 404 (pas encore terminée)")
ok(c.get("/duel/seasons/2026-13/standings").status_code == 404 and c.get("/duel/seasons/abc/standings").status_code == 404, "saison invalide : 404")

print()
print("RÉSULTAT :", "TOUT EST VERT" if not FAILS else "%d ÉCHEC(S)" % len(FAILS))
raise SystemExit(1 if FAILS else 0)
