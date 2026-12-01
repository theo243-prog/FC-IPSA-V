"""
Test (branche admin-tentatives, 01/12/2026, demandé par Théo) : les tentatives ratées sur la clé admin sont notées (date, adresse,
route, motif, longueur), JAMAIS la clé essayée ; rien n'est bloqué ; consultables par l'admin seulement ; comptées au tableau de bord.
Lancé par tests/run_tests.py.
"""
from fastapi.testclient import TestClient
from app.main import app
from app.database import SessionLocal
from app import admin_attempts
c = TestClient(app); FAILS = []
def ok(cond, msg):
    print(("  OK   " if cond else "  ÉCHEC ") + msg)
    if not cond: FAILS.append(msg)
db = SessionLocal(); A = {"X-Admin-Key": "k"}
T = admin_attempts.AdminFailedAttempt
start = db.query(T).count()

print("1) LES TENTATIVES SONT NOTÉES")
ok(c.get("/admin/users").status_code == 403, "sans clé : refusé")
ok(c.get("/admin/users", headers={"X-Admin-Key": "devine123", "X-Forwarded-For": "203.0.113.7, 10.0.0.1"}).status_code == 403, "mauvaise clé : refusé")
ok(c.post("/admin/set-password", json={"pseudo": "x", "new_password": "abcd"}, headers={"X-Admin-Key": "kk"}).status_code == 403, "mauvaise clé sur une commande (module à part) : refusé")
c.post("/auth/register", json={"pseudo": "tenta", "password": "test1234"})
tok = c.post("/auth/login", json={"pseudo": "tenta", "password": "test1234"}).json()["token"]
r = c.get("/collection", headers={"Authorization": "Bearer " + tok, "X-Admin-Key": "zzz"})
ok(r.status_code == 200, "route publique avec une mauvaise clé : marche normalement (sans révéler les cartes)")
c.get("/collection", headers={"Authorization": "Bearer " + tok})
db.expire_all()
rows = db.query(T).order_by(T.id).all()[start:]
ok(len(rows) == 4, "4 tentatives notées (la collection sans clé n'en est pas une) — %d" % len(rows))
ok(rows[0].reason == "sans clé" and rows[0].key_len is None, "motif « sans clé »")
ok(rows[1].reason == "mauvaise clé" and rows[1].key_len == 9 and rows[1].ip == "203.0.113.7" and rows[1].path == "/admin/users", "mauvaise clé : longueur 9, adresse réelle (X-Forwarded-For), route")
ok(rows[2].path == "/admin/set-password" and rows[3].path == "/collection", "commande d'un autre module et route publique notées")
cols = [x for x in T.__table__.columns.keys()]
ok(not any("devine" in str(getattr(r, k) or "") for r in rows for k in cols), "la clé essayée n'est enregistrée nulle part")

print("2) RIEN N'EST BLOQUÉ")
for _ in range(15):
    c.get("/admin/users", headers={"X-Admin-Key": "faux"})
ok(c.get("/admin/users", headers=A).status_code == 200, "après 15 échecs, la bonne clé marche toujours")
ok(c.get("/admin/users", headers=A).status_code == 200 and db.query(T).count() == start + 19, "la bonne clé n'est pas notée")

print("3) CONSULTATION PAR L'ADMIN")
ok(c.get("/admin/failed-attempts").status_code == 403, "liste réservée à l'admin")
r = c.get("/admin/failed-attempts?limit=5", headers=A).json()
ok(len(r) == 5 and r[0]["motif"] in ("mauvaise clé", "sans clé") and "ip" in r[0] and "route" in r[0], "liste : la plus récente en premier")
r = c.get("/admin/failed-attempts?ip=203.0.113.7", headers=A).json()
ok(len(r) == 1 and r[0]["longueur"] == 9, "filtre par adresse")
g = c.get("/admin/failed-attempts-by-ip", headers=A).json()
ok(g and g[0]["tentatives"] >= 18 and sum(x["tentatives"] for x in g) >= 19, "regroupées par adresse, la plus active en premier")
s = c.get("/admin/stats", headers=A).json()
sec = [x for x in s["sections"] if x["title"].startswith("Clé admin")]
ok(sec and sec[0]["items"][0]["value"] >= 19, "tableau de bord : tentatives des dernières 24 h")

print("4) ESSAIS SUR L'ADRESSE DE LA PAGE ADMIN")
n0 = db.query(T).count()
ok(c.get("/admin-panel").status_code == 200, "ouverture normale de la page")
db.expire_all(); ok(db.query(T).count() == n0, "l'ouverture normale n'est pas notée")
c.post("/admin-panel", data={"key": "secret99"})
c.get("/admin-panel?key=secret99&user=admin")
c.get("/admin-panel/login")
c.put("/admin/users", json={})
db.expire_all()
new = db.query(T).order_by(T.id).all()[n0:]
ok(len(new) == 4 and all(r.reason in ("essai sur la page admin", "méthode refusée") for r in new), "formulaire, clé dans l'adresse, sous-adresse, mauvaise méthode : 4 essais notés — %s" % [(r.method, r.path, r.reason) for r in new])
ok(any(r.path == "/admin-panel?key=…&user=…" for r in new), "seulement le nom des paramètres : %s" % [r.path for r in new])
ok(not any("secret99" in str(getattr(r, k) or "") for r in new for k in cols), "la valeur essayée n'est enregistrée nulle part")
ok(c.get("/admin/users", headers=A).status_code == 200 and c.post("/admin/set-password", json={"pseudo": "personne", "new_password": "abcd"}, headers=A).status_code in (400, 404), "la bonne clé : rien de noté, même si la commande échoue")
db.expire_all(); ok(db.query(T).count() == n0 + 4, "toujours 4")

print("5) MÉNAGE")
old = admin_attempts.KEEP; admin_attempts.KEEP = 10
for _ in range(60):
    c.get("/admin/users", headers={"X-Admin-Key": "x"})
db.expire_all()
ok(db.query(T).count() <= 60, "les plus anciennes lignes partent (au plus KEEP gardées après chaque ménage)")
admin_attempts.KEEP = old

print()
print("RÉSULTAT :", "TOUT EST VERT" if not FAILS else "%d ÉCHEC(S)" % len(FAILS))
raise SystemExit(1 if FAILS else 0)
