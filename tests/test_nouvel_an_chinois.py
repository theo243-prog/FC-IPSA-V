"""
Test : thème du Pass « Nouvel an chinois » (janvier) et habillage dessiné d'une édition libre (game_logic.EDITION_DESIGNS).
Lancé par tests/run_tests.py.
"""
from datetime import datetime
from fastapi.testclient import TestClient
from app.main import app
from app.database import SessionLocal
from app import battlepass as BP, game_logic as GL, pass_catalog as P
from app.models import User, Card, Tier
c = TestClient(app); A = {"X-Admin-Key": "k"}; FAILS = []
def ok(cond, msg):
    print(("  OK   " if cond else "  ÉCHEC ") + msg)
    if not cond: FAILS.append(msg)
db = SessionLocal()

print("1) THÈME DU PASS")
ok("nouvel_an_chinois" in P.THEMES and P.DEFAULT_THEME_BY_MONTH[1] == "nouvel_an_chinois", "thème « Nouvel an chinois », celui de janvier par défaut")
ok(BP.theme_for(db, "2027-01") == "nouvel_an_chinois" and BP.theme_for(db, "2027-02") == "hiver", "janvier 2027 : Nouvel an chinois ; février reste Hiver")
items = [i for i in P.ITEMS.values() if i.get("theme") == "nouvel_an_chinois"]
ok(len(items) >= 30 and any(i["name"] == "Badge Enveloppe rouge" for i in items), "ses objets du Pass existent (%d)" % len(items))
ok(BP.theme_edition(db, "nouvel_an_chinois") is None, "sans édition créée : pas d'édition liée")

print("2) ÉDITION À HABILLAGE DESSINÉ")
body = {"label": "Nouvel an chinois", "icon": "🧧", "color1": "#7A0A12", "color2": "#F2C14E", "start": "2027-01-01", "end": "2027-01-31", "slot": "ed3"}
ok(c.post("/admin/define-edition", json={**body, "design": "licorne"}, headers=A).status_code == 400, "habillage inconnu : refusé")
r = c.post("/admin/define-edition", json={**body, "design": "nouvel-an-chinois"}, headers=A)
ok(r.status_code == 200 and r.json()["edition"]["design"] == "nouvel-an-chinois", "édition créée avec l'habillage (ed3)")
eds = {e["key"]: e for e in c.get("/game/editions").json()}
ok(eds["ed3"]["design"] == "nouvel-an-chinois" and eds["ed3"]["label"] == "Nouvel an chinois", "/game/editions renvoie l'habillage au site")
ok(eds.get("halloween", {}).get("design") is None, "les autres éditions n'ont pas d'habillage")
ok(BP.theme_edition(db, "nouvel_an_chinois") == "ed3" and BP.theme_edition(db, "noel") == "noel", "le thème retrouve son édition (ed3) ; Noël garde la sienne")
r = c.post("/admin/define-edition", json={**body, "slot": "ed3", "design": ""}, headers=A)
ok(r.status_code == 200 and r.json()["edition"]["design"] is None, "relancée sans habillage : retour aux 2 couleurs")
c.post("/admin/define-edition", json={**body, "slot": "ed3", "design": "nouvel-an-chinois"}, headers=A)

print("3) PACK D'ÉDITION DU PASS")
c.post("/admin/create-edition-cards", json={"edition": "ed3", "players": ["Lucas", "Hugo", "Nathan"]}, headers=A)
t = c.post("/auth/register", json={"pseudo": "nac1", "password": "test1234"}).json()["token"]; H = {"Authorization": "Bearer " + t}
u = db.query(User).filter_by(pseudo="nac1").first(); u.credits = 1000; db.commit()
BP.now_paris = lambda: datetime(2027, 1, 25, 10, 0)
c.post("/pass/premium", headers=H); c.post("/admin/pass-grant", json={"pseudo": "nac1", "points": 2100}, headers=A)
r = c.post("/pass/claim", json={"track": "premium", "level": 20}, headers=H).json()
ep = (r.get("reward") or {}).get("edition_pack") or {}
ok(ep.get("edition") == "ed3" and ep.get("size") == 2, "niveau 20 du Pass de janvier : un pack de l'édition Nouvel an chinois (%s)" % ep)

print("4) HABILLAGE POSÉ APRÈS COUP (édition déjà créée, avec des cartes)")
c.post("/admin/define-edition", json={**body, "label": "Fête des lanternes", "slot": "ed4"}, headers=A)
c.post("/admin/create-edition-cards", json={"edition": "ed4", "players": ["Enzo"]}, headers=A)
ok(c.post("/admin/define-edition", json={**body, "label": "Fête des lanternes", "slot": "ed4", "design": "nouvel-an-chinois"}, headers=A).status_code == 400, "relancer une édition qui a des cartes : toujours refusé")
ok(c.post("/admin/edition-design", json={"edition": "ed4", "design": "nouvel-an-chinois"}).status_code == 403, "commande admin : clé exigée")
r = c.post("/admin/edition-design", json={"edition": "ed4", "design": "nouvel-an-chinois"}, headers=A)
ok(r.status_code == 200 and r.json()["edition"]["design"] == "nouvel-an-chinois" and r.json()["edition"]["cards"] == 1 and r.json()["edition"]["label"] == "Fête des lanternes", "habillage posé ; nom et cartes inchangés")
ok(c.post("/admin/edition-design", json={"edition": "ed4", "design": "licorne"}, headers=A).status_code == 400 and c.post("/admin/edition-design", json={"edition": "ed9", "design": "nouvel-an-chinois"}, headers=A).status_code == 404, "habillage inconnu 400 ; édition pas créée 404")
r = c.post("/admin/edition-design", json={"edition": "ed4", "design": ""}, headers=A)
ok(r.json()["edition"]["design"] is None, "« aucun » : retour aux 2 couleurs")

db.close()
print(); print("BILAN (Nouvel an chinois) :", "TOUT EST VERT" if not FAILS else f"{len(FAILS)} ÉCHEC(S) : {FAILS}")
