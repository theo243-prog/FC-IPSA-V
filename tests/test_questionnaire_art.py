"""
Test : questionnaire des cartes Art (centres d'intérêt des joueurs, branche questionnaire-art). Lancé par tests/run_tests.py.
"""
from fastapi.testclient import TestClient
from app.main import app
from app.database import SessionLocal
from app import art_survey as AS, game_logic as GL
from app.models import User, Player
c = TestClient(app); FAILS = []
def ok(cond, msg):
    print(("  OK   " if cond else "  ÉCHEC ") + msg)
    if not cond: FAILS.append(msg)
db = SessionLocal()
ADMIN = {"X-Admin-Key": "k"}
def mk(p):
    t = c.post("/auth/register", json={"pseudo": p, "password": "test1234"}).json()["token"]
    return {"Authorization": "Bearer " + t}
H = {p: mk(p) for p in ("ana", "bob", "cleo")}
joueurs = sorted(p.name for p in db.query(Player).all() if GL.card_kind(p) == "joueur")
fans = sorted(p.name for p in db.query(Player).all() if GL.card_kind(p) == "fan")
autres = [p.name for p in db.query(Player).all() if GL.card_kind(p) not in ("joueur", "fan")]

print("0) LES TYPES DES COLONNES (PostgreSQL ne pardonne pas comme SQLite)")
from app.models import User as _U
for col, ref in (("user_id", _U.__table__.c.id), ("player_id", Player.__table__.c.id)):
    ok(type(AS.ArtSurveyAnswer.__table__.c[col].type) is type(ref.type), "%s a le même type que l'identifiant qu'il désigne (%s)" % (col, type(ref.type).__name__))

print("1) LE BANDEAU ET LA LISTE DES NOMS")
me = c.get("/me", headers=H["ana"]).json()
ok(me["art_survey"] == {"open": True, "answered": False}, "/me : questionnaire ouvert, pas encore répondu (le bandeau s'affiche)")
g = c.get("/art-survey", headers=H["ana"]).json()
ok(set(joueurs) <= set(g["names"]) and set(fans) <= set(g["names"]) and not set(autres) & set(g["names"]), "la liste : vrais joueurs et fans, ni mascotte, ni équipement, ni carte de collection")
ok(g["names"] == sorted(g["names"], key=str.lower) and g["mine"] is None, "ordre alphabétique ; pas encore de réponse")
ok(c.get("/art-survey").status_code == 401, "il faut un compte connecté")

print("2) RÉPONDRE")
nom = joueurs[0]
ok(c.post("/art-survey", json={"player_name": "Zinedine", "text": "le ski et les mangas"}, headers=H["ana"]).status_code == 400, "un nom hors de la liste : refusé")
ok(c.post("/art-survey", json={"player_name": nom, "text": "ski"}, headers=H["ana"]).status_code == 400, "un texte trop court : refusé")
ok(c.post("/art-survey", json={"player_name": nom, "text": "x" * 501}, headers=H["ana"]).status_code == 400, "un texte trop long : refusé")
r = c.post("/art-survey", json={"player_name": nom.upper(), "text": "  le ski, les mangas, mon chat  "}, headers=H["ana"]).json()
ok(r["player"] == nom and r["text"] == "le ski, les mangas, mon chat", "réponse enregistrée (majuscules acceptées, espaces retirés)")
ok(c.get("/me", headers=H["ana"]).json()["art_survey"]["answered"] is True, "/me : répondu, le bandeau disparaît")
r = c.post("/art-survey", json={"player_name": nom, "text": "le foot et la cuisine"}, headers=H["ana"]).json()
g = c.get("/art-survey", headers=H["ana"]).json()
ok(g["mine"] == {"player": nom, "text": "le foot et la cuisine"} and db.query(AS.ArtSurveyAnswer).count() == 1, "modifiable : une seule réponse par compte")
c.post("/art-survey", json={"player_name": fans[0] if fans else nom, "text": "la musique, le basket"}, headers=H["bob"])

print("3) ADMIN")
a = c.get("/admin/art-survey", headers=ADMIN).json()
ok(a["count"] == 2 and {x["pseudo"] for x in a["answers"]} == {"ana", "bob"} and any(x["player"] == nom and x["text"] == "le foot et la cuisine" for x in a["answers"]), "admin : toutes les réponses (nom, pseudo, texte)")
ok(nom not in a["missing"] and all(j in a["missing"] for j in joueurs[1:]), "admin : les joueurs qui n'ont pas encore de réponse")
ok(c.get("/admin/art-survey").status_code in (401, 403), "admin : clé exigée")
c.post("/admin/art-survey-settings", json={"open": False}, headers=ADMIN)
ok(c.get("/me", headers=H["cleo"]).json()["art_survey"]["open"] is False, "fermé : plus de bandeau")
ok(c.post("/art-survey", json={"player_name": nom, "text": "la plage, le vélo"}, headers=H["cleo"]).status_code == 400, "fermé : on ne peut plus répondre")
c.post("/admin/art-survey-settings", json={"open": True}, headers=ADMIN)

print("4) RENOMMAGE ET SUPPRESSION D'UN COMPTE")
c.post("/admin/rename-player", json={"old_name": nom, "new_name": nom + "x"}, headers=ADMIN)
ok(c.get("/art-survey", headers=H["ana"]).json()["mine"]["player"] == nom + "x", "le nom choisi suit un renommage")
c.post("/admin/delete-user", json={"pseudo": "ana"}, headers=ADMIN); db.expire_all()
ok(db.query(AS.ArtSurveyAnswer).count() == 1, "compte supprimé : sa réponse aussi")

db.close()
print()
if FAILS:
    print("ÉCHECS :", len(FAILS)); raise SystemExit(1)
print("TOUT EST VERT")
