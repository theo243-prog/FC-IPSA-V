"""
Test : le Loup reprend du buzz (module loup, branche loup-buzz). Calcul des pleines lunes, nuits de pleine lune (crédits ×3, plafond ×3,
hurlements ×2), hurlement (lot, plafond du jour, chat, notification, récit), crédits au défi du club, succès « Meute » et « Hurleur »,
reprise de l'historique, annonces, /me, /duel/config, administration, suppression d'un compte. Lancé par tests/run_tests.py.
"""
import json
from datetime import date, datetime, timedelta
from fastapi.testclient import TestClient
from app.main import app
from app.database import SessionLocal
from app import loup as LOUP, duel_engine as DE, game_logic as GL, missions as MI, profiles as PR, cosmetics as CO, club as CLB, chat as CH
from app.models import User, Card, Player, OwnedCard, Tier, Duel, JobRun, AppSetting
c = TestClient(app); FAILS = []
def ok(cond, msg):
    print(("  OK   " if cond else "  ÉCHEC ") + msg)
    if not cond: FAILS.append(msg)
db = SessionLocal(); real_today = GL.today_paris
ADMIN = {"X-Admin-Key": "k"}
card = lambda n, t="commune": db.query(Card).join(Player).filter(Player.name == n, Card.tier == Tier(t)).first()
U = lambda p: (db.expire_all(), db.query(User).filter_by(pseudo=p).first())[1]
CORE = [("Mathis", "GB"), ("Nathan", "DEF"), ("Hugo", "MC"), ("Enzo", "MC"), ("Lucas", "ATT")]
def mk(p):
    t = c.post("/auth/register", json={"pseudo": p, "password": "test1234"}).json()["token"]; u = db.query(User).filter_by(pseudo=p).first(); u.credits = 2000
    for n, _ in CORE: db.add(OwnedCard(user_id=u.id, card_id=card(n).id, quantity=1))
    db.commit(); return {"Authorization": "Bearer " + t}
H = {p: mk(p) for p in ("ana", "bob", "cleo")}
team = {"formation": "1-2-1", "tactic": "pressing", "slots": [{"card_id": card(n).id, "slot_category": s} for n, s in CORE]}
def special(name, poste, tier):
    p = Player(name=name, poste=poste); db.add(p); db.flush()
    k = Card(player_id=p.id, tier=Tier(tier), vitesse=0, tir=0); db.add(k); db.commit(); return k
def give(pseudo, k):
    db.add(OwnedCard(user_id=U(pseudo).id, card_id=k.id, quantity=1)); db.commit()
wolf_l, wolf_c = special("Loup Lune", "MASCOTTE", "legendaire"), special("Loup Gris", "MASCOTTE", "commune")
give("ana", wolf_l); give("bob", wolf_c); give("cleo", wolf_l)
DE.draw_goals = lambda xg: 1                                  # matchs nuls : la mise revient à chacun
def duel(creator="ana", player="bob", cteam=None, pteam=None):
    pid = c.post("/duel/proposals", json={**(cteam or team), "stake": 3}, headers=H[creator]).json()["id"]
    return c.post("/duel/proposals/%s/play" % pid, json=pteam or team, headers=H[player]).json()
class Rig:                                                    # tirage du hurlement contrôlé
    def __init__(self, val, kind="credits"): self.val, self.kind = val, kind
    def random(self): return self.val
    def choices(self, pop, weights=None): return [self.kind]

print("1) LA LUNE")
moons = {LOUP.full_moon_instant(k).strftime("%Y-%m-%d %H") for k in range(280, 345)}
ok({"2025-01-13 22", "2025-11-05 13", "2025-12-04 23", "2026-12-24 01"} <= moons, "pleines lunes connues retrouvées à l'heure près (13/01/2025, 05/11/2025, 04/12/2025, 24/12/2026)")
ok(LOUP.astro_full_moon_days(date(2026, 12, 1), date(2026, 12, 31)) == [date(2026, 12, 24)], "décembre 2026 : une pleine lune, le 24 (heure de Paris)")
ok(LOUP.astro_full_moon_days(date(2027, 1, 1), date(2027, 3, 31)) == [date(2027, 1, 22), date(2027, 2, 21), date(2027, 3, 22)], "les trois suivantes : 22/01, 21/02 (20/02 à 23 h 23 UTC = minuit passé à Paris), 22/03/2027")
ok(LOUP.is_full_moon(db, date(2026, 12, 24)) and not LOUP.is_full_moon(db, date(2026, 12, 23)), "is_full_moon : le 24 oui, le 23 non")
ok(LOUP.next_full_moon(db, date(2026, 12, 6)) == date(2026, 12, 24), "prochaine pleine lune après le 6 décembre : le 24")

