"""
Test (branche compo-match, 02/12/2026, demandé par Théo) : compo d'un match réel à venir (formation, 11 titulaires, banc,
capitaine), renforts externes sans carte, affichage public, annonce, pré-remplissage des présents, renommage suivi,
compo partie avec le match enregistré. Lancé par tests/run_tests.py.
"""
from fastapi.testclient import TestClient
from app.main import app
from app.database import SessionLocal
from app import game_logic
from app.models import Player
from app.chat import ChatMessage
c = TestClient(app); FAILS = []
def ok(cond, msg):
    print(("  OK   " if cond else "  ÉCHEC ") + msg)
    if not cond: FAILS.append(msg)
db = SessionLocal(); A = {"X-Admin-Key": "k"}
real = [p.name for p in db.query(Player).all() if game_logic.card_kind(p) == "joueur"]
fan = next((p.name for p in db.query(Player).all() if game_logic.card_kind(p) == "fan"), None)
c.post("/admin/add-upcoming-match", json={"date": "2030-05-04", "opponent": "Les Renards", "location": "Stade X"}, headers=A)
up = lambda: next(u for u in c.get("/matches/upcoming").json() if u["opponent"] == "Les Renards")
uid = up()["id"]
starters = real[:9] + ["Jean Renfort", "Paul Extérieur"]
bench = real[9:11] + ([fan] if fan else []) + ["Bob Invité"]

print("1) PAS ENCORE DE COMPO")
ok(up()["lineup"] is None and up()["presents"] == [], "un match annoncé n'a pas de compo")

print("2) VÉRIFICATIONS")
post = lambda **kw: c.post("/admin/upcoming-lineup", json=dict({"upcoming_id": uid, "formation": "4-4-2", "starters": starters, "bench": bench}, **kw), headers=A)
ok(c.post("/admin/upcoming-lineup", json={"upcoming_id": uid, "starters": starters}).status_code in (401, 403), "sans clé admin : refusé")
ok(post(starters=starters[:10]).status_code == 400, "10 titulaires : refusé")
ok(post(formation="4-4-3").status_code == 400 and post(formation="abc").status_code == 400, "formation qui ne fait pas 10 joueurs de champ : refusée")
ok(post(bench=bench + [starters[0].upper()]).status_code == 400, "un joueur mis deux fois (majuscules comprises) : refusé")
ok(post(captain="Personne").status_code == 400, "capitaine qui n'est pas titulaire : refusé")
ok(c.post("/admin/upcoming-lineup", json={"upcoming_id": "inconnu", "starters": starters}, headers=A).status_code == 404, "match inconnu : 404")
ok(up()["lineup"] is None, "rien n'est enregistré après un refus")

print("3) PUBLICATION ET RENFORTS")
chat0 = db.query(ChatMessage).count()
r = post(captain=real[0].lower(), starters=[real[0].upper()] + starters[1:])
d = r.json()
ok(r.status_code == 200 and {"Jean Renfort", "Paul Extérieur", "Bob Invité"} <= set(d["renforts"]),"publiée ; la réponse liste les renforts — %s" % d.get("renforts"))
ok(not fan or fan in d["renforts"], "un fan n'est pas un joueur : compté comme renfort")
L = up()["lineup"]
ok(L["formation"] == "4-4-2" and L["lines"] == [4, 4, 2] and len(L["starters"]) == 11 and len(L["bench"]) == len(bench), "formation, 11 titulaires et le banc renvoyés publiquement")
ok(L["starters"][0]["name"] == real[0] and not L["starters"][0]["renfort"], "nom tapé en majuscules : relié au vrai joueur, avec son vrai nom")
ok(L["starters"][0]["captain"] and sum(p["captain"] for p in L["starters"]) == 1, "un seul capitaine, le bon")
ok(L["starters"][9] == {"name": "Jean Renfort", "renfort": True, "photo_url": None, "poste": None, "captain": False}, "renfort : nom seul, sans photo ni carte")
ok(db.query(Player).filter(Player.name == "Jean Renfort").count() == 0, "aucune carte ni fiche créée pour un renfort")
ok(db.query(ChatMessage).count() == chat0, "sans « annoncer » : rien dans le chat")
ok(up()["presents"] == real[:11], "présents = joueurs du jeu (titulaires puis banc), sans les renforts")

print("4) MODIFIER ET ANNONCER")
r = post(formation="4-2-3-1", announce=True)
ok(r.status_code == 200 and up()["lineup"]["lines"] == [4, 2, 3, 1], "compo modifiée (4-2-3-1)")
db.expire_all()
ok(db.query(ChatMessage).count() == chat0 + 1 and "Les Renards" in db.query(ChatMessage).order_by(ChatMessage.id.desc()).first().text, "annoncer : un message dans le chat")
ok(all(not p["captain"] for p in up()["lineup"]["starters"]), "sans capitaine : personne n'a le brassard")

