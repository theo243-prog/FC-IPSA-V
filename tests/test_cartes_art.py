"""
Test (branche cartes-art, 04/12/2026, demandé par Théo) : cartes Art. Une carte par vrai joueur, créée quand son image est posée,
1 chance sur 1000 par carte tirée (réglable), semaine Art ×2, fonction en essai, collection seulement (ni note, ni niveau, ni
match), hors du % de collection, annonce dans le chat une fois ouverte à tous. Lancé par tests/run_tests.py.
"""
import random

from fastapi.testclient import TestClient
from app.main import app
from app.database import SessionLocal
from app import game_logic as GL, art_cards as AC, duel_engine as DE
from app.models import User, Player, Card, Tier, OwnedCard
from app.chat import ChatMessage
c = TestClient(app); A = {"X-Admin-Key": "k"}; FAILS = []
def ok(cond, msg):
    print(("  OK   " if cond else "  ÉCHEC ") + msg)
    if not cond: FAILS.append(msg)
db = SessionLocal()
H = {p: {"Authorization": "Bearer " + c.post("/auth/register", json={"pseudo": p, "password": "test1234"}).json()["token"]} for p in ("arto", "bert")}
U = lambda p: (db.expire_all(), db.query(User).filter_by(pseudo=p).first())[1]
real = [p for p in db.query(Player).order_by(Player.name).all() if GL.card_kind(p) == "joueur" and not p.unique_card]
other = next((p for p in db.query(Player).all() if GL.card_kind(p) not in ("joueur", "fan")), None)
photo = lambda name, url: c.post("/admin/set-player-photo", json={"player_name": name, "photo_url": url, "tier": "art"}, headers=A)
arts = lambda: db.query(Card).filter(Card.tier == Tier.art).all()

class Always(random.Random):          # chaque carte tirée tente d'être un Art
    def random(self): return 0.0
class Never(random.Random):
    def random(self): return 0.99999

def open_packs(who, n=1, kind="free"):
    u = U(who); u.pack_state.stored_packs = 99; db.commit()
    out = []
    for _ in range(n):
        out += GL.open_pack_for_user(db, U(who), kind)["cards_won"]
    return out

print("1) PAS D'IMAGE, PAS DE CARTE")
ok(not arts() and AC.pool(db) == [], "aucune carte Art tant qu'aucune image n'est posée")
ok(other is None or photo(other.name, "/photos/x-art.webp").status_code == 400, "un équipement, une mascotte… n'a pas de carte Art (joueurs et fans seulement)")
r = photo(real[0].name, "/photos/art1.webp"); db.expire_all()
ok(r.status_code == 200 and len(arts()) == 1 and arts()[0].player_id == real[0].id, "image posée : la carte Art du joueur est créée tout de suite")
photo(real[1].name, "art2.webp"); db.expire_all()
ok(len(arts()) == 2 and len(AC.pool(db)) == 2, "deux images : deux cartes dans le tirage")
art0 = next(a for a in arts() if a.player_id == real[0].id)

fp = Player(name="Supporter Art", poste="FAN"); db.add(fp); db.commit()
r = photo("Supporter Art", "/photos/fan-art.webp"); db.expire_all()
fan_art = next((a for a in arts() if a.player_id == fp.id), None)
ok(r.status_code == 200 and fan_art is not None and len(arts()) == 3, "un fan a aussi sa carte Art")
u0 = U("bert"); db.add(OwnedCard(user_id=u0.id, card_id=fan_art.id, quantity=1)); db.commit()
slots = []
for cat, n in DE.FORMATIONS["1-2-1"].items():
    for cd in [x for x in db.query(Card).filter(Card.tier.in_([Tier.commune, Tier.rare])).all() if GL.card_kind(x.player) == "joueur" and DE.poste_category(x.player.poste) in (cat, None) and x.id not in {s["card_id"] for s in slots}][:n]:
        db.add(OwnedCard(user_id=u0.id, card_id=cd.id, quantity=1)); slots.append({"card_id": cd.id, "slot_category": cat})
db.commit()
try:
    DE.validate_team(db, U("bert"), "1-2-1", "pressing", slots, fan_card_id=fan_art.id); fan_ok = False
except DE.DuelError as e:
    fan_ok = "(Art) est une carte de collection" in str(e)
try:
    DE.validate_team(db, U("bert"), "1-2-1", "pressing", slots); team_ok = True
except DE.DuelError as e:
    team_ok = False; print("    ", e)
ok(team_ok, "(la même équipe sans l'Art du fan est valable)")
ok(fan_ok, "l'Art d'un fan ne joue pas (ni sur le terrain ni comme Fan)")
photo("Supporter Art", ""); db.expire_all()

print("2) CHANCE ET SEMAINE ART")
ok(AC.one_in(db) == 1000 and abs(AC.chance(db) - 0.001) < 1e-12, "1 chance sur 1000 par défaut")
ok(c.post("/admin/art-settings", json={"one_in": 500}, headers=A).status_code == 200 and AC.one_in(db) == 500, "chance réglable sans déploiement (1 sur 500)")
ok(c.post("/admin/art-settings", json={"one_in": 1}, headers=A).status_code == 422, "valeur absurde refusée")
c.post("/admin/art-settings", json={"one_in": 1000}, headers=A)
r = c.post("/admin/event", json={"kind": "art_week", "duration_hours": 48}, headers=A)
ok(r.status_code == 200 and abs(AC.chance(db) - 0.002) < 1e-12, "semaine Art : chance doublée (1 sur 500)")
c.post("/admin/event-cancel", json={"id": r.json()["id"]}, headers=A)
ok(abs(AC.chance(db) - 0.001) < 1e-12, "fin de la semaine Art : retour à 1 sur 1000")

