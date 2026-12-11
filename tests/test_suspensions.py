"""
Test (branche suspensions-cartons, 11/12/2026, demandé par Théo) : un carton dans un vrai match suspend toutes les cartes du joueur
en match 1v1 (jaune 1 jour, rouge 3 jours, à partir de l'enregistrement du match). Publier ou relever un défi avec une carte
suspendue est refusé ; un défi déjà publié devenu invalide est annulé et la mise rendue ; le défi du club reste possible ;
supprimer le match lève la suspension ; annonce dans le chat. Lancé par tests/run_tests.py.
"""
from datetime import timedelta

from fastapi.testclient import TestClient
from app.main import app
from app.database import SessionLocal
from app import duel_engine as DE, suspensions as SU
from app.models import User, Card, Player, OwnedCard, Tier, MatchProposal
from app.chat import ChatMessage
c = TestClient(app); A = {"X-Admin-Key": "k"}; FAILS = []
def ok(cond, msg):
    print(("  OK   " if cond else "  ÉCHEC ") + msg)
    if not cond: FAILS.append(msg)
db = SessionLocal(); CORE = ["Lucas", "Hugo", "Nathan", "Léo", "Enzo"]; SPARE = "Axel"
card = lambda n, t=Tier.commune: db.query(Card).join(Player).filter(Player.name == n, Card.tier == t).first()
def mk(p, credits=1000):
    t = c.post("/auth/register", json={"pseudo": p, "password": "test1234"}).json()["token"]; u = db.query(User).filter_by(pseudo=p).first(); u.credits = credits
    for n in CORE + [SPARE]:
        db.add(OwnedCard(user_id=u.id, card_id=card(n).id, quantity=1))
    rare = card("Lucas", Tier.rare)
    if rare: db.add(OwnedCard(user_id=u.id, card_id=rare.id, quantity=1))
    db.commit(); return {"Authorization": "Bearer " + t}
H = {"spa": mk("spa"), "spb": mk("spb")}
credits = lambda p: (db.expire_all(), db.query(User).filter_by(pseudo=p).first().credits)[1]
def team(names): return {"formation": "1-2-1", "tactic": "pressing", "slots": [{"card_id": card(n).id, "slot_category": cat} for n, cat in zip(names, ["GB", "DEF", "MC", "MC", "ATT"])]}
T1 = team(CORE); T2 = team([SPARE] + CORE[1:])            # T2 : sans Lucas
DE.draw_goals = lambda xg: 1

print("1) UN DÉFI PUBLIÉ AVANT LE CARTON")
pid_old = c.post("/duel/proposals", json={**T1, "stake": 7}, headers=H["spa"]).json()["id"]
ok(credits("spa") == 993, "défi publié avec Lucas (mise 7 séquestrée)")

print("2) LE MATCH AVEC UN CARTON")
before = db.query(ChatMessage).count()
r = c.post("/admin/record-match", json={"date": "2026-12-05", "opponent": "AS Carton", "score_us": 1, "score_them": 1,
           "cartons_jaunes": ["Hugo", "Lucas"], "cartons_rouges": ["Lucas"]}, headers=A)
ok(r.status_code == 200, "match enregistré (%s)" % r.status_code)
d = r.json(); mid = d.get("match_id"); sp = {s["player"]: s for s in d.get("suspensions", [])}
ok(sp.get("Lucas", {}).get("kind") == "rouge" and sp.get("Hugo", {}).get("kind") == "jaune", "Lucas : rouge (jaune + rouge), Hugo : jaune (%s)" % d.get("suspensions"))
db.expire_all(); rows = {SU.LABELS[r.kind]: r for r in db.query(SU.CardSuspension).filter_by(match_id=mid).all()}
act = SU.active(db)
pl = lambda n: db.query(Player).filter_by(name=n).first().id
ok(abs((act[pl("Lucas")]["ends_at"] - SU.now_paris()) - timedelta(days=3)) < timedelta(minutes=2), "rouge : 3 jours à partir de maintenant")
ok(abs((act[pl("Hugo")]["ends_at"] - SU.now_paris()) - timedelta(days=1)) < timedelta(minutes=2), "jaune : 1 jour à partir de maintenant")
msgs = [m.text for m in db.query(ChatMessage).order_by(ChatMessage.id).all()[before:]]
ok(any("Lucas" in m and "rouge" in m and "3 jours" in m for m in msgs) and any("Hugo" in m and "jaune" in m and "1 jour" in m for m in msgs), "annonces dans le chat (%s)" % msgs)
me = c.get("/me", headers=H["spb"]).json()
ok({s["player_name"] for s in me.get("suspensions", [])} == {"Lucas", "Hugo"}, "/me renvoie les suspensions en cours")
ok(c.get("/suspensions").status_code == 200 and len(c.get("/suspensions").json()["items"]) == 2, "GET /suspensions (public)")

