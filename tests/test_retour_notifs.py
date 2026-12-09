"""
Test : bonus de retour, pack offert pour les notifications, source d'inscription (branche retour-et-notifs). Lancé par tests/run_tests.py.
"""
import os
os.environ["PUSH_ALLOW_ANY_ENDPOINT"] = "1"
from datetime import date, datetime, timedelta
from fastapi.testclient import TestClient
from app.main import app
from app.database import SessionLocal
from app import comeback as CB, push
from app.models import User, JobRun
from app.profiles import UserCounter
from app.sessions import UserSession
c = TestClient(app); FAILS = []
def ok(cond, msg):
    print(("  OK   " if cond else "  ÉCHEC ") + msg)
    if not cond: FAILS.append(msg)
db = SessionLocal()
ADMIN = {"X-Admin-Key": "k"}
def mk(p, src=None):
    r = c.post("/auth/register", json={"pseudo": p, "password": "test1234", "src": src}).json()
    return {"Authorization": "Bearer " + r["token"]}
def uid(p):
    db.expire_all(); return db.query(User).filter_by(pseudo=p).first()
def counter(p, key):
    db.expire_all(); r = db.query(UserCounter).filter_by(user_id=uid(p).id, key=key).first(); return r.value if r else None
def set_counter(p, key, v):
    r = db.query(UserCounter).filter_by(user_id=uid(p).id, key=key).first()
    if r is None: db.add(UserCounter(user_id=uid(p).id, key=key, value=v))
    else: r.value = v
    db.commit()
def ultra(p): return uid(p).pack_state.ultra_pack_tokens or 0
def rare(p): return uid(p).pack_state.rare_pack_tokens or 0
today = CB.game_logic.today_paris().toordinal()

print("1) NOUVEAU COMPTE ET SOURCE")
H = {"ana": mk("ana", "Affiche!"), "bob": mk("bob"), "cleo": mk("cleo")}
me = c.get("/me", headers=H["ana"]).json()
ok(me["comeback"]["unseen"] == 0 and me["comeback"]["push_reward"] == {"given": False, "pack": "rare"}, "/me : rien à montrer, pack des notifications pas encore pris")
ok(counter("ana", CB.LAST_KEY) == today, "le jour de visite est noté")
ok(counter("ana", "signup_src:affiche") == 1 and counter("bob", "signup_src:affiche") is None, "source « affiche » notée (minuscules, caractères nettoyés) ; rien sans source")
u0 = ultra("ana"); c.get("/me", headers=H["ana"])
ok(ultra("ana") == u0, "un nouveau compte ne reçoit pas de bonus de retour")

print("2) BONUS DE RETOUR")
set_counter("ana", CB.LAST_KEY, today - 6); c.get("/me", headers=H["ana"])
ok(ultra("ana") == u0 and counter("ana", CB.LAST_KEY) == today, "6 jours d'absence : pas de bonus (le jour est mis à jour)")
set_counter("ana", CB.LAST_KEY, today - 9); me = c.get("/me", headers=H["ana"]).json()
ok(ultra("ana") == u0 + 1 and me["comeback"]["unseen"] == 9, "9 jours d'absence : un pack ultra et la fenêtre « 9 jours »")
c.get("/me", headers=H["ana"])
ok(ultra("ana") == u0 + 1, "une seule fois pour ce retour")
ok(c.post("/comeback/seen", headers=H["ana"]).status_code == 200 and c.get("/me", headers=H["ana"]).json()["comeback"]["unseen"] == 0, "vu : la fenêtre ne revient plus")
set_counter("ana", CB.LAST_KEY, today - 8); c.get("/me", headers=H["ana"])
ok(ultra("ana") == u0 + 1, "nouvelle absence moins de 30 jours après le dernier bonus : rien")
set_counter("ana", CB.GRANT_KEY, today - 30); set_counter("ana", CB.LAST_KEY, today - 8); c.get("/me", headers=H["ana"])
ok(ultra("ana") == u0 + 2, "30 jours après le dernier bonus : de nouveau un pack ultra")
n = c.get("/notifications", headers=H["ana"]).json()
ok(any("Content de te revoir" in x["title"] for x in n["items"]), "notification « Content de te revoir » dans l'encadré")

print("3) COMPTE DE TEST")
t = uid("cleo"); t.is_test = True; db.commit()
set_counter("cleo", CB.LAST_KEY, today - 20); u1 = ultra("cleo"); c.get("/me", headers=H["cleo"])
ok(ultra("cleo") == u1, "compte de test : pas de bonus de retour")
t = uid("cleo"); t.is_test = False; db.commit()

print("4) REPRISE AU DÉMARRAGE")
db.query(UserCounter).filter_by(user_id=uid("bob").id, key=CB.LAST_KEY).delete(); db.query(JobRun).filter_by(name=CB.BACKFILL_JOB).delete()
for s in db.query(UserSession).filter_by(user_id=uid("bob").id).all(): s.last_seen = datetime.utcnow() - timedelta(days=12)
db.commit()
n1 = CB.backfill(db)
ok(n1 >= 1 and counter("bob", CB.LAST_KEY) == today - 12, "dernier jour de visite repris de la dernière connexion (il y a 12 jours)")
ok(CB.backfill(db) == 0, "une seule fois (verrou)")
u2 = ultra("bob"); c.get("/me", headers=H["bob"])
ok(ultra("bob") == u2 + 1, "le joueur parti avant la mise en ligne reçoit bien son bonus à son retour")

print("5) PACK DES NOTIFICATIONS")
if push.AVAILABLE:
    sub = {"endpoint": "https://push.example/abc", "keys": {"p256dh": "x" * 20, "auth": "y" * 10}}
    r0 = rare("bob"); r = c.post("/push/subscribe", json=sub, headers=H["bob"]).json()
    ok(r["reward"] == "rare" and rare("bob") == r0 + 1, "premier abonnement : un pack rare")
    r = c.post("/push/subscribe", json=sub, headers=H["bob"]).json()
    ok(r["reward"] is None and rare("bob") == r0 + 1, "réabonnement du même compte : rien de plus")
    c.post("/push/unsubscribe", json={"endpoint": sub["endpoint"]}, headers=H["bob"])
    r = c.post("/push/subscribe", json=dict(sub, endpoint="https://push.example/def"), headers=H["bob"]).json()
    ok(r["reward"] is None and rare("bob") == r0 + 1, "désabonné puis autre appareil : toujours une seule fois par compte")
    ok(c.get("/me", headers=H["bob"]).json()["comeback"]["push_reward"]["given"] is True, "/me : pack des notifications pris (le bandeau disparaît)")
else:
    print("  (notifications indisponibles ici : partie sautée)")

print("6) ADMIN ET SUPPRESSION")
a = c.get("/admin/comeback", headers=ADMIN).json()
ok(a["sources"]["affiche"]["count"] == 1 and a["sources"]["affiche"]["accounts"][0]["pseudo"] == "ana", "admin : comptes venus par l'affiche")
ok(any(g["pseudo"] == "ana" for g in a["grants"]) and any(g["pseudo"] == "bob" and g["days_away"] == 12 for g in a["grants"]), "admin : bonus de retour versés")
ok(c.get("/admin/comeback").status_code in (401, 403), "admin : clé exigée")
c.post("/admin/delete-user", json={"pseudo": "ana"}, headers=ADMIN); db.expire_all()
ok(db.query(CB.ComebackGrant).count() == 1, "compte supprimé : ses bonus de retour aussi")

db.close()
print()
if FAILS:
    print("ÉCHECS :", len(FAILS)); raise SystemExit(1)
print("TOUT EST VERT")