print("3) FONCTION EN ESSAI : PAS D'ACCÈS, PAS D'ART")
AC.RNG = Always()
ok(not any(x.tier == Tier.art for x in open_packs("arto", 5)), "sans accès : jamais de carte Art, même avec un tirage forcé")
col = c.get("/collection", headers=H["arto"]).json()
ok(not any(x["tier"] == "art" for x in col), "sans accès : pas de case « ? » Art dans la collection")
ok("art" not in GL.pack_odds(db)["counts"], "les chances des packs n'affichent pas les cartes Art")

print("4) AVEC ACCÈS : TIRAGE")
c.post("/admin/feature-settings", json={"feature": "art", "allowed": ["arto"]}, headers=A)
chat0 = db.query(ChatMessage).count()
won = open_packs("arto", 1)
n_art = sum(1 for x in won if x.tier == Tier.art)
ok(len(won) == 3 and n_art == 2 and len({x.id for x in won}) == 3, "pack de 3 : les 2 Arts possibles sortent, jamais deux fois la même carte — %d Art(s)" % n_art)
ok(db.query(AC.ArtDraw).filter_by(user_id=U("arto").id).count() == 2, "chaque Art tiré est noté")
db.expire_all()
ok(db.query(ChatMessage).count() == chat0, "fonction en essai : rien dans le chat")
AC.RNG = Never()
ok(not any(x.tier == Tier.art for x in open_packs("arto", 10)), "sans le tirage chanceux : pas d'Art")
AC.RNG = Always()
kind = next(k for k in ("ultra", "match", "rare") if GL.pack_available(GL.tier_card_counts(db), k))
u = U("arto"); setattr(u.pack_state, GL.PACK_TYPES[kind]["token_field"], 1); db.commit()
won = GL.open_pack_for_user(db, U("arto"), kind)["cards_won"]
ok(sum(1 for x in won if x.tier == Tier.art) == 2, "aussi dans les packs du shop (pack %s)" % kind)

print("5) OUVERTE À TOUS : ANNONCE")
c.post("/admin/feature-settings", json={"feature": "art", "public": True}, headers=A)
chat0 = db.query(ChatMessage).count()
open_packs("bert", 1); db.expire_all()
last = db.query(ChatMessage).order_by(ChatMessage.id.desc()).first()
ok(db.query(ChatMessage).count() > chat0 and "🎨 bert a tiré l'Art de" in last.text, "annonce dans le chat — %s" % (last.text if last else None))
AC.RNG = random.Random()

print("6) COLLECTION SEULEMENT")
ok(GL.get_display_note(art0.player, "art", art0) is None, "pas de note")
r = c.get("/cards/%s/level" % art0.id, headers=H["arto"]).json()
ok(not r.get("can_evolve", False) and "Art" in (r.get("reason") or ""), "pas de niveau — %s" % r.get("reason"))
ok(Tier.art in GL.hidden_collection_tiers(db), "hors du % de collection et de la complétion")
co = {x["id"]: x for x in c.get("/collection", headers=H["arto"]).json()}
ok(co[art0.id]["quantity"] >= 1 and co[art0.id]["display_note"] is None and co[art0.id]["photo_size"] == "maxi", "dans la collection : sans note, illustration en grand")
u = U("arto")
try:
    DE.validate_team(db, u, "1-2-1", "pressing", [{"card_id": art0.id, "slot_category": "GB"}] + [{"card_id": "x%d" % i, "slot_category": "ATT"} for i in range(4)])
    refused = False
except DE.DuelError as e:
    refused = "collection" in str(e)
ok(refused, "refusée en match (carte de collection)")
from app import club, draft
ok("art" in club.NEVER_PLAYED and "art" in draft.NEVER, "jamais dans l'équipe du club ni dans le draft")
owned = db.query(OwnedCard).filter_by(user_id=u.id, card_id=art0.id).first(); owned.quantity = 2; db.commit()
ok(GL.sell_duplicate(db, U("arto"), art0.id) == 100, "un doublon d'Art se revend 100 crédits")

print("7) IMAGE RETIRÉE, COMPTE SUPPRIMÉ")
photo(real[1].name, ""); db.expire_all()
ok(len(AC.pool(db)) == 1 and len(arts()) == 3, "image retirée : la carte sort du tirage (les exemplaires restent)")
v = c.get("/admin/art", headers=A).json()
ok(v["avec_image"] == 1 and v["tirages"] >= 5 and any(r["joueur"] == real[0].name and "arto" in r["détenteurs"] for r in v["cartes"]), "vue admin : images, tirages, détenteurs")
uid = U("arto").id
ok(c.post("/admin/delete-user", json={"pseudo": "arto"}, headers=A).status_code == 200, "compte supprimé")
db.expire_all()
ok(db.query(AC.ArtDraw).filter_by(user_id=uid).count() == 0, "ses tirages sont effacés")

print()
print("RÉSULTAT :", "TOUT EST VERT" if not FAILS else "%d ÉCHEC(S)" % len(FAILS))
raise SystemExit(1 if FAILS else 0)
