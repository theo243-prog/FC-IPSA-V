"""
Test : banque des joueurs (pot commun, parts, prêts 24 h / 3 jours / 7 jours, 50 % des gains, échéance et dette, pertes partagées).
Lancé par tests/run_tests.py.
"""
from datetime import datetime, timedelta
from fastapi.testclient import TestClient
from app.main import app
from app.database import SessionLocal
from app import banque as BK, credit_log as CL
from app.models import User
c = TestClient(app); A = {"X-Admin-Key": "k"}; FAILS = []
def ok(cond, msg):
    print(("  OK   " if cond else "  ÉCHEC ") + msg)
    if not cond: FAILS.append(msg)
db = SessionLocal()
U = lambda p: (db.expire_all(), db.query(User).filter_by(pseudo=p).first())[1]
def mk(p, credits=1000):
    t = c.post("/auth/register", json={"pseudo": p, "password": "test1234"}).json()["token"]
    u = U(p); u.credits = credits; db.commit()
    return {"Authorization": "Bearer " + t}
H = {p: mk(p) for p in ("bk_pret", "bk_pret2", "bk_emp", "bk_pauvre", "bk_test", "bk_fantome")}
def gain(p, n, label="Crédits d'un pack"):
    u = U(p); CL.add(u, n, label); db.commit()
def loan_of(p):
    db.expire_all(); return BK.open_loan(db, U(p).id)

print("1) FONCTION EN ESSAI")
ok(c.get("/bank", headers=H["bk_pret"]).status_code == 403, "sans accès : 403")
ok(c.get("/me", headers=H["bk_pret"]).json().get("bank") is None, "/me : rien sans accès")
c.post("/admin/feature-settings", json={"feature": "banque", "allowed": list(H)}, headers=A)
ok(c.get("/bank", headers=H["bk_pret"]).status_code == 200, "avec accès : 200")

print("2) PRÊTER")
r = c.post("/bank/deposit", json={"amount": 600}, headers=H["bk_pret"])
ok(r.status_code == 200 and U("bk_pret").credits == 400 and r.json()["pool"]["cash"] == 600 and r.json()["me"]["value"] == 600, "600 prêtés : solde 400, pot 600, part 600")
ok(c.post("/bank/deposit", json={"amount": 5000}, headers=H["bk_pret"]).status_code == 400, "plus que son solde : refusé")
dep = c.get("/me", headers=H["bk_pret"]).json()["bank"]["deposit"]
ok(dep == {"value": 600, "invested": 600, "gain": 0}, "/me : ce que vaut son dépôt (bandeau du site)")

print("3) PLAFOND D'EMPRUNT : GAINS DU JEU DES 7 DERNIERS JOURS")
gain("bk_emp", 300); gain("bk_emp", 500, "Vente au marché"); gain("bk_emp", 200, "Enchère dépassée : remboursement"); gain("bk_emp", 100, "Victoire 1v1 (mises)")
b = c.get("/bank", headers=H["bk_emp"]).json()["borrow"]
ok(b["game_gains_7d"] == 300 and b["max"] == 300, "seuls les gains du jeu comptent (300 ; ventes, remboursements et mises exclus)")
ok(c.post("/bank/borrow", json={"amount": 301, "kind": "court"}, headers=H["bk_emp"]).status_code == 400, "au-delà du plafond : refusé")
ok(c.post("/bank/borrow", json={"amount": 50, "kind": "inconnu"}, headers=H["bk_emp"]).status_code == 400, "durée inconnue : refusée")
ok(c.post("/bank/borrow", json={"amount": 5, "kind": "court"}, headers=H["bk_emp"]).status_code == 400, "moins de 10 : refusé")
c.post("/admin/set-test-account", json={"pseudo": "bk_test", "is_test": True}, headers=A); gain("bk_test", 300)
ok(c.post("/bank/borrow", json={"amount": 50, "kind": "court"}, headers=H["bk_test"]).status_code == 400, "compte de test : jamais d'emprunt")

