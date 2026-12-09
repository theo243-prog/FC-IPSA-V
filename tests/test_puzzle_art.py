"""
Test (branche puzzle-art, 09/12/2026, demandé par Théo) : le puzzle des cartes Art. Une pièce par carte Art du tirage, ordre
fixe (une nouvelle Art s'ajoute au bout), une pièce manquante ne dit rien, réservé aux comptes qui ont accès aux Art, puzzle d'un
autre joueur ; images Art passées en .webp une seule fois au démarrage. Lancé par tests/run_tests.py.
"""
import json

from fastapi.testclient import TestClient
from app.main import app
from app.database import SessionLocal
from app import game_logic as GL, art_cards as AC
from app.models import User, Player, Card, Tier, OwnedCard, JobRun
c = TestClient(app); A = {"X-Admin-Key": "k"}; FAILS = []
def ok(cond, msg):
    print(("  OK   " if cond else "  ÉCHEC ") + msg)
    if not cond: FAILS.append(msg)
db = SessionLocal()
H = {p: {"Authorization": "Bearer " + c.post("/auth/register", json={"pseudo": p, "password": "test1234"}).json()["token"]} for p in ("pz1", "pz2", "pz3")}
U = lambda p: (db.expire_all(), db.query(User).filter_by(pseudo=p).first())[1]
real = sorted((p for p in db.query(Player).all() if GL.card_kind(p) == "joueur" and not p.unique_card), key=lambda p: p.name.lower())
photo = lambda name, url: c.post("/admin/set-player-photo", json={"player_name": name, "photo_url": url, "tier": "art"}, headers=A)
art_of = lambda p: (db.expire_all(), db.query(Card).filter(Card.tier == Tier.art, Card.player_id == p.id).first())[1]

print("1) ACCÈS")
ok(c.get("/art/puzzle").status_code == 401, "sans compte : refusé")
ok(c.get("/art/puzzle", headers=H["pz1"]).status_code == 403, "sans accès aux Art (fonction en essai) : refusé")
c.post("/admin/feature-settings", json={"feature": "art", "allowed": ["pz1", "pz2"]}, headers=A)
r = c.get("/art/puzzle", headers=H["pz1"])
ok(r.status_code == 200 and r.json()["total"] == 0 and r.json()["pieces"] == [], "avec accès, sans aucune Art : puzzle vide")

print("2) ORDRE FIXE")
for p in (real[2], real[0], real[1]):
    photo(p.name, "/photos/%s-art.webp" % p.id)
d = c.get("/art/puzzle", headers=H["pz1"]).json()
ok(d["total"] == 3 and d["owned"] == 0, "3 Art : 3 pièces, aucune à moi")
ok(all(set(x) == {"owned"} and not x["owned"] for x in d["pieces"]), "une pièce manquante n'envoie ni nom ni image")
db.add(OwnedCard(user_id=U("pz1").id, card_id=art_of(real[1]).id, quantity=2)); db.commit()
d = c.get("/art/puzzle", headers=H["pz1"]).json()
ok(d["owned"] == 1 and d["pieces"][1]["owned"] and d["pieces"][1]["name"] == real[1].name and d["pieces"][1]["card_id"] == art_of(real[1]).id,
   "les premières dans l'ordre alphabétique ; ma pièce a son nom et sa carte")
ok(d["pieces"][1]["photo"] == "/photos/%s-art.webp" % real[1].id and d["mine"] and d["pseudo"] == "pz1", "image de la pièce, et c'est mon puzzle")
new = next(p for p in real[3:] if p.name.lower() < real[2].name.lower()) if any(p.name.lower() < real[2].name.lower() for p in real[3:]) else real[3]
photo(new.name, "/photos/new-art.webp")
db.add(OwnedCard(user_id=U("pz1").id, card_id=art_of(new).id, quantity=1)); db.commit()
d = c.get("/art/puzzle", headers=H["pz1"]).json()
ok(d["total"] == 4 and d["pieces"][3].get("name") == new.name and d["pieces"][1].get("name") == real[1].name,
   "une nouvelle Art s'ajoute AU BOUT (même si son nom vient avant) : les autres pièces gardent leur place")
from app.models import AppSetting
saved = json.loads(db.get(AppSetting, AC.ORDER_SETTING).value)
ok(len(saved) == 4, "l'ordre est enregistré")
photo(real[0].name, ""); db.expire_all()
d = c.get("/art/puzzle", headers=H["pz1"]).json()
ok(d["total"] == 3 and d["pieces"][0]["owned"] and d["pieces"][0]["name"] == real[1].name, "image retirée : la pièce sort du puzzle, l'ordre des autres ne change pas")
photo(real[0].name, "/photos/back-art.webp")
d = c.get("/art/puzzle", headers=H["pz1"]).json()
ok(d["total"] == 4 and not d["pieces"][0]["owned"] and d["pieces"][1]["name"] == real[1].name, "image remise : la pièce reprend sa place")

print("3) PUZZLE D'UN AUTRE JOUEUR")
d = c.get("/art/puzzle?pseudo=pz1", headers=H["pz2"]).json()
ok(d["pseudo"] == "pz1" and not d["mine"] and d["owned"] == 2, "je vois le puzzle de pz1 (ses 2 pièces)")
ok(c.get("/art/puzzle?pseudo=inconnu", headers=H["pz2"]).status_code == 404, "joueur inconnu : 404")
ok(c.get("/art/puzzle?pseudo=pz1", headers=H["pz3"]).status_code == 403, "sans accès aux Art : pas de puzzle des autres non plus")
o = db.query(OwnedCard).filter_by(user_id=U("pz1").id, card_id=art_of(real[1]).id).first(); o.quantity = 0; db.commit()
ok(c.get("/art/puzzle", headers=H["pz1"]).json()["owned"] == 1, "une Art vendue (quantité 0) n'est plus dans mon puzzle")

print("4) IMAGES EN .WEBP (UNE SEULE FOIS)")
db.query(JobRun).filter_by(name=AC.WEBP_LOCK).delete(); db.commit()
p1, p2, p3 = real[4], real[5], real[6]
for p, url in ((p1, "/photos/clement-art.png"), (p2, "/photos/leo-art.jpeg"), (p3, "/photos/inconnu-art.png")):
    GL.set_tier_photo(db.get(Player, p.id), "art", url); db.flush()
db.commit()
n = AC.webp_once(db); db.expire_all()
tp = lambda p: GL.tier_photos(db.get(Player, p.id)).get("art")
ok(n == 2 and tp(p1) == "/photos/clement-art.webp" and tp(p2) == "/photos/leo-art.webp", "les images converties passent en .webp")
ok(tp(p3) == "/photos/inconnu-art.png", "une image sans .webp garde son adresse")
GL.set_tier_photo(db.get(Player, p1.id), "art", "/photos/clement-art.png"); db.commit()
ok(AC.webp_once(db) == 0 and tp(p1) == "/photos/clement-art.png", "une seule fois (verrou)")

print()
print("RÉSULTAT :", "TOUT EST VERT" if not FAILS else "%d ÉCHEC(S)" % len(FAILS))
raise SystemExit(1 if FAILS else 0)