print("3) LE 1V1 EST BLOQUÉ")
r = c.post("/duel/proposals", json={**T1, "stake": 1}, headers=H["spb"])
ok(r.status_code == 400 and "suspendu" in r.json().get("detail", ""), "publier un défi avec Lucas : refusé (%s)" % r.json().get("detail"))
T3 = team(["Lucas", "Axel", "Nathan", "Léo", "Enzo"])     # sans Hugo, avec Lucas (commune)
rare = card("Lucas", Tier.rare)
if rare:
    T4 = {"formation": "1-2-1", "tactic": "pressing", "slots": [{"card_id": rare.id, "slot_category": "GB"}] + T2["slots"][1:]}
    T4["slots"] = [{"card_id": rare.id, "slot_category": "GB"}, {"card_id": card("Axel").id, "slot_category": "DEF"}] + [{"card_id": card(n).id, "slot_category": c_} for n, c_ in zip(["Nathan", "Léo", "Enzo"], ["MC", "MC", "ATT"])]
    r = c.post("/duel/proposals", json={**T4, "stake": 1}, headers=H["spb"])
    ok(r.status_code == 400, "TOUTES les cartes du joueur : sa rare aussi est refusée")
good = team(["Axel", "Nathan", "Léo", "Enzo", "Nathan"])
r = c.post(f"/duel/proposals/{pid_old}/play", json=team(["Axel"] + ["Nathan", "Léo", "Enzo"] + ["Nathan"]), headers=H["spb"])   # (équipe invalide : doublon)
ok(r.status_code == 400, "équipe invalide refusée avant tout")
db.expire_all()
ok(db.query(MatchProposal).filter_by(id=pid_old).first() is not None, "le vieux défi existe encore")

print("4) LE VIEUX DÉFI EST ANNULÉ ET REMBOURSÉ")
# l'équipe de celui qui relève ne contient ni Lucas ni Hugo : seul le défi publié est en cause
no_susp = {"formation": "2-1-1", "tactic": "pressing", "slots": [{"card_id": card(n).id, "slot_category": c_} for n, c_ in zip(["Axel", "Nathan", "Léo", "Enzo"], ["GB", "DEF", "DEF", "MC"])]}
# il faut 5 cartes : on donne une carte de plus à spb
extra = db.query(Card).join(Player).filter(Player.name == "Mathis", Card.tier == Tier.commune).first()
ub = db.query(User).filter_by(pseudo="spb").first(); db.add(OwnedCard(user_id=ub.id, card_id=extra.id, quantity=1)); db.commit()
no_susp["slots"].append({"card_id": extra.id, "slot_category": "ATT"})
r = c.post(f"/duel/proposals/{pid_old}/play", json=no_susp, headers=H["spb"])
ok(r.status_code == 400 and "carton" in r.json().get("detail", ""), "relever le vieux défi : annulé, message clair (%s)" % r.json().get("detail"))
db.expire_all()
ok(db.query(MatchProposal).filter_by(id=pid_old).first() is None and credits("spa") == 1000, "le défi a disparu et la mise est rendue")
pid = c.post("/duel/proposals", json={**no_susp, "stake": 1}, headers=H["spb"])
ok(pid.status_code == 200, "un défi sans carte suspendue se publie (%s)" % pid.status_code)
r = c.post(f"/duel/proposals/{pid.json()['id']}/play", json=T1, headers=H["spa"])
ok(r.status_code == 400 and "suspendu" in r.json().get("detail", ""), "relever un défi avec Lucas : refusé")

print("5) LE DÉFI DU CLUB RESTE POSSIBLE")
r = c.post("/club/facile/play", json=T1, headers=H["spa"])
ok(r.status_code == 200, "défi du club avec Lucas suspendu : joué (%s %s)" % (r.status_code, r.text[:120]))

