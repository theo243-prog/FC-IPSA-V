"""
Test (branche stats-art-succes-neige, 11/12/2026, demandé par Théo) : centre de stats (périodes avec plus de 300 matchs, explications du
radar), cartes Art sur le profil, dans la complétion du jeu (pas dans le % de collection) et dans le classement (colonne puzzle Art),
nouveaux succès et paliers ajoutés sans rien retirer. Lancé par tests/run_tests.py.
"""
from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from app.main import app
from app.database import SessionLocal
from app import game_logic as GL, profiles, cosmetics, card_levels
from app.models import User, Duel, Player, Card, Tier, OwnedCard
c = TestClient(app); A = {"X-Admin-Key": "k"}; FAILS = []
def ok(cond, msg):
    print(("  OK   " if cond else "  ÉCHEC ") + msg)
    if not cond: FAILS.append(msg)
db = SessionLocal()
H = {p: {"Authorization": "Bearer " + c.post("/auth/register", json={"pseudo": p, "password": "test1234"}).json()["token"]} for p in ("sa1", "sa2")}
U = lambda p: (db.expire_all(), db.query(User).filter_by(pseudo=p).first())[1]
a, b = U("sa1"), U("sa2")

print("1) PÉRIODES DU CENTRE DE STATS AVEC PLUS DE 300 MATCHS")
now = datetime.utcnow()
for i in range(420):                                  # 400 matchs il y a 40 à 120 jours, 20 dans les dernières 24 h
    when = now - timedelta(days=120 - i * 80 / 400) if i < 400 else now - timedelta(hours=420 - i)
    db.add(Duel(challenger_id=a.id, defender_id=b.id, stake=0, formation_challenger="1-2-1", formation_defender="2-1-1",
                score_challenger=1 if i % 2 else 2, score_defender=1, elo_challenger_before=1000 + i, elo_defender_before=1000,
                elo_challenger_after=1001 + i, elo_defender_after=999, created_at=when))
db.commit()
get = lambda scope, who="sa1": c.get("/users/sa1/stats-center?scope=" + scope, headers=H[who]).json()
al, m30 = get("all"), get("30d")
ok(len(al["duel"]["elo_points"]) == 300, "Tout : 300 points au plus sur la courbe")
ok(al["duel"]["elo_points"][0]["elo"] == 1000 and al["duel"]["elo_points"][-1]["elo"] == 1420, "Tout : la courbe part du 1er match et finit au dernier (avant : les 300 derniers)")
ok(m30["duel"]["elo_points"][0]["elo"] == 1400 and len(m30["duel"]["elo_points"]) == 21, "30 jours : seulement les 20 matchs récents (la courbe change avec la période)")
ok(al["duel"]["period"]["played"] == 420 and m30["duel"]["period"]["played"] == 20, "bilan de la période : 420 sur Tout, 20 sur 30 jours")
ok(get("30d", "sa2")["duel"]["period"]["played"] == 20, "même chose vu par un autre joueur")

print("2) EXPLICATIONS DU RADAR")
rad = al["overview"]["radar"]["axes"]
ok(len(rad) == 6 and all(x.get("how") and x.get("parts") for x in rad), "chaque axe a son explication et ses critères")
comp = next(x for x in rad if x["id"] == "competiteur")
ok(comp["parts"][0]["value"] == 420 and comp["parts"][0]["score"] == 100 and comp["parts"][0]["rank"] == 1, "Compétiteur : 420 matchs, 1er des joueurs actifs = 100")
ok(all(x["value"] == round(sum(p["score"] for p in x["parts"]) / len(x["parts"])) for x in rad), "note de l'axe = moyenne de ses critères")

print("3) CARTES ART : PROFIL, COMPLÉTION DU JEU, CLASSEMENT")
real = [p for p in db.query(Player).all() if GL.card_kind(p) == "joueur" and not p.unique_card][:2]
for p in real:
    c.post("/admin/set-player-photo", json={"player_name": p.name, "photo_url": "/photos/%s-art.webp" % p.id, "tier": "art"}, headers=A)
