"""
Toutes les règles du jeu, isolées ici pour que les routes de l'API restent
simples. Rien ici ne touche au HTTP — uniquement de la logique + la base.
"""
import math
import random
from datetime import datetime, timedelta

from sqlalchemy import func
from sqlalchemy.orm import Session

from . import credit_log
from .models import User, Card, OwnedCard, Tier, Player, AppSetting

PACK_REGEN_SECONDS = 2 * 3600          # 2h pour régénérer un pack gratuit
MAX_STORED_PACKS = 3                   # jamais plus de 3 packs gratuits en stock

CREDIT_WEIGHTS = {1: 40, 2: 25, 3: 18, 4: 12, 5: 5}         # plus le nombre est grand, plus c'est rare
# Probas par carte tirée dans un pack classique. Les cartes secrètes n'y sont JAMAIS (fusion uniquement) et les
# spéciales n'existent que dans les packs match.
# Épiques et légendaires doivent avoir de la VALEUR : elles sont rares (rendues plus rares le 7/11/2026 : épique 2 → 1,2,
# légendaire 0,5 → 0,15, rare 18 → 15). Par pack de 3 cartes : une épique tombe environ 1 fois sur 28 (3,6 %), une légendaire
# environ 1 fois sur 220 (0,45 %).
# Le GOLD (souvenirs des vrais matchs, une dizaine par match) est fréquent : 8 % des cartes PENDANT une édition limitée.
# Son poids de départ tient compte de la part réservée à l'édition (EDITION_SHARE) : 8 / (1 - 0,035) = 8,29 (8,29 % hors édition).
# La commune absorbe la différence (total 100).
TIER_WEIGHTS = {"commune": 75.36, "rare": 15, "gold": 8.29, "epique": 1.2, "legendaire": 0.15}
# (une rareté dont aucune carte n'existe encore est ignorée au tirage, les autres se rééquilibrent)

# Nombre de cartes à partir duquel une rareté atteint sa probabilité "pleine".
# En dessous, sa probabilité est réduite proportionnellement : avec peu de cartes
# épiques/légendaires, chacune ne tombe jamais plus souvent qu'avec le nombre de référence.
TIER_REF_COUNT = {"gold": 6, "speciale": 6, "epique": 6, "legendaire": 3, "halloween": 5, "noel": 5}

# Valeur de revente d'un doublon, en crédits. Les spéciales et les secrètes valent autant que les épiques ; les éditions limitées autant que les gold.
DUPLICATE_SELL_VALUE = {"commune": 1, "communaute": 2, "rare": 3, "halloween": 5, "noel": 5, "gold": 5, "secrete": 10, "speciale": 10, "epique": 10, "saison": 25, "legendaire": 50, "art": 100, "numerotee": 0}      # une numérotée n'a jamais de doublon (une carte par exemplaire)

# Ordre de rareté, de la plus commune à la plus rare.
TIER_ORDER = ["commune", "communaute", "rare", "halloween", "noel", "gold", "secrete", "speciale", "epique", "saison", "legendaire", "art", "numerotee"]      # art : carte Art (art_cards.py), la plus rare des packs ; numérotée : hors packs, à part
CUSTOM_EDITION_SLOTS = tuple("ed%d" % i for i in range(1, 13))       # 12 emplacements libres : tu les nommes toi-même (voir define_edition)
EDITION_TIERS = ("halloween", "noel") + CUSTOM_EDITION_SLOTS      # les éditions limitées : plus rares que la rare, moins que les autres

# Types de packs. "guaranteed" = raretés garanties ; les autres cartes (jusqu'à 3) suivent les probas classiques.
PACK_TYPES = {
    "classique": {"label": "Pack classique", "price": 10, "guaranteed": [],
                  "token_field": "shop_pack_tokens",
                  "description": "3 cartes aux probabilités classiques"},
    "rare": {"label": "Pack rare", "price": 50, "guaranteed": ["rare", "rare"],
             "token_field": "rare_pack_tokens",
             "description": "2 cartes rares garanties + 1 carte aux probabilités classiques"},
    "epique": {"label": "Pack épique", "price": 300, "guaranteed": ["epique"],
               "token_field": "epic_pack_tokens",
               "description": "1 carte épique garantie + 2 cartes aux probabilités classiques"},
    "legendaire": {"label": "Pack légendaire", "price": 500, "guaranteed": ["legendaire"],
                   "token_field": "legendary_pack_tokens",
                   "description": "1 carte légendaire garantie + 2 cartes aux probabilités classiques"},
    # Le pack ULTRA : 10 cartes, toutes différentes. Pour chaque case, les raretés autorisées gardent les MÊMES rapports que dans
    # un pack classique (voir SLOT_RULES). Les cases sont listées dans l'ordre où on les tire (les plus contraignantes d'abord).
    "ultra": {"label": "Pack ultra", "price": 500, "guaranteed": [],
              "token_field": "ultra_pack_tokens",
              "slots": [(1, "edition_min"), (3, "rare_plus"), (6, "toutes")],      # 19/11/2026 : plus d'épique garantie (avant : 1 épique, 1 gold+, 2 rare+, 6 classiques), le pack tombe tous les 20 matchs 1v1
              "description": "10 cartes : 6 aux probabilités classiques, 3 rares ou mieux, 1 gold, édition limitée ou mieux"},
    # Récompense des matchs 1v1, et en vente au shop depuis le 02/12/2026 (branche `packs-match-shop`, demandé par Théo, pour aider à avoir
    # des spéciales) : 75 crédits, au plus SHOP_DAILY_MAX["match"] = 3 achats par jour. Un peu mieux que le pack classique pour CHAQUE rareté
    # (rare 26 contre 15, gold 10,64 contre 8,29, épique 2,5 contre 1,2, légendaire 0,3 contre 0,15), et le seul où sortent les spéciales (8).
    # Gold : 10 % des cartes pendant une édition limitée (10 / (1 - 0,06) = 10,64) ; la commune absorbe la différence (total 100).
    "match": {"label": "Pack match", "price": 75, "guaranteed": [],
              "token_field": "match_pack_tokens",
              "weights": {"commune": 49.56, "rare": 26, "gold": 10.64, "speciale": 11, "epique": 2.5, "legendaire": 0.3},      # spéciale 11 (avant 8), la commune absorbe
              "description": "3 cartes avec un peu plus de chances de rares que le pack classique, et le seul pack où sortent les cartes spéciales"},
}

