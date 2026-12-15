"""
Journal des actions de l'administration et tableau de bord.

- JOURNAL : chaque commande d'administration qui MODIFIE quelque chose (POST/DELETE sur /admin/...) est notée : quand, laquelle, avec
  quelles valeurs (raccourcies), et si elle a réussi. Les simples consultations ne sont pas notées. La clé admin n'est jamais enregistrée.
  Le journal ne peut jamais bloquer une commande : s'il échoue, la commande passe quand même.
- TABLEAU DE BORD : joueurs, activité, packs, matchs 1v1, marché, crédits en circulation.
"""
import json
import statistics
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import Column, DateTime, Integer, String, Text, func
from sqlalchemy.orm import Session

from .database import Base, SessionLocal, get_db
from .models import Duel, Listing, MatchProposal, User
from .common import require_admin
from . import admin_attempts, duel_engine, game_logic, missions, profiles, sessions, welcome

router = APIRouter()
MAX_PAYLOAD_CHARS = 700


class AdminLog(Base):
    """Une action d'administration (sans clés étrangères : le journal est une trace, il survit à tout)."""
    __tablename__ = "admin_log"
    id = Column(Integer, primary_key=True, autoincrement=True)
    at = Column(DateTime, default=datetime.utcnow, index=True)
    method = Column(String, nullable=False)
    path = Column(String, nullable=False)
    status = Column(Integer, nullable=False)
    summary = Column(Text, nullable=False)
    payload = Column(Text, nullable=True)
    ip = Column(String, nullable=True)


# ------------------------------------------------------------------ résumé lisible d'une action
def _s(p, k, default=""):
    v = p.get(k) if isinstance(p, dict) else None
    return default if v is None else v


