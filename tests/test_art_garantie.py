"""
Test (branche art-premiere-garantie, 09/12/2026, demandé par Théo) : cartes Art à 1 chance sur 400 et première Art garantie
au 40e pack ouvert sans en avoir jamais eu (seulement la première, seulement avec accès). Lancé par tests/run_tests.py.
"""
import random

from fastapi.testclient import TestClient
from app.main import app
from app.database import SessionLocal
from app import game_logic as GL, art_cards as AC, profiles
from app.models import User, Player, Card, Tier, OwnedCard
c = TestClient(app); A = {"X-Admin-Key": "k"}; FAILS = []
def ok(cond, msg):
    print(("  OK   " if cond else "  ÉCHEC ") + msg)
    if not cond: FAILS.append(msg)
db = SessionLocal()
for p in ("pity", "riche", "acheteur"):
    c.post("/auth/register", json={"pseudo": p, "password": "test1234"})
U = lambda p: (db.expire_all(), db.query(User).filter_by(pseudo=p).first())[1]
real = [p for p in db.query(Player).order_by(Player.name).all() if GL.card_kind(p) == "joueur" and not p.unique_card]
for i, p in enumerate(real[:3]):
    c.post("/admin/set-player-photo", json={"player_name": p.name, "photo_url": "/photos/g%d-art.webp" % i, "tier": "art"}, headers=A)
db.expire_all()

class Never(random.Random):           # le hasard ne donne jamais d'Art
    def random(self): return 0.99999
AC.RNG = Never()

def open_packs(who, n):
    u = U(who); u.pack_state.stored_packs = 99; db.commit()
    out = []
    for _ in range(n):
        out.append(GL.open_pack_for_user(db, U(who), "free")["cards_won"])
    return out
n_art = lambda packs: sum(1 for pk in packs for x in pk if x.tier == Tier.art)
pity = lambda who: profiles._counter(db, U(who).id, AC.PITY_KEY)

print("1) CHANCE PAR DÉFAUT")
ok(AC.ONE_IN == 400 and AC.one_in(db) == 400, "1 chance sur 400 par carte tirée")
ok(AC.PITY_PACKS == 40, "première Art garantie au 40e pack")

print("2) SANS ACCÈS : RIEN NE COMPTE")
ok(n_art(open_packs("pity", 45)) == 0 and pity("pity") == 0, "fonction en essai sans accès : ni Art ni compteur")

print("3) AVEC ACCÈS : LA PREMIÈRE ART ARRIVE AU 40e PACK")
c.post("/admin/feature-settings", json={"feature": "art", "allowed": ["pity", "riche", "acheteur"]}, headers=A)
ok(n_art(open_packs("pity", 39)) == 0 and pity("pity") == 39, "39 packs sans chance : pas d'Art (compteur 39)")
last = open_packs("pity", 1)[0]
ok(sum(1 for x in last if x.tier == Tier.art) == 1, "40e pack : exactement une carte Art")
ok(AC.has_had_art(db, U("pity")) and db.query(AC.ArtDraw).filter_by(user_id=U("pity").id).count() == 1, "le tirage est noté comme un Art normal")
ok(n_art(open_packs("pity", 45)) == 0, "ensuite, plus de garantie : 45 packs sans chance, pas d'Art")

print("4) DÉJÀ UNE ART : PAS DE GARANTIE")
art = db.query(Card).filter(Card.tier == Tier.art).first()
db.add(OwnedCard(user_id=U("acheteur").id, card_id=art.id, quantity=1)); db.commit()
ok(n_art(open_packs("acheteur", 41)) == 0 and pity("acheteur") == 0, "une Art achetée ou échangée compte comme la première")

print("5) LE HASARD AVANT LA GARANTIE")
class Once(random.Random):
    n = 0
    def random(self):
        Once.n += 1
        return 0.0 if Once.n == 1 else 0.99999
AC.RNG = Once()
first = open_packs("riche", 1)
AC.RNG = Never()
ok(n_art(first) == 1 and n_art(open_packs("riche", 45)) == 0, "Art tirée par chance au 1er pack : pas de deuxième garantie")

print("6) VUE ADMIN")
v = c.get("/admin/art", headers=A).json()
ok(v.get("premiere_garantie_au_pack") == 40 and v.get("one_in") == 400, "l'admin voit 1 sur 400 et la garantie au 40e pack")

print()
print("RÉSULTAT :", "TOUT EST VERT" if not FAILS else "%d ÉCHEC(S)" % len(FAILS))
raise SystemExit(1 if FAILS else 0)
