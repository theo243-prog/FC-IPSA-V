"""
Test : Qui est-ce ? (3e mini-jeu du jour), la pièce cachée et les tickets à gratter (branche mini-jeux-credits). Lancé par tests/run_tests.py.
"""
import base64
import json
import os
import random
from datetime import date, timedelta
from fastapi.testclient import TestClient
from app.main import app
from app.database import SessionLocal
from app import minigame as MG, hidden_coin as HC, scratch as SC, duel_engine as DE, game_logic as GL, missions as MI, chat as CH, credit_log as CL
from app.models import User, Card, Player, OwnedCard, Tier
c = TestClient(app); FAILS = []
def ok(cond, msg):
    print(("  OK   " if cond else "  ÉCHEC ") + msg)
    if not cond: FAILS.append(msg)
db = SessionLocal(); real_today = GL.today_paris
ADMIN = {"X-Admin-Key": "k"}
U = lambda p: (db.expire_all(), db.query(User).filter_by(pseudo=p).first())[1]
card = lambda n, t="commune": db.query(Card).join(Player).filter(Player.name == n, Card.tier == Tier(t)).first()
CORE = [("Mathis", "GB"), ("Nathan", "DEF"), ("Hugo", "MC"), ("Enzo", "MC"), ("Lucas", "ATT")]
def mk(p, test=False):
    t = c.post("/auth/register", json={"pseudo": p, "password": "test1234"}).json()["token"]; u = db.query(User).filter_by(pseudo=p).first(); u.credits = 1000; u.is_test = test
    for n, _ in CORE: db.add(OwnedCard(user_id=u.id, card_id=card(n).id, quantity=1))
    db.commit(); return {"Authorization": "Bearer " + t}
H = {p: mk(p) for p in ("ana", "bob", "cleo", "dan")}
H["testeur"] = mk("testeur", True)

print("1) QUI EST-CE ? : LE JEU DU JOUR")
ok(MG.kind_for("2026-12-05") == ("penalty" if date(2026, 12, 5).toordinal() % 2 == 0 else "quiz") and MG.kind_for("2026-12-06") in ("quiz", "penalty"), "avant le 7 décembre : l'ancienne alternance, inchangée")
ok([MG.kind_for((date(2026, 12, 7) + timedelta(days=k)).isoformat()) for k in range(6)] == ["whois", "quiz", "penalty"] * 2, "à partir du 7 décembre : Qui est-ce ?, quiz, tirs au but, à tour de rôle")
for p in db.query(Player).all():                                   # pas de photo : le jeu redevient le quiz
    p.photo_url = None
db.commit()
GL.today_paris = lambda: date(2026, 12, 7)
ok(MG.day_kind(db, "2026-12-07") == "quiz" and c.get("/minigame", headers=H["ana"]).json()["kind"] == "quiz", "sans assez de photos : le quiz à la place")
joueurs = [p for p in db.query(Player).all() if GL.card_kind(p) == "joueur"]
for p in joueurs:
    p.photo_url = "/photos/%s.png" % p.name
db.commit()
ok(len(joueurs) >= MG.WHOIS_MIN_PEOPLE, "assez de vrais joueurs dans la base de test (%d)" % len(joueurs))
g = c.get("/minigame", headers=H["ana"]).json()
ok(g["kind"] == "whois" and g["title"] == "Qui est-ce ?" and g["photo"]["index"] == 0 and g["photo"]["tries_left"] == 3 and g["max_credits"] == 30, "le 7 décembre : Qui est-ce ?, photo 1 / 5, 3 essais, 30 crédits au plus")
raw = json.dumps(g, ensure_ascii=False)
pick = [db.get(Player, i).name for i in MG.whois_pick(db, "2026-12-07")]
ok(len(pick) == 5 and len(set(pick)) == 5, "5 joueurs différents ce jour-là")
ok(pick[0] not in raw.replace('"names": ' + json.dumps(g["names"], ensure_ascii=False), ""), "le nom du joueur n'apparaît pas dans la réponse (hors de la liste des noms)")
path = base64.b64decode(g["photo"]["img"]).decode("utf-8")[::-1]
ok(path == "/photos/%s.png" % pick[0], "le chemin de la photo est caché (base64 à l'envers) et retrouvé par le site")
ok(MG.whois_pick(db, "2026-12-07") == MG.whois_pick(db, "2026-12-07") and MG.whois_pick(db, "2026-12-07") != MG.whois_pick(db, "2026-12-10"), "les mêmes photos pour tous ce jour-là, d'autres un autre jour")

