"""
Tentatives ratées sur la clé admin (branche `admin-tentatives`, 01/12/2026, demandé par Théo : des amis essaient de la trouver).

- Chaque appel d'une route d'administration avec une clé absente ou fausse est noté : quand, depuis quelle adresse, quelle route,
  et le motif (« sans clé » ou « mauvaise clé »). Aussi une MAUVAISE clé envoyée aux routes publiques qui acceptent la clé admin
  (collection). La clé tapée n'est JAMAIS enregistrée (ce pourrait être la vraie avec une faute de frappe) : seulement sa longueur.
- Aussi (branche `admin-tentatives-page`) les essais sur l'ADRESSE de la page d'administration : tout ce qui arrive sur /admin-panel sauf
  l'ouverture normale de la page (formulaire envoyé, clé dans l'adresse, sous-adresse inventée…), et une méthode refusée (405) sur une
  route /admin/… (`PageAttemptMiddleware`). Ces essais ne peuvent jamais réussir (la page ne vérifie aucune clé) mais Théo veut les voir.
  Seuls les NOMS des paramètres de l'adresse sont gardés, jamais leurs valeurs ; le corps envoyé n'est pas lu.
- Rien n'est bloqué (décidé ainsi) : on regarde seulement. Si la clé est trouvée, Théo la change dans Railway.
- Au plus KEEP lignes (les plus anciennes partent) : un script qui tente des milliers de clés ne remplit pas la base.
- Noter ne lève JAMAIS d'exception : une erreur ici ne change pas la réponse (403).
"""
from datetime import datetime, timedelta
from urllib.parse import parse_qsl

from starlette.concurrency import run_in_threadpool

from sqlalchemy import Column, DateTime, Integer, String, func

from .database import Base, SessionLocal

KEEP = 2000                                         # lignes gardées au plus


class AdminFailedAttempt(Base):
    __tablename__ = "admin_failed_attempts"
    id = Column(Integer, primary_key=True, autoincrement=True)
    at = Column(DateTime, default=datetime.utcnow, index=True)
    ip = Column(String, nullable=True)
    method = Column(String, nullable=True)
    path = Column(String, nullable=True)
    reason = Column(String, nullable=False)         # « sans clé » ou « mauvaise clé »
    key_len = Column(Integer, nullable=True)        # longueur de la clé essayée (jamais la clé elle-même)
    agent = Column(String, nullable=True)           # navigateur / outil (User-Agent, raccourci)


def client_ip(request) -> str:
    """L'adresse du visiteur (derrière le proxy de Railway : la première de X-Forwarded-For)."""
    try:
        fwd = request.headers.get("x-forwarded-for") or ""
        if fwd.strip():
            return fwd.split(",")[0].strip()
        return request.client.host if request.client else "?"
    except Exception:
        return "?"


def record(request, key) -> None:
    """Note une tentative ratée. Ne lève jamais d'exception."""
    try:
        key = key or ""
        _save(AdminFailedAttempt(ip=client_ip(request) if request is not None else "?",
                                 method=getattr(request, "method", None), path=str(request.url.path)[:200] if request is not None else None,
                                 reason="mauvaise clé" if key else "sans clé", key_len=len(key) if key else None,
                                 agent=((request.headers.get("user-agent") or "")[:160] if request is not None else None)))
    except Exception:
        pass


def _save(row) -> None:
    """Enregistre une ligne et fait le ménage de temps en temps. Ne lève jamais d'exception."""
    try:
        db = SessionLocal()
        try:
            db.add(row); db.commit()
            if row.id and row.id % 50 == 0:                     # ménage de temps en temps
                db.query(AdminFailedAttempt).filter(AdminFailedAttempt.id <= row.id - KEEP).delete(synchronize_session=False)
                db.commit()
        finally:
            db.close()
    except Exception:
        pass


PANEL = "/admin-panel"
PLAIN_METHODS = ("GET", "HEAD")