print("4) EMPRUNTER (7 jours, 15 %)")
c0 = U("bk_emp").credits
r = c.post("/bank/borrow", json={"amount": 200, "kind": "long"}, headers=H["bk_emp"])
L = r.json().get("loan") or {}
ok(r.status_code == 200 and L.get("due") == 230 and L.get("interest") == 30 and U("bk_emp").credits == c0 + 200, "200 empruntés : 230 à rendre, +200 sur le solde")
ok(r.json()["pool"]["cash"] == 400, "le pot n'a plus que 400 disponibles")
ok(c.post("/bank/borrow", json={"amount": 20, "kind": "court"}, headers=H["bk_emp"]).status_code == 400, "un seul prêt à la fois")
ok(c.post("/bank/deposit", json={"amount": 10}, headers=H["bk_emp"]).status_code == 400, "pas de dépôt avec un prêt en cours")
ok(c.get("/me", headers=H["bk_emp"]).json()["bank"]["loan"]["remaining"] == 230, "/me : le prêt en cours (badge de l'en-tête)")
ok(c.get("/me", headers=H["bk_emp"]).json()["bank"]["deposit"] is None, "/me : pas de dépôt pour l'emprunteur")
hist = c.get("/credits/history", headers=H["bk_emp"]).json()["items"]
ok(hist[0]["label"] == "Banque : emprunt" and hist[0]["delta"] == 200, "l'emprunt est dans l'historique des crédits")

print("5) 50 % DE CHAQUE GAIN REMBOURSE")
c0 = U("bk_emp").credits
gain("bk_emp", 40, "Loup")
l = loan_of("bk_emp")
ok(l.paid == 20 and U("bk_emp").credits == c0 + 20, "gain de 40 : 20 remboursés, 20 gardés")
u = U("bk_emp"); u.credits += 11; db.commit()                         # gain sans libellé (ancien code)
ok(loan_of("bk_emp").paid == 25, "gain sans libellé de 11 : 5 remboursés (arrondi en dessous)")
labels = [x["label"] for x in c.get("/credits/history", headers=H["bk_emp"]).json()["items"][:4]]
ok("Banque : remboursement" in labels, "le remboursement automatique est dans l'historique")
c0 = U("bk_emp").credits
r = c.post("/bank/repay", json={"amount": 30}, headers=H["bk_emp"])
ok(r.status_code == 200 and loan_of("bk_emp").paid == 55 and U("bk_emp").credits == c0 - 30, "remboursement à la main de 30 (rien n'est pris en plus)")

print("6) VALEUR DES PARTS : LES INTÉRÊTS COURENT")
l = loan_of("bk_emp"); l.created_at -= timedelta(hours=84); l.due_at -= timedelta(hours=84); db.commit()   # moitié du délai écoulée
v = c.get("/bank", headers=H["bk_pret"]).json()["me"]["value"]
ok(abs(v - 615) < 1.5, "à mi-délai, la part du prêteur vaut 600 + la moitié des 30 d'intérêts (%s)" % v)
r = c.post("/bank/deposit", json={"amount": 615}, headers=H["bk_pret2"]).json()
ok(abs(r["me"]["value"] - 615) < 1.5, "un nouveau prêteur paie ses parts au prix du moment : 615 valent 615 (pas d'intérêts déjà courus pour lui)")

print("7) ÉCHÉANCE : CE QU'IL A EST PRIS, LE RESTE DEVIENT UNE DETTE")
u = U("bk_emp"); u.credits = 100; db.commit()
l = loan_of("bk_emp"); rest = BK.remaining(l)                        # 175
BK.tick(db, now=l.due_at + timedelta(minutes=1))
l = loan_of("bk_emp")
ok(U("bk_emp").credits == 0 and l.status == "late" and BK.remaining(l) == rest - 100, "solde 100 pris, il reste %d de dette (statut late)" % (rest - 100))
me = c.get("/me", headers=H["bk_emp"]).json()
ok(me["bank"]["display_balance"] == -(rest - 100), "le site affiche un solde négatif (%s)" % me["bank"]["display_balance"])
gain("bk_emp", 30, "Ticket à gratter")
ok(BK.remaining(loan_of("bk_emp")) == rest - 130 and U("bk_emp").credits == 0, "dette : 100 % du gain suivant rembourse")
gain("bk_emp", 500, "Récompense du Pass")
db.expire_all(); l = db.query(BK.BankLoan).filter_by(user_id=U("bk_emp").id).first()
ok(l.status == "paid" and U("bk_emp").credits == 500 - (rest - 130), "la dette soldée, le reste du gain est gardé")
ok(c.get("/me", headers=H["bk_emp"]).json()["bank"]["loan"] is None, "plus de prêt en cours")

