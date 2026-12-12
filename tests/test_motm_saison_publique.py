"""
Test (branche motm-classement-saison, 11/12/2026, demandé par Théo) : le classement total de la saison des votes de l'homme du match
est montré à tous dans l'onglet Actualité (GET /motm → season). Seuls les votes CLÔTURÉS de la saison comptent ; aucun bonus ni
carte. Lancé par tests/run_tests.py.
"""
import json
from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from app.main import app
from app.database import SessionLocal
from app import motm as M
from app.models import Card, Player, Tier
c = TestClient(app); A = {"X-Admin-Key": "k"}; FAILS = []
def ok(cond, msg):
    print(("  OK   " if cond else "  ÉCHEC ") + msg)
    if not cond: FAILS.append(msg)
db = SessionLocal()

print("1) SANS SAISON")
ok(c.get("/motm").json().get("season") is None, "aucune saison : rien d'affiché")

print("2) UNE SAISON AVEC DES VOTES")
today = datetime.utcnow().strftime("%Y-%m-%d")
r = c.post("/admin/motm-season-create", json={"name": "Saison 2026", "starts": "2026-01-01", "ends": "2027-12-31"}, headers=A)
ok(r.status_code == 200, "saison créée")
sid = r.json()["id"]
now = datetime.utcnow()
def vote(status, points):
    v = M.MotmVote(match_label="FC contre X", match_date=today, players_json=json.dumps(list(points)), opens_at=now - timedelta(days=2),
                   closes_at=now - timedelta(days=1) if status == "closed" else now + timedelta(hours=5), status=status,
                   closed_at=now - timedelta(days=1) if status == "closed" else None, season_id=sid if status == "closed" else None)
    db.add(v); db.flush()
    for i, (name, (pts, f, s, t)) in enumerate(points.items()):
        db.add(M.MotmPoint(vote_id=v.id, player_name=name, points=pts, firsts=f, seconds=s, thirds=t, rank=i + 1))
    db.commit()
    return v
vote("closed", {"Lucas": (13, 2, 1, 0), "Hugo": (8, 1, 1, 0), "Nathan": (3, 0, 1, 0)})
vote("closed", {"Hugo": (10, 2, 0, 0), "Enzo": (6, 0, 2, 0), "Lucas": (1, 0, 0, 1)})
vote("open", {"Nathan": (50, 10, 0, 0)})                               # vote en cours : ne compte pas
legend_before = {c_.player_id: c_.note for c_ in db.query(Card).filter(Card.tier == Tier.legendaire).all()}
se = c.get("/motm").json()["season"]
ok(se and se["name"] == "Saison 2026" and se["votes"] == 2 and se["status"] == "open", "la saison ouverte, 2 votes clôturés (%s)" % (se and se.get("votes")))
rk = [(r["player"], r["points"]) for r in se["ranking"]]
ok(rk == [("Hugo", 18), ("Lucas", 14), ("Enzo", 6), ("Nathan", 3)], "classement total des points, du 1er au dernier, avec tous les joueurs votés (%s)" % rk)
ok(se["ranking"][0]["firsts"] == 3 and se["ranking"][0]["votes"] == 2 and se["ranking"][0]["rank"] == 1, "nombre de 1res places et de votes")
ok(not any(r["player"] == "Nathan" and r["points"] > 3 for r in se["ranking"]), "les points d'un vote encore ouvert ne comptent pas")
ok(all("photo_url" in r for r in se["ranking"]), "photo de chaque joueur")
ok(c.get("/motm", headers={}).status_code == 200, "visible sans compte")

print("3) AUCUN BONUS")
db.expire_all()
ok({c_.player_id: c_.note for c_ in db.query(Card).filter(Card.tier == Tier.legendaire).all()} == legend_before, "aucune légendaire n'a bougé")
r = c.post("/admin/motm-season-close", json={"season_id": sid}, headers=A)
ok(r.status_code == 200, "saison clôturée")
se = c.get("/motm").json()["season"]
ok(se["status"] == "closed" and [x["player"] for x in se["ranking"]][:2] == ["Hugo", "Lucas"], "saison terminée : son classement figé reste affiché")

print()
print("TOUT EST VERT" if not FAILS else "%d ÉCHEC(S)" % len(FAILS))
if FAILS:
    raise SystemExit(1)
