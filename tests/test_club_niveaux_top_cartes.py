"""
Test : niveaux des cartes du club (Facile 0-1, Normal 1-3, Difficile 3-5, seulement les cartes qui évoluent), nouveaux coûts des niveaux
(communes ÷3, éditions au prix des rares) et cartes les plus fortes du Panthéon (top 3, top 100, propriétaires, secrète masquée,
jamais un compte de test). Lancé par tests/run_tests.py.
"""
import json
import random

from fastapi.testclient import TestClient
from app.main import app
from app.database import SessionLocal
from app import club as CL, card_levels as LV, duel_engine as DE, game_logic as GL, pantheon as PA
from app.models import User, Card, Player, OwnedCard, Tier
c = TestClient(app); A = {"X-Admin-Key": "k"}; FAILS = []
def ok(cond, msg):
    print(("  OK   " if cond else "  ÉCHEC ") + msg)
    if not cond: FAILS.append(msg)
db = SessionLocal()
card = lambda n, t: db.query(Card).join(Player).filter(Player.name == n, Card.tier == Tier(t)).first()
U = lambda p: (db.expire_all(), db.query(User).filter_by(pseudo=p).first())[1]
for p in db.query(Player).all():                       # des épiques, des légendaires et une édition pour tout l'effectif
    for t in ("epique", "legendaire", "halloween"):
        if card(p.name, t) is None: db.add(Card(player_id=p.id, tier=Tier(t), vitesse=0, tir=0))
db.commit()

print("1) LE CLUB A DES CARTES ÉVOLUÉES")
CL.RNG = random.Random(7)
rng = random.Random(3); seen = {k: set() for k in CL.LEVELS}; never_epic = True
for _ in range(60):
    for k in CL.LEVELS:
        spec = CL.generate_team(db, k, rng)
        by_id = {x.id: x for x in db.query(Card).filter(Card.id.in_([s["card_id"] for s in spec["slots"]])).all()}
        for s in spec["slots"]:
            cd = by_id[s["card_id"]]
            if LV.group_of(cd) is None: never_epic &= s["level"] == 0
            else: seen[k].add(s["level"])
ok(seen["facile"] <= {0, 1} and seen["normal"] <= {1, 2, 3} and seen["difficile"] <= {3, 4, 5}, "niveaux tirés : Facile 0-1, Normal 1-3, Difficile 3-5 (%s)" % {k: sorted(v) for k, v in seen.items()})
ok(seen["facile"] == {0, 1} and seen["difficile"] == {3, 4, 5}, "toutes les valeurs de la plage sortent")
ok(never_epic, "épiques et légendaires du club : jamais de niveau")

H = {p: {"Authorization": "Bearer " + c.post("/auth/register", json={"pseudo": p, "password": "test1234"}).json()["token"]} for p in ("ana", "bob", "cyr", "tst")}
t = U("tst"); t.is_test = True; db.commit()
g = c.get("/club", headers=H["ana"]).json(); lv = {x["level"]: x for x in g["levels"]}
fac = lv["facile"]["team"]["cards"]
ok(all("level" in cd for cd in fac) and all(cd["level"] in (0, 1) for cd in fac), "/club renvoie le niveau de chaque carte du club")
up = [cd for cd in fac if cd["level"]]
ok(all(cd["display_note"]["value"] == cd["base_note"] + LV.note_bonus(cd["level"]) for cd in up), "la note affichée d'une carte du club compte son niveau")
row = CL.team_of_day(db, "difficile"); lvls = CL._team_levels(row)
side = CL.club_side(db, "difficile", row)[0]
order = [s["card_id"] for s in json.loads(row.slots)]
m_ok = [m["level"] for m in side["members"]] == [lvls[cid] for cid in order] and any(m["level"] >= 3 for m in side["members"]) == any(v >= 3 for v in lvls.values())
ok(m_ok, "le moteur reçoit les niveaux des cartes du club")
# une ancienne équipe (sans niveaux) en reçoit une seule fois, enregistrés
old = CL.team_of_day(db, "normal"); sl = json.loads(old.slots)
for s in sl: s.pop("level", None)
old.slots = json.dumps(sl); db.commit()
a = CL._team_levels(CL.team_of_day(db, "normal")); b = CL._team_levels(CL.team_of_day(db, "normal"))
ok(all("level" in s for s in json.loads(CL.team_of_day(db, "normal").slots)) and a == b, "équipe tirée avant la mise en ligne : niveaux ajoutés une fois, toujours les mêmes")