print("8) GAIN DES PRÊTEURS")
s = c.get("/bank", headers=H["bk_pret"]).json()
ok(s["pool"]["lent"] == 0 and s["pool"]["interest_30d"] == 30, "tout est rendu : 30 d'intérêts payés au pot")
ok(abs(s["me"]["value"] - 622.5) < 1.5 and abs(c.get("/bank", headers=H["bk_pret2"]).json()["me"]["value"] - 622.5) < 1.5,
   "1er prêteur 600 → 622,5 (15 courus seul + la moitié des 15 suivants) ; 2e arrivé à mi-délai 615 → 622,5")
c0 = U("bk_pret").credits
r = c.post("/bank/withdraw", json={"amount": 0}, headers=H["bk_pret"])
ok(r.status_code == 200 and U("bk_pret").credits - c0 in (622, 623) and r.json()["me"]["value"] == 0, "tout retirer : le prêteur récupère 622 (600 + 22)")

print("9) RETRAIT LIMITÉ AUX CRÉDITS DISPONIBLES ; UN RETRAIT REMBOURSE D'ABORD")
gain("bk_pret2", 400)
c.post("/bank/borrow", json={"amount": 400, "kind": "court"}, headers=H["bk_pret2"])      # il emprunte à son propre pot
can = c.get("/bank", headers=H["bk_pret2"]).json()["me"]["withdrawable"]
ok(can in (222, 223), "le pot n'a plus que 223 disponibles : retrait limité (%s)" % can)
ok(c.post("/bank/withdraw", json={"amount": can + 50}, headers=H["bk_pret2"]).status_code == 400, "retirer plus que disponible : refusé")
c0 = U("bk_pret2").credits
r = c.post("/bank/withdraw", json={"amount": 200}, headers=H["bk_pret2"]).json()
ok(r["repaid"] == 200 and U("bk_pret2").credits == c0 and BK.remaining(loan_of("bk_pret2")) == 212, "retrait de 200 avec un prêt : les 200 remboursent le prêt d'abord")
c.post("/bank/repay", json={"amount": 0}, headers=H["bk_pret2"])
ok(loan_of("bk_pret2") is None, "« tout rembourser » solde le prêt")

print("10) PERTES PARTAGÉES")
gain("bk_fantome", 200)
c.post("/bank/borrow", json={"amount": 200, "kind": "court"}, headers=H["bk_fantome"])
v0 = c.get("/bank", headers=H["bk_pret2"]).json()["me"]["value"]
ok(c.post("/admin/delete-user", json={"pseudo": "bk_fantome"}, headers=A).status_code == 200, "compte de l'emprunteur supprimé")
v1 = c.get("/bank", headers=H["bk_pret2"]).json()["me"]["value"]
ok(v1 < v0 - 190, "sa dette est une perte pour les prêteurs (%s → %s)" % (v0, v1))
gain("bk_pauvre", 50)
c.post("/bank/borrow", json={"amount": 50, "kind": "moyen"}, headers=H["bk_pauvre"])
lid = loan_of("bk_pauvre").id
ok(c.post("/admin/bank-forgive", json={"loan_id": lid}).status_code == 403 and c.post("/admin/bank-forgive", json={"loan_id": lid}, headers=A).status_code == 200, "(admin) effacer une dette")
ok(loan_of("bk_pauvre") is None and c.get("/admin/bank", headers=A).status_code == 200, "dette effacée ; état du pot lisible par l'admin")

print("11) RAPPEL AVANT L'ÉCHÉANCE")
gain("bk_pauvre", 100)
c.post("/bank/borrow", json={"amount": 40, "kind": "court"}, headers=H["bk_pauvre"])
l = loan_of("bk_pauvre")
BK.tick(db, now=l.due_at - timedelta(hours=5))
ok(loan_of("bk_pauvre").reminded == 1, "un rappel quand il reste moins d'un quart du délai")

db.close()
print(); print("BILAN (banque des joueurs) :", "TOUT EST VERT" if not FAILS else f"{len(FAILS)} ÉCHEC(S) : {FAILS}")
