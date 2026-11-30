"""
Test : changement de saison des divisions (bug du 01/12/2026). À minuit le 1er, le mois change avant que la saison d'avant soit clôturée
(Elo remis à 1000) : aucune récompense de division ne doit être versée dans ce moment-là, et la commande d'administration reprend celles
versées à tort (crédits, pack pas encore ouvert) pour qu'elles redeviennent à gagner.
Lancé par tests/run_tests.py.
"""
from datetime import date, datetime, timedelta
from fastapi.testclient import TestClient
from app.main import app
from app.database import SessionLocal
from app import divisions as DV, seasons, game_logic
from app.models import User, PackState, Duel
c = TestClient(app); FAILS = []
def ok(cond, msg):
    print(("  OK   " if cond else "  ÉCHEC ") + msg)
    if not cond: FAILS.append(msg)
db = SessionLocal(); A = {"X-Admin-Key": "k"}
H = {p: {"Authorization": "Bearer " + c.post("/auth/register", json={"pseudo": p, "password": "test1234"}).json()["token"]} for p in ("divelite", "divor")}
U = lambda p: (db.expire_all(), db.query(User).filter_by(pseudo=p).first())[1]
real_today = game_logic.today_paris
c.get("/me", headers=H["divelite"])                                # (crée la ligne de saison si besoin)
NOV, DEC = "2026-11", "2026-12"

print("1) MINUIT : LE MOIS A CHANGÉ, LA SAISON N'EST PAS ENCORE CLÔTURÉE")
st = db.query(seasons.SeasonState).first()
if st is None:
    st = seasons.SeasonState(id=1, current_key=NOV); db.add(st)
st.current_key = NOV; db.commit()
u = U("divelite"); u.elo = 2100; db.commit()
game_logic.today_paris = lambda now_utc=None: date(2026, 12, 1)
ok(DV.season_ready(db) is False, "saison de novembre pas encore clôturée : pas prête")
cr0 = U("divelite").credits
c.get("/me", headers=H["divelite"])
db.expire_all()
ok(U("divelite").credits == cr0 and not DV.reached(db, U("divelite").id, DEC), "Élite à 2100 avec l'Elo de novembre : AUCUNE récompense de décembre")
st = db.query(seasons.SeasonState).first(); st.current_key = DEC; db.commit()
u = U("divelite"); u.elo = 1000; db.commit()
ok(DV.season_ready(db) is True, "une fois la saison clôturée (Elo remis à 1000) : prête")
c.get("/me", headers=H["divelite"]); db.expire_all()
ok(U("divelite").credits == cr0 and not DV.reached(db, U("divelite").id, DEC), "à 1000 : rien (Argent)")

print("2) REPRENDRE LES RÉCOMPENSES VERSÉES PAR ERREUR")
# ce que le bug avait fait : Or → Élite versés à divelite en décembre
ue = U("divelite"); ps = db.query(PackState).filter_by(user_id=ue.id).first()
given = 0
for did in ("or", "platine", "diamant", "champion", "elite"):
    rw = DV.REWARDS[did]; given += rw.get("credits", 0)
    db.add(DV.DivisionReached(user_id=ue.id, season=DEC, division=did, credits=rw.get("credits", 0), pack=rw.get("pack")))
ue.credits += given
ps.rare_pack_tokens = (ps.rare_pack_tokens or 0) + 1; ps.match_pack_tokens = (ps.match_pack_tokens or 0) + 1; ps.epic_pack_tokens = (ps.epic_pack_tokens or 0) + 1
ps.ultra_pack_tokens = 0                                             # le pack ultra a déjà été ouvert
db.commit()
# divor a VRAIMENT atteint l'Or en décembre (match 1v1 après la remise à 1000) : sa récompense reste
uo = U("divor"); other = U("divelite")
db.add(Duel(challenger_id=uo.id, defender_id=other.id, stake=0, formation_challenger="1-2-1", formation_defender="1-2-1", score_challenger=2, score_defender=0,
            elo_challenger_before=1000, elo_defender_before=1000, elo_challenger_after=1210, elo_defender_after=990,
            lineups_json="{}", events_json="[]", created_at=datetime(2026, 12, 1, 10, 0)))
db.add(DV.DivisionReached(user_id=uo.id, season=DEC, division="or", credits=50)); db.commit()
before = U("divelite").credits
r = c.post("/admin/divisions-rollover-fix", json={"season": DEC}, headers=A).json()
ok(not r["applied"] and r["count"] == 5 and {x["pseudo"] for x in r["rows"]} == {"divelite"}, "aperçu : les 5 récompenses de divelite, pas l'Or mérité de divor")
ok(U("divelite").credits == before and len(DV.reached(db, U("divelite").id, DEC)) == 5, "l'aperçu ne change rien")
r = c.post("/admin/divisions-rollover-fix", json={"season": DEC, "dry_run": False}, headers=A).json()
db.expire_all(); ps = db.query(PackState).filter_by(user_id=U("divelite").id).first()
ok(r["applied"] and U("divelite").credits == before - given, "crédits repris (%d)" % given)
ok(ps.rare_pack_tokens == 0 and ps.match_pack_tokens == 0 and ps.epic_pack_tokens == 0, "packs pas encore ouverts repris")
ok(any(x["division"] == "elite" and x.get("pack_taken") is False for x in r["rows"]), "pack ultra déjà ouvert : signalé, impossible à reprendre")
ok(not DV.reached(db, U("divelite").id, DEC) and DV.reached(db, U("divor").id, DEC) == {"or"}, "les divisions redeviennent à gagner ; l'Or de divor reste")
ok(c.post("/admin/divisions-rollover-fix", json={"season": DEC}).status_code in (401, 403), "clé admin obligatoire")

print("3) ELLES SE REGAGNENT NORMALEMENT")
u = U("divelite"); u.elo = 1250; db.commit()
cr1 = U("divelite").credits
c.get("/me", headers=H["divelite"]); db.expire_all()
from app import credit_log as CLG
ok(DV.reached(db, U("divelite").id, DEC) == {"or"} and db.query(CLG.CreditLog).filter_by(user_id=U("divelite").id, label="Division Or", delta=DV.REWARDS["or"]["credits"]).count() == 1, "montée en Or en décembre : récompense versée à nouveau (une seule fois)")
game_logic.today_paris = real_today

print()
print("RÉSULTAT :", "TOUT EST VERT" if not FAILS else "%d ÉCHEC(S)" % len(FAILS))
raise SystemExit(1 if FAILS else 0)