print("2) NOUVEAUX COÛTS DES NIVEAUX")
ok(LV.COSTS["commune"] == [5, 10, 20, 35, 50] and LV.DUPES_REQUIRED["commune"] == [2, 4, 8, 15, 30], "communes : 5/10/20/35/50 crédits, 2/4/8/15/30 doublons")
ok(LV.COSTS["edition"] == LV.COSTS["rare"] and LV.DUPES_REQUIRED["edition"] == [1, 3, 5, 8, 10], "éditions : crédits des rares, doublons inchangés")
u = U("bob"); cm = card("Hugo", "commune"); db.add(OwnedCard(user_id=u.id, card_id=cm.id, quantity=3)); u.credits = 100; db.commit()
r = c.post("/cards/%s/evolve" % cm.id, headers=H["bob"])
db.expire_all(); u = U("bob")
ok(r.status_code == 200 and u.credits == 95 and db.query(OwnedCard).filter_by(user_id=u.id, card_id=cm.id).first().quantity == 1, "commune niveau 1 : 2 doublons et 5 crédits")

print("3) PANTHÉON : CARTES LES PLUS FORTES")
c.post("/admin/feature-settings", json={"feature": "pantheon", "public": True}, headers=A)
ra = card("Lucas", "rare"); ed = card("Enzo", "halloween"); lg = card("Nathan", "legendaire")
for p, cd, lvl in (("ana", ra, 5), ("cyr", ed, 4), ("bob", lg, 0), ("cyr", lg, 0), ("tst", ra, 5)):
    uu = U(p); db.add(OwnedCard(user_id=uu.id, card_id=cd.id, quantity=1)); db.commit()
    if lvl: LV.set_level(db, uu.id, cd.id, lvl); db.commit()
sc = card("Mathis", "secrete") or Card(player_id=card("Mathis", "commune").player_id, tier=Tier.secrete, vitesse=0, tir=0)
db.add(sc); db.commit(); db.add(OwnedCard(user_id=U("bob").id, card_id=sc.id, quantity=1)); db.commit()
p = c.get("/pantheon", headers=H["ana"]).json()["strongest"]
ok(len(p) == 3 and p[0]["note"] == 100 and p[0]["owners"] == ["ana"] and p[0]["card"]["level"] == 5 and p[0]["card"]["display_note"]["value"] == 100,
   "1re : la rare niveau 5 d'ana, 85 + 15 = 100 (le compte de test qui a la même n'apparaît pas)")
ok(p[1]["note"] == 96 and p[1]["owners"] == ["cyr"], "2e : l'édition niveau 4 de cyr (85 + 11 = 96)")
full = c.get("/pantheon/strongest-cards", headers=H["ana"]).json()
items = full["items"]; notes = [x["note"] for x in items]
ok(full["top"] == 100 and len(items) <= 100 and notes == sorted(notes, reverse=True), "top 100 trié de la plus forte à la plus faible")
leg = [x for x in items if x["tier"] == "legendaire" and x["card"] and x["card"]["player_name"] == "Nathan"]
ok(len(leg) == 1 and leg[0]["owners"] == ["bob", "cyr"], "une légendaire possédée par 2 joueurs à la même note : une ligne, 2 propriétaires")
sec = [x for x in items if x["tier"] == "secrete"]
ok(sec and sec[0]["hidden"] and sec[0]["card"] is None and "Mathis" not in json.dumps(sec[0]), "secrète que ana n'a pas : masquée")
sec_b = [x for x in c.get("/pantheon/strongest-cards", headers=H["bob"]).json()["items"] if x["tier"] == "secrete"]
ok(sec_b and not sec_b[0]["hidden"] and sec_b[0]["card"]["player_name"], "bob, qui l'a, la voit")
ok("tst" not in json.dumps(full), "jamais un compte de test")
ok(not any(x["tier"] in ("art", "numerotee", "saison") for x in items), "ni Art, ni numérotée, ni trophée")
ok(c.get("/pantheon/strongest-cards", headers=H["ana"], params={"limit": 2}).json()["items"].__len__() == 2 and c.get("/pantheon/strongest-cards").status_code == 401, "limite respectée ; sans compte : 401")
c.post("/admin/feature-settings", json={"feature": "pantheon", "public": False}, headers=A)
ok(c.get("/pantheon/strongest-cards", headers=H["bob"]).status_code == 403, "Panthéon fermé : 403")

print(); print("BILAN (club évolué, coûts des niveaux, cartes les plus fortes) :", "TOUT EST VERT" if not FAILS else f"{len(FAILS)} ÉCHEC(S) : {FAILS}")