print("2) ADMINISTRATION")
ok(c.get("/admin/loup").status_code in (401, 403), "sans clé : refusé")
r = c.post("/admin/loup-settings", json={"extra_day": "2026-12-10"}, headers=ADMIN)
ok(r.status_code == 200 and LOUP.is_full_moon(db, date(2026, 12, 10)), "un jour de pleine lune en plus (pour essayer)")
ok(c.post("/admin/loup-settings", json={"extra_day": "demain"}, headers=ADMIN).status_code == 400, "date invalide : 400")
c.post("/admin/loup-settings", json={"remove_day": "2026-12-10", "paused": True}, headers=ADMIN); db.expire_all()
ok(not LOUP.is_full_moon(db, date(2026, 12, 24)) and LOUP.next_full_moon(db) is None, "pause : plus de pleine lune")
c.post("/admin/loup-settings", json={"paused": False}, headers=ADMIN); db.expire_all()
a = c.get("/admin/loup", headers=ADMIN).json()
ok(a["settings"] == {"paused": False, "extra_days": []} and len(a["next_full_moons"]) >= 6 and a["rules"]["full_moon_factor"] == 3, "GET /admin/loup : réglage, prochaines pleines lunes, règles")

print("3) NUIT DE PLEINE LUNE : CRÉDITS ×3, PLAFOND ×3")
LOUP.HOWL_ENABLED = False
GL.today_paris = lambda: real_today() + timedelta(days=1)
LOUP.MOON_OVERRIDE = True
res = [duel(cteam={**team, "mascot_card_id": wolf_l.id}, pteam={**team, "mascot_card_id": wolf_c.id}) for _ in range(10)]
la = [r.get("loup_credits", {}).get("ana", 0) for r in res]; lb = [r.get("loup_credits", {}).get("bob", 0) for r in res]
ok(la == [15] * 6 + [0] * 4, "Loup légendaire : 15 crédits par match (5 × 3), plafond 90 (30 × 3) (%s)" % la)
ok(lb == [3] * 10, "Loup commun : 3 crédits par match (1 × 3) (%s)" % lb)
log = PR._counter(db, U("ana").id, "loup_matches")
ok(log == 10 and PR._counter(db, U("bob").id, "loup_matches") == 10, "la meute : 10 matchs avec un Loup comptés pour chacun")
r = duel(cteam={**team, "mascot_card_id": wolf_l.id}, pteam={**team, "mascot_card_id": wolf_c.id})
ok(not r.get("loup_credits") and PR._counter(db, U("bob").id, "loup_matches") == 11, "après les 10 premiers matchs 1v1 du jour : plus de crédits, mais le match compte pour la meute")
LOUP.MOON_OVERRIDE = False
GL.today_paris = lambda: real_today() + timedelta(days=2)
r = duel(cteam={**team, "mascot_card_id": wolf_l.id})
ok(r.get("loup_credits", {}).get("ana") == 5, "nuit normale : le barème habituel (5)")

print("4) LE HURLEMENT")
LOUP.HOWL_ENABLED = True
ok(abs(LOUP.howl_chance(wolf_c, 0, False) - 0.02) < 1e-9 and abs(LOUP.howl_chance(wolf_l, 5, False) - 0.075) < 1e-9 and abs(LOUP.howl_chance(wolf_l, 0, True) - 0.10) < 1e-9,
   "chances : commune 2 %, légendaire niveau 5 7,5 %, légendaire sous la pleine lune 10 %")
LOUP.RNG = Rig(0.5)
r = duel(cteam={**team, "mascot_card_id": wolf_l.id})
ok(not r.get("loup_howls"), "tirage au-dessus de la chance : pas de hurlement")
a0 = U("ana").credits; LOUP.RNG = Rig(0.0, "credits")
r = duel(cteam={**team, "mascot_card_id": wolf_l.id})
hw = (r.get("loup_howls") or {}).get("ana")
ok(hw and hw["kind"] == "credits" and hw["credits"] == 50 and U("ana").credits - a0 == 5 + 50, "hurlement : +50 crédits en plus des 5 du Loup (%s)" % hw)
ok(r["lineups"]["defender"]["mascot"].get("howl", {}).get("kind") == "credits" and "howl" not in (r["lineups"]["challenger"].get("mascot") or {}), "le récit montre le hurlement dans la composition du bon joueur")
msgs = [m.text for m in db.query(CH.ChatMessage).filter(CH.ChatMessage.kind == "event").all()]
ok(any("Le Loup de ana a hurlé" in t and "+50 crédits" in t for t in msgs), "annonce du chat : « Le Loup de ana a hurlé : +50 crédits ! »")
ok(PR._counter(db, U("ana").id, "loup_howls") == 1 and db.query(LOUP.LoupHowl).count() == 1, "hurlement compté (succès Hurleur) et noté pour l'administration")
m0 = U("ana").pack_state.match_pack_tokens; LOUP.RNG = Rig(0.0, "match")
r = duel(cteam={**team, "mascot_card_id": wolf_l.id})
ok((r.get("loup_howls") or {}).get("ana", {}).get("kind") == "match" and U("ana").pack_state.match_pack_tokens == m0 + 1, "hurlement : un pack match")
r = duel(cteam={**team, "mascot_card_id": wolf_l.id})
ok(not (r.get("loup_howls") or {}).get("ana") and MI.daily_count(db, U("ana"), "loup_howls") == 2, "au plus 2 hurlements par jour")
ok(not (r.get("loup_howls") or {}).get("bob"), "pas de Loup : jamais de hurlement")
u = U("cleo"); u.is_test = True; db.commit(); n0 = db.query(CH.ChatMessage).count()
r = duel(creator="cleo", cteam={**team, "mascot_card_id": wolf_l.id})
ok((r.get("loup_howls") or {}).get("cleo") and db.query(CH.ChatMessage).count() == n0, "compte de test : il hurle, mais rien dans le chat")
u = U("cleo"); u.is_test = False; db.commit()
LOUP.RNG = Rig(0.5)

