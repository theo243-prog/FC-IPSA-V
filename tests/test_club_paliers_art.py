"""
Test : paliers 15 000 (pack légendaire) et 20 000 (pack Art) de l'objectif du club, et le pack Art (réserve, ouverture, repli).
Lancé par tests/run_tests.py.
"""
import json
import random
from datetime import datetime
from fastapi.testclient import TestClient
from app.main import app
from app.database import SessionLocal
from app import battlepass as BP, edition_packs as EP, pass_catalog as P, art_cards as AC, game_logic as GL
from app.models import User, Card, Player, OwnedCard, Tier, AppSetting
c = TestClient(app); A = {"X-Admin-Key": "k"}; FAILS = []
def ok(cond, msg):
    print(("  OK   " if cond else "  ÉCHEC ") + msg)
    if not cond: FAILS.append(msg)
NOW = [datetime(2026, 12, 13, 10, 0)]; BP.now_paris = lambda: NOW[0]
db = SessionLocal()
def mk(p):
    t = c.post("/auth/register", json={"pseudo": p, "password": "test1234"}).json()["token"]; return {"Authorization": "Bearer " + t}
U = lambda p: (db.expire_all(), db.query(User).filter_by(pseudo=p).first())[1]
H = {p: mk(p) for p in ("cpa1", "cpa2", "cpa3")}
claim = lambda p, i: c.post("/pass/claim", json={"track": "club", "level": i}, headers=H[p])

print("1) LES PALIERS")
tiers = c.get("/pass", headers=H["cpa1"]).json()["current"]["club"]["tiers"]
ok([t["goal"] for t in tiers][-3:] == [10000, 15000, 20000] and len(tiers) == 12, "12 paliers : 10 000, puis 15 000 et 20 000")
ok(tiers[10]["label"] == "1 pack légendaire" and "pack Art" in tiers[11]["label"], "libellés : %s / %s" % (tiers[10]["label"], tiers[11]["label"]))
ok("autocollants" in tiers[9]["label"].lower() and "autocollants" not in tiers[11]["label"].lower(), "les autocollants du club restent au palier 10 000")
db.add(AppSetting(key="pass_club_goals", value=json.dumps([100, 200, 300, 400, 500, 600, 700, 800, 900, 1000]))); db.commit()
ok(BP.club_goals(db) == [100, 200, 300, 400, 500, 600, 700, 800, 900, 1000, 15000, 20000], "paliers réglés à la main (10) : 15 000 et 20 000 s'ajoutent")
db.query(AppSetting).filter_by(key="pass_club_goals").delete(); db.commit()

print("2) PALIER 15 000 : PACK LÉGENDAIRE")
ok(claim("cpa1", 10).status_code == 400, "pas encore atteint : refusé")
c.post("/admin/pass-club", json={"packs": 20000}, headers=A)
field = GL.PACK_TYPES["legendaire"]["token_field"]; b = getattr(U("cpa1").pack_state, field)
r = claim("cpa1", 10)
ok(r.status_code == 200 and r.json()["reward"]["pack"] == "legendaire" and getattr(U("cpa1").pack_state, field) == b + 1, "un jeton de pack légendaire")
ok(claim("cpa1", 10).status_code == 400, "réclamer deux fois : refusé")

print("3) PALIER 20 000 : PACK ART")
real = [p for p in db.query(Player).order_by(Player.name).all() if GL.card_kind(p) == "joueur" and not p.unique_card]
for i, p in enumerate(real[:3]):
    c.post("/admin/set-player-photo", json={"player_name": p.name, "photo_url": "/photos/cpa%d-art.webp" % i, "tier": "art"}, headers=A)
c.post("/admin/feature-settings", json={"feature": "art", "allowed": ["cpa1", "cpa2"]}, headers=A)
db.expire_all(); arts = {x.id for x in AC.pool(db)}
ok(len(arts) == 3, "3 cartes Art dans le tirage")
r = claim("cpa1", 11)
ok(r.status_code == 200 and r.json()["reward"].get("art_pack") == 1, "palier récupéré : 1 pack Art")
packs = c.get("/me", headers=H["cpa1"]).json()["edition_packs"]
ok(len(packs) == 1 and packs[0]["edition"] == "art" and packs[0]["size"] == 3, "le pack Art est dans la réserve (/me)")
first = sorted(arts)[0]
o = GL.get_or_create_owned(db, U("cpa1"), db.get(Card, first)); o.quantity = 1; db.commit()      # il a déjà une des 3 Art
EP.RNG = random.Random(3)
cr0 = U("cpa1").credits
r = c.post("/pack/open", json={"pack_type": "edition", "edition_pack_id": packs[0]["id"]}, headers=H["cpa1"])
won = r.json()["cards_won"] if r.status_code == 200 else []
art_won = [x for x in won if x["tier"] == "art"]
ok(r.status_code == 200 and len(won) == 3 and len({x["id"] for x in won}) == 3, "ouverture : 3 cartes différentes")
ok(len(art_won) == 1 and art_won[0]["id"] in arts and art_won[0]["id"] != first, "exactement une carte Art, une qu'il n'avait pas")
ok(r.json()["credits_won"] >= 1 and U("cpa1").credits == cr0 + r.json()["credits_won"], "des crédits comme un pack")
ok(c.get("/me", headers=H["cpa1"]).json()["edition_packs"] == [], "le pack a quitté la réserve")
ok(db.query(AC.ArtDraw).filter_by(user_id=U("cpa1").id).count() == 1, "le tirage de l'Art est noté")

r = c.post("/pass/claim-all", json={}, headers=H["cpa2"]).json()
ok(r["summary"]["art_packs"] == 1 and r["summary"]["packs"].get("legendaire") == 1, "« Récupérer tout » annonce le pack Art et le pack légendaire")

print("4) SANS CARTE ART : UN PACK ULTRA À LA PLACE")
c.post("/pass/claim", json={"track": "club", "level": 11}, headers=H["cpa3"])          # cpa3 n'a pas accès aux Art
pid = c.get("/me", headers=H["cpa3"]).json()["edition_packs"][0]["id"]
u0 = U("cpa3").pack_state.ultra_pack_tokens
r = c.post("/pack/open", json={"pack_type": "edition", "edition_pack_id": pid}, headers=H["cpa3"])
ok(r.status_code == 400 and "pack ultra" in r.json()["detail"] and U("cpa3").pack_state.ultra_pack_tokens == u0 + 1 and c.get("/me", headers=H["cpa3"]).json()["edition_packs"] == [],
   "sans accès aux Art : le pack devient un pack ultra")

db.close()
print(); print("BILAN (paliers du club, pack Art) :", "TOUT EST VERT" if not FAILS else f"{len(FAILS)} ÉCHEC(S) : {FAILS}")
