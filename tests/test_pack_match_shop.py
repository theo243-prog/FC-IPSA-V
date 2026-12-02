"""
Test (branche packs-match-shop, 02/12/2026, demandé par Théo) : le pack match en vente au shop, 75 crédits, 3 achats par jour au plus
(heure de Paris), promotions appliquées, sans toucher aux 10 packs gagnés par jour en 1v1. Lancé par tests/run_tests.py.
"""
import json
from datetime import datetime, timedelta
from fastapi.testclient import TestClient
from app.main import app
from app.database import SessionLocal
from app import missions, game_logic, events
from app.models import User
c = TestClient(app); FAILS = []
def ok(cond, msg):
    print(("  OK   " if cond else "  ÉCHEC ") + msg)
    if not cond: FAILS.append(msg)
db = SessionLocal(); A = {"X-Admin-Key": "k"}
def mk(p, credits):
    t = c.post("/auth/register", json={"pseudo": p, "password": "test1234"}).json()["token"]
    u = db.query(User).filter_by(pseudo=p).first(); u.credits = credits; db.commit()
    return {"Authorization": "Bearer " + t}
U = lambda p: (db.expire_all(), db.query(User).filter_by(pseudo=p).first())[1]
H, P = mk("pmsa", 1000), mk("pmsb", 100)
item = lambda h=None: next((x for x in c.get("/shop/items", headers=h or {}).json() if x["pack_type"] == "match"), None)

print("1) EN VENTE : 75 CRÉDITS, 3 PAR JOUR")
it = item()
ok(it and it["price"] == 75 and it["daily_max"] == 3 and it["left_today"] == 3, "le pack match est au shop (sans compte : 3 restants) — %s" % it)
ok(item(H)["left_today"] == 3, "connecté : encore 3 aujourd'hui")
tok0, cr0 = U("pmsa").pack_state.match_pack_tokens, U("pmsa").credits
for k in range(3):
    r = c.post("/shop/buy", json={"item": "pack_match"}, headers=H)
    ok(r.status_code == 200, "achat %d : accepté" % (k + 1))
u = U("pmsa")
ok(u.credits == cr0 - 225 and u.pack_state.match_pack_tokens == tok0 + 3, "3 achats : -225 crédits, 3 packs match de plus")
ok(item(H)["left_today"] == 0 and item(H)["bought_today"] == 3, "plus rien aujourd'hui")
r = c.post("/shop/buy", json={"item": "pack_match"}, headers=H)
ok(r.status_code == 400 and "3 packs match" in r.json()["detail"] and U("pmsa").credits == cr0 - 225, "4e achat : refusé, rien retiré — %s" % r.json().get("detail"))
ok(c.post("/shop/buy", json={"item": "pack_classique"}, headers=H).status_code == 200, "les autres packs restent sans limite")

print("2) PAS ASSEZ DE CRÉDITS")
c.post("/shop/buy", json={"item": "pack_match"}, headers=P)
r = c.post("/shop/buy", json={"item": "pack_match"}, headers=P)
ok(r.status_code == 400 and "crédits" in r.json()["detail"] and U("pmsb").credits == 25, "100 crédits : un achat puis refus (25 restants)")
ok(item(P)["left_today"] == 2, "un achat refusé ne compte pas dans les 3 du jour")

print("3) OUVERTURE")
r = c.post("/pack/open", json={"pack_type": "match"}, headers=H)
ok(r.status_code == 200 and len(r.json().get("cards_won", [])) == 3, "le pack acheté s'ouvre (3 cartes)")
ok(U("pmsa").pack_state.match_pack_tokens == tok0 + 2, "un pack de moins")

print("4) LES 10 PACKS GAGNÉS EN 1V1 NE BOUGENT PAS")
u = U("pmsa")
ok(missions.daily_count(db, u, "duel_packs") == 0, "acheter ne compte pas dans les packs gagnés en 1v1")

print("5) LENDEMAIN")
r = missions._row(db, u); r.day = (game_logic.today_paris() - timedelta(days=1)).isoformat(); db.commit()
ok(item(H)["left_today"] == 3, "le lendemain : de nouveau 3")
ok(c.post("/shop/buy", json={"item": "pack_match"}, headers=H).status_code == 200, "achat possible le lendemain")

print("6) PROMOTION DU SHOP")
r = c.post("/admin/event", json={"kind": "shop_discount", "percent": 20, "start_in_hours": 0, "duration_hours": 2}, headers=A)
ok(r.status_code == 200, "promotion -20 % lancée")
ok(item(H)["price"] == events.shop_price(db, 75) and item(H)["price"] < 75, "prix réduit au shop : %s" % item(H)["price"])
cr = U("pmsa").credits
c.post("/shop/buy", json={"item": "pack_match"}, headers=H)
ok(U("pmsa").credits == cr - events.shop_price(db, 75), "payé au prix réduit")
ok(c.post("/admin/event", json={"kind": "free_pack", "pack": "match", "per_day": 1, "start_in_hours": 0, "duration_hours": 2}, headers=A).status_code == 422, "le pack match reste hors des packs gratuits du jour")

print("7) PLUSIEURS PACKS EN UN CLIC (branche shop-quantite)")
Q = mk("pmsq", 100000)
unit = lambda k: next(x for x in c.get("/shop/items", headers=Q).json() if x["pack_type"] == k)["price"]
u = U("pmsq"); t0, cr0 = u.pack_state.shop_pack_tokens, u.credits
r = c.post("/shop/buy", json={"item": "pack_classique", "quantity": 5}, headers=Q)
u = U("pmsq")
ok(r.status_code == 200 and r.json()["quantity"] == 5 and r.json()["paid"] == 5 * unit("classique"), "5 packs classiques d'un coup : payé 5 × le prix (%s)" % r.json())
ok(u.pack_state.shop_pack_tokens == t0 + 5 and u.credits == cr0 - 5 * unit("classique"), "5 packs de plus, crédits retirés une fois")
m0 = u.pack_state.match_pack_tokens
r = c.post("/shop/buy", json={"item": "pack_match", "quantity": 4}, headers=Q)
ok(r.status_code == 400 and "3" in r.json()["detail"] and U("pmsq").pack_state.match_pack_tokens == m0, "4 packs match d'un coup : refusé (3 par jour), rien ne bouge — %s" % r.json().get("detail"))
r = c.post("/shop/buy", json={"item": "pack_match", "quantity": 3}, headers=Q)
ok(r.status_code == 200 and U("pmsq").pack_state.match_pack_tokens == m0 + 3 and item(Q)["left_today"] == 0, "3 packs match d'un coup : acceptés, plus rien aujourd'hui")
for bad in (0, -2, 51):
    ok(c.post("/shop/buy", json={"item": "pack_classique", "quantity": bad}, headers=Q).status_code == 400, "quantité %d refusée" % bad)
R = mk("pmsr", 20)          # promotion -20 % encore en cours : 3 classiques = 24 > 20, 1 classique = 8
r = c.post("/shop/buy", json={"item": "pack_classique", "quantity": 3}, headers=R)
ok(r.status_code == 400 and "crédits" in r.json()["detail"] and U("pmsr").credits == 20 and U("pmsr").pack_state.shop_pack_tokens == 0, "pas assez pour 3 : tout ou rien, rien retiré")
ok(c.post("/shop/buy", json={"item": "pack_classique"}, headers=R).status_code == 200, "sans quantité : 1 pack, comme avant")

print()
print("RÉSULTAT :", "TOUT EST VERT" if not FAILS else "%d ÉCHEC(S)" % len(FAILS))
raise SystemExit(1 if FAILS else 0)
