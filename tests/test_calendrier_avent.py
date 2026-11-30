"""
Test : calendrier de l'avent (branche calendrier-avent, 30/11/2026) : une case par jour du 1er au 25 décembre, rattrapage des jours passés,
cadeaux versés (crédits, packs, Poppers, gel, pack d'édition Noël le 24, pack ultra le 25), titre « Lutin du club » au calendrier complet.
Lancé par tests/run_tests.py.
"""
from datetime import date
from fastapi.testclient import TestClient
from app.main import app
from app.database import SessionLocal
from app import advent as AV, poppers, fatigue_gel, edition_packs, credit_log, cosmetics
from app.models import User, Card, Player, Tier, PackState
from app.profiles import UserCounter
c = TestClient(app); FAILS = []
def ok(cond, msg):
    print(("  OK   " if cond else "  ÉCHEC ") + msg)
    if not cond: FAILS.append(msg)
db = SessionLocal(); A = {"X-Admin-Key": "k"}
H = {p: {"Authorization": "Bearer " + c.post("/auth/register", json={"pseudo": p, "password": "test1234"}).json()["token"]} for p in ("noela", "noelb", "noelc")}
U = lambda p: (db.expire_all(), db.query(User).filter_by(pseudo=p).first())[1]
def at(d): AV._today = lambda: date(2026, 12, d) if d > 0 else date(2026, 11, 30)
def counter(p, key):
    db.expire_all(); r = db.query(UserCounter).filter_by(user_id=U(p).id, key=key).first(); return r.value if r else 0
tokens = lambda p, f: (db.expire_all(), getattr(db.query(PackState).filter_by(user_id=U(p).id).first(), f))[1]
openc = lambda p, d: c.post("/advent/open/%d" % d, headers=H[p])

print("1) AVANT LE 1ER DÉCEMBRE")
at(0)
ok(c.get("/advent", headers=H["noela"]).json()["active"] is False, "le 30 novembre : calendrier pas encore actif")
ok(openc("noela", 1).status_code == 400, "aucune case ne s'ouvre avant le début")
ok(c.get("/me", headers=H["noela"]).json()["advent"]["active"] is False, "/me renvoie advent (inactif)")

print("2) LE 1ER DÉCEMBRE")
at(1)
st = c.get("/advent", headers=H["noela"]).json()
ok(st["active"] and st["day"] == 1 and st["todo"] == 1 and st["cases"][0]["state"] == "ready" and st["cases"][1]["state"] == "locked", "case 1 prête, case 2 fermée")
ok("label" not in st["cases"][5], "le cadeau d'une case à venir n'est pas dévoilé")
cr0 = U("noela").credits
r = openc("noela", 1)
ok(r.status_code == 200 and r.json()["credits"] == 30 and U("noela").credits == cr0 + 30, "case 1 : +30 crédits")
db.expire_all(); ok(db.query(credit_log.CreditLog).filter_by(user_id=U("noela").id, label="Calendrier de l'avent").count() == 1, "historique des crédits : « Calendrier de l'avent »")
ok(openc("noela", 1).status_code == 400 and U("noela").credits == cr0 + 30, "la même case deux fois : refus")
r = openc("noela", 2)
ok(r.status_code == 400 and "Patience" in r.json()["detail"], "une case à venir : refus")

print("3) RATTRAPAGE")
at(9)
st = c.get("/advent", headers=H["noela"]).json()
ok(st["todo"] == 8 and st["opened"] == 1, "le 9 : 8 cases à ouvrir (2 à 9), 1 déjà ouverte")
t0 = tokens("noela", "shop_pack_tokens")
ok(openc("noela", 2).status_code == 200 and tokens("noela", "shop_pack_tokens") == t0 + 1, "case 2 rattrapée : 1 pack classique")
ok(openc("noela", 3).status_code == 200 and counter("noela", fatigue_gel.LEFT_KEY) == fatigue_gel.MATCHES, "case 3 : gel de fatigue (5 matchs)")
m0 = tokens("noela", "match_pack_tokens")
ok(openc("noela", 5).status_code == 200 and tokens("noela", "match_pack_tokens") == m0 + 1, "case 5 : 1 pack match")
ok(openc("noela", 6).status_code == 200 and tokens("noela", "shop_pack_tokens") == t0 + 3, "case 6 : 2 packs classiques")
r0 = tokens("noela", "rare_pack_tokens")
ok(openc("noela", 7).status_code == 200 and tokens("noela", "rare_pack_tokens") == r0 + 1, "case 7 : 1 pack rare")
ok(openc("noela", 9).status_code == 200 and counter("noela", poppers.LEFT_KEY) == 1, "case 9 : 1 Poppers")
ok(c.get("/advent", headers=H["noela"]).json()["todo"] == 2, "restent les cases 4 et 8")