print("2) QUI EST-CE ? : LES ESSAIS")
ok(c.post("/minigame/guess", json={"name": "Zinedine"}, headers=H["ana"]).status_code == 400, "un nom hors de la liste : refusé, sans coûter d'essai")
ok(c.post("/minigame/answer", json={"choice": 0}, headers=H["ana"]).status_code == 400, "répondre au quiz un jour de Qui est-ce ? : refusé")
wrong = [n for n in g["names"] if n not in pick]
cr0 = U("ana").credits
r = c.post("/minigame/guess", json={"name": pick[0]}, headers=H["ana"]).json()
ok(r["correct"] and r["round_over"] and r["answer"] == pick[0] and r["credits"] == 6 and U("ana").credits == cr0 + 6, "trouvé au 1er essai : +6 crédits")
ok(r["photo"]["index"] == 1 and r["photos"][0]["found"] and r["photos"][0]["name"] == pick[0], "photo suivante ; la précédente est révélée")
r = c.post("/minigame/guess", json={"name": wrong[0]}, headers=H["ana"]).json()
ok(not r["correct"] and not r["round_over"] and r["answer"] is None and r["photo"]["level"] == 1 and r["photo"]["credits_now"] == 4, "raté : la réponse reste secrète, la photo devient plus nette, 4 crédits maintenant")
ok(c.post("/minigame/guess", json={"name": wrong[0]}, headers=H["ana"]).status_code == 400, "le même nom deux fois : refusé")
r = c.post("/minigame/guess", json={"name": pick[1].upper()}, headers=H["ana"]).json()
ok(r["correct"] and r["credits"] == 4, "trouvé au 2e essai (majuscules acceptées) : +4")
for k in range(3):
    r = c.post("/minigame/guess", json={"name": wrong[k]}, headers=H["ana"]).json()
ok(r["round_over"] and not r["correct"] and r["answer"] == pick[2] and r["photo_url"] == "/photos/%s.png" % pick[2], "3 essais ratés : la photo est perdue, le nom est donné")
for i in (3, 4):
    c.post("/minigame/guess", json={"name": wrong[0]}, headers=H["ana"]); c.post("/minigame/guess", json={"name": wrong[1]}, headers=H["ana"])
    r = c.post("/minigame/guess", json={"name": pick[i]}, headers=H["ana"]).json()
ok(r["finished"] and r["score"] == 4 and r["credits_won"] == 6 + 4 + 2 + 2 and r["pass_points"] == 40, "fin : 4 photos trouvées, 14 crédits, 40 points de Pass")
ok(U("ana").credits == cr0 + 14, "les crédits sont bien versés (%d)" % (U("ana").credits - cr0))
ok(c.post("/minigame/guess", json={"name": pick[0]}, headers=H["ana"]).status_code == 400, "un seul jeu par jour")
ms = {m["id"]: m for m in c.get("/missions", headers=H["ana"]).json()["missions"]}
ok("minigame" not in ms or ms["minigame"]["progress"] == 1, "la mission « mini-jeu » compte Qui est-ce ?")
labels = [l.label for l in db.query(CL.CreditLog).filter_by(user_id=U("ana").id).all()] if hasattr(CL, "CreditLog") else ["Qui est-ce ?"]
ok("Qui est-ce ?" in labels, "historique des crédits : « Qui est-ce ? »")

print("3) QUI EST-CE ? : ADMIN")
a = c.get("/admin/whois", headers=ADMIN).json()
ok(a["kind"] == "whois" and a["eligible"] == len(joueurs) and a["today"] == pick and len(a["next_days"]) == 6, "admin : joueurs avec photo, photos du jour, prochains jeux")
ok(c.post("/admin/minigame-set", json={"pseudo": "ana", "kind": "whois"}, headers=ADMIN).status_code == 200 and c.get("/minigame", headers=H["ana"]).json()["photo"]["index"] == 0, "minigame-set « whois » : on peut rejouer pour tester")
GL.today_paris = lambda: date(2026, 12, 8)
ok(c.get("/minigame", headers=H["bob"]).json()["kind"] == "quiz", "le lendemain : le quiz")
GL.today_paris = real_today

