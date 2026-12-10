"""
Test (branche epique-passes, 10/12/2026, demandé par Théo) : les passes décisives font monter la carte épique.
La 1re action de la saison (but ou passe) crée l'épique à 85, puis un but +2 et une passe +1. Les passeurs des matchs
déjà joués reçoivent leur épique une seule fois au démarrage (verrou job_runs « epiques_passes »).
Lancé par tests/run_tests.py.
"""
from fastapi.testclient import TestClient
from app.main import app
from app.database import SessionLocal
from app import game_logic as GL
from app.models import Player, Card, Tier, JobRun
c = TestClient(app); A = {"X-Admin-Key": "k"}; FAILS = []
def ok(cond, msg):
    print(("  OK   " if cond else "  ÉCHEC ") + msg)
    if not cond: FAILS.append(msg)
db = SessionLocal()
def P(name):
    db.expire_all(); return db.query(Player).filter_by(name=name).first()
def epic(name):
    db.expire_all(); return db.query(Card).filter_by(player_id=P(name).id, tier=Tier.epique).first()
fresh = [p.name for p in sorted(db.query(Player).all(), key=lambda p: p.name.lower())
         if GL.card_kind(p) == "joueur" and not p.unique_card and not (p.buts or 0) and not (p.passes_decisives or 0)
         and not db.query(Card).filter_by(player_id=p.id, tier=Tier.epique).first()]
ok(len(fresh) >= 4, "au moins 4 vrais joueurs sans but, sans passe et sans épique dans les données de test")
PA, PB, PC, PD = fresh[:4]

print("1) LE CALCUL")
ok(GL.epic_note(1, 0) == 85 and GL.epic_note(3, 0) == 89, "buts seuls : inchangé (85 puis +2 par but)")
ok(GL.epic_note(0, 1) == 85, "1 passe seule : 85")
ok(GL.epic_note(0, 3) == 87, "3 passes sans but : 87")
ok(GL.epic_note(1, 1) == 86, "1 but + 1 passe : 86")
ok(GL.epic_note(3, 2) == 91, "3 buts + 2 passes : 91")
ok(GL.epic_note(0, 0) == 85, "aucune action : 85 (comme avant)")

print("2) UN MATCH AVEC UNE PASSE")
r = c.post("/admin/record-match", json={"date": "2026-12-01", "opponent": "AS Passe", "score_us": 1, "score_them": 0,
           "buteurs": [{"player_name": PB, "count": 1}], "passeurs": [{"player_name": PA, "count": 1}, {"player_name": PB, "count": 1}]}, headers=A)
ok(r.status_code == 200, "match enregistré")
d = r.json(); m1 = d.get("match_id")
ok(PA in d["epic_cards_created"] and PB in d["epic_cards_created"], "le passeur reçoit son épique, comme le buteur")
ok(d["epic_notes"].get(PA) == 85, "passeur : épique à 85")
ok(d["epic_notes"].get(PB) == 86, "buteur + passeur : 86 (but 85, passe +1)")
ok(epic(PA) is not None and GL.card_note(P(PA), "epique", epic(PA)) == 85, "la note de la carte suit (85)")

print("3) D'AUTRES PASSES")
r = c.post("/admin/record-match", json={"date": "2026-12-05", "opponent": "FC Passes", "score_us": 2, "score_them": 0,
           "buteurs": [{"player_name": PB, "count": 2}], "passeurs": [{"player_name": PA, "count": 2}]}, headers=A)
d = r.json(); m2 = d.get("match_id")
ok(r.status_code == 200 and PA not in d["epic_cards_created"], "pas de 2e épique")
ok(db.query(Card).filter_by(player_id=P(PA).id, tier=Tier.epique).count() == 1, "toujours une seule carte épique")
ok(d["epic_notes"].get(PA) == 87, "3 passes : 87")
ok(d["epic_notes"].get(PB) == 90, "3 buts + 1 passe : 90 (85 + 2 + 2 + 1)")
ok(GL.get_display_note(P(PA), "epique", epic(PA))["value"] == 87, "note affichée de la carte : 87")

print("4) MATCH SUPPRIMÉ")
c.post("/admin/delete-match", json={"match_id": m2}, headers=A)
ok(epic(PA) is not None and GL.card_note(P(PA), "epique", epic(PA)) == 85, "il reste 1 passe : l'épique reste, à 85")
c.post("/admin/delete-match", json={"match_id": m1}, headers=A)
ok(epic(PA) is None, "plus aucun but ni passe : l'épique du passeur disparaît (comme pour un buteur)")
ok(epic(PB) is None, "le buteur aussi")

print("5) MATCHS DÉJÀ JOUÉS (RATTRAPAGE)")
db.query(JobRun).filter_by(name=GL.EPIC_ASSISTS_LOCK).delete(); db.commit()
pc, pd = P(PC), P(PD); pc.passes_decisives = 2; pd.passes_decisives = 1; pd.unique_card = True; db.commit()
created = GL.backfill_epic_assists(db)
ok(PC in created and epic(PC) is not None, "un passeur d'un ancien match reçoit son épique")
ok(GL.card_note(P(PC), "epique", epic(PC)) == 86, "et sa note compte ses passes (2 passes : 86)")
ok(PD not in created and epic(PD) is None, "carte unique : pas d'épique")
ok(GL.backfill_epic_assists(db) == [], "une seule fois (verrou)")
pc, pd = P(PC), P(PD); pd.unique_card = False; pd.passes_decisives = 0; pc.passes_decisives = 0; db.commit()

print()
print("RÉSULTAT :", "TOUT EST VERT" if not FAILS else "%d ÉCHEC(S)" % len(FAILS))
raise SystemExit(1 if FAILS else 0)