print("4) LE 24 : PACK D'ÉDITION DE LA SAISON (NOËL)")
at(24)
r0 = tokens("noelb", "rare_pack_tokens")
r = openc("noelb", 24)
ok(r.status_code == 200 and r.json().get("pack") == "rare" and tokens("noelb", "rare_pack_tokens") == r0 + 1, "sans carte Noël dans le jeu : un pack rare à la place")
np = Player(name="Noël Test", poste="ATT"); db.add(np); db.flush(); db.add(Card(player_id=np.id, tier=Tier.noel, vitesse=0, tir=0)); db.commit()
r = openc("noela", 24)
db.expire_all(); packs = db.query(edition_packs.OwnedEditionPack).filter_by(user_id=U("noela").id).all()
ok(r.status_code == 200 and r.json().get("edition") == "noel" and len(packs) == 1 and packs[0].edition == "noel" and packs[0].size == 3, "pack d'édition Noël (3 cartes) dans la réserve")
ok(any(p["edition"] == "noel" for p in c.get("/me", headers=H["noela"]).json()["edition_packs"]), "/me le montre dans les packs à ouvrir")
o = c.post("/pack/open", json={"pack_type": "edition", "edition_pack_id": packs[0].id}, headers=H["noela"])
ok(o.status_code == 200, "il s'ouvre comme un pack d'édition du Pass")

print("5) LE 25 : CALENDRIER COMPLET")
at(25)
for d in range(1, 26):
    if d not in (1, 2, 3, 5, 6, 7, 9, 24):
        openc("noela", d)
u0 = tokens("noela", "ultra_pack_tokens")
st = c.get("/advent", headers=H["noela"]).json()
ok(st["opened"] == 25 and st["complete"] and st["todo"] == 0, "les 25 cases ouvertes")
ok(AV.titles(db, U("noela").id) == [("avent-2026", "Lutin du club")] and AV.titles(db, U("noelc").id) == [], "titre « Lutin du club » au calendrier complet seulement")
cat = c.get("/cosmetics", headers=H["noela"])
if cat.status_code == 200:
    ok(any(t["id"] == "avent-2026" and t["unlocked"] for t in cat.json()["titles"]), "le titre se choisit dans les titres")
ok(cosmetics.title_label("avent-2026", db) == "Lutin du club", "son nom s'affiche (classement, chat, profil)")

print("6) APRÈS LE 25, ADMINISTRATION, SUPPRESSION")
at(26)
ok(c.get("/advent", headers=H["noelc"]).json()["active"] is False and openc("noelc", 3).status_code == 400, "le 26 : calendrier fermé")
at(1)
ok(c.post("/admin/advent-open", json={"pseudo": "noelc", "day": 20}).status_code in (401, 403), "clé admin obligatoire")
r = c.post("/admin/advent-open", json={"pseudo": "noelc", "day": 20}, headers=A)
ok(r.status_code == 200 and tokens("noelc", "rare_pack_tokens") >= 1, "l'admin ouvre la case 20 à l'avance pour un compte (essai)")
adm = c.get("/admin/advent", headers=A).json()
ok(adm["opened_per_day"]["24"] == 2 and adm["complete"] == 1, "tableau de l'admin : ouvertures par case, calendriers complets")
r = c.post("/admin/advent-settings", json={"start": "2026-11-28"}, headers=A)
ok(r.status_code == 200 and c.get("/advent", headers=H["noelc"]).json()["day"] == 4, "date de début réglable (28/11 → le 1er décembre est la case 4)")
c.post("/admin/advent-settings", json={"start": "2026-12-01"}, headers=A)
cid = U("noelc").id
c.post("/admin/delete-user", json={"pseudo": "noelc"}, headers=A)
db.expire_all(); ok(db.query(AV.AdventClaim).filter_by(user_id=cid).count() == 0, "compte supprimé : ses cases disparaissent")

print()
print("RÉSULTAT :", "TOUT EST VERT" if not FAILS else "%d ÉCHEC(S)" % len(FAILS))
raise SystemExit(1 if FAILS else 0)