print("5) DÉFI DU CLUB")
GL.today_paris = lambda: real_today() + timedelta(days=3)
CLB.today = lambda: "2026-12-20"
b0 = U("bob").credits
lv = c.get("/club", headers=H["bob"]).json()["levels"][0]["level"]
r = c.post("/club/%s/play" % lv, json={**team, "mascot_card_id": wolf_c.id}, headers=H["bob"]).json()
gain = r["club"]["credits"] if r["club"].get("rewarded") else 0
ok(r["club"]["loup_credits"] == 1 and r["lineups"]["challenger"]["mascot"]["credits_won"] == 1 and U("bob").credits - b0 == gain + 1, "défi du club : le Loup commun rapporte 1 crédit")
ok(MI.daily_count(db, U("bob"), "loup_credits") == 1 and MI.daily_count(db, U("bob"), "duel_matches") == 0, "même plafond du jour que le 1v1, sans compter un match 1v1")

print("6) SUCCÈS DE LA MEUTE")
L = {l["id"]: l for l in PR.LADDERS}
ok(L["meute"]["goals"][:4] == [10, 50, 150, 400] and L["meute"].get("master_at") == 4 and L["hurleur"]["goals"] == [1, 5, 15], "succès Meute (10/50/150/400) et Hurleur (1/5/15)")
ok(CO.MASTER_TITLES["meute"] == "Chef de meute" and CO.MASTER_TITLES["hurleur"] == "Enfant de la lune" and CO.BASE_TITLES["meute"] == "Louveteau", "titres : Louveteau, Chef de meute, Hurleur, Enfant de la lune")
m = PR.metrics(db, U("ana"))
ok(m["loup_matches"] >= 10 and m["loup_howls"] == 2, "mesures des succès : matchs avec un Loup et hurlements (%s, %s)" % (m["loup_matches"], m["loup_howls"]))

print("7) REPRISE DE L'HISTORIQUE")
db.query(JobRun).filter_by(name=LOUP.BACKFILL_JOB).delete()
db.query(PR.UserCounter).filter_by(key="loup_matches").delete(); db.commit()
n = LOUP.backfill(db)
exp = sum(1 for d in db.query(Duel).all() for side in ("challenger", "defender") if (json.loads(d.lineups_json or "{}").get(side) or {}).get("mascot"))
ok(n == exp + 1 and PR._counter(db, U("bob").id, "loup_matches") >= 12, "les matchs déjà joués avec un Loup sont repris (1v1 et club : %d)" % n)
ok(LOUP.backfill(db) == 0, "une seule fois (verrou)")

print("8) /me, /duel/config, ANNONCES")
GL.today_paris = real_today
me = c.get("/me", headers=H["ana"]).json()
ok(set(me["loup"]) >= {"full_moon", "tomorrow", "next_full_moon", "factor"} and me["loup"]["factor"] == 3, "/me renvoie l'état de la lune")
cfg = c.get("/duel/config").json()
ok(cfg["loup_howl_credits"] == 50 and cfg["loup_howl_daily_max"] == 2 and cfg["loup_full_moon_factor"] == 3 and cfg["loup_howl_chance"]["legendaire"] == 0.05, "/duel/config donne les règles du hurlement")
LOUP.MOON_OVERRIDE = True
n0 = db.query(CH.ChatMessage).count()
LOUP.tick(db); LOUP.tick(db)
moon_msgs = [m.text for m in db.query(CH.ChatMessage).order_by(CH.ChatMessage.id).all()[n0:]]
from app import weekly
h = weekly.to_paris(datetime.utcnow()).hour
expect = (1 if h >= LOUP.DAY_HOUR else 0) + (1 if h >= LOUP.EVE_HOUR else 0)
ok(len(moon_msgs) == expect and all("pleine lune" in t for t in moon_msgs), "annonces (le jour dès 8 h, la veille dès 18 h), une seule fois chacune (%d)" % len(moon_msgs))
LOUP.MOON_OVERRIDE = False

print("9) SUPPRESSION D'UN COMPTE")
r = c.post("/admin/delete-user", json={"pseudo": "ana"}, headers=ADMIN)
ok(r.status_code == 200 and db.query(LOUP.LoupHowl).filter_by(user_id=None).count() == 0 and db.query(LOUP.LoupHowl).count() == 1, "ses hurlements sont effacés (reste celui de cleo)")

print("BILAN (Loup) :", "TOUT EST VERT" if not FAILS else "%d ÉCHEC(S)" % len(FAILS))
raise SystemExit(1 if FAILS else 0)