def is_page_attempt(method, path, query, status) -> str | None:
    """Le motif si cette requête est un essai sur l'adresse de la page d'administration, sinon None."""
    if path == PANEL or path.startswith(PANEL + "/") or path.startswith(PANEL + "?"):
        if method in PLAIN_METHODS and path.rstrip("/") == PANEL and not query:
            return None                                  # ouverture normale de la page
        return "essai sur la page admin"
    if path.startswith("/admin/") and status == 405:
        return "méthode refusée"                         # route admin appelée avec une mauvaise méthode (formulaire envoyé…)
    return None


class PageAttemptMiddleware:
    """Middleware ASGI : note les essais sur l'adresse de la page d'administration (voir en tête du module), après la réponse."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "") if scope["type"] == "http" else ""
        if not (path.startswith(PANEL) or path.startswith("/admin/")):
            return await self.app(scope, receive, send)
        status = {"code": 500}

        async def spy(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, spy)
        finally:
            try:
                query = (scope.get("query_string") or b"").decode("latin-1")
                reason = is_page_attempt(scope["method"], path, query, status["code"])
                if reason:
                    headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
                    ip = (headers.get("x-forwarded-for") or (scope.get("client") or ["?"])[0]).split(",")[0].strip()
                    names = sorted({k for k, _ in parse_qsl(query, keep_blank_values=True)})[:10]
                    shown = path[:150] + (("?" + "&".join(n[:20] + "=…" for n in names)) if names else ("?…" if query else ""))
                    row = AdminFailedAttempt(ip=ip, method=scope["method"], path=shown[:200], reason=reason, key_len=None,
                                             agent=(headers.get("user-agent") or "")[:160])
                    await run_in_threadpool(_save, row)
            except Exception:
                pass


def recent(db, limit=100, ip=""):
    """Les dernières tentatives ratées (la plus récente en premier)."""
    limit = max(1, min(int(limit), 500))
    q = db.query(AdminFailedAttempt)
    if ip and ip.strip():
        q = q.filter(AdminFailedAttempt.ip == ip.strip())
    return [{"at": r.at.isoformat() if r.at else None, "ip": r.ip, "motif": r.reason, "longueur": r.key_len, "route": (r.method or "") + " " + (r.path or ""),
             "navigateur": r.agent} for r in q.order_by(AdminFailedAttempt.id.desc()).limit(limit).all()]


def by_ip(db, days=7):
    """Tentatives regroupées par adresse sur les `days` derniers jours (la plus active en premier)."""
    since = datetime.utcnow() - timedelta(days=max(1, min(int(days), 90)))
    rows = (db.query(AdminFailedAttempt.ip, func.count(AdminFailedAttempt.id), func.min(AdminFailedAttempt.at), func.max(AdminFailedAttempt.at))
            .filter(AdminFailedAttempt.at >= since).group_by(AdminFailedAttempt.ip).all())
    rows.sort(key=lambda r: -r[1])
    return [{"ip": ip, "tentatives": n, "première": a.isoformat() if a else None, "at": b.isoformat() if b else None} for ip, n, a, b in rows]


def counts(db):
    """Nombres pour le tableau de bord : 24 h, 7 jours, adresses différentes sur 7 jours, dernière tentative."""
    now = datetime.utcnow()
    q = db.query(AdminFailedAttempt)
    d1 = q.filter(AdminFailedAttempt.at >= now - timedelta(days=1)).count()
    d7 = q.filter(AdminFailedAttempt.at >= now - timedelta(days=7)).count()
    ips = db.query(func.count(func.distinct(AdminFailedAttempt.ip))).filter(AdminFailedAttempt.at >= now - timedelta(days=7)).scalar() or 0
    last = db.query(func.max(AdminFailedAttempt.at)).scalar()
    return {"day": d1, "week": d7, "ips_week": int(ips), "last": last}