db.expire_all()
arts = db.query(Card).filter(Card.tier == Tier.art).all()
ok(len(arts) == 2, "2 cartes Art")
prof = lambda: c.get("/users/sa1/profile", headers=H["sa1"]).json()
before_game = card_levels.game_completion(db, [a.id]).get(a.id, 0.0)
ok(not any(t["tier"] == "art" for t in prof()["tiers"]), "Art pas encore ouvertes à tous : pas de ligne Art sur le profil")
lb = {r["pseudo"]: r for r in c.get("/leaderboard").json()}
ok(lb["sa1"].get("art_total") is None, "classement : pas de colonne Art tant que la fonction est en essai")
c.post("/admin/feature-settings", json={"feature": "art", "public": True}, headers=A)
db.add(OwnedCard(user_id=a.id, card_id=arts[0].id, quantity=1)); db.commit()
p1 = prof()
art_row = next((t for t in p1["tiers"] if t["tier"] == "art"), None)
ok(art_row and art_row["owned"] == 1 and art_row["total"] == 2, "profil : rareté Art 1 / 2 (%s)" % art_row)
lb = {r["pseudo"]: r for r in c.get("/leaderboard").json()}
ok(lb["sa1"]["art_owned"] == 1 and lb["sa1"]["art_total"] == 2 and lb["sa2"]["art_owned"] == 0, "classement : puzzle Art 1/2 et 0/2")
total_pct = db.query(Card).filter(Card.tier.notin_(GL.hidden_collection_tiers(db))).count()
ok(lb["sa1"]["completion_pct"] == 0.0, "l'Art ne compte pas dans le % de collection")
after = card_levels.game_completion(db, [a.id]).get(a.id, 0.0)
ok(after > before_game, "l'Art compte dans la complétion du jeu (%s → %s)" % (before_game, after))

print("4) NOUVEAUX SUCCÈS ET PALIERS")
by = {l["id"]: l for l in profiles.LADDERS}
ok(profiles.total_levels() == 161 and len(profiles.LADDERS) == 40, "40 succès, 161 niveaux (avant 32 et 115)")
for k in ("art", "gratteur", "avent", "pieces", "drafteur", "bavard", "parrain", "grimpeur"):
    ok(k in by and k in cosmetics.MASTER_TITLES, "nouveau succès %s (avec son titre maître)" % k)
ok(profiles.level_names(by["packs"])[-1] == "Mythique" and profiles.LEVEL_REWARD["Mythique"] == 100, "Packs : 6e niveau Mythique (100 crédits)")
ok(profiles.level_names(by["legendaires"]) == ["Or", "Légende", "Mythique"], "Légendes : les niveaux déjà gagnés gardent leur nom, + Mythique")
cat = {t[0]: t for t in cosmetics._title_catalog()}
ok("niveau Or" in cat["legendaires"][2] and "niveau Légende" in cat["legendaires_max"][2], "Légendes : titre de base au niveau 1, titre maître au niveau 2 (comme avant)")
ok("niveau Diamant" in cat["secretes_max"][2] and "niveau Or" in cat["variete_max"][2], "titres maîtres gardés à l'ancien dernier niveau (secrètes, éventail)")
c.get("/me", headers=H["sa1"])
earned = {(bd.badge_id, bd.level) for bd in db.query(profiles.UserBadge).filter_by(user_id=a.id).all()}
ok(("matchs", 4) in earned and ("matchs", 5) not in earned and ("art", 1) in earned, "les succès comptent le passé : 420 matchs (Diamant, pas Légende) et 1 Art (Galeriste) (%s)" % sorted(k for k in earned if k[0] in ("matchs", "art")))
ok(("matchs", 6) not in earned, "Mythique des matchs à 1000 : pas encore")

print()
print("TOUT EST VERT" if not FAILS else "%d ÉCHEC(S)" % len(FAILS))
if FAILS:
    raise SystemExit(1)