print("6) ADMIN ET SUPPRESSION DU MATCH")
ok(c.get("/admin/suspensions", headers=A).status_code == 200 and len(c.get("/admin/suspensions", headers=A).json()["active"]) == 2, "GET /admin/suspensions")
r = c.post("/admin/suspension-lift", json={"player_name": "Hugo"}, headers=A)
ok(r.status_code == 200 and r.json()["lifted"] == 1 and "Hugo" not in {s["player_name"] for s in SU.public(db)}, "lever la suspension de Hugo")
ok(c.post("/admin/suspension-lift", json={"player_name": "Personne"}, headers=A).status_code == 404, "joueur inconnu : 404")
r = c.post("/admin/delete-match", json={"match_id": mid}, headers=A)
ok(r.status_code == 200 and r.json().get("reverted", {}).get("suspensions") == "levées", "supprimer le match lève les suspensions (%s)" % r.json().get("reverted"))
db.expire_all()
ok(SU.public(db) == [], "plus aucune suspension")
r = c.post("/duel/proposals", json={**T1, "stake": 1}, headers=H["spa"])
ok(r.status_code == 200, "Lucas rejoue en 1v1")

print("7) LA SUSPENSION SE TERMINE TOUTE SEULE")
c.post("/admin/record-match", json={"date": "2026-12-06", "opponent": "AS Jaune", "score_us": 0, "score_them": 0, "cartons_jaunes": ["Nathan"]}, headers=A)
db.expire_all(); nid = pl("Nathan")
ok(nid in SU.active(db), "Nathan suspendu (jaune)")
ok(nid in SU.active(db, SU.now_paris() + timedelta(hours=23)) and nid not in SU.active(db, SU.now_paris() + timedelta(hours=24, minutes=1)), "fin au bout de 24 h")

print("8) RATTRAPAGE : MATCHS ENREGISTRÉS AVANT LA MISE EN LIGNE")
import json
from datetime import datetime
from app.models import Match
def old_match(opp, hours_ago, yellow=(), red=()):
    m = Match(date=datetime(2026, 12, 5), opponent=opp, score_us=0, score_them=1, created_at=datetime.utcnow() - timedelta(hours=hours_ago),
              yellow_json=json.dumps(list(yellow), ensure_ascii=False), red_json=json.dumps(list(red), ensure_ascii=False))
    db.add(m); db.commit(); return m.id
m_hier = old_match("AS Hier", 20, yellow=["Léo"], red=["Enzo"])     # rouge d'hier : encore 2 jours ; jaune d'hier : encore 4 h
m_vieux = old_match("AS Vieux", 4 * 24, red=["Axel"])                # rouge d'il y a 4 jours : fini
m_jaune = old_match("AS Fini", 30, yellow=["Mathis"])                # jaune d'il y a 30 h : fini
before = db.query(ChatMessage).count()
out = SU.backfill(db)
db.expire_all(); act = SU.active(db)
ok({s["player"] for s in out} == {"Enzo", "Léo"}, "rattrapage : Enzo et Léo suspendus, pas les cartons dont le délai est fini (%s)" % out)
start = SU.now_paris() - timedelta(hours=20)
ok(abs(act[pl("Enzo")]["ends_at"] - (start + timedelta(days=3))) < timedelta(minutes=2) and act[pl("Enzo")]["kind"] == "rouge", "rouge d'hier : 3 jours comptés depuis l'enregistrement du match")
ok(abs(act[pl("Léo")]["ends_at"] - (start + timedelta(days=1))) < timedelta(minutes=2), "jaune d'hier : fin 24 h après l'enregistrement")
ok(pl("Axel") not in act and pl("Mathis") not in act, "cartons trop anciens : pas de suspension")
msgs = [m.text for m in db.query(ChatMessage).order_by(ChatMessage.id).all()[before:]]
ok(any("Enzo" in m and "rouge" in m for m in msgs), "annonce dans le chat au rattrapage")
ok({s["player_name"] for s in c.get("/me", headers=H["spa"]).json().get("suspensions", [])} >= {"Enzo", "Léo"}, "/me renvoie les suspensions rattrapées")
enzo_team = team(["Lucas", "Hugo", "Nathan", "Léo", "Enzo"])
r = c.post("/duel/proposals", json={**enzo_team, "stake": 1}, headers=H["spb"])
ok(r.status_code == 400 and "suspendu" in r.json().get("detail", ""), "1v1 refusé avec la carte d'Enzo (%s)" % r.json().get("detail"))
ok(SU.backfill(db) == [], "rattrapage refait : rien de plus (pas de doublon ni de nouvelle annonce)")
c.post("/admin/suspension-lift", json={"player_name": "Enzo"}, headers=A)
db.expire_all()
ok(SU.backfill(db) == [] and pl("Enzo") not in SU.active(db), "suspension levée par l'admin : le rattrapage ne la remet pas")

print()
print("TOUT EST VERT" if not FAILS else "%d ÉCHEC(S)" % len(FAILS))
if FAILS:
    raise SystemExit(1)