def summarize(path: str, payload) -> str:
    name = path.rsplit("/", 1)[-1]
    p = payload if isinstance(payload, dict) else {}
    who = _s(p, "pseudo") or _s(p, "grant_to_pseudo")
    try:
        if name == "grant-credits": return "%+d crédits à %s" % (int(_s(p, "amount", 0)), who)
        if name == "grant-packs": return "%s pack(s) %s à %s" % (_s(p, "count", 1), _s(p, "pack_type", "classique"), who)
        if name == "delete-user": return "Suppression du compte %s" % who
        if name == "set-test-account": return "Compte de test %s : %s" % (who, "oui" if p.get("is_test", True) else "non")
        if name == "reset-missions": return "Missions et série remises à zéro pour %s" % who
        if name == "create-unique-card": return "Carte unique %s (%s, %s)%s" % (_s(p, "name"), _s(p, "tier"), _s(p, "poste", "X"), " offerte à " + _s(p, "grant_to_pseudo") if _s(p, "grant_to_pseudo") else "")
        if name == "divisions-rollover-fix": return "Divisions %s : récompenses versées par erreur %s" % (_s(p, "season") or "du mois", "listées (aperçu)" if p.get("dry_run", True) else "reprises")
        if name == "hidden-coin-settings": return "Pièce cachée : réglage (%s)" % ", ".join("%s=%s" % (k, v) for k, v in (p or {}).items())
        if name == "bank-forgive": return "Banque : dette du prêt %s effacée (perte partagée entre les prêteurs)" % _s(p, "loan_id")
        if name == "suspension-lift": return "Suspension levée : %s" % _s(p, "player_name")
        if name == "loup-settings": return "Loup : réglage des pleines lunes (%s)" % ", ".join("%s=%s" % (k, v) for k, v in (p or {}).items())
        if name == "advent-open": return "Calendrier de l'avent : case %s ouverte pour %s" % (_s(p, "day"), who)
        if name == "advent-settings": return "Calendrier de l'avent : début le %s" % _s(p, "start")
        if name == "all-cards": return "Toutes les cartes pour %s : %s" % (who, "oui" if p.get("enabled", True) else "non")
        if name == "create-card": return "Carte %s (%s) créée%s" % (_s(p, "player_name"), _s(p, "tier"), " et offerte à " + who if who else "")
        if name == "delete-card": return "Carte %s (%s) supprimée" % (_s(p, "player_name"), _s(p, "tier"))
        if name == "create-player": return "Joueur %s créé (poste %s)%s" % (_s(p, "name"), _s(p, "poste", "X"), ", cartes offertes à " + who if who else "")
        if name == "delete-player": return "Joueur %s supprimé" % _s(p, "player_name")
        if name == "set-player-info": return "Surnoms / numéros : %d personne(s)%s" % (len(p.get("players") or []), " (aperçu, rien enregistré)" if p.get("dry_run") else "")
        if name == "collection-bonus-grant": return "Récompense secrète %s de %s donnée à %s" % (_s(p, "kind"), _s(p, "player_name"), who)
        if name == "collection-bonus-replay": return "Révélations des récompenses secrètes rejouées pour %s" % who
        if name == "rename-player": return "Joueur renommé : %s → %s" % (_s(p, "old_name"), _s(p, "new_name"))
        if name == "card-photo-size": return "Taille de la photo de %s (%s) : %s" % (_s(p, "player_name"), _s(p, "tier"), _s(p, "size"))
        if name == "set-player-photo": return "Photo de %s%s" % (_s(p, "player_name"), " (rareté " + _s(p, "tier") + ")" if _s(p, "tier") else "")
        if name == "set-player-poste": return "Poste de %s : %s" % (_s(p, "player_name"), _s(p, "poste"))
        if name == "edition-design": return "Habillage de l'édition %s : %s" % (_s(p, "edition"), _s(p, "design") or "2 couleurs")
        if name == "define-edition": return "Édition « %s » %s créée (%s → %s)" % (_s(p, "label"), _s(p, "icon"), _s(p, "start"), _s(p, "end"))
        if name == "remove-edition": return "Édition %s supprimée" % _s(p, "edition")
        if name == "set-edition-dates": return "Dates de l'édition %s : %s → %s%s" % (_s(p, "edition"), _s(p, "start", "—"), _s(p, "end", "—"), " (retour aux dates d'origine)" if p.get("reset") else "")
        if name == "create-edition-cards": return "Cartes de l'édition %s : %d joueur(s)%s" % (_s(p, "edition"), len(p.get("players") or []), ", offertes à " + who if who else "")
        if name == "cancel-proposal": return "Défi %s annulé" % str(_s(p, "proposal_id"))[:8]
        if name == "welcome-gift": return "Packs ultra de bienvenue : %s prochains comptes" % _s(p, "remaining")
        if name == "reset-1v1": return "Ménage 1v1 : %s%s" % (_s(p, "scope"), " (aperçu)" if p.get("dry_run", True) else " (EFFACÉ)")
        if name == "run-weekly-specials": return "Cartes spéciales de la semaine%s" % (" (aperçu)" if p.get("dry_run", True) else "")
        if name == "record-match": return "Match enregistré : %s %s-%s" % (_s(p, "opponent"), _s(p, "score_us", 0), _s(p, "score_them", 0))
        if name == "delete-match": return "Match supprimé : %s (%s)" % (_s(p, "opponent"), _s(p, "date"))
        if name == "match-lineup": return "Compo d'un match joué " + ("retirée" if p.get("remove") else "enregistrée")
        if name == "upcoming-lineup": return "Compo publiée%s" % (" (annoncée)" if p.get("announce") else "") if not p.get("remove") else "Compo retirée"
        if name == "add-upcoming-match": return "Match à venir : %s (%s)" % (_s(p, "opponent"), _s(p, "date"))
        if name == "delete-upcoming-match": return "Match à venir retiré : %s (%s)" % (_s(p, "opponent"), _s(p, "date"))
        if name == "push-broadcast": return "Notification « %s »%s" % (_s(p, "title"), " à " + who if who else " à tous")
        if name == "tournament-settings": return "Tournoi : %s" % " · ".join(x for x in (("droit d'entrée %s crédits" % p["entry_fee"]) if p.get("entry_fee") is not None else "", ("bonus du club %s crédits" % p["bonus"]) if p.get("bonus") is not None else "") if x)
        if name == "set-password": return "Nouveau mot de passe pour %s (tous ses appareils déconnectés)" % who
        if name == "first-steps-reset": return "Premiers pas : récupération de la récompense effacée pour %s" % who
        if name == "shop-cosmetics-refund": return "Cosmétique du shop %s remboursé à %s" % (_s(p, "item_id"), who)
        if name == "set-card-level": return "Niveau %s pour %s (%s) de %s" % (_s(p, "level", 0), _s(p, "player_name"), _s(p, "tier"), who)
        if name == "series-create": return "Série numérotée « %s — %s » créée (%s exemplaires)" % (_s(p, "title"), _s(p, "subject"), _s(p, "total"))
        if name == "series-mint": return "Exemplaire %sde la série %s donné à %s" % (("n° %s " % p["number"]) if p.get("number") else "", _s(p, "series"), who)
        if name == "series-award-first": return "Série %s : n° 1 à %s aux premiers inscrits%s" % (_s(p, "series"), _s(p, "count"), " (aperçu)" if p.get("dry_run", True) else "")
        if name == "series-photo": return "Image de la série %s : %s" % (_s(p, "series"), "photo du joueur" if p.get("from_subject") or not p.get("photo_url") else _s(p, "photo_url"))
        if name == "series-photo-sync": return "Séries %s : photo actuelle des joueurs%s" % (_s(p, "title", "Édition Noire"), " (aperçu)" if p.get("dry_run", True) else "")
        if name == "series-replace-black": return "Séries Édition Noire remplacées par des séries de 5%s" % (" (aperçu)" if p.get("dry_run", True) else "")
        if name == "series-create-all": return "Séries Édition Noire de tous les joueurs et fans%s" % (" (aperçu)" if p.get("dry_run", True) else "")
        if name == "club-auctions-launch": return "Enchères du club : lot lancé à la main%s" % ((" (%s min)" % p["minutes"]) if p.get("minutes") else "")
        if name == "club-auctions-cancel": return "Enchères du club : enchère %s annulée" % str(_s(p, "auction_id"))[:8]
        if name == "club-auctions-settings":
            parts = []
            if p.get("start_at"): parts.append("démarrage le %s" % p["start_at"])
            if "paused" in p and p["paused"] is not None: parts.append("en pause" if p["paused"] else "reprise")
            if p.get("per_day"): parts.append("%s enchères par jour" % p["per_day"])
            if p.get("start_price"): parts.append("prix de départ %s" % p["start_price"])
            if "teaser" in p: parts.append("teaser %s" % ("affiché" if p["teaser"] else "masqué"))
            return "Enchères du club : " + (", ".join(parts) or "réglages")
        if name == "series-reclaim": return "Série %s : n° %s remis dans la réserve" % (_s(p, "series"), _s(p, "number"))
        if name == "create-free-cards": return "%d carte(s) libre(s) créée(s) : %s" % (len(p.get("cards") or []), ", ".join("%s (%s, %s)" % ((c or {}).get("name", ""), (c or {}).get("kind", ""), (c or {}).get("tier", "")) for c in (p.get("cards") or [])))
        if name == "site-banner": return "Bandeau du site : %s" % (("« %s »" % p.get("text")) if p.get("enabled", True) and p.get("text") else "retiré")
        if name == "create-crests": return "%d écusson(s) gold ajouté(s) : %s" % (len(p.get("clubs") or []), ", ".join(str((c or {}).get("name", "")) for c in (p.get("clubs") or [])))
        if name == "create-gold": return "%d carte(s) gold ajoutée(s) sans match" % len(p.get("moments") or [])
        if name == "changelog-add": return "Historique : note « %s » (%s) publiée" % (_s(p, "title"), _s(p, "category", "autre"))
        if name == "changelog-delete": return "Historique : note %s supprimée" % _s(p, "note_id")
        if name == "motm-extend": return "Vote homme du match prolongé de %s h" % _s(p, "hours", 0)
        if name == "motm-close": return "Vote homme du match clôturé tout de suite"
        if name == "motm-cancel": return "Vote homme du match annulé"
        if name == "motm-season-create": return "Saison des votes « %s » créée (%s → %s)" % (_s(p, "name"), _s(p, "starts"), _s(p, "ends"))
        if name == "motm-season-attach": return ("Aperçu : " if p.get("dry_run", True) else "") + "votes oubliés ajoutés à la saison des votes"
        if name == "motm-season-close": return "Saison des votes clôturée (classement figé)"
        if name == "motm-season-publish": return "Podium de la saison des votes publié dans le chat"
        if name == "chat-silent": return "Annonces automatiques du chat %s pour %s" % ("coupées" if p.get("enabled", True) else "rétablies", who)
        if name == "feature-settings": return "Fonction en essai %s : %s%s" % (_s(p, "feature"), "ouverte à tous" if p.get("public") else "réservée à la liste", (" (" + ", ".join(p.get("allowed") or []) + ")") if p.get("allowed") is not None else "")
        if name == "draft-settings": return "Mode draft : %s%s" % ("ouvert à tous" if p.get("public") else "réservé à la liste", (" (" + ", ".join(p.get("allowed") or []) + ")") if p.get("allowed") is not None else "")
        if name == "draft-week": return "Semaine draft %s : %s" % (_s(p, "month") or "du mois", ", ".join(x for x in ("départ " + _s(p, "start") if _s(p, "start") else "", "nouveau tirage" if p.get("redraw") else "", "ouverte tout de suite" if p.get("open_now") else "", ("pause" if p.get("paused") else "reprise") if p.get("paused") is not None else "") if x) or "rien")
        if name == "draft-reset-ranking": return "Mode draft : classement effacé (%s)" % (_s(p, "season") or "mois en cours")
        if name == "communaute-review": return "Carte de la communauté : proposition %s %s%s" % (_s(p, "proposal_id"), "acceptée" if _s(p, "decision") in ("accept", "accepter") else "refusée", (" (« " + _s(p, "name") + " »)") if _s(p, "name") else "")
        if name == "art-survey-settings": return "Questionnaire des cartes Art : %s" % ("ouvert" if (p or {}).get("open") else "fermé")
        if name == "art-launch-reset": return "Cartes Art : animation de lancement rejouée pour %s" % _s(p, "pseudo")
        if name == "art-settings": return "Cartes Art : 1 chance sur %s par carte tirée" % _s(p, "one_in")
        if name == "communaute-release": return "Carte de la communauté : proposition %s sortie tout de suite" % _s(p, "proposal_id")
        if name == "draft-cancel": return "Mode draft : partie %s annulée" % str(_s(p, "room_id"))[:8]
        if name == "club-reset": return "Défi du club : essais et récompenses du jour remis à zéro pour %s" % who
        if name == "tournament-cancel": return "Tournoi du mois annulé (droits d'entrée remboursés)"
        if name == "pass-theme": return "Thème du Pass de %s : %s" % (_s(p, "month"), _s(p, "theme"))
        if name == "pass-grant": return "Pass : %s%s pour %s" % (("+%s points" % p.get("points")) if p.get("points") else "", (", Premium " + ("activé" if p.get("premium") else "retiré")) if p.get("premium") is not None else "", who)
        if name == "pass-club": return "Objectif du club : %s%s" % (("+%s packs" % p.get("packs")) if p.get("packs") else "", (" paliers " + str(p.get("goals"))) if p.get("goals") else "")
        if name == "give-trophies": return "Cartes de trophée (rangs %s, %s) offertes à %s" % (",".join(str(r) for r in p.get("ranks", [1, 2, 3, 4, 5])), p.get("month") or "mois en cours", who)
        if name == "minigame-set": return "Mini-jeu du jour (%s) donné à %s pour test" % (p.get("kind"), who)
        if name == "event": return "Événement lancé : %s (%s h)" % (p.get("kind"), p.get("duration_hours", 48))
        if name == "event-cancel": return "Événement annulé"
        if name == "backup-now": return "Sauvegarde de la base prise à la main"
        if name == "unlock-cosmetics": return "%s pour %s" % ("Tous les cosmétiques (titres, cadres, objets des Pass) débloqués" if p.get("enabled", True) else "Déblocage manuel des cosmétiques retiré", who)
        if name == "chat-delete": return "Message %s du chat supprimé" % _s(p, "id")
        if name == "chat-mute": return "%s rendu muet %s h dans le chat" % (who, _s(p, "hours"))
        if name == "chat-unmute": return "%s peut de nouveau écrire dans le chat" % who
        if name == "prono-bonus": return "Bonus de %s crédits sur la cagnotte d'un pronostic" % _s(p, "bonus")
        if name == "remove-avatar": return "Photo de profil de %s retirée" % who
        if name == "create-mascot": return "Mascotte %s créée" % _s(p, "name", "Le Loup")
        if name == "create-equipment": return "Équipements officiels créés"
    except Exception:
        pass
    return "%s %s" % ("POST", path)