print("5) RENOMMAGE SUIVI")
old = real[1]
r = c.post("/admin/rename-player", json={"old_name": old, "new_name": old + " Nouveau"}, headers=A)
ok(r.status_code == 200 and up()["lineup"]["starters"][1]["name"] == old + " Nouveau" and old + " Nouveau" in up()["presents"], "joueur renommé : la compo suit — %s %s" % (r.status_code, r.text[:200]))
c.post("/admin/rename-player", json={"old_name": old + " Nouveau", "new_name": old}, headers=A)

print("6) RETIRER, PUIS MATCH ENREGISTRÉ")
ok(post(remove=True).status_code == 200 and up()["lineup"] is None, "compo retirée")
post(captain=real[0])
r = c.post("/admin/record-match", json={"date": "2030-05-04", "opponent": "Les Renards", "score_us": 3, "score_them": 1, "lineup": up()["presents"],
           "buteurs": [{"player_name": real[2], "count": 2}, {"player_name": real[3], "count": 1}], "passeurs": [{"player_name": real[4], "count": 1}],
           "cartons_jaunes": [real[5]], "cartons_rouges": [real[6]], "homme_du_match": real[2]}, headers=A)
ok(r.status_code == 200 and not any(u["opponent"] == "Les Renards" for u in c.get("/matches/upcoming").json()), "résultat enregistré : le match n'est plus à venir")

print("7) LA COMPO RESTE DANS L'HISTORIQUE, AVEC LES BADGES (branche compo-historique)")
played = lambda opp: next(m for m in c.get("/matches").json() if m["opponent"] == opp)
L = played("Les Renards")["lineup"]
ok(L and L["formation"] == "4-4-2" and len(L["starters"]) == 11 and len(L["bench"]) == len(bench), "compo gardée sur le match joué")
S = {p["name"]: p for p in L["starters"]}
ok(S[real[2]]["goals"] == 2 and S[real[2]]["motm"] and S[real[3]]["goals"] == 1, "buteurs (2 buts, 1 but) et homme du match")
ok(S[real[4]]["assists"] == 1 and S[real[5]]["yellow"] == 1 and S[real[6]]["red"] == 1, "passe décisive, carton jaune, carton rouge")
ok(S[real[0]]["captain"] and sum(p["motm"] for p in L["starters"] + L["bench"] if not p["renfort"]) == 1, "capitaine gardé, une seule couronne")
ok("goals" not in S["Jean Renfort"] and S["Jean Renfort"]["renfort"], "un renfort n'a pas de badge")
ok(all("player_id" not in p for p in L["starters"]), "pas d'identifiant interne dans la réponse publique")

print("8) COMPO AJOUTÉE À UN MATCH DÉJÀ JOUÉ")
c.post("/admin/record-match", json={"date": "2030-04-01", "opponent": "Vieux Club", "score_us": 1, "score_them": 0, "buteurs": [{"player_name": real[7], "count": 1}]}, headers=A)
mid = played("Vieux Club")["id"]
ok(played("Vieux Club")["lineup"] is None, "un ancien match n'a pas de compo")
mpost = lambda **kw: c.post("/admin/match-lineup", json=dict({"match_id": mid, "formation": "3-5-2", "starters": real[:10] + ["Invité"], "bench": []}, **kw), headers=A)
ok(c.post("/admin/match-lineup", json={"match_id": mid, "starters": real[:11]}).status_code in (401, 403), "sans clé admin : refusé")
ok(mpost(starters=real[:5]).status_code == 400 and c.post("/admin/match-lineup", json={"match_id": "x", "starters": real[:11]}, headers=A).status_code == 404, "compo invalide ou match inconnu : refusés")
r = mpost()
L = played("Vieux Club")["lineup"]
ok(r.status_code == 200 and r.json()["renforts"] == ["Invité"] and L["lines"] == [3, 5, 2], "compo ajoutée (3-5-2), renfort signalé")
ok(next(p for p in L["starters"] if p["name"] == real[7])["goals"] == 1, "les badges viennent du match enregistré")
ok(mpost(remove=True).status_code == 200 and played("Vieux Club")["lineup"] is None, "compo retirée")

print()
print("RÉSULTAT :", "TOUT EST VERT" if not FAILS else "%d ÉCHEC(S)" % len(FAILS))
raise SystemExit(1 if FAILS else 0)
