"""
Test : échanger plusieurs exemplaires d'un coup (branche echange-quantites, 30/11/2026) : give_qty × une carte contre want_qty × une autre.
Lancé par tests/run_tests.py.
"""
from fastapi.testclient import TestClient
from app.main import app
from app.database import SessionLocal
from app import card_levels as CL, swaps as SW
from app.models import User, Card, OwnedCard, Player, Tier
c = TestClient(app); FAILS = []
def ok(cond, msg):
    print(("  OK   " if cond else "  ÉCHEC ") + msg)
    if not cond: FAILS.append(msg)
db = SessionLocal()
H = {p: {"Authorization": "Bearer " + c.post("/auth/register", json={"pseudo": p, "password": "test1234"}).json()["token"]} for p in ("quana", "quanb")}
U = lambda p: (db.expire_all(), db.query(User).filter_by(pseudo=p).first())[1]
def qty(p, card_id):
    db.expire_all(); o = db.query(OwnedCard).filter_by(user_id=U(p).id, card_id=card_id).first(); return o.quantity if o else 0
def setq(p, card_id, q):
    o = db.query(OwnedCard).filter_by(user_id=U(p).id, card_id=card_id).first()
    if o is None: db.add(OwnedCard(user_id=U(p).id, card_id=card_id, quantity=q))
    else: o.quantity = q
    db.commit()
lvl = lambda p, cid: (db.expire_all(), CL.level_of(db, U(p).id, cid))[1]
cards = db.query(Card).join(Player).filter(Card.tier == Tier.commune, Player.poste.notin_(["TROPHEE", "MOMENT", "NUMEROTEE"])).order_by(Player.name).limit(4).all()
X, Y, Z, W = cards
setq("quana", X.id, 8); setq("quanb", Y.id, 6); setq("quana", Z.id, 2); setq("quanb", W.id, 3)
CL.set_level(db, U("quana").id, X.id, 2); CL.set_level(db, U("quana").id, Z.id, 1); db.commit()
prop = lambda g, w, gq, wq, who="quana", to="quanb": c.post("/swaps", json={"to": to, "give_card_id": g.id, "want_card_id": w.id, "give_qty": gq, "want_qty": wq}, headers=H[who])

print("1) PROPOSER 5 CONTRE 5")
r = prop(X, Y, 5, 5)
ok(r.status_code == 200, "5 X contre 5 Y : proposition acceptée par le serveur")
sid = r.json().get("id")
inc = c.get("/swaps", headers=H["quanb"]).json()["incoming"]
ok(inc and inc[0]["give_qty"] == 5 and inc[0]["want_qty"] == 5, "la proposition reçue montre 5 et 5")
ok(prop(X, Y, 9, 1).status_code == 400 and "8" in prop(X, Y, 9, 1).json()["detail"], "en donner plus qu'on n'en a : refus (%s)" % prop(X, Y, 9, 1).json()["detail"])
ok(prop(X, Y, 1, 7).status_code == 400, "en demander plus qu'il n'en a : refus")
ok(prop(X, Y, 0, 1).status_code == 400 and prop(X, Y, 1, SW.MAX_QTY + 1).status_code == 400, "0 ou plus de %d : refus" % SW.MAX_QTY)
ok(prop(X, Y, 5, 5).status_code == 400, "la même proposition deux fois : refus")
ok(prop(X, Y, 1, 1).status_code == 200, "une autre quantité, même cartes : permis")

print("2) ACCEPTER")
r = c.post("/swaps/%s/accept" % sid, headers=H["quanb"])
ok(r.status_code == 200 and r.json()["got_qty"] == 5 and r.json()["gave_qty"] == 5, "échange accepté")
ok(qty("quana", X.id) == 3 and qty("quanb", X.id) == 5, "X : 8 → 3 chez quana, 5 chez quanb")
ok(qty("quanb", Y.id) == 1 and qty("quana", Y.id) == 5, "Y : 6 → 1 chez quanb, 5 chez quana")
ok(lvl("quana", X.id) == 2 and lvl("quanb", X.id) == 0, "il lui reste des X : sa copie évoluée (niveau 2) reste, les 5 partent en copies normales")

print("3) TOUS LES EXEMPLAIRES, AVEC LE NIVEAU")
r = prop(Z, W, 2, 3)
r2 = c.post("/swaps/%s/accept" % r.json()["id"], headers=H["quanb"])
ok(r2.status_code == 200 and qty("quana", Z.id) == 0 and qty("quanb", Z.id) == 2 and qty("quanb", W.id) == 0 and qty("quana", W.id) == 3, "2 Z (tous) contre 3 W (tous)")
ok(lvl("quana", Z.id) == 0 and lvl("quanb", Z.id) == 1, "tous les exemplaires partent : le niveau 1 part avec eux")

print("4) PLUS ASSEZ AU MOMENT D'ACCEPTER")
r = prop(Y, X, 4, 4, who="quana")
setq("quana", Y.id, 3)
r2 = c.post("/swaps/%s/accept" % r.json()["id"], headers=H["quanb"])
ok(r2.status_code == 400 and "4 exemplaires" in r2.json()["detail"] and qty("quanb", X.id) == 5, "quana n'a plus que 3 Y sur 4 : refus, rien ne bouge (%s)" % r2.json().get("detail"))

print("5) ANCIENNE PROPOSITION (SANS QUANTITÉ)")
old = SW.CardSwap(proposer_id=U("quanb").id, target_id=U("quana").id, give_card_id=X.id, want_card_id=Y.id, give_qty=None, want_qty=None)
db.add(old); db.commit()
row = next(s for s in c.get("/swaps", headers=H["quana"]).json()["incoming"] if s["id"] == old.id)
ok(row["give_qty"] == 1 and row["want_qty"] == 1, "quantités vides = 1")
r = c.post("/swaps/%s/accept" % old.id, headers=H["quana"])
ok(r.status_code == 200 and qty("quanb", X.id) == 4 and qty("quana", X.id) == 4, "acceptée : 1 contre 1")

print()
print("RÉSULTAT :", "TOUT EST VERT" if not FAILS else "%d ÉCHEC(S)" % len(FAILS))
raise SystemExit(1 if FAILS else 0)