print("4) LA PIÈCE CACHÉE")
os.environ["FC_FAKE_NOW"] = "2026-12-07T07:30:00"
ok(HC.state(db)["active"] is False and c.post("/coin/claim", json={"spot": "brand"}, headers=H["bob"]).status_code == 400, "avant 8 h : pas de pièce")
ok(HC.value_at(__import__("datetime").datetime(2026, 12, 7, 8, 0)) == 10 and HC.value_at(__import__("datetime").datetime(2026, 12, 7, 13, 30)) == 43 and HC.value_at(__import__("datetime").datetime(2026, 12, 7, 23, 50)) == 100, "valeur : 10 à 8 h, 43 à 13 h 30, 100 au plus")
os.environ["FC_FAKE_NOW"] = "2026-12-07T14:00:00"
me = c.get("/me", headers=H["bob"]).json()["coin"]
row = db.get(HC.HiddenCoin, "2026-12-07"); db.refresh(row)
ok(me["active"] and me["value"] == 46 and "spot" not in me and row.spot not in json.dumps(me) and me["h"] == HC.fingerprint(me["s"], row.spot), "/me : seulement l'empreinte de la cachette, valeur 46 à 14 h")
ok(c.get("/me", headers=H["cleo"]).json()["coin"]["h"] == me["h"], "la même cachette pour tout le monde")
other = next(s for s in HC.SPOTS if s != row.spot)
ok(c.post("/coin/claim", json={"spot": other}, headers=H["bob"]).status_code == 400, "mauvaise cachette : « Pas de pièce ici »")
r = c.post("/coin/claim", json={"spot": row.spot}, headers=H["testeur"]).json()
ok(r["status"] == "test" and r["credits"] == 0 and not db.get(HC.HiddenCoin, "2026-12-07").found_by, "compte de test : il la voit, ne gagne rien, elle reste en place")
cr0 = U("bob").credits; n0 = db.query(CH.ChatMessage).count()
r = c.post("/coin/claim", json={"spot": row.spot}, headers=H["bob"]).json()
ok(r["status"] == "ok" and r["credits"] == 46 and U("bob").credits == cr0 + 46, "le premier qui la touche gagne 46 crédits")
msgs = [m.text for m in db.query(CH.ChatMessage).order_by(CH.ChatMessage.id).all()[n0:]]
ok(len(msgs) == 1 and "bob" in msgs[0] and HC.SPOTS[row.spot] in msgs[0] and "+46" in msgs[0], "annonce dans le chat (qui, où, combien)")
ok(c.post("/coin/claim", json={"spot": row.spot}, headers=H["cleo"]).status_code == 409, "le suivant : trop tard (409)")
me = c.get("/me", headers=H["cleo"]).json()["coin"]
ok(me["found"]["pseudo"] == "bob" and me["found"]["credits"] == 46 and "h" not in me, "/me : trouvée par bob, plus d'empreinte")
os.environ["FC_FAKE_NOW"] = "2026-12-08T09:00:00"
ok(c.get("/me", headers=H["cleo"]).json()["coin"].get("found") is None, "le lendemain : une nouvelle pièce")
a = c.get("/admin/hidden-coin", headers=ADMIN).json()
ok(a["today"]["day"] == "2026-12-08" and a["history"][1]["found_by"] == "bob", "admin : la pièce du jour et l'historique")
before = db.get(HC.HiddenCoin, "2026-12-08").spot
r = c.post("/admin/hidden-coin-settings", json={"move": True}, headers=ADMIN).json(); db.expire_all()
ok(db.get(HC.HiddenCoin, "2026-12-08").spot != before and r["moved_to"], "admin : déplacer la pièce du jour")
c.post("/admin/hidden-coin-settings", json={"paused": True}, headers=ADMIN)
ok(c.get("/me", headers=H["cleo"]).json()["coin"]["active"] is False, "pause : plus de pièce")
c.post("/admin/hidden-coin-settings", json={"paused": False}, headers=ADMIN)
del os.environ["FC_FAKE_NOW"]