SECRET_FIELDS = ("new_password", "password")      # jamais écrits dans le journal (il est lisible dans l'administration et part dans les sauvegardes)


def write_entry(method: str, path: str, status: int, body: bytes, ip: str) -> None:
    """Note une action. Ne lève JAMAIS d'exception."""
    try:
        payload = None
        try:
            payload = json.loads(body.decode("utf-8")) if body else None
        except Exception:
            payload = None
        if isinstance(payload, dict):
            payload = {k: ("(masqué)" if k in SECRET_FIELDS else v) for k, v in payload.items()}
        if payload is not None:
            raw = json.dumps(payload, ensure_ascii=False)
        elif path.endswith("/set-password"):
            raw = "(masqué)"                                      # contenu illisible : on ne le recopie pas, il pourrait contenir le mot de passe
        else:
            raw = body.decode("utf-8", "replace") if body else ""
        raw = raw[:MAX_PAYLOAD_CHARS]
        db = SessionLocal()
        try:
            db.add(AdminLog(method=method, path=path, status=status, summary=summarize(path, payload), payload=raw, ip=ip))
            db.commit()
        finally:
            db.close()
    except Exception:
        pass


class AdminLogMiddleware:
    """Middleware ASGI : lit le corps des commandes d'administration qui modifient quelque chose, le rend intact à la commande,
    puis note le résultat (code de réponse) dans le journal."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in ("POST", "DELETE", "PUT", "PATCH") or not scope["path"].startswith("/admin/"):
            return await self.app(scope, receive, send)
        chunks, more = [], True
        while more:
            msg = await receive()
            if msg["type"] != "http.request":
                break
            chunks.append(msg.get("body", b""))
            more = msg.get("more_body", False)
        body = b"".join(chunks)
        sent = False

        async def replay():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        status = {"code": 500}

        async def spy(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
            await send(message)

        try:
            await self.app(scope, replay, spy)
        finally:
            headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
            ip = (headers.get("x-forwarded-for") or (scope.get("client") or ["?"])[0]).split(",")[0].strip()
            write_entry(scope["method"], scope["path"], status["code"], body, ip)


@router.get("/admin/log", dependencies=[Depends(require_admin)])
def admin_log(limit: int = 100, q: str = "", db: Session = Depends(get_db)):
    """Les dernières actions d'administration (la plus récente en premier). `q` filtre sur le texte."""
    limit = max(1, min(int(limit), 500))
    query = db.query(AdminLog)
    if q.strip():
        like = "%" + q.strip() + "%"
        query = query.filter(AdminLog.summary.ilike(like) | AdminLog.path.ilike(like) | AdminLog.payload.ilike(like))
    return [{"id": r.id, "at": r.at.isoformat(), "action": r.summary, "result": ("OK" if 200 <= r.status < 300 else "ÉCHEC %d" % r.status), "status": r.status,
             "route": r.path, "payload": r.payload} for r in query.order_by(AdminLog.id.desc()).limit(limit).all()]


