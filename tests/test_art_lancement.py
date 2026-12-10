"""
Test (branche art-lancement, 10/12/2026, demandé par Théo) : l'animation de lancement des cartes Art. À la première visite d'un
compte qui a accès aux Art, /me renvoie art_launch {show}, GET /art/launch donne le puzzle COMPLET (images seules, jamais de nom)
et les pièces déjà possédées ; POST /art/launch/seen la marque vue (une fois par compte) ; l'admin peut la rejouer.
Lancé par tests/run_tests.py.
"""
from fastapi.testclient import TestClient
from app.main import app
from app.database import SessionLocal
from app import game_logic as GL
from app.models import User, Player, Card, Tier, OwnedCard
c = TestClient(app); A = {"X-Admin-Key": "k"}; FAILS = []
def ok(cond, msg):
    print(("  OK   " if cond else "  ÉCHEC ") + msg)
    if not cond: FAILS.append(msg)
db = SessionLocal()
H = {p: {"Authorization": "Bearer " + c.post("/auth/register", json={"pseudo": p, "password": "test1234"}).json()["token"]} for p in ("al1", "al2", "al3")}
U = lambda p: (db.expire_all(), db.query(User).filter_by(pseudo=p).first())[1]
me = lambda p: c.get("/me", headers=H[p]).json()
real = sorted((p for p in db.query(Player).all() if GL.card_kind(p) == "joueur" and not p.unique_card), key=lambda p: p.name.lower())

print("1) ACCÈS")
ok(c.get("/art/launch").status_code == 401, "sans compte : refusé")
ok(c.get("/art/launch", headers=H["al1"]).status_code == 403, "sans accès aux Art : refusé")
ok(me("al1").get("art_launch") is None, "sans accès : rien à montrer")
c.post("/admin/feature-settings", json={"feature": "art", "allowed": ["al1", "al2"]}, headers=A)
ok(me("al1").get("art_launch") is None, "avec accès mais aucune carte Art : rien à montrer")

print("2) LE PUZZLE COMPLET")
for p in real[:3]:
    c.post("/admin/set-player-photo", json={"player_name": p.name, "photo_url": "/photos/%s-art.webp" % p.id, "tier": "art"}, headers=A)
ok(me("al1").get("art_launch") == {"show": True}, "avec accès et des cartes Art : l'animation est à montrer")
db.expire_all()
art = db.query(Card).filter(Card.tier == Tier.art, Card.player_id == real[1].id).first()
db.add(OwnedCard(user_id=U("al1").id, card_id=art.id, quantity=1)); db.commit()
d = c.get("/art/launch", headers=H["al1"]).json()
ok(d["total"] == 3 and len(d["pieces"]) == 3 and all(x["photo"] for x in d["pieces"]), "toutes les pièces avec leur image (puzzle complet)")
ok(all(set(x) == {"photo", "owned"} for x in d["pieces"]), "jamais de nom ni d'identifiant de carte")
ok(d["owned"] == 1 and [x["owned"] for x in d["pieces"]] == [False, True, False], "mes pièces sont signalées, dans l'ordre du puzzle")
ok(d["one_in"] >= 1 and d["pity_packs"] == 40, "la chance et la garantie sont renvoyées pour le texte")

print("3) UNE SEULE FOIS")
ok(c.post("/art/launch/seen", headers=H["al1"]).status_code == 200, "marquée vue")
c.post("/art/launch/seen", headers=H["al1"])
ok(me("al1").get("art_launch") is None, "vue : plus rien à montrer")
ok(me("al2").get("art_launch") == {"show": True}, "un autre compte la verra toujours")
ok(c.post("/admin/art-launch-reset", json={"pseudo": "al1"}, headers=A).status_code == 200, "l'admin la rejoue")
ok(me("al1").get("art_launch") == {"show": True}, "rejouée à la prochaine visite")
ok(c.post("/admin/art-launch-reset", json={"pseudo": "inconnu"}, headers=A).status_code == 404, "pseudo inconnu : 404")
ok(c.post("/art/launch/seen").status_code == 401, "sans compte : refusé")

print("4) OUVERTURE À TOUS")
ok(me("al3").get("art_launch") is None, "al3 sans accès : rien")
c.post("/admin/feature-settings", json={"feature": "art", "public": True}, headers=A)
ok(me("al3").get("art_launch") == {"show": True}, "fonction ouverte à tous : al3 la verra à sa visite")

print()
print("RÉSULTAT :", "TOUT EST VERT" if not FAILS else "%d ÉCHEC(S)" % len(FAILS))
raise SystemExit(1 if FAILS else 0)