# Packs du shop limités par jour (heure de Paris, compteur du jour « shop_<pack> » de missions.daily_count) : seulement le pack match.
SHOP_DAILY_MAX = {"match": 3}
SHOP_MAX_QTY = 50                       # packs du même type achetés en un clic au plus (branche `shop-quantite`, 02/12/2026)

# Plus aucun craft automatique : les doublons ne servent qu'à être revendus ou à remplir la jauge de la carte secrète.

# Fusion vers la carte SECRÈTE d'un joueur / fan / mascotte : 100 « points » de doublons.
# Un doublon commune vaut 1 point, un doublon rare en vaut 5.
SECRET_FUSION_COST = 100          # points de doublons pour débloquer une secrète (100 depuis le 24/11/2026 comme au départ ; 200 du 11/11, 300 le 10/11)
RARE_FUSION_VALUE = 5


def _roll_weighted(weights: dict) -> str:
    total = sum(weights.values())
    r = random.uniform(0, total)
    upto = 0.0
    for key, w in weights.items():
        upto += w
        if r <= upto:
            return key
    return next(iter(weights))  # filet de sécurité, ne devrait jamais arriver


def regen_user_packs(db: Session, user: User) -> None:
    """Met à jour le nombre de packs gratuits en stock en fonction du temps écoulé."""
    ps = user.pack_state
    now = datetime.utcnow()

    if ps.stored_packs >= MAX_STORED_PACKS:
        ps.last_regen_at = now  # on ne fait pas "stocker" du temps au-delà du cap
        db.commit()
        return

    elapsed = (now - ps.last_regen_at).total_seconds()
    gained = int(elapsed // PACK_REGEN_SECONDS)
    if gained > 0:
        ps.stored_packs = min(MAX_STORED_PACKS, ps.stored_packs + gained)
        ps.last_regen_at = ps.last_regen_at + timedelta(seconds=gained * PACK_REGEN_SECONDS)
        if ps.stored_packs >= MAX_STORED_PACKS:
            ps.last_regen_at = now
        db.commit()


def seconds_until_next_pack(user: User) -> int | None:
    """None si le joueur est déjà au max (3), sinon le nombre de secondes avant le prochain."""
    ps = user.pack_state
    if ps.stored_packs >= MAX_STORED_PACKS:
        return None
    elapsed = (datetime.utcnow() - ps.last_regen_at).total_seconds()
    remaining = PACK_REGEN_SECONDS - elapsed
    return max(0, int(remaining))


def get_or_create_owned(db: Session, user: User, card: Card) -> OwnedCard:
    owned = db.query(OwnedCard).filter_by(user_id=user.id, card_id=card.id).first()
    if not owned:
        owned = OwnedCard(user_id=user.id, card_id=card.id, quantity=0)
        db.add(owned)
        db.flush()
    return owned


def tier_card_counts(db: Session) -> dict:
    """Nombre de cartes existantes par rareté, ex. {"commune": 24, "rare": 24, "epique": 1}."""
    rows = db.query(Card.tier, func.count(Card.id)).group_by(Card.tier).all()
    return {tier.value: n for tier, n in rows}


# ---------------------------------------------------------------------
# ÉDITIONS LIMITÉES : un thème (Halloween, Noël…) avec ses dates. Ses cartes ne sortent des packs que pendant la
# fenêtre (le changement se fait à minuit, heure de Paris) ; ensuite elles restent aux joueurs et s'échangent.
# Les dates ci-dessous sont celles de départ : la commande /admin/set-edition-dates les change sans rien déployer.
# ---------------------------------------------------------------------
EDITIONS = {
    "halloween": {"label": "Halloween", "icon": "🎃", "start": "2026-10-08", "end": "2026-11-30"},
    "noel": {"label": "Noël", "icon": "❄️", "start": "2026-12-01", "end": "2026-12-31"},
}
for _slot in CUSTOM_EDITION_SLOTS:       # un emplacement pas encore configuré : jamais « en cours » (dates très lointaines) et sans carte
    EDITIONS[_slot] = {"label": "Édition libre " + _slot[2:], "icon": "🎁", "start": "2100-01-01", "end": "2100-01-01", "custom": True}
# Habillages dessinés pour une édition libre (branche nouvel-an-chinois, 15/12/2026, demandé par Théo) : choisis à la création de l'édition,
# le site remplace alors le style aux 2 couleurs par un décor fait main (lanternes, nuages, pièces d'or…).
EDITION_DESIGNS = {"nouvel-an-chinois": "Nouvel an chinois"}
EDITION_SHARE = {"classique": 0.035, "match": 0.06}     # part des cartes tirées qui sont de l'édition en cours (3,5 % / 6 %)


def today_paris(now_utc=None):
    """La date du jour à Paris (l'édition change à minuit, heure de Paris)."""
    from . import weekly                       # (import ici pour éviter une dépendance circulaire)
    return weekly.to_paris(now_utc or datetime.utcnow()).date()


def _parse_day(text: str):
    return datetime.strptime(text, "%Y-%m-%d").date()


def _edition_defs(db: Session) -> dict:
    """Les éditions libres déjà configurées : {emplacement: nom, emoji, 2 couleurs, dates}."""
    import json
    row = db.get(AppSetting, "edition_defs")
    try:
        data = json.loads(row.value) if row is not None else {}
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


def edition_spec(db: Session, key: str) -> dict:
    """Nom, emoji, couleurs et dates de départ d'une édition (pour une édition libre : ceux que tu as choisis)."""
    spec = dict(EDITIONS[key])
    spec.update({k: v for k, v in _edition_defs(db).get(key, {}).items() if k in ("label", "icon", "c1", "c2", "start", "end", "design")})
    return spec


def edition_configured(db: Session, key: str) -> bool:
    """Halloween et Noël existent toujours ; un emplacement libre n'existe qu'une fois configuré."""
    return key in EDITIONS and (not EDITIONS[key].get("custom") or key in _edition_defs(db))


def define_edition(db: Session, key: str, label: str, icon: str, c1: str, c2: str, start: str, end: str, design: str = None) -> None:
    """Configure (ou reconfigure) un emplacement libre. Le contrôle des valeurs est fait par la route d'administration."""
    import json
    defs = _edition_defs(db)
    defs[key] = {"label": label, "icon": icon, "c1": c1, "c2": c2, "start": start, "end": end}
    if design:
        defs[key]["design"] = design
    row = db.get(AppSetting, "edition_defs")
    if row is None:
        db.add(AppSetting(key="edition_defs", value=json.dumps(defs)))
    else:
        row.value = json.dumps(defs)


def set_edition_design(db: Session, key: str, design: str = None) -> None:
    """Pose (ou retire) l'habillage dessiné d'une édition libre déjà créée, même si elle a des cartes (purement visuel)."""
    import json
    defs = _edition_defs(db)
    if design:
        defs.setdefault(key, {})["design"] = design
    elif key in defs:
        defs[key].pop("design", None)
    row = db.get(AppSetting, "edition_defs")
    if row is None:
        db.add(AppSetting(key="edition_defs", value=json.dumps(defs)))
    else:
        row.value = json.dumps(defs)


def edition_for_design(db: Session, design: str):
    """L'édition libre créée avec cet habillage (la plus récente si plusieurs), ou None."""
    keys = [k for k in CUSTOM_EDITION_SLOTS if edition_configured(db, k) and edition_spec(db, k).get("design") == design]
    return max(keys, key=lambda k: edition_window(db, k)[0]) if keys else None


def remove_edition(db: Session, key: str) -> None:
    """Libère un emplacement : il redevient « Édition libre N » (seulement possible s'il n'a plus aucune carte)."""
    import json
    defs = _edition_defs(db)
    defs.pop(key, None)
    row = db.get(AppSetting, "edition_defs")
    if row is not None:
        row.value = json.dumps(defs)
    dates = db.get(AppSetting, "edition_dates")
    if dates is not None:
        try:
            d = json.loads(dates.value)
            d.pop(key, None)
            dates.value = json.dumps(d)
        except ValueError:
            pass


def edition_window(db: Session, key: str):
    """(début, fin) d'une édition, fin comprise : les dates changées par commande priment sur celles de départ."""
    import json
    spec = edition_spec(db, key); start, end = spec["start"], spec["end"]
    row = db.get(AppSetting, "edition_dates")
    if row is not None:
        try:
            over = json.loads(row.value).get(key) or {}
            start, end = over.get("start", start), over.get("end", end)
        except ValueError:
            pass
    return _parse_day(start), _parse_day(end)


def edition_status(db: Session, key: str, today=None) -> str:
    """"upcoming" (pas encore commencée), "active" (cartes dans les packs) ou "ended" (terminée)."""
    start, end = edition_window(db, key)
    today = today or today_paris()
    return "upcoming" if today < start else ("ended" if today > end else "active")


def edition_info(db: Session, key: str, today=None) -> dict:
    start, end = edition_window(db, key)
    n = db.query(Card).filter_by(tier=Tier(key)).count()
    spec = edition_spec(db, key)
    return {"key": key, "label": spec["label"], "icon": spec["icon"], "c1": spec.get("c1"), "c2": spec.get("c2"), "custom": bool(spec.get("custom")),
            "configured": edition_configured(db, key), "design": spec.get("design") or None, "start": start.isoformat(), "end": end.isoformat(), "status": edition_status(db, key, today), "cards": n}


def weights_with_editions(db: Session, base_weights: dict, kind: str, counts: dict, today=None) -> dict:
    """Ajoute au tirage l'édition limitée en cours (3,5 % des cartes du pack classique, 6 % du pack match) : les autres
    raretés se partagent le reste. Sans édition en cours (ou sans carte créée), rien ne change."""
    active = [k for k in EDITION_TIERS if counts.get(k, 0) > 0 and edition_status(db, k, today) == "active"]
    if not active:
        return dict(base_weights)
    share = EDITION_SHARE["match" if kind == "match" else "classique"]
    total = sum(base_weights.values())
    out = {t: w * (1 - share) for t, w in base_weights.items() if t not in EDITION_TIERS}
    for k in active:
        out[k] = total * share / len(active)
    return out


def classic_tier_weights(counts: dict, base_weights: dict = None) -> dict:
    """Probabilités de tirage : une rareté sans carte est ignorée, et les raretés récentes
    (épique, légendaire) sont réduites tant qu'elles ont peu de cartes.
    base_weights : poids de départ (classiques par défaut, boostés pour le pack match)."""
    weights = {}
    for name, weight in (base_weights or TIER_WEIGHTS).items():
        n = counts.get(name, 0)
        if n == 0:
            continue
        ref = TIER_REF_COUNT.get(name)
        if ref:
            weight = weight * min(1.0, n / ref)
        weights[name] = weight
    return weights


# Raretés autorisées pour chaque case d'un pack ultra (None = toutes). Les cartes spéciales (pack match seulement) et
# secrètes (fusion seulement) ne sortent jamais d'un pack à vendre.
SLOT_RULES = {
    "toutes": None,
    "rare_plus": {"rare", "gold", "epique", "legendaire"} | set(EDITION_TIERS),          # pas de commune
    "edition_min": {"gold", "epique", "legendaire"} | set(EDITION_TIERS),                # gold, édition limitée ou mieux : pas de commune ni de rare
    "epique": {"epique"},                                                             # la case « épique garantie » du pack ultra
    "epique_legendaire": {"epique", "legendaire"},                                   # (repli seulement)
}


# Cartes de la COMMUNAUTÉ (communaute.py, en essai) : leur chance se règle CARTE PAR CARTE. Une carte communauté précise tombe moins
# souvent qu'une commune précise et plus souvent qu'une rare précise (moyenne géométrique des deux). La part de la rareté grandit donc
# avec le nombre de cartes sorties, plafonnée au poids de la rare (COMMUNITY_MAX_SHARE fois) ; les autres raretés sont réduites
# d'autant, en gardant leurs rapports entre elles (le total ne change pas).
COMMUNITY_MAX_SHARE = 1.0


def community_tier_weights(weights: dict, counts: dict) -> dict:
    """Ajoute la rareté « communaute » aux poids d'un tirage (déjà réduits par classic_tier_weights). Sans carte communauté : inchangés."""
    n = counts.get("communaute", 0)
    if n <= 0 or not weights:
        return dict(weights)
    per = [weights[t] / counts[t] for t in ("commune", "rare") if weights.get(t) and counts.get(t)]
    if not per:
        return dict(weights)
    per_card = math.sqrt(per[0] * per[1]) if len(per) == 2 else per[0]
    total = sum(weights.values())
    w = min(n * per_card, COMMUNITY_MAX_SHARE * weights.get("rare", n * per_card), 0.5 * total)
    factor = (total - w) / total
    out = {t: v * factor for t, v in weights.items() if t != "communaute"}
    out["communaute"] = w
    return out


def community_allowed(db: Session, user=None) -> bool:
    """Les cartes communauté sortent-elles des packs pour ce joueur ? Oui si la fonction est ouverte à tous, ou si le joueur y a accès
    (essai). user None : seulement si elle est ouverte à tous (aide du site, % de collection)."""
    from . import features                     # (import ici : features ne dépend pas de game_logic)
    if user is None:
        return bool(features.get(db, "communaute")["public"])
    return features.has_access(db, user, "communaute")


def pack_weights(db: Session, counts: dict, base_weights: dict, kind: str, user=None) -> dict:
    """Les poids réels d'un tirage : rareté sans carte ignorée, édition en cours, puis cartes communauté si le joueur y a droit."""
    weights = classic_tier_weights(counts, weights_with_editions(db, base_weights, kind, counts))
    return community_tier_weights(weights, counts) if community_allowed(db, user) else weights


def hidden_collection_tiers(db: Session) -> list:
    """Raretés qui ne comptent pas dans le % de collection et la complétion : trophées de saison, numérotées, et les cartes communauté
    tant que la fonction est en essai."""
    tiers = [Tier.saison, Tier.numerotee, Tier.art]          # (cartes Art : hors du % de collection, décidé ainsi : sinon 100 % devient impossible)
    if not community_allowed(db):
        tiers.append(Tier.communaute)
    return tiers


def _slot_weights(weights: dict, rule: str) -> dict:
    """Les probabilités d'une case : celles du pack classique, limitées aux raretés autorisées (mêmes rapports entre elles).
    Si aucune rareté autorisée n'a de carte, on retombe sur la règle juste au-dessus, puis sur toutes les raretés."""
    for r in (rule, "edition_min", "epique_legendaire"):
        allowed = SLOT_RULES[r]
        sw = {t: w for t, w in weights.items() if allowed is None or t in allowed}
        if sw:
            return sw
    return dict(weights)


def pack_available(counts: dict, pack_type: str) -> bool:
    """Un pack à carte garantie n'est disponible que si la rareté garantie existe déjà ; le pack ultra, que si chacune de ses
    cases a au moins une rareté avec des cartes (depuis le 19/11/2026, il n'a plus de case « épique garantie »)."""
    spec = PACK_TYPES[pack_type]
    if spec.get("slots"):                                       # chaque case doit pouvoir tirer au moins une rareté qui a des cartes
        return all(any(counts.get(t, 0) > 0 for t in (SLOT_RULES[rule] or counts)) for _, rule in spec["slots"])
    return all(counts.get(t, 0) > 0 for t in set(spec["guaranteed"]))


def _draw_distinct_card(db: Session, tier_name: str, weights: dict, taken: set) -> Card:
    """Tire une carte de la rareté demandée qui n'est PAS déjà dans le pack en cours.
    Si toutes les cartes de cette rareté sont déjà sorties (ex. une seule carte légendaire existe), on tire une autre
    rareté selon les mêmes probabilités, plutôt que de redonner la même carte. Ce n'est qu'en dernier recours, avec un
    catalogue minuscule où il est impossible de faire autrement, qu'une carte peut revenir."""
    tried = set()
    tier = tier_name
    while True:
        pool = [c for c in db.query(Card).filter_by(tier=Tier(tier)).all() if c.id not in taken]
        if pool:
            return random.choice(pool)
        tried.add(tier)
        remaining = {t: w for t, w in weights.items() if t not in tried}
        if not remaining:
            break
        tier = _roll_weighted(remaining)
    return random.choice(db.query(Card).filter_by(tier=Tier(tier_name)).all())


def open_pack_for_user(db: Session, user: User, pack_type: str = "free") -> dict:
    """
    Ouvre un pack. pack_type : "free" (pack gratuit qui se régénère) ou un type de PACK_TYPES
    (consomme un jeton de ce type). Tire les crédits, puis 3 cartes (dont les cartes garanties
    du type de pack), applique les crafts.
    Les 3 cartes d'un pack sont TOUJOURS différentes (jamais deux fois la même carte).
    Lève ValueError("no_pack_available") / ValueError("tier_unavailable") / ValueError("unknown_pack").
    """
    effective = "classique" if pack_type == "free" else pack_type
    if effective not in PACK_TYPES:
        raise ValueError("unknown_pack")
    spec = PACK_TYPES[effective]

    regen_user_packs(db, user)
    ps = user.pack_state
    counts = tier_card_counts(db)

    # on vérifie AVANT de consommer quoi que ce soit que le pack peut tenir sa promesse
    if not pack_available(counts, effective):
        raise ValueError("tier_unavailable")

    if getattr(user, "is_test", False):
        source = "test"                      # compte de test : aucune limite, rien n'est décompté
    elif pack_type == "free":
        if ps.stored_packs <= 0:
            raise ValueError("no_pack_available")
        ps.stored_packs -= 1
        source = "free"
    else:
        field = spec["token_field"]
        if getattr(ps, field) <= 0:
            raise ValueError("no_pack_available")
        setattr(ps, field, getattr(ps, field) - 1)
        source = "shop"

    credits_won = int(_roll_weighted(CREDIT_WEIGHTS))
    credit_log.add(user, credits_won, "Crédits d'un pack", "Pack gratuit" if pack_type == "free" else (PACK_TYPES.get(effective, {}).get("label") or effective))

    weights = pack_weights(db, counts, spec.get("weights") or TIER_WEIGHTS, effective, user)      # (+ cartes communauté si le joueur y a droit)
    if spec.get("slots"):
        # pack ultra : chaque case a ses propres raretés autorisées
        plan = []
        for n, rule in spec["slots"]:
            slot_w = _slot_weights(weights, rule)
            plan += [(_roll_weighted(slot_w), slot_w) for _ in range(n)]
    else:
        tiers_to_draw = list(spec["guaranteed"])
        while len(tiers_to_draw) < 3:
            tiers_to_draw.append(_roll_weighted(weights))
        random.shuffle(tiers_to_draw)
        plan = [(t, weights) for t in tiers_to_draw]

    from . import art_cards
    art_draw = art_cards.drawer(db, user)        # carte Art : 1 chance sur 400 par carte tirée de remplacer la carte, 1re garantie au 40e pack (None sans accès)
    arts = []
    cards_won = []
    new_flags = []
    taken = set()                               # les cartes déjà sorties dans CE pack
    for tier_name, slot_weights in plan:
        art = art_draw(taken) if art_draw else None
        card = art or _draw_distinct_card(db, tier_name, slot_weights, taken)
        if art:
            arts.append(art)
        taken.add(card.id)
        owned = get_or_create_owned(db, user, card)
        new_flags.append(owned.quantity == 0)   # première fois qu'on possède cette carte => NEW
        owned.quantity += 1
        cards_won.append(card)
    if spec.get("slots"):                       # l'ordre des cases ne doit rien révéler
        mixed = list(zip(cards_won, new_flags)); random.shuffle(mixed)
        cards_won, new_flags = [c for c, _ in mixed], [f for _, f in mixed]
    if arts:
        art_cards.record(db, user, arts, effective)

    db.commit()

    return {"credits_won": credits_won, "cards_won": cards_won, "new_flags": new_flags,
            "crafted": [], "source": source, "pack_type": effective}


# ---------------------------------------------------------------------
# Notes des cartes : UNE seule note par carte, déterminée par sa rareté
# (plus de notes par poste). Réutilisée par le moteur de duel.
# ---------------------------------------------------------------------

CARD_NOTE = {"commune": 75, "rare": 85, "halloween": 85, "noel": 85, "secrete": 90, "saison": 92, "legendaire": 90}      # légendaire 90 depuis novembre 2026 (avant 95)
SPECIAL_BASE_NOTE = 80      # note d'une carte spéciale à sa création ; +1 à chaque nouvelle récompense (weekly.plan_awards)
SPECIAL_MAX_NOTE = 99       # les +1 du vendredi s'arrêtent à 99 (avant 90 ; une carte déjà au-dessus n'est jamais baissée)
LEGENDARY_NOTE_DROP = 5     # passage des légendaires de 95 à 90 : les légendaires qui ont leur propre note (homme du match) perdent 5, une seule fois
# Rééquilibrage « les cartes d'abord » : dans un match, ce qui compte le plus est la note des cartes joueurs (et leurs niveaux),
# puis la tactique, puis le Fan, devenu le SEUL bonus de puissance d'équipe (petit : 0,75 % à 3 %, multiplié par sa forme du jour).
TIER_FAN_BONUS = {"commune": 0.0075, "rare": 0.015, "halloween": 0.015, "noel": 0.015, "epique": 0.02, "secrete": 0.02, "saison": 0.025, "legendaire": 0.03}  # bonus apporté par le Fan
# Le Loup (mascotte) ne donne plus de puissance : il rapporte des crédits après chaque match 1v1 joué (duel_engine.play_proposal),
# pendant les DUEL_PACK_DAILY_CAP (10) premiers matchs 1v1 du jour du joueur, LOUP_DAILY_CAP crédits par jour au plus. Sa forme n'y change rien.
TIER_MASCOT_BONUS = {t: 0.0 for t in TIER_FAN_BONUS}      # (gardé à 0 pour l'affichage et les anciens appels : aucun bonus de puissance)
LOUP_CREDITS_BY_TIER = {"commune": 1, "rare": 2, "halloween": 2, "noel": 2, "epique": 3, "secrete": 3, "saison": 4, "legendaire": 5}   # crédits par match 1v1
LOUP_DAILY_CAP = 30                                      # crédits gagnés grâce au Loup : 30 par jour et par joueur au plus

# Cartes Équipement : plus de bonus de puissance. Elles réduisent la fatigue (perte de forme par match 1v1, fatigue.FORM_LOSS_PER_MATCH)
# de toutes les cartes utilisées dans le match. Utiles uniquement en 1v1 (le tournoi et le défi du club ne fatiguent pas).
# Plusieurs pièces : les réductions s'additionnent, plafonnées à EQUIPMENT_FATIGUE_MAX. La forme de l'équipement ne change pas sa réduction.
TIER_EQUIPMENT_BONUS = {"commune": 0.0, "rare": 0.0, "epique": 0.0, "legendaire": 0.0}     # (gardé à 0 : aucun bonus de puissance)
EQUIPMENT_FATIGUE_REDUCTION = {"commune": 0.05, "rare": 0.10, "epique": 0.15, "legendaire": 0.25}      # (novembre 2026, avant 15 / 25 / 40 / 60 %)
EQUIPMENT_FATIGUE_MAX = 0.25
MAX_EQUIPMENT = 1

# Niveaux des cartes Fan, Loup et Équipement (card_levels, 11/11/2026) : des gains MODÉRÉS, cumulés, du niveau 0 au niveau 5.
FAN_LEVEL_BONUS = (0.0, 0.001, 0.002, 0.003, 0.004, 0.005)          # Fan : +0,1 point de bonus d'équipe par niveau (niveau 5 : +0,5 %), multiplié par sa forme
EQUIPMENT_LEVEL_REDUCTION = (0.0, 0.01, 0.02, 0.03, 0.04, 0.05)     # Équipement : +1 point de réduction de la fatigue par niveau (au-delà du plafond de 25 %)
LOUP_LEVEL_CREDITS = (0, 0, 1, 1, 1, 2)                             # Loup : crédits en plus par match 1v1 (niveaux 2 et 5)
LOUP_LEVEL_DAILY_CAP = (0, 2, 4, 6, 8, 10)                          # … et plafond du jour relevé (30 + 10 au niveau 5)


def _lv(levels, card_id) -> int:
    return max(0, min(5, int((levels or {}).get(card_id, 0) or 0)))


def equipment_fatigue_reduction(equipment_cards, levels=None) -> float:
    """Réduction de la perte de forme apportée par l'équipement d'une équipe : sa rareté (EQUIPMENT_FATIGUE_MAX au plus), plus le bonus
    du niveau de la pièce la mieux montée (EQUIPMENT_LEVEL_REDUCTION, qui peut dépasser le plafond). levels : {carte: niveau} du propriétaire."""
    cards = list(equipment_cards or [])
    base = min(EQUIPMENT_FATIGUE_MAX, sum(EQUIPMENT_FATIGUE_REDUCTION.get(c.tier.value, 0.0) for c in cards))
    return base + max([EQUIPMENT_LEVEL_REDUCTION[_lv(levels, c.id)] for c in cards] or [0.0])


def fan_bonus_value(fan_card, level: int = 0) -> float:
    """Bonus d'équipe d'un Fan (avant sa forme) : sa rareté + son niveau."""
    return TIER_FAN_BONUS.get(fan_card.tier.value, 0.0) + FAN_LEVEL_BONUS[max(0, min(5, int(level or 0)))] if fan_card is not None else 0.0

# Les cartes "qui ne sont pas des joueurs" sont repérées par leur poste (comme les Fans) :
#   FAN... -> supporter / mascotte ; EQUIPEMENT -> équipement ; STADE -> stade ; autre -> joueur.
def card_kind(player) -> str:
    poste = (player.poste or "").upper()
    if poste == "MASCOTTE" or poste.startswith("FAN/MASCOTTE"):     # (l'ancien format FAN/Mascotte est reconnu aussi)
        return "mascotte"
    if poste.startswith("FAN"):
        return "fan"
    if poste == "EQUIPEMENT":
        return "equipement"
    if poste == "STADE":
        return "stade"
    if poste == "MOMENT":
        return "moment"
    if poste == "NUMEROTEE":
        return "numerotee"                # exemplaire numéroté d'une série limitée (numbered.py) : collection, marché, enchères
    if poste == "ECUSSON":
        return "ecusson"                  # écusson d'un club adverse : carte gold de collection (ni note, ni match)
    if poste == "COMMUNAUTE":
        return "communaute"               # carte de la communauté (communaute.py) : proposée et votée par les joueurs, collection seulement
    if poste == "TROPHEE":
        return "trophee"                  # trophée de saison : ni note, ni bonus, ni match, ni échange
    if poste == "PRISME":
        return "prisme"                   # récompense secrète (collection_bonus) : les 5 cartes de base d'une personne réunies
    if poste == "COURONNE":
        return "couronne"                 # récompense secrète (collection_bonus) : toute la série Édition Noire d'une personne, unique au monde
    return "joueur"


def is_fan(player) -> bool:
    return card_kind(player) == "fan"


def is_mascot(player) -> bool:
    return card_kind(player) == "mascotte"


def has_secret_card(player) -> bool:
    """Chaque joueur, fan et la mascotte ont leur carte secrète (pas les équipements, stades, moments gold ni écussons)."""
    return card_kind(player) in ("joueur", "fan", "mascotte") and not getattr(player, "unique_card", False)      # (carte unique : jamais de secrète)


def is_equipment(player) -> bool:
    return card_kind(player) == "equipement"


def is_stadium(player) -> bool:
    return card_kind(player) == "stade"


# Équipements créés par la commande admin /admin/create-equipment (nom, rareté).
EQUIPMENT_CATALOG = [
    ("Gourde", "commune"), ("Ballon du match", "commune"), ("Protège-tibias", "commune"),
    ("Chasuble", "commune"), ("Chaussettes trouées", "commune"), ("Banc de touche", "commune"),
    ("Galette-saucisse", "rare"), ("Enceinte JBL", "rare"), ("Trousse à pharmacie", "rare"), ("Tableau tactique", "rare"),
    ("Pack de bière", "epique"),
]

# Carte épique (buteurs et passeurs) : la 1re action de la saison (but ou passe décisive) crée la carte à 85,
# puis chaque action en plus ajoute : un but +2, une passe décisive +1 (branche epique-passes, 10/12/2026, demandé par Théo ;
# avant, seulement les buts). Calcul sans ordre : si le joueur a marqué, c'est le 1er but qui « crée » la carte.
EPIC_BASE_NOTE = 85
EPIC_NOTE_PER_EXTRA_GOAL = 2
EPIC_NOTE_PER_ASSIST = 1


def has_epic_right(player: Player) -> bool:
    """Un joueur a droit à sa carte épique dès son premier but OU sa première passe décisive de la saison."""
    return (player.buts or 0) > 0 or (player.passes_decisives or 0) > 0


def epic_note(buts: int, passes: int) -> int:
    """Note de l'épique : 85, +2 par but en plus du 1er, +1 par passe (sans but : +1 par passe en plus de la 1re)."""
    buts, passes = max(0, buts or 0), max(0, passes or 0)
    if buts > 0:
        return EPIC_BASE_NOTE + EPIC_NOTE_PER_EXTRA_GOAL * (buts - 1) + EPIC_NOTE_PER_ASSIST * passes
    return EPIC_BASE_NOTE + EPIC_NOTE_PER_ASSIST * max(0, passes - 1)


def card_note(player: Player, tier: str, card=None) -> int:
    """La note d'une carte : fixe selon la rareté ; l'épique grimpe avec les buts et les passes décisives du joueur ;
    la spéciale vaut 80 au départ puis +1 à chaque nouvelle récompense (valeur stockée sur la carte)."""
    if tier == "epique":
        return epic_note(player.buts, player.passes_decisives)
    if tier == "speciale":
        return (card.note if card is not None and card.note else SPECIAL_BASE_NOTE)
    if tier == "legendaire" and card is not None and card.note:      # légendaire : sa propre note (homme du match : +2, sans plafond)
        return card.note
    return CARD_NOTE.get(tier, 75)


def lower_legendary_notes(db) -> int:
    """Une seule fois (verrou job_runs « legendaires_90 ») : les légendaires qui ont leur propre note (+2 de l'homme du match) perdent
    LEGENDARY_NOTE_DROP, pour suivre le passage de 95 à 90 en gardant leurs +2 (97 -> 92). Renvoie le nombre de cartes changées."""
    from .models import JobRun
    if db.get(JobRun, "legendaires_90") is not None:
        return 0
    db.add(JobRun(name="legendaires_90", last_run_at=datetime.utcnow())); db.flush()
    n = 0
    for card in db.query(Card).filter(Card.tier == Tier.legendaire, Card.note.isnot(None)).all():
        card.note = max(CARD_NOTE["legendaire"], card.note - LEGENDARY_NOTE_DROP); n += 1
    db.commit()
    return n


def ensure_epic_card(db, player: Player) -> bool:
    """Crée la carte épique d'un buteur ou d'un passeur s'il n'en a pas (une seule fois, ensuite tirable dans les packs).
    Carte unique (une seule rareté) : jamais d'épique créée. Renvoie True si elle vient d'être créée."""
    if player.unique_card or not has_epic_right(player):
        return False
    if db.query(Card).filter_by(player_id=player.id, tier=Tier.epique).first():
        return False
    db.add(Card(player_id=player.id, tier=Tier.epique, vitesse=0, tir=0))
    db.flush()
    return True


EPIC_ASSISTS_LOCK = "epiques_passes"      # verrou job_runs : rattrapage des passeurs des matchs déjà joués


def backfill_epic_assists(db) -> list:
    """Une seule fois (verrou job_runs « epiques_passes », 10/12/2026) : les vrais joueurs qui ont fait une passe décisive
    dans un match déjà enregistré, sans carte épique, reçoivent la leur (leur note compte déjà leurs passes : elle
    se calcule à partir des stats). Renvoie les noms des épiques créées."""
    from .models import JobRun
    if db.get(JobRun, EPIC_ASSISTS_LOCK) is not None:
        return []
    db.add(JobRun(name=EPIC_ASSISTS_LOCK, last_run_at=datetime.utcnow())); db.flush()
    created = []
    for p in db.query(Player).filter(Player.passes_decisives > 0).order_by(Player.name).all():
        if card_kind(p) == "joueur" and ensure_epic_card(db, p):
            created.append(p.name)
    db.commit()
    return created


def get_display_note(player: Player, tier: str = "commune", card=None):
    """Note affichée sur la carte. Seuls les joueurs ont une note : Fans et équipements donnent un bonus,
    les stades n'ont ni note ni bonus."""
    if card_kind(player) != "joueur" or tier == "art":      # (carte Art : collection seulement, pas de note)
        return None
    return {"label": "NOTE", "value": card_note(player, tier, card)}


def sell_duplicate(db: Session, user: User, card_id: str, count: int = 1) -> int:
    """Vend des exemplaires en doublon d'une carte contre des crédits : `count` (au plus ses doublons, on garde toujours 1 exemplaire),
    ou tous ses doublons avec count=None. Renvoie les crédits gagnés. Lève ValueError si pas de doublon."""
    owned = db.query(OwnedCard).filter_by(user_id=user.id, card_id=card_id).first()
    if not owned or owned.quantity <= 1 or owned.card.tier == Tier.saison:      # (un trophée de saison ne se vend jamais)
        raise ValueError("no_duplicate")
    n = owned.quantity - 1 if count is None else max(1, min(int(count), owned.quantity - 1))
    value = DUPLICATE_SELL_VALUE[owned.card.tier.value] * n
    owned.quantity -= n
    credit_log.add(user, value, "Vente de doublon", credit_log.card_name(owned.card))
    db.commit()
    return value


# ---------------------------------------------------------------------
# Cartes SECRÈTES : une par joueur / fan / mascotte, jamais dans les packs.
# Elles se débloquent en fusionnant des doublons de communes (1 point) et de rares (5 points) du même joueur.
# ---------------------------------------------------------------------

def ensure_secret_cards(db: Session) -> int:
    """Crée la carte secrète manquante de chaque joueur / fan / mascotte. Retourne le nombre créé."""
    created = 0
    for player in db.query(Player).all():
        if not has_secret_card(player):
            continue
        if db.query(Card).filter_by(player_id=player.id, tier=Tier.secrete).first() is None:
            db.add(Card(player_id=player.id, tier=Tier.secrete, vitesse=0, tir=0))
            created += 1
    if created:
        db.commit()
    return created


def fusion_points(commune_qty: int, rare_qty: int) -> int:
    """Points de fusion : seuls les DOUBLONS comptent (le premier exemplaire de chaque carte reste au joueur)."""
    return max(0, commune_qty - 1) + RARE_FUSION_VALUE * max(0, rare_qty - 1)


def fusion_state(db: Session, user: User, card: Card) -> dict:
    """Progression d'un joueur vers la carte secrète `card`."""
    qty = {}
    for tier in (Tier.commune, Tier.rare):
        c = db.query(Card).filter_by(player_id=card.player_id, tier=tier).first()
        o = db.query(OwnedCard).filter_by(user_id=user.id, card_id=c.id).first() if c else None
        qty[tier.value] = o.quantity if o else 0
    points = fusion_points(qty["commune"], qty["rare"])
    return {"points": points, "needed": SECRET_FUSION_COST, "ready": points >= SECRET_FUSION_COST,
            "commune_dupes": max(0, qty["commune"] - 1), "rare_dupes": max(0, qty["rare"] - 1)}


def unlock_secret(db: Session, user: User, card_id: str) -> dict:
    """Débloque une carte secrète en consommant des doublons : d'abord les communes, puis les rares
    (5 points chacune) pour compléter. Lève ValueError("not_secret" | "already_owned" | "not_enough")."""
    card = db.get(Card, card_id)
    if card is None or card.tier != Tier.secrete:
        raise ValueError("not_secret")
    owned_secret = get_or_create_owned(db, user, card)
    if owned_secret.quantity > 0:
        raise ValueError("already_owned")
    state = fusion_state(db, user, card)
    if not state["ready"]:
        raise ValueError("not_enough")
    need = SECRET_FUSION_COST
    used = {"commune": 0, "rare": 0}
    commune_card = db.query(Card).filter_by(player_id=card.player_id, tier=Tier.commune).first()
    rare_card = db.query(Card).filter_by(player_id=card.player_id, tier=Tier.rare).first()
    if commune_card:
        o = db.query(OwnedCard).filter_by(user_id=user.id, card_id=commune_card.id).first()
        take = min(need, max(0, (o.quantity if o else 0) - 1))
        if take:
            o.quantity -= take; used["commune"] = take; need -= take
    if need > 0 and rare_card:
        o = db.query(OwnedCard).filter_by(user_id=user.id, card_id=rare_card.id).first()
        take = -(-need // RARE_FUSION_VALUE)                       # on arrondit au-dessus
        o.quantity -= take; used["rare"] = take; need = 0
    owned_secret.quantity = 1
    db.commit()
    return {"card_id": card.id, "player": card.player.name, "surnom": card.player.surnom, "numero": card.player.numero, "used": used}


# ---------------------------------------------------------------------
# Règles exposées au site (page d'aide) : les % de tirage sont calculés EN DIRECT, avec les cartes qui existent.
# ---------------------------------------------------------------------

def _percent(weights: dict) -> dict:
    total = sum(weights.values())
    # une décimale ; deux sous 1 % (sinon la légendaire à 0,15 % s'afficherait « 0,1 % »)
    return {k: (round(100 * w / total, 2) if 100 * w / total < 1 else round(100 * w / total, 1)) for k, w in weights.items()} if total else {}


ULTRA_DISPLAY_ORDER = ["toutes", "rare_plus", "edition_min", "epique", "epique_legendaire"]     # ordre d'affichage : cartes 1 à 6, 7-8, 9, 10


def pack_odds(db: Session) -> dict:
    """Pour chaque type de pack : les cartes garanties et la chance de chaque rareté pour les autres cartes."""
    counts = tier_card_counts(db)
    if not community_allowed(db):                  # cartes communauté en essai : ni comptées ni affichées dans l'aide
        counts = {k: v for k, v in counts.items() if k != "communaute"}
    counts = {k: v for k, v in counts.items() if k != "art"}       # cartes Art : à part (art_cards.py), pas une rareté du tirage
    packs = {}
    for key, spec in PACK_TYPES.items():
        base = weights_with_editions(db, spec.get("weights") or TIER_WEIGHTS, key, counts)      # + l'édition limitée en cours
        packs[key] = {
            "label": spec["label"], "price": spec["price"], "description": spec["description"],
            "guaranteed": list(spec["guaranteed"]), "available": pack_available(counts, key),
            "odds": _percent(community_tier_weights(classic_tier_weights(counts, base), counts)),          # réel (rareté sans carte ignorée, rareté récente réduite)
            "nominal": _percent(base),                                      # théorique, avec toutes les raretés présentes
        }
        if spec.get("slots"):                                                   # pack ultra : les chances de CHAQUE case
            real = community_tier_weights(classic_tier_weights(counts, base), counts)
            packs[key]["cards"] = sum(n for n, _ in spec["slots"])
            packs[key]["slots"] = [{"count": n, "rule": rule, "odds": _percent(_slot_weights(real, rule))}
                                   for n, rule in sorted(spec["slots"], key=lambda s: ULTRA_DISPLAY_ORDER.index(s[1]))]
    return {"counts": counts, "packs": packs, "never_in_packs": ["secrete"],
            "sell_values": DUPLICATE_SELL_VALUE, "secret_fusion": {"cost": SECRET_FUSION_COST, "rare_value": RARE_FUSION_VALUE},
            "tier_order": TIER_ORDER, "free_packs_max": MAX_STORED_PACKS, "free_pack_hours": PACK_REGEN_SECONDS // 3600,
            "edition_share_pct": {k: round(100 * v, 1) for k, v in EDITION_SHARE.items()},      # part de l'édition en cours (aides du site)
            "editions": [edition_info(db, k) for k in EDITIONS if edition_configured(db, k)]}


# ---------------------------------------------------------------------
# Postes : une faute de frappe ne doit pas casser une carte.
# ---------------------------------------------------------------------
VALID_POSTES = ("ATT", "MC", "DEF", "GB", "X", "FAN")
RESERVED_POSTES = ("MASCOTTE", "EQUIPEMENT", "STADE", "MOMENT", "ECUSSON", "NUMEROTEE", "COMMUNAUTE")


def normalize_poste(raw: str) -> str:
    """Met un poste au bon format (majuscules, sans espaces en trop) ou lève ValueError avec un message clair.
    Accepte ATT, MC, DEF, GB, X, FAN, et FAN/<rôle> (ex. « FAN/Responsable com »)."""
    text = " ".join((raw or "").split())
    head, _, role = text.partition("/")
    head = head.strip().upper()
    if head in RESERVED_POSTES:
        raise ValueError("« %s » est réservé : les mascottes, équipements, stades et écussons se créent avec leur propre commande" % head)
    if head not in VALID_POSTES:
        raise ValueError("Poste « %s » invalide : choisis parmi ATT, MC, DEF, GB, X (pas encore défini) ou FAN" % (raw or "").strip())
    if role.strip():
        if head != "FAN":
            raise ValueError("Seul FAN accepte un rôle (ex. FAN/Responsable com)")
        return "FAN/" + role.strip()
    return head


# ---------------------------------------------------------------------
# Photos : une photo par défaut pour le joueur, et au besoin une photo différente pour une rareté donnée.
# La photo d'une rareté peut être enregistrée AVANT que la carte existe (ex. la carte spéciale du vendredi).
# ---------------------------------------------------------------------

def tier_photos(player) -> dict:
    import json
    try:
        data = json.loads(player.tier_photos) if player.tier_photos else {}
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


def photo_for(player, tier: str):
    """La photo à afficher sur la carte (joueur, rareté) : celle de la rareté si elle existe, sinon celle du joueur."""
    return tier_photos(player).get(tier) or player.photo_url or None


def set_tier_photo(player, tier: str, url: str) -> None:
    """Enregistre (url non vide) ou retire (url vide) la photo propre à une rareté."""
    import json
    data = tier_photos(player)
    if url:
        data[tier] = url
    else:
        data.pop(tier, None)
    player.tier_photos = json.dumps(data, ensure_ascii=False) if data else None


# ---------------------------------------------------------------------
# Les 12 emplacements d'édition libres (ed1 à ed12) suivent exactement les mêmes règles qu'Halloween et Noël :
# même note, même bonus de fan, mêmes crédits du Loup, même prix de revente d'un doublon, même place dans l'ordre des raretés.
# ---------------------------------------------------------------------
for _slot in CUSTOM_EDITION_SLOTS:
    TIER_REF_COUNT[_slot] = TIER_REF_COUNT["halloween"]
    DUPLICATE_SELL_VALUE[_slot] = DUPLICATE_SELL_VALUE["halloween"]
    CARD_NOTE[_slot] = CARD_NOTE["halloween"]
    TIER_FAN_BONUS[_slot] = TIER_FAN_BONUS["halloween"]
    TIER_MASCOT_BONUS[_slot] = TIER_MASCOT_BONUS["halloween"]
    LOUP_CREDITS_BY_TIER[_slot] = LOUP_CREDITS_BY_TIER["halloween"]
TIER_ORDER[TIER_ORDER.index("noel") + 1:TIER_ORDER.index("noel") + 1] = list(CUSTOM_EDITION_SLOTS)