@router.get("/admin/failed-attempts", dependencies=[Depends(require_admin)])
def admin_failed_attempts(limit: int = 100, ip: str = "", db: Session = Depends(get_db)):
    """Les dernières tentatives avec une clé admin absente ou fausse (jamais la clé essayée, seulement sa longueur). `ip` filtre sur une adresse."""
    return admin_attempts.recent(db, limit, ip)


@router.get("/admin/failed-attempts-by-ip", dependencies=[Depends(require_admin)])
def admin_failed_attempts_by_ip(days: int = 7, db: Session = Depends(get_db)):
    """Les tentatives ratées regroupées par adresse (la plus active en premier)."""
    return admin_attempts.by_ip(db, days)


# ------------------------------------------------------------------ tableau de bord
def _item(label, value, hint=""):
    return {"label": label, "value": value, "hint": hint}


@router.get("/admin/stats", dependencies=[Depends(require_admin)])
def admin_stats(db: Session = Depends(get_db)):
    """Le tableau de bord : des rubriques de chiffres lisibles (les comptes de test ne comptent pas, sauf mention)."""
    from .main import leaderboard                                    # (import tardif : main importe ce module)
    now = datetime.utcnow(); d1, d7 = now - timedelta(days=1), now - timedelta(days=7)
    real = db.query(User).filter(User.is_test == False)              # noqa: E712
    n_real, n_test = real.count(), db.query(User).filter(User.is_test == True).count()   # noqa: E712
    new1, new7 = real.filter(User.created_at >= d1).count(), real.filter(User.created_at >= d7).count()
    per_day = []
    for k in range(6, -1, -1):
        a = (now - timedelta(days=k)).replace(hour=0, minute=0, second=0, microsecond=0)
        per_day.append("%s : %d" % (a.strftime("%d/%m"), real.filter(User.created_at >= a, User.created_at < a + timedelta(days=1)).count()))
    seen = dict(db.query(sessions.UserSession.user_id, func.max(sessions.UserSession.last_seen)).group_by(sessions.UserSession.user_id).all())
    real_ids = {u.id for u in real.all()}
    act1 = sum(1 for uid, t in seen.items() if uid in real_ids and t and t >= d1); act7 = sum(1 for uid, t in seen.items() if uid in real_ids and t and t >= d7)
    today = game_logic.today_paris().isoformat()
    packs_today = 0
    for row in db.query(missions.UserDaily).filter(missions.UserDaily.day == today).all():
        try:
            packs_today += int(json.loads(row.progress or "{}").get("open_packs", 0))
        except Exception:
            pass
    packs_total = int(db.query(func.coalesce(func.sum(profiles.UserCounter.value), 0)).filter(profiles.UserCounter.key == "open_packs").scalar() or 0)
    duels_total = db.query(Duel).count(); duels1 = db.query(Duel).filter(Duel.created_at >= d1).count(); duels7 = db.query(Duel).filter(Duel.created_at >= d7).count()
    players7 = set()
    for a, b in db.query(Duel.challenger_id, Duel.defender_id).filter(Duel.created_at >= d7).all():
        players7.update((a, b))
    from .offers import BuyOffer, Trade
    trades_total = db.query(Trade).count(); trades7 = db.query(Trade).filter(Trade.created_at >= d7).count()
    traded7 = int(db.query(func.coalesce(func.sum(Trade.price), 0)).filter(Trade.created_at >= d7).scalar() or 0)
    rows = leaderboard(db)
    credits = [r["credits"] for r in rows]
    reserved = sum(duel_engine.reserved_credits(db).values()) if rows else 0
    top = sorted(rows, key=lambda r: -r["credits"])[:5]
    wg = welcome.remaining(db)
    given = int(db.query(func.count()).select_from(profiles.UserCounter).filter(profiles.UserCounter.key == "welcome_gift", profiles.UserCounter.value == 1).scalar() or 0)
    fa = admin_attempts.counts(db)
    return {"generated_at": now.isoformat(), "sections": [
        {"title": "Joueurs", "items": [_item("Comptes joueurs", n_real, "%d compte(s) de test en plus" % n_test), _item("Nouveaux (24 h)", new1), _item("Nouveaux (7 jours)", new7, " · ".join(per_day)),
                                         _item("Actifs (24 h)", act1, "au moins une visite"), _item("Actifs (7 jours)", act7)]},
        {"title": "Packs et collection", "items": [_item("Packs ouverts aujourd'hui", packs_today, "d'après les missions du jour"), _item("Packs ouverts au total", packs_total, "depuis l'arrivée des succès"),
                                                   _item("Collection moyenne", ("%.1f %%" % (sum(r["completion_pct"] for r in rows) / len(rows))) if rows else "—"), _item("Succès moyens", ("%.1f / %d" % (sum(r["achievements"] for r in rows) / len(rows), rows[0]["achievements_total"])) if rows else "—")]},
        {"title": "Matchs 1v1", "items": [_item("Matchs joués (total)", duels_total), _item("Matchs (24 h)", duels1), _item("Matchs (7 jours)", duels7), _item("Joueurs ayant joué (7 jours)", len(players7)),
                                         _item("Défis ouverts", db.query(MatchProposal).count())]},
        {"title": "Marché", "items": [_item("Annonces en vente", db.query(Listing).count()), _item("Offres d'achat ouvertes", db.query(BuyOffer).count()), _item("Échanges (7 jours)", trades7, "%d au total" % trades_total), _item("Crédits échangés (7 jours)", traded7)]},
        {"title": "Crédits en circulation", "items": [_item("Total (joueurs)", sum(credits), "mises et offres comprises"), _item("Moyenne par joueur", round(statistics.mean(credits), 1) if credits else 0), _item("Médiane", statistics.median(credits) if credits else 0),
                                                       _item("Bloqués (défis, offres)", reserved), _item("Les plus riches", " · ".join("%s %d" % (r["pseudo"], r["credits"]) for r in top) or "—")]},
        {"title": "Accueil", "items": [_item("Packs ultra de bienvenue restants", wg), _item("Packs ultra de bienvenue donnés", given)]},
        {"title": "Clé admin : tentatives ratées", "items": [_item("Tentatives (24 h)", fa["day"]), _item("Tentatives (7 jours)", fa["week"], "%d adresse(s) différente(s)" % fa["ips_week"]),
                                                             _item("Dernière tentative", (fa["last"].strftime("%d/%m %H:%M") + " UTC") if fa["last"] else "aucune", "détail : « Tentatives ratées sur la clé admin »")]},
    ]}