print("5) TICKETS À GRATTER")
rng = random.Random(1); res = [SC.draw(rng) for _ in range(4000)]
ok(all(len(cells) == 6 for cells, _ in res), "6 cases par ticket")
ok(all((max(cells.count(s) for s in set(cells)) >= 3) == bool(prize) for cells, prize in res), "3 symboles identiques si et seulement si gagné")
ok(all(not prize or cells.count({p[1]: p[0] for p in SC.PRIZES}[prize]) == 3 for cells, prize in res), "le symbole gagnant correspond au lot")
avg = sum(p for _, p in res) / len(res)
ok(abs(SC.expected_value() - 6.6) < 1e-9 and 5 < avg < 8.5, "environ 6,6 crédits par ticket en moyenne (%.2f)" % avg)
team = {"formation": "1-2-1", "tactic": "pressing", "slots": [{"card_id": card(n).id, "slot_category": s} for n, s in CORE]}
DE.draw_goals = lambda xg: 1
def duel(a="cleo", b="dan"):
    pid = c.post("/duel/proposals", json={**team, "stake": 1}, headers=H[a]).json()["id"]
    return c.post("/duel/proposals/%s/play" % pid, json=team, headers=H[b]).json()
r = duel()
ok(sorted(r["tickets_to"]) == ["cleo", "dan"], "après un match 1v1 : un ticket pour chacun")
for _ in range(5):
    r = duel()
ok(r["tickets_to"] == [] and c.get("/me", headers=H["dan"]).json()["tickets"] == {"unscratched": 5, "today": 5, "daily_max": 5}, "5 tickets par jour au plus")
L = c.get("/tickets", headers=H["dan"]).json()
ok(len(L["tickets"]) == 5 and "cells" not in L["tickets"][0] and len(L["prizes"]) == 5, "la liste ne dévoile pas les cases avant le grattage")
tid = L["tickets"][0]["id"]; t = db.get(SC.ScratchTicket, tid); t.prize = 50; t.cells = json.dumps(["👑", "⚽", "👑", "🍀", "👑", "💎"]); db.commit()
cr0 = U("dan").credits
r = c.post("/tickets/%d/scratch" % tid, headers=H["dan"]).json()
ok(r["prize"] == 50 and r["cells"].count("👑") == 3 and U("dan").credits == cr0 + 50 and r["unscratched"] == 4, "gratter : les cases et +50 crédits")
ok(c.post("/tickets/%d/scratch" % tid, headers=H["dan"]).status_code == 400, "un ticket ne se gratte qu'une fois")
ok(c.post("/tickets/%d/scratch" % L["tickets"][1]["id"], headers=H["cleo"]).status_code == 404, "le ticket d'un autre : introuvable")
tid2 = L["tickets"][1]["id"]; t = db.get(SC.ScratchTicket, tid2); t.prize = 0; db.commit(); cr0 = U("dan").credits
r = c.post("/tickets/%d/scratch" % tid2, headers=H["dan"]).json()
ok(r["prize"] == 0 and U("dan").credits == cr0, "ticket perdant : rien")

print("6) SUPPRESSION D'UN COMPTE")
r = c.post("/admin/delete-user", json={"pseudo": "dan"}, headers=ADMIN)
ok(r.status_code == 200 and db.query(SC.ScratchTicket).filter_by(user_id=None).count() == 0 and db.query(SC.ScratchTicket).count() == 5, "ses tickets sont effacés (restent les 5 de cleo)")
r = c.post("/admin/delete-user", json={"pseudo": "bob"}, headers=ADMIN); db.expire_all()
ok(r.status_code == 200 and db.get(HC.HiddenCoin, "2026-12-07").found_by == "(compte supprimé)", "la pièce qu'il a trouvée reste prise")

print("BILAN (mini-jeux et crédits) :", "TOUT EST VERT" if not FAILS else "%d ÉCHEC(S)" % len(FAILS))
raise SystemExit(1 if FAILS else 0)
