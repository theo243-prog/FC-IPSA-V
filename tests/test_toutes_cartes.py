"""
Test : un compte « toutes les cartes » (administration) possède d'office chaque carte du jeu et reçoit chaque nouvelle carte.
Lancé par tests/run_tests.py.
"""
from fastapi.testclient import TestClient
from app.main import app
from app.database import SessionLocal
from app import all_cards as AC, game_logic
from app.models import User, Card, Player, OwnedCard, Tier
c = TestClient(app); FAILS = []
def ok(cond, msg):
    print(("  OK   " if cond else "  ÉCHEC ") + msg)
    if not cond: FAILS.append(msg)
db = SessionLocal(); A = {"X-Admin-Key": "k"}
def mk(p):
    t = c.post("/auth/register", json={"pseudo": p, "password": "test1234"}).json()["token"]
    return {"Authorization": "Bearer " + t}
H = {"tout1": mk("tout1"), "autre": mk("autre1")}
uid = lambda p: (db.expire_all(), db.query(User).filter_by(pseudo=p).first().id)[1]
def owned(p):
    db.expire_all(); return {o.card_id: o.quantity for o in db.query(OwnedCard).filter_by(user_id=uid(p)).all() if o.quantity > 0}
def expected():
    db.expire_all()
    up = {k for k in game_logic.EDITION_TIERS if game_logic.edition_status(db, k) == "upcoming"}
    return {cd.id for cd in db.query(Card).all() if cd.tier not in (Tier.saison, Tier.numerotee) and cd.tier.value not in up}

# des cartes qui ne doivent jamais être données : un trophée de saison et un exemplaire numéroté
tp = Player(name="Champion de test (11/2026)", poste="TROPHEE"); db.add(tp); db.flush(); db.add(Card(player_id=tp.id, tier=Tier.saison, vitesse=0, tir=0))
lucas_c = db.query(Card).join(Player).filter(Player.name == "Lucas", Card.tier == Tier.commune).first()
db.add(OwnedCard(user_id=uid("tout1"), card_id=lucas_c.id, quantity=3)); db.commit()
c.post("/admin/series-create", json={"title": "Série test", "subject": "Lucas", "total": 2}, headers=A)

print("1) ACTIVER")
ok(c.post("/admin/all-cards", json={"pseudo": "tout1"}).status_code in (401, 403), "clé admin obligatoire")
ok(c.post("/admin/all-cards", json={"pseudo": "personne"}, headers=A).status_code == 404, "pseudo inconnu : 404")
r = c.post("/admin/all-cards", json={"pseudo": "tout1", "enabled": True}, headers=A)
o, exp = owned("tout1"), expected()
ok(r.status_code == 200 and r.json()["cards_given"] == len(exp) - 1, "toutes les cartes données d'un coup (%s sur %d)" % (r.json().get("cards_given"), len(exp)))
ok(exp <= set(o), "le compte possède chaque carte du jeu")
db.expire_all()
ok(not any(db.get(Card, cid).tier in (Tier.saison, Tier.numerotee) for cid in o), "jamais de trophée ni d'exemplaire numéroté")
ok(o[lucas_c.id] == 3, "une carte déjà possédée garde sa quantité (3)")
ok(not owned("autre1"), "les autres comptes ne reçoivent rien")
ok([a["pseudo"] for a in c.get("/admin/all-cards", headers=A).json()["accounts"]] == ["tout1"], "liste des comptes")

print("2) UNE NOUVELLE CARTE SORT")
c.post("/admin/create-unique-card", json={"name": "Nouveau Test", "tier": "rare", "poste": "ATT"}, headers=A)
new1 = db.query(Card).join(Player).filter(Player.name == "Nouveau Test").first()
ok(new1.id not in owned("tout1"), "pas encore donnée avant la vérification")
c.get("/me", headers=H["tout1"])
ok(owned("tout1").get(new1.id) == 1, "donnée à la visite suivante du compte (/me)")
c.post("/admin/create-unique-card", json={"name": "Nouveau Test 2", "tier": "epique", "poste": "DEF"}, headers=A)
new2 = db.query(Card).join(Player).filter(Player.name == "Nouveau Test 2").first()
AC.tick(db)
ok(owned("tout1").get(new2.id) == 1, "donnée par la tâche de fond (moins d'une minute)")
ok(new2.id not in owned("autre1"), "pas aux autres comptes")

print("3) CARTE VENDUE, ÉDITION À VENIR")
db.query(OwnedCard).filter_by(user_id=uid("tout1"), card_id=new1.id).update({"quantity": 0}); db.commit()
c.get("/me", headers=H["tout1"])
ok(owned("tout1").get(new1.id) == 1, "une carte partie revient")
real = game_logic.edition_status
ed = next((t for t in game_logic.EDITION_TIERS if db.query(Card).filter(Card.tier == t).count()), None)
if ed:
    ed_cards = [cd.id for cd in db.query(Card).filter(Card.tier == ed).all()]
    db.query(OwnedCard).filter(OwnedCard.user_id == uid("tout1"), OwnedCard.card_id.in_(ed_cards)).delete(synchronize_session=False); db.commit()
    game_logic.edition_status = lambda d, k: "upcoming" if k == ed else real(d, k)
    AC.tick(db)
    ok(not set(ed_cards) & set(owned("tout1")), "édition pas encore commencée (%s) : rien avant son ouverture" % ed)
    game_logic.edition_status = real
    AC.tick(db)
    ok(set(ed_cards) <= set(owned("tout1")), "à son ouverture : ses cartes arrivent")

print("4) ARRÊTER, SUPPRIMER")
r = c.post("/admin/all-cards", json={"pseudo": "tout1", "enabled": False}, headers=A)
ok(r.status_code == 200 and c.get("/admin/all-cards", headers=A).json()["accounts"] == [], "décoché : retiré de la liste")
c.post("/admin/create-unique-card", json={"name": "Nouveau Test 3", "tier": "rare", "poste": "MC"}, headers=A)
new3 = db.query(Card).join(Player).filter(Player.name == "Nouveau Test 3").first()
c.get("/me", headers=H["tout1"]); AC.tick(db)
ok(new3.id not in owned("tout1") and new1.id in owned("tout1"), "plus rien de nouveau, les cartes déjà données restent")
c.post("/admin/all-cards", json={"pseudo": "autre1"}, headers=A)
c.post("/admin/delete-user", json={"pseudo": "autre1"}, headers=A)
db.expire_all(); ok(AC.account_ids(db) == [], "compte supprimé : retiré de la liste")

print()
print("RÉSULTAT :", "TOUT EST VERT" if not FAILS else "%d ÉCHEC(S)" % len(FAILS))
raise SystemExit(1 if FAILS else 0)
