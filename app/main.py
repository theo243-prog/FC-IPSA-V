"""
API du site de cartes FC Format A5.

Lancer en local :
    uvicorn app.main:app --reload
Puis ouvrir http://127.0.0.1:8000/docs pour tester chaque route.
"""
import asyncio
import json
import os
import re
from typing import Optional
from datetime import datetime, timedelta

from fastapi import FastAPI, Depends, Header, HTTPException, Request
from pydantic import BaseModel
from .common import optional_user
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session

from .database import Base, engine, get_db, SessionLocal
from . import game_logic, duel_engine, schemas, schemas_social, weekly, push, schema_upgrades, missions, profiles, challenges, offers, seasons, version, admin_page, welcome, sessions, collection_tools, admin_tools, avatars, cosmetics, chat, swaps, prono, tournament, battlepass, backup, events, auctions, referral, minigame, club, first_steps, shop_cosmetics, motm, card_levels, fatigue, inbox, changelog, ownership, numbered, club_auctions, tactic_trends, player_packs, shop_sounds, draft, duel_stats, features, pantheon, communaute, secret_achievements, dupe_upgrade, fatigue_gel, poppers, advent, all_cards as every_card, rename_player, edition_packs, draft_week, collection_bonus, presence, credit_log, divisions, photo_renames, admin_attempts, match_lineups, art_cards, loup, hidden_coin, scratch, art_survey, comeback
from . import stats_center                    # centre de stats du profil (graphes)
from . import suspensions                     # suspensions en 1v1 après un carton dans un vrai match
from . import banque                          # banque des joueurs : pot commun, prêts avec intérêts (en essai)
from sqlalchemy import or_, func
from .models import (User, Card, Player, OwnedCard, PackState, Listing, Tier, Match, MatchGoal, MatchAssist,
                     Team, TeamSlot, Duel, MatchProposal, UpcomingMatch, MatchMoment, JobRun, PushSubscription, NotifPref, NotifState, PushOutbox, AppSetting, CardUsage)
from .security import hash_password, verify_password, generate_token, get_current_user

# Clé secrète pour les routes /admin/*. À définir dans Railway (Variables -> ADMIN_KEY).
# Tant qu'elle n'est pas définie, toutes les routes admin refusent l'accès par sécurité.
ADMIN_KEY = os.getenv("ADMIN_KEY", "")


def require_admin(request: Request, x_admin_key: str = Header(default=None)):
    if not ADMIN_KEY or x_admin_key != ADMIN_KEY:
        admin_attempts.record(request, x_admin_key)     # tentative ratée notée pour l'administration (rien n'est bloqué)
        raise HTTPException(status_code=403, detail="Clé admin manquante ou invalide")

Base.metadata.create_all(bind=engine)
schema_upgrades.ensure_schema(engine)      # ajoute les colonnes apparues depuis la création de la base (sans toucher aux données)

app = FastAPI(title="FC IPSA V — API")
app.include_router(challenges.router)      # défis privés, revanche, annulation d'un défi par l'admin
app.include_router(offers.router)          # offres d'achat au marché
app.include_router(seasons.router)         # saisons mensuelles du 1v1
app.add_middleware(admin_tools.AdminLogMiddleware)       # journal des actions d'administration
app.add_middleware(admin_attempts.PageAttemptMiddleware)  # essais sur l'adresse de la page d'administration
app.include_router(admin_tools.router)         # journal et tableau de bord de l'administration
app.include_router(events.router)              # événements éphémères (promotions, Pass ×2, pack gratuit)
app.include_router(auctions.router)            # enchères au marché
app.include_router(referral.router)            # parrainage
app.include_router(minigame.router)            # mini-jeu du jour
app.include_router(hidden_coin.router)         # la pièce cachée du jour
app.include_router(art_survey.router)          # questionnaire des cartes Art (centres d'intérêt)
app.include_router(comeback.router)            # bonus de retour (7 jours d'absence), pack offert pour les notifications
app.include_router(scratch.router)             # tickets à gratter après les matchs 1v1
app.include_router(backup.router)              # sauvegarde de la base : instantanés, export
app.include_router(battlepass.router)           # pass de saison
app.include_router(tournament.router)          # tournoi 1v1 mensuel
app.include_router(club.router)                # défi du club (équipe du club contrôlée par le jeu)
app.include_router(first_steps.router)         # Premiers pas : objectifs des nouveaux comptes
app.include_router(shop_cosmetics.router)      # cosmétiques à paliers vendus au shop
app.include_router(shop_sounds.router)          # son d'ouverture de la semaine au shop (100 crédits)
app.include_router(collection_bonus.router)    # récompenses secrètes de collection : Prisme et Couronne noire (en essai)
app.include_router(draft_week.router)          # semaine draft du mois : tirage, annonce, podium (admin)
app.include_router(rename_player.router)        # admin : renommer une personne du club (fiche, cartes gold, Édition Noire, historique)
app.include_router(every_card.router)            # admin : comptes qui ont d'office toutes les cartes du jeu
app.include_router(loup.router)                 # le Loup : pleines lunes, hurlements (admin)
app.include_router(advent.router)               # calendrier de l'avent : une case par jour du 1er au 25 décembre
app.include_router(banque.router)               # banque des joueurs : prêter au pot commun, emprunter (en essai)
app.include_router(poppers.router)              # poppers au shop : une personne remise à 100 % de forme (100 crédits, 1 achat par jour)
app.include_router(fatigue_gel.router)          # gel de fatigue au shop : 5 matchs 1v1 sans fatigue (50 crédits, le prix double à chaque achat du jour)
app.include_router(features.router)             # fonctions en essai : cachées aux joueurs sauf aux comptes choisis, sorties ensemble
app.include_router(secret_achievements.router)  # Succès secrets (en essai)
app.include_router(art_cards.router)            # Cartes Art : illustration de chaque joueur, 1 carte tirée sur 400, la 1re garantie au 40e pack (en essai)
app.include_router(communaute.router)           # Cartes de la communauté : propositions, tri par l'admin, vote du jour (en essai)
app.include_router(pantheon.router)             # Panthéon : palmarès des saisons et des tournois, records du jeu et du club (en essai)
app.include_router(duel_stats.router)           # mes stats 1v1 (bilan, face à face, cartes, buteurs), visibles par moi seul
app.include_router(stats_center.router)         # centre de stats du profil (graphes) : crédits et 1v1 détaillé pour soi seul
app.include_router(suspensions.router)          # suspensions en 1v1 après un carton (public : qui est suspendu jusqu'à quand)
app.include_router(draft.router)                # mode draft : match en direct, équipe construite aux enchères (comptes choisis)
app.include_router(cosmetics.router)         # titres et cadres de profil
app.include_router(chat.router)              # chat général et fil d'activité
app.include_router(swaps.router)             # échanges de cartes entre joueurs
app.include_router(prono.router)             # pronostics sur les vrais matchs
app.include_router(avatars.router)            # photos de profil
app.include_router(collection_tools.router)   # vendre tous les doublons d'un coup
app.include_router(welcome.router)         # accueil des nouveaux comptes : pop-up de bienvenue et pack ultra offert
app.include_router(inbox.router)           # encadré « Notifications » du site (défi relevé, carte vendue, enchère dépassée…)
app.include_router(card_levels.router)     # niveaux de cartes : faire évoluer une copie (+1 de note par niveau, 5 au plus)
app.include_router(motm.router)            # homme du match : vote après un match officiel, classement privé de la saison
app.include_router(club_auctions.router)    # enchères quotidiennes du club (cartes uniques Édition Noire)
app.include_router(numbered.router)         # cartes numérotées à tirage limité (séries, exemplaires « n° 12/22 »)
app.include_router(ownership.router)        # part des joueurs qui possèdent chaque carte (fiche d'une carte)
app.include_router(changelog.router)        # historique des changements du jeu (bouton « 📜 Nouveautés »)
app.include_router(player_packs.router)     # packs joueur du shop (une carte d'un joueur garantie, offres du jour)
app.include_router(dupe_upgrade.router)     # 5 doublons d'une commune → la rare de la même personne
app.include_router(divisions.router)        # divisions de saison 1v1 (Fer → Élite selon l'Elo)
app.include_router(credit_log.router)       # historique des crédits (toucher ses crédits en haut du site)
app.include_router(match_lineups.router)    # compo des matchs réels à venir (onglet Actualité)
app.include_router(admin_page.router)      # la page d'administration (/admin-panel) et le numéro de version (/version)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],   # en prod, remplace par l'URL exacte de ton frontend
    allow_methods=["*"],
    allow_headers=["*"],
)


def locked_out(card: Card) -> dict:
    """Ce que le serveur dit d'une carte PAS ENCORE DÉBLOQUÉE : sa rareté, et rien d'autre (ni nom, ni poste, ni photo,
    ni note). Le nom n'est même pas envoyé au navigateur : la surprise reste entière, même en regardant le réseau."""
    return {"id": card.id, "tier": card.tier.value, "player_name": "?", "poste": None, "player_photo_url": None,
            "display_note": None, "vitesse": 0, "tir": 0, "locked": True}


def is_admin_key(x_admin_key, request=None) -> bool:
    ok = bool(ADMIN_KEY) and x_admin_key == ADMIN_KEY
    if not ok and x_admin_key:                          # une MAUVAISE clé envoyée à une route publique : notée aussi
        admin_attempts.record(request, x_admin_key)
    return ok


def card_out(card: Card) -> dict:
    return {
        "id": card.id,
        "player_name": card.player.name,
        "poste": card.player.poste,
        "player_photo_url": game_logic.photo_for(card.player, card.tier.value),
        "display_note": game_logic.get_display_note(card.player, card.tier.value, card),
        "tier": card.tier.value,
        "vitesse": card.vitesse,
        "tir": card.tir,
        "surnom": card.player.surnom,       # (affichés sur la carte secrète)
        "numero": card.player.numero,
        "trophy": seasons.trophy_info(card.player) if card.tier == Tier.saison else None,       # trophée de saison : rang, titre et mois
        "bonus": collection_bonus.info(card.player) if card.tier == Tier.saison else None,     # récompense secrète : Prisme ou Couronne noire
        "proposed_by": getattr(card.player, "proposed_by", None),    # carte de la communauté : pseudo de son auteur
        "photo_size": getattr(card, "photo_size", None) or ("maxi" if card.tier == Tier.art else "classique"),      # (une carte Art : l'illustration couvre toute la carte)  # « maxi » : la photo remplit toute la carte (photo avec un fond)
    }


def with_level(row: dict, level: int) -> dict:
    """Ajoute le niveau d'une copie évoluée à une carte envoyée au site : la note affichée devient note de base + bonus du niveau (card_levels.LEVEL_NOTE_BONUS)."""
    if level and row.get("display_note"):
        row = {**row, "display_note": {**row["display_note"], "value": row["display_note"]["value"] + card_levels.note_bonus(level)}, "base_note": row["display_note"]["value"]}
    return {**row, "level": level or 0}


@app.get("/health")
def health():
    return {"status": "ok"}


# ---------------------------------------------------------------- Auth ----

@app.post("/auth/register")
def register(payload: schemas.RegisterRequest, db: Session = Depends(get_db)):
    if db.query(User).filter_by(pseudo=payload.pseudo).first():
        raise HTTPException(status_code=400, detail="Ce pseudo est déjà pris")

    user = User(
        pseudo=payload.pseudo,
        password_hash=hash_password(payload.password),
        token=generate_token(),
        credits=0,
    )
    db.add(user)
    db.flush()
    gift = welcome.take_gift(db)                     # les N prochains comptes reçoivent un pack ultra tout de suite
    db.add(PackState(user_id=user.id, stored_packs=3, last_regen_at=datetime.utcnow(), shop_pack_tokens=0, ultra_pack_tokens=1 if gift else 0))
    welcome.mark_new_account(db, user, gift)         # …et ce nouveau compte verra le pop-up de bienvenue une fois
    comeback.note_signup(db, user, payload.src)      # venu par l'affiche (?src=affiche) : noté pour l'administration
    sessions.adopt_token(db, user)                   # sa première session
    db.commit()
    chat.post_event(db, "👋 %s a rejoint le club !" % user.pseudo, user)
    return {"token": user.token, "pseudo": user.pseudo, "referral": referral.try_apply(db, user, payload.referral_code)}


@app.post("/auth/login")
def login(payload: schemas.LoginRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter_by(pseudo=payload.pseudo).first()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Pseudo ou mot de passe incorrect")
    token = sessions.open_session(db, user)          # une nouvelle session : les autres appareils restent connectés
    db.commit()
    return {"token": token, "pseudo": user.pseudo}


@app.post("/auth/logout")
def logout(authorization: Optional[str] = Header(default=None), db: Session = Depends(get_db)):
    """Déconnexion de CET appareil seulement (les autres restent connectés). Sans erreur si la session n'existe déjà plus."""
    if authorization and authorization.startswith("Bearer "):
        sessions.close_session(db, authorization[len("Bearer "):].strip())
        db.commit()
    return {"status": "ok"}


def pack_tokens_out(user: User) -> dict:
    ps = user.pack_state
    return {t: getattr(ps, spec["token_field"]) for t, spec in game_logic.PACK_TYPES.items()}


def _safe_loup(db):
    try:
        return loup.state(db)
    except Exception:
        return None


def _safe_suspensions(db):
    try:
        return suspensions.public(db)
    except Exception:
        return []


def _safe_coin(db):
    try:
        return hidden_coin.state(db)
    except Exception:
        db.rollback()
        return None


def _safe_art_survey(db, user):
    try:
        return art_survey.state(db, user)
    except Exception:
        db.rollback()
        return None


def _safe_tickets(db, user):
    try:
        return scratch.state(db, user)
    except Exception:
        return None


def _safe_advent(db, user):
    try:
        return advent.state(db, user)
    except Exception:
        return None


@app.get("/me")
def me(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    game_logic.regen_user_packs(db, user)
    db.refresh(user.pack_state)
    try:                                                      # compte « toutes les cartes » (admin) : les cartes sorties depuis la dernière visite
        if every_card.check_user(db, user):
            db.commit()
    except Exception:
        db.rollback()
    unseen_badges = profiles.safe_unseen(db, user)       # succès gagnés depuis la dernière visite (les crédits sont déjà ajoutés ci-dessous)
    bonus_unseen = collection_bonus.safe_unseen(db, user)    # récompenses secrètes (Prisme, Couronne noire) pas encore révélées
    presence.mark(user, "site")                               # joueurs connectés : /me est appelé toutes les 30 s par une page ouverte
    divisions.safe_check(db, user)                            # divisions de saison : récompense d'une montée pas encore versée (rattrapage)
    comeback.safe_visit(db, user)                             # jour de visite ; bonus de retour après 7 jours d'absence
    welcome_info = welcome.status(db, user)              # pop-up de bienvenue d'un compte tout neuf (sinon None)
    tokens = pack_tokens_out(user)
    if user.is_test:
        # affichage clair pour un compte de test : pas de cap, pas d'attente
        return {
            "pseudo": user.pseudo,
            "credits": user.credits,
            "stored_packs": 99,
            "shop_pack_tokens": tokens["classique"],
            "pack_tokens": tokens,
            "seconds_until_next_pack": None,
            "is_test": True,
            "unseen_badges": unseen_badges,
            "bonus_unseen": bonus_unseen,
            "online": presence.counts(),                      # joueurs connectés : {site, draft} (points verts des onglets 1v1 et Draft)
            "welcome": welcome_info,
            "chat_last_id": chat.last_id(db),
            "tournament_todo": tournament.todo(db, user),
            "motm_todo": motm.todo(db, user),                     # un vote « homme du match » est ouvert et je n'ai pas voté
            "notices_unread": inbox.unread_count(db, user.id),   # encadré « Notifications » du site
            "pass_todo": battlepass.claimable_count(db, user),
            "open_sound": battlepass.open_sound(db, user),       # son d'ouverture de packs choisi (None = hurlement du loup)
            "player_packs": player_packs.owned_out(db, user.id),   # packs joueur achetés, pas encore ouverts
            "edition_packs": edition_packs.owned_out(db, user.id), # packs d'édition limitée gagnés dans le Pass, pas encore ouverts
            "ultra_progress": duel_engine.ultra_progress(db, user),  # barre de l'onglet 1v1 : matchs du jour vers le prochain pack ultra
            "fatigue_gel": fatigue_gel.state(db, user),            # gel de fatigue : matchs 1v1 sans fatigue restants, prix du prochain achat
            "poppers": poppers.state(db, user),                    # poppers : en réserve, achat du jour possible (forme à 100 %)
            "bank": banque.me_state(db, user),                     # banque : prêt en cours (None sans accès)
            "advent": _safe_advent(db, user),                      # calendrier de l'avent : cases, case du jour, rattrapage
            "loup": _safe_loup(db),                                # nuits de pleine lune du Loup (aujourd'hui, demain, la prochaine)
            "coin": _safe_coin(db),                                # pièce cachée du jour (empreinte de la cachette, valeur, trouvée par…)
            "tickets": _safe_tickets(db, user),                    # tickets à gratter pas encore grattés
            "art_survey": _safe_art_survey(db, user),              # questionnaire des cartes Art : ouvert ? déjà répondu ?
            "comeback": comeback.safe_state(db, user),             # bonus de retour à montrer ; pack des notifications déjà pris ?
            "art_launch": art_cards.safe_launch_state(db, user),  # animation de lancement des cartes Art (puzzle complet) pas encore vue
            "draft_access": draft.has_access(db, user),           # mode draft (ouvert aux comptes choisis dans l'administration)
            "draft_week": draft_week.status(db),                  # semaine draft du mois (annonce, ouverte, terminée) : bandeau de l'onglet 1v1
            "features": features.flags_for(db, user),             # fonctions en essai : {nom: accès} (draft, pantheon…)
            "features_public": features.public_flags(db),         # {nom: ouverte à tous} : plus de badge « essai » sur le site
            "suspensions": _safe_suspensions(db),            # joueurs du club suspendus en 1v1 après un carton : [{player_name, kind, ends_at}]
            "division": divisions.state(db, user),                # division de saison 1v1 (barre de l'onglet 1v1)
        }
    return {
        "pseudo": user.pseudo,
        "credits": user.credits,
        "stored_packs": user.pack_state.stored_packs,
        "shop_pack_tokens": tokens["classique"],
        "pack_tokens": tokens,
        "seconds_until_next_pack": game_logic.seconds_until_next_pack(user),
        "is_test": False,
        "unseen_badges": unseen_badges,
        "bonus_unseen": bonus_unseen,
        "online": presence.counts(),
            "welcome": welcome_info,
            "chat_last_id": chat.last_id(db),
            "tournament_todo": tournament.todo(db, user),
            "motm_todo": motm.todo(db, user),                     # un vote « homme du match » est ouvert et je n'ai pas voté
            "notices_unread": inbox.unread_count(db, user.id),   # encadré « Notifications » du site
            "pass_todo": battlepass.claimable_count(db, user),
            "open_sound": battlepass.open_sound(db, user),       # son d'ouverture de packs choisi (None = hurlement du loup)
            "player_packs": player_packs.owned_out(db, user.id),   # packs joueur achetés, pas encore ouverts
            "edition_packs": edition_packs.owned_out(db, user.id), # packs d'édition limitée gagnés dans le Pass, pas encore ouverts
            "ultra_progress": duel_engine.ultra_progress(db, user),  # barre de l'onglet 1v1 : matchs du jour vers le prochain pack ultra
            "fatigue_gel": fatigue_gel.state(db, user),            # gel de fatigue : matchs 1v1 sans fatigue restants, prix du prochain achat
            "poppers": poppers.state(db, user),                    # poppers : en réserve, achat du jour possible (forme à 100 %)
            "bank": banque.me_state(db, user),                     # banque : prêt en cours (None sans accès)
            "advent": _safe_advent(db, user),                      # calendrier de l'avent : cases, case du jour, rattrapage
            "loup": _safe_loup(db),                                # nuits de pleine lune du Loup (aujourd'hui, demain, la prochaine)
            "coin": _safe_coin(db),                                # pièce cachée du jour (empreinte de la cachette, valeur, trouvée par…)
            "tickets": _safe_tickets(db, user),                    # tickets à gratter pas encore grattés
            "art_survey": _safe_art_survey(db, user),              # questionnaire des cartes Art : ouvert ? déjà répondu ?
            "comeback": comeback.safe_state(db, user),             # bonus de retour à montrer ; pack des notifications déjà pris ?
            "art_launch": art_cards.safe_launch_state(db, user),  # animation de lancement des cartes Art (puzzle complet) pas encore vue
            "draft_access": draft.has_access(db, user),           # mode draft (ouvert aux comptes choisis dans l'administration)
            "draft_week": draft_week.status(db),                  # semaine draft du mois (annonce, ouverte, terminée) : bandeau de l'onglet 1v1
            "features": features.flags_for(db, user),             # fonctions en essai : {nom: accès} (draft, pantheon…)
            "features_public": features.public_flags(db),         # {nom: ouverte à tous} : plus de badge « essai » sur le site
            "suspensions": _safe_suspensions(db),            # joueurs du club suspendus en 1v1 après un carton : [{player_name, kind, ends_at}]
            "division": divisions.state(db, user),                # division de saison 1v1 (barre de l'onglet 1v1)
    }


# --------------------------------------------------------------- Packs ----

@app.get("/badges")
def get_badges(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Tous mes succès, avec les niveaux déjà gagnés et la progression vers le suivant."""
    return profiles.badges_out(db, user)


@app.post("/badges/seen")
def badges_seen(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """J'ai vu les annonces de nouveaux succès : elles ne sont plus répétées."""
    profiles.mark_seen(db, user)
    return {"status": "ok"}


@app.post("/profile/showcase")
def set_my_showcase(payload: profiles.ShowcaseRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Choisit jusqu'à 3 cartes (que je possède) pour ma vitrine. Liste vide : retour à la vitrine automatique (mes cartes les plus rares)."""
    try:
        profiles.set_showcase(db, user, payload.card_ids)
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    cards, auto = profiles.showcase_cards(db, user)
    return {"showcase": [card_out(c) for c in cards], "showcase_auto": auto}


@app.get("/missions")
def get_missions(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Série de connexion, 3 missions du jour et bonus, avec leur avancement."""
    return missions.state_out(db, user)


@app.post("/missions/claim")
def claim_mission_reward(payload: missions.ClaimRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Récupère la récompense de la série (kind=streak), d'une mission (kind=mission + mission_id) ou le bonus du jour (kind=bonus)."""
    try:
        gained = missions.claim(db, user, payload.kind, payload.mission_id)
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    return {**gained, "state": missions.state_out(db, user)}


@app.post("/pack/open")
def open_pack(
    payload: schemas.OpenPackRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    pack_type = payload.pack_type or ("classique" if payload.use_shop_token else "free")
    try:
        if pack_type == "joueur":                       # pack joueur du shop (player_packs) : une carte d'un joueur garantie
            result = player_packs.open_for_user(db, user, payload.player_pack_id)
        elif pack_type == "edition":                    # pack d'édition limitée gagné dans le Pass Premium (edition_packs)
            result = edition_packs.open_for_user(db, user, payload.edition_pack_id or payload.player_pack_id)
        else:
            result = game_logic.open_pack_for_user(db, user, pack_type=pack_type)
    except ValueError as e:
        if str(e) == "tier_unavailable":
            raise HTTPException(status_code=400, detail="Ce pack n'est pas encore disponible : aucune carte de cette rareté n'existe cette saison")
        if str(e) == "edition_empty":
            raise HTTPException(status_code=400, detail="Cette édition n'a plus aucune carte : ton pack d'édition est remplacé par un pack rare (dans ta réserve)")
        if str(e) == "art_empty":
            raise HTTPException(status_code=400, detail="Aucune carte Art n'est disponible : ton pack Art est remplacé par un pack ultra (dans ta réserve)")
        if str(e) == "unknown_pack":
            raise HTTPException(status_code=400, detail="Type de pack inconnu")
        raise HTTPException(status_code=400, detail="Aucun pack disponible pour le moment")

    missions.safe_record(db, user, "open_packs")
    missions.safe_record(db, user, "new_card", sum(1 for flag in result["new_flags"] if flag))
    secret_achievements.on_pack(db, user, pack_type, result["cards_won"])        # succès secrets : légendaire en pack classique, 2 légendaires, packs sans épique
    legendary = [c for c in result["cards_won"] if c.tier == Tier.legendaire]
    if legendary:
        chat.post_event(db, "👑 %s a ouvert une légendaire : %s !" % (user.pseudo, legendary[0].player.name), user)        # annonce dans le chat
    return {
        "credits_won": result["credits_won"],
        "cards_won": [{**card_out(c), "is_new": flag} for c, flag in zip(result["cards_won"], result["new_flags"])],
        "crafted": result["crafted"],
        "source": result["source"],
        "pack_type": result["pack_type"],
    }


# ---------------------------------------------------------- Collection ----

@app.get("/collection")
def get_collection(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db), x_admin_key: Optional[str] = Header(default=None)):
    reveal = is_admin_key(x_admin_key, request)          # seul l'admin voit le détail des cartes pas encore débloquées
    all_cards = db.query(Card).all()
    owned_rows = {o.card_id: o.quantity for o in db.query(OwnedCard).filter_by(user_id=user.id).all()}
    lv = card_levels.levels_for(db, user.id)               # copies évoluées : +niveau sur la note
    fm = fatigue.forms_for(db, user.id)                    # forme en 1v1 (100 % si la personne est reposée), au dixième près
    rec = fatigue.recovery_for(db, user.id)                # minutes avant de retrouver 100 % (la forme remonte de 1 % par heure)
    qty_by_player = {}                      # joueur -> quantités possédées en commune / rare (pour la jauge de fusion)
    for c in all_cards:
        if c.tier in (Tier.commune, Tier.rare):
            qty_by_player.setdefault(c.player_id, {})[c.tier.value] = owned_rows.get(c.id, 0)
    out = []
    upcoming = {k for k in game_logic.EDITION_TIERS if game_logic.edition_status(db, k) == "upcoming"}
    community_on = game_logic.community_allowed(db, user)
    art_on = art_cards.allowed(db, user)                 # cartes Art en essai : visibles seulement avec accès
    for c in all_cards:
        if c.tier.value in upcoming and not owned_rows.get(c.id, 0):
            continue                                   # édition pas encore commencée : ses cartes restent une surprise
        if c.tier == Tier.saison and not owned_rows.get(c.id, 0) and not reveal:
            continue                                   # un trophée de saison n'est visible que de ceux qui l'ont gagné
        if c.tier == Tier.numerotee and not owned_rows.get(c.id, 0):
            continue                                   # exemplaire numéroté : seulement ceux qu'on possède (jamais de case « ? »)
        if c.tier == Tier.communaute and not owned_rows.get(c.id, 0) and not reveal and not community_on:
            continue                                   # carte de la communauté en essai : cachée à ceux qui n'y ont pas accès
        if c.tier == Tier.art and not owned_rows.get(c.id, 0) and not reveal and not art_on:
            continue                                   # carte Art en essai : cachée à ceux qui n'y ont pas accès
        qty = owned_rows.get(c.id, 0)
        row = {**(with_level(card_out(c), lv.get(c.id, 0) if qty > 0 else 0) if (qty > 0 or reveal) else locked_out(c)), "quantity": qty}
        if qty > 0:
            row["form"] = round(fm.get(c.id, 1.0) * 100, 1)
            if c.id in rec:
                row["form_full_in"] = rec[c.id]
        if c.tier == Tier.secrete:
            q = qty_by_player.get(c.player_id, {})
            points = game_logic.fusion_points(q.get("commune", 0), q.get("rare", 0))
            row["fusion"] = {"points": points, "needed": game_logic.SECRET_FUSION_COST,
                             "ready": points >= game_logic.SECRET_FUSION_COST and row["quantity"] == 0}
        out.append(row)
    return out


@app.post("/collection/unlock-secret")
def unlock_secret(payload: schemas.UnlockSecretRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Débloque une carte secrète en fusionnant des doublons (200 points : commune = 1, rare = 5)."""
    try:
        result = game_logic.unlock_secret(db, user, payload.card_id)
    except ValueError as e:
        messages = {"not_secret": "Cette carte n'est pas une carte secrète", "already_owned": "Tu as déjà cette carte secrète",
                    "not_enough": "Pas assez de doublons : il faut %d points (commune = 1, rare = 5)" % game_logic.SECRET_FUSION_COST}
        raise HTTPException(status_code=400, detail=messages.get(str(e), "Fusion impossible"))
    secret = db.get(Card, payload.card_id)
    if secret is not None:
        chat.post_event(db, "🔮 %s a débloqué la carte secrète de %s !" % (user.pseudo, secret.player.name), user)
    return {"status": "ok", **result}


@app.post("/collection/sell-duplicate")
def sell_duplicate(
    payload: schemas.SellDuplicateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    owned = db.query(OwnedCard).filter_by(user_id=user.id, card_id=payload.card_id).first()
    sold = max(0, owned.quantity - 1) if (owned and payload.all) else 1          # « tous les doublons de cette carte » : on garde 1 exemplaire
    try:
        credits_gained = game_logic.sell_duplicate(db, user, payload.card_id, None if payload.all else 1)
    except ValueError:
        raise HTTPException(status_code=400, detail="Pas de doublon à vendre pour cette carte")
    missions.safe_record(db, user, "sell_dupes", sold)              # (missions et succès « Recycleur » : chaque doublon compte)
    return {"credits_gained": credits_gained, "credits_total": user.credits, "sold": sold}


@app.get("/players/{player_name:path}/detail")      # « :path » : le nom d'un exemplaire numéroté contient « / » (« n° 12/22 »)
def player_detail(player_name: str, tier: str = "commune", db: Session = Depends(get_db)):
    """Fiche d'un joueur. `tier` = rareté de la carte sur laquelle on a cliqué
    (détermine l'unique note affichée)."""
    player = db.query(Player).filter_by(name=player_name).first()
    if not player:
        raise HTTPException(status_code=404, detail="Joueur introuvable")
    try:
        card = db.query(Card).filter_by(player_id=player.id, tier=Tier(tier)).first()
    except ValueError:
        card = None
    moment = None
    if game_logic.card_kind(player) == "moment":          # carte gold : l'action, le joueur, le match
        mm = db.query(MatchMoment).filter_by(moment_player_id=player.id).first()
        if mm:
            m = db.get(Match, mm.match_id)
            moment = {"player": mm.real_player_name, "action": mm.action,
                      "opponent": m.opponent if m else None, "date": m.date.date().isoformat() if m else None}
    return {
        "name": player.name,
        "moment": moment,
        "edition": game_logic.edition_info(db, tier) if tier in game_logic.EDITION_TIERS else None,
        "poste": player.poste,
        "photo_url": game_logic.photo_for(player, tier),
        "matches_joues": player.matches_joues,
        "buts": player.buts,
        "passes_decisives": player.passes_decisives,
        "cartons_jaunes": player.cartons_jaunes,
        "cartons_rouges": player.cartons_rouges,
        "homme_du_match_count": player.homme_du_match_count,
        "tier": tier,
        "display_note": game_logic.get_display_note(player, tier, card),
        "surnom": player.surnom,
        "numero": player.numero,
        "proposed_by": player.proposed_by,       # carte de la communauté : pseudo de son auteur
        "image_desc": communaute.image_desc_for(db, card),      # carte de la communauté : l'image demandée par son auteur, telle qu'il l'a écrite
    }


@app.get("/matches")
def list_matches(db: Session = Depends(get_db)):
    matches = db.query(Match).order_by(Match.date.desc(), Match.created_at.desc()).all()
    players = {p.id: p for p in db.query(Player).all()} if any(m.compo_json for m in matches) else {}
    return [
        {
            "id": m.id,
            "date": m.date.date().isoformat(),
            "opponent": m.opponent,
            "stade": m.stade,
            "moments": [{"player": mm.real_player_name, "action": mm.action} for mm in m.moments],
            "score_us": m.score_us,
            "score_them": m.score_them,
            "homme_du_match": m.motm_player.name if m.motm_player else None,
            "buteurs": [{"player_name": g.player.name, "count": g.count} for g in m.goals],
            "passeurs": [{"player_name": a.player.name, "count": a.count} for a in m.assists],
            "lineup": match_lineups.match_public(db, m, players),      # compo avec les badges (None sans compo)
        }
        for m in matches
    ]


@app.get("/matches/upcoming")
def list_upcoming_matches(db: Session = Depends(get_db)):
    rows = db.query(UpcomingMatch).order_by(UpcomingMatch.date.asc()).all()
    players = {p.id: p for p in db.query(Player).all()} if any(u.lineup_json for u in rows) else {}
    return [{
        "id": u.id, "date": u.date.date().isoformat(),
        "time": u.date.strftime("%H:%M") if (u.date.hour or u.date.minute) else None,
        "opponent": u.opponent, "location": u.location,
        "lineup": match_lineups.public(db, u, players),          # compo publiée (None sinon)
        "presents": match_lineups.presents(db, u, players),                    # joueurs du jeu de la compo (pré-remplissage de l'admin)
    } for u in rows]


@app.get("/game/editions")
def game_editions(db: Session = Depends(get_db)):
    """Les éditions limitées : dates, état (à venir / en cours / terminée) et nombre de cartes."""
    return [game_logic.edition_info(db, k) for k in game_logic.EDITIONS if game_logic.edition_configured(db, k)]


@app.get("/game/rules")
def game_rules(db: Session = Depends(get_db)):
    """Chances de tirage des packs (calculées en direct), valeurs de revente, règle de fusion : alimente les pages d'aide."""
    return game_logic.pack_odds(db)


# ------------------------------------------------------- Notifications ----

_last_test = {}


@app.get("/push/config")
def push_config(db: Session = Depends(get_db)):
    """Ce dont le site a besoin pour proposer les notifications (clé publique du serveur)."""
    if not push.AVAILABLE:
        return {"available": False, "public_key": None}
    return {"available": True, "public_key": push.public_key(db), "quiet_start": push.QUIET_START,
            "quiet_end": push.QUIET_END, "max_per_day": push.MAX_PER_DAY}


@app.get("/push/status")
def push_status(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return {"devices": push.device_count(db, user.id), "prefs": push.prefs_dict(db, user.id)}


@app.post("/push/subscribe")
def push_subscribe(payload: schemas.PushSubscribeRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if not push.AVAILABLE:
        raise HTTPException(status_code=503, detail="Les notifications ne sont pas disponibles sur le serveur")
    if not push.endpoint_allowed(payload.endpoint):
        raise HTTPException(status_code=400, detail="Adresse de notification non reconnue")
    sub = db.query(PushSubscription).filter_by(endpoint=payload.endpoint).first()
    if sub is None:
        if push.device_count(db, user.id) >= push.MAX_DEVICES:
            raise HTTPException(status_code=400, detail="Tu as déjà %d appareils : désactive-en un avant d'en ajouter" % push.MAX_DEVICES)
        sub = PushSubscription(user_id=user.id, endpoint=payload.endpoint, p256dh=payload.keys.p256dh, auth=payload.keys.auth)
        db.add(sub)
    else:                                    # même appareil, mis à jour (ou autre compte sur le même appareil)
        sub.user_id, sub.p256dh, sub.auth, sub.failures = user.id, payload.keys.p256dh, payload.keys.auth, 0
    db.flush()
    reward = comeback.push_reward(db, user)          # premier abonnement du compte : un pack rare, une seule fois
    db.commit()
    return {"status": "ok", "devices": push.device_count(db, user.id), "reward": reward}


@app.post("/push/unsubscribe")
def push_unsubscribe(payload: schemas.PushUnsubscribeRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    db.query(PushSubscription).filter_by(endpoint=payload.endpoint, user_id=user.id).delete()
    db.commit()
    return {"status": "ok", "devices": push.device_count(db, user.id)}


@app.post("/push/prefs")
def push_prefs(payload: schemas.PushPrefsRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    row = db.get(NotifPref, user.id)
    if row is None:
        row = NotifPref(user_id=user.id, packs=True, cards=True, duels=True, market=True)
        db.add(row)
    for key in push.KINDS:
        value = getattr(payload, key)
        if value is not None:
            setattr(row, key, value)
    db.commit()
    return {"prefs": push.prefs_dict(db, user.id)}


@app.post("/push/test")
def push_test(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Envoie tout de suite une notification de test aux appareils du joueur (1 toutes les 20 secondes)."""
    if not push.AVAILABLE:
        raise HTTPException(status_code=503, detail="Les notifications ne sont pas disponibles sur le serveur")
    now = datetime.utcnow()
    if now - _last_test.get(user.id, datetime.min) < timedelta(seconds=20):
        raise HTTPException(status_code=429, detail="Patiente quelques secondes avant un nouveau test")
    if push.device_count(db, user.id) == 0:
        raise HTTPException(status_code=400, detail="Aucun appareil n'est abonné sur ce compte")
    _last_test[user.id] = now
    return push.deliver(db, user.id, {"title": "Notifications activées ✅", "tag": "test", "url": "/",
                                      "body": "Tu seras prévenu des packs prêts, des nouvelles cartes, des défis et des ventes.",
                                      "icon": "/icons/icon-192.png", "badge": "/icons/badge-96.png"})


@app.get("/players/stats")
def players_stats(db: Session = Depends(get_db)):
    """Statistiques RÉELLES de saison des joueurs (hors supporters), classées par buts."""
    players = [p for p in db.query(Player).all() if game_logic.card_kind(p) == "joueur"]
    players.sort(key=lambda p: (-p.buts, -p.passes_decisives, -p.homme_du_match_count, -p.matches_joues, p.name))
    return [{
        "name": p.name, "poste": p.poste, "matches_joues": p.matches_joues, "buts": p.buts,
        "passes_decisives": p.passes_decisives, "homme_du_match_count": p.homme_du_match_count,
        "cartons_jaunes": p.cartons_jaunes or 0, "cartons_rouges": p.cartons_rouges or 0,
    } for p in players]


@app.get("/users/{pseudo}/collection")
def get_user_collection(pseudo: str, request: Request, db: Session = Depends(get_db), x_admin_key: Optional[str] = Header(default=None)):
    """Collection PUBLIQUE d'un autre joueur (lecture seule), pour le classement. Les cartes qu'il n'a pas encore sont
    cachées (rareté seulement, pas de nom) : cette adresse est ouverte à tous, elle ne doit rien révéler."""
    user = db.query(User).filter_by(pseudo=pseudo).first()
    if not user:
        raise HTTPException(status_code=404, detail="Utilisateur introuvable")
    reveal = is_admin_key(x_admin_key, request)
    all_cards = db.query(Card).all()
    owned_rows = {o.card_id: o.quantity for o in db.query(OwnedCard).filter_by(user_id=user.id).all()}
    lv = card_levels.levels_for(db, user.id)               # ses copies évoluées
    upcoming = {k for k in game_logic.EDITION_TIERS if game_logic.edition_status(db, k) == "upcoming"}
    community_on = game_logic.community_allowed(db)
    art_on = art_cards.allowed(db)
    out = []
    for c in all_cards:
        qty = owned_rows.get(c.id, 0)
        if c.tier.value in upcoming and not qty and not reveal:
            continue                                   # une édition pas encore commencée reste une surprise pour tout le monde
        if c.tier == Tier.saison and not qty and not reveal:
            continue                                   # un trophée de saison n'est visible que de ceux qui l'ont gagné
        if c.tier == Tier.numerotee and not qty:
            continue                                   # exemplaire numéroté : seulement ceux qu'il possède
        if c.tier == Tier.communaute and not qty and not reveal and not community_on:
            continue                                   # carte de la communauté en essai : pas de case « ? » chez les autres
        if c.tier == Tier.art and not qty and not reveal and not art_on:
            continue                                   # carte Art en essai : pas de case « ? » chez les autres
        out.append({**(with_level(card_out(c), lv.get(c.id, 0) if qty > 0 else 0) if (qty > 0 or reveal) else locked_out(c)), "quantity": qty})
    return out


# -------------------------------------------------------------- Marché ----

@app.get("/market/listings")
def list_listings(db: Session = Depends(get_db)):
    listings = db.query(Listing).order_by(Listing.created_at.desc()).all()
    lvls = {r.listing_id: r.level for r in db.query(card_levels.ListingLevel).all()}
    return [
        {
            "id": l.id,
            "seller_pseudo": l.seller.pseudo,
            "card": with_level(card_out(l.card), lvls.get(l.id, 0)),
            "price": l.price,
            "level": lvls.get(l.id, 0),                # niveau de la carte vendue (gardé par l'acheteur s'il n'a pas déjà mieux)
        }
        for l in listings
    ]


@app.post("/market/list")
def create_listing(
    payload: schemas.CreateListingRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    owned = db.query(OwnedCard).filter_by(user_id=user.id, card_id=payload.card_id).first()
    if not owned or owned.quantity < 1:
        raise HTTPException(status_code=400, detail="Tu ne possèdes pas cette carte")
    if owned.card.tier == Tier.saison:
        raise HTTPException(status_code=400, detail="Un trophée de saison ne se vend pas : c'est un souvenir")
    level = card_levels.copy_leaving(db, user.id, payload.card_id, owned.quantity, payload.evolved)     # la copie évoluée part-elle ?
    owned.quantity -= 1  # la carte est réservée tant que l'annonce est ouverte
    listing = Listing(seller_id=user.id, card_id=payload.card_id, price=payload.price)
    db.add(listing)
    db.flush()
    if level:
        db.add(card_levels.ListingLevel(listing_id=listing.id, level=level))
    db.commit()
    missions.safe_record(db, user, "market_list")
    return {"id": listing.id}


@app.post("/market/buy/{listing_id}")
def buy_listing(listing_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    listing = db.query(Listing).filter_by(id=listing_id).first()
    if not listing:
        raise HTTPException(status_code=404, detail="Cette offre n'existe plus")
    if listing.seller_id == user.id:
        raise HTTPException(status_code=400, detail="Tu ne peux pas acheter ta propre offre")
    if user.credits < listing.price:
        raise HTTPException(status_code=400, detail="Pas assez de crédits")

    seller = listing.seller
    credit_log.add(user, -listing.price, "Achat au marché", credit_log.card_name(listing.card))
    credit_log.add(seller, listing.price, "Vente au marché", credit_log.card_name(listing.card))
    buyer_owned = game_logic.get_or_create_owned(db, user, listing.card)
    buyer_owned.quantity += 1
    lrow = db.get(card_levels.ListingLevel, listing.id); level = lrow.level if lrow else 0
    kept = card_levels.copy_arriving(db, user.id, listing.card_id, level)       # le niveau suit la carte (l'acheteur garde son meilleur niveau)
    if lrow is not None:
        db.delete(lrow)
    sold_card, sold_price, seller_id = listing.card, listing.price, listing.seller_id
    db.delete(listing)
    db.commit()
    offers.record_trade(db, "annonce", seller, user, sold_card, sold_price, level)       # historique des échanges du marché
    push.safe(db, push.notify_listing_sold, seller_id, user.pseudo, sold_card, sold_price)     # prévient le vendeur
    missions.safe_record(db, user, "market_buy")
    return {"status": "ok", "level": level, "level_kept": bool(level) and kept}


@app.delete("/market/listings/{listing_id}")
def cancel_listing(listing_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    listing = db.query(Listing).filter_by(id=listing_id).first()
    if not listing or listing.seller_id != user.id:
        raise HTTPException(status_code=404, detail="Offre introuvable")
    owned = game_logic.get_or_create_owned(db, user, listing.card)
    owned.quantity += 1
    lrow = db.get(card_levels.ListingLevel, listing.id)
    if lrow is not None:                                     # l'annonce annulée rend la carte ET son niveau
        card_levels.copy_arriving(db, user.id, listing.card_id, lrow.level)
        db.delete(lrow)
    db.delete(listing)
    db.commit()
    return {"status": "ok"}


# ---------------------------------------------------- Matchs 1v1 (5 joueurs) -----

def duel_call(fn, *args, **kwargs):
    """Exécute une fonction du moteur de duel en transformant ses erreurs en réponses HTTP."""
    try:
        return fn(*args, **kwargs)
    except duel_engine.DuelError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message)


@app.get("/duel/config")
def duel_config():
    return duel_engine.get_config()


@app.get("/duel/board")
def duel_board(db: Session = Depends(get_db)):
    return duel_engine.duel_board(db)


@app.get("/duel/history")
def duel_history(limit: int = 15, db: Session = Depends(get_db)):
    return duel_engine.duel_history(db, max(1, min(limit, 50)))


@app.get("/duel/history/{duel_id}")
def duel_recap(duel_id: str, db: Session = Depends(get_db)):
    return duel_call(duel_engine.duel_recap, db, duel_id)


@app.get("/duel/card-stats")
def duel_card_stats(limit: int = 5, scope: str = "all", db: Session = Depends(get_db)):
    """Les cartes les plus utilisées / les plus décisives (buts, passes) dans les matchs 1v1.
    scope=all (défaut) : depuis le début, par carte. scope=week : la semaine en cours (remise à zéro chaque
    vendredi 17h), comptée comme les cartes spéciales : « la plus utilisée » par groupe de rareté (most_used_groups),
    buts et passes par joueur."""
    limit = max(1, min(limit, 10))
    if scope == "week":
        board = weekly.week_board(db, datetime.utcnow(), limit)
        rank = {t: i for i, t in enumerate(game_logic.TIER_ORDER)}

        def week_cards(entries):
            out = []
            for name, tier, n in entries:
                card = None
                try:
                    card = db.query(Card).join(Player).filter(Player.name == name, Card.tier == Tier(tier)).first()
                except ValueError:
                    pass
                if card is None:      # la carte utilisée n'existe plus : on affiche une autre carte du même joueur
                    player = db.query(Player).filter_by(name=name).first()
                    others = sorted(player.cards, key=lambda c: rank.get(c.tier.value, 99)) if player else []
                    card = others[0] if others else None
                if card:
                    out.append({"card": card_out(card), "count": n})
            return out

        return {"scope": "week", "since": board["since"].isoformat(), "resets_at": board["resets_at"].isoformat(),
                "most_used_groups": [{"group": g["group"], "label": g["label"], "cards": week_cards(g["entries"])} for g in board["most_used_groups"]],
                "top_scorers": week_cards(board["top_scorers"]),
                "top_assisters": week_cards(board["top_assisters"]),
                "forecast": board["forecast"]}             # si la semaine finissait maintenant : +1 et créations par catégorie
    used, goals, assists = duel_engine.duel_card_stats(db)

    def top(counter):
        out = []
        for (name, tier), n in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0][0], kv[0][1])):
            try:
                card = db.query(Card).join(Player).filter(Player.name == name, Card.tier == Tier(tier)).first()
            except ValueError:
                card = None
            if card:   # une carte supprimée depuis (ex. épique retirée) n'apparaît plus
                out.append({"card": card_out(card), "count": n})
            if len(out) >= limit:
                break
        return out

    return {"scope": "all", "most_used": top(used), "top_scorers": top(goals), "top_assisters": top(assists)}


@app.get("/duel/proposals")
def duel_proposals(db: Session = Depends(get_db), viewer: Optional[User] = Depends(optional_user)):
    rows = challenges.filter_proposals(db, duel_engine.list_proposals(db), viewer)
    # la formation d'un défi est secrète comme sa tactique (elles vont ensemble : synergie) : seul son créateur la voit avant le match
    return [r if viewer is not None and r.get("creator") == viewer.pseudo else {k: v for k, v in r.items() if k != "formation"} for r in rows]


@app.post("/duel/proposals")
def create_duel_proposal(payload: challenges.TargetedCreateRequest, user: User = Depends(get_current_user),
                         db: Session = Depends(get_db)):
    target = challenges.resolve_target(db, user, payload.target)          # défi adressé à un joueur précis (facultatif)
    challenges.check_no_trophy(db, payload.slots)                          # un trophée de saison ne joue pas
    slots = [{"card_id": s.card_id, "slot_category": s.slot_category} for s in payload.slots]
    proposal = duel_call(duel_engine.create_proposal, db, user, payload.formation, payload.tactic, payload.stake,
                         slots, payload.captain_card_id, payload.fan_card_id, payload.equipment_card_ids, payload.mascot_card_id, payload.referee_bid)
    if target is not None:
        challenges.attach(db, proposal, target)
        push.safe(db, challenges.notify, user, target, payload.stake)
    missions.safe_record(db, user, "propose_duel")
    return {"id": proposal.id, "credits": user.credits, "target": target.pseudo if target else None}


@app.delete("/duel/proposals/{proposal_id}")
def cancel_duel_proposal(proposal_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    proposal = db.query(MatchProposal).filter_by(id=proposal_id).first()
    if not proposal or proposal.creator_id != user.id:
        raise HTTPException(status_code=404, detail="Défi introuvable")
    duel_engine.cancel_proposal(db, proposal)
    db.commit()
    return {"status": "ok", "credits": user.credits}


@app.post("/duel/proposals/{proposal_id}/play")
def play_duel_proposal(proposal_id: str, payload: schemas.TeamPayload, user: User = Depends(get_current_user),
                       db: Session = Depends(get_db)):
    challenges.check_can_play(db, user, proposal_id)          # un défi privé ne se joue que par le joueur défié
    challenges.check_no_trophy(db, payload.slots)             # un trophée de saison ne joue pas
    slots = [{"card_id": s.card_id, "slot_category": s.slot_category} for s in payload.slots]
    result = duel_call(duel_engine.play_proposal, db, user, proposal_id, payload.formation, payload.tactic, slots,
                       payload.captain_card_id, payload.fan_card_id, payload.equipment_card_ids, payload.mascot_card_id, payload.referee_bid)
    push.safe(db, push.notify_duel_played, result)          # prévient le créateur du défi (jamais bloquant)
    missions.safe_record(db, user, "play_duel")             # missions : le joueur qui joue, et le créateur dont le défi vient d'être joué
    creator = db.query(User).filter_by(pseudo=result["defender"]).first()
    if creator is not None:
        missions.safe_record(db, creator, "play_duel")
    if result["result"] == "victoire":
        missions.safe_record(db, user, "win_duel")
    elif result["result"] == "défaite" and creator is not None:
        missions.safe_record(db, creator, "win_duel")
    return result


# --------------------------------------------------------------- Shop -----

def _shop_daily(db, user, pack_type):
    """La limite du jour d'un pack du shop (pack match : 3 par jour), ou None s'il n'en a pas."""
    cap = game_logic.SHOP_DAILY_MAX.get(pack_type)
    if cap is None:
        return None
    bought = missions.daily_count(db, user, "shop_" + pack_type) if user is not None else 0
    return {"daily_max": cap, "bought_today": bought, "left_today": max(0, cap - bought)}


@app.get("/shop/items")
def shop_items(db: Session = Depends(get_db), user: Optional[User] = Depends(optional_user)):
    counts = game_logic.tier_card_counts(db)
    return [
        {
            **(_shop_daily(db, user, key) or {}),
            "item": "pack_" + key,
            "pack_type": key,
            "label": spec["label"],
            "price": events.shop_price(db, spec["price"]),        # (réduit pendant un événement de promotion)
            "base_price": spec["price"],
            "discount": events.discount_percent(db),
            "description": spec["description"],
            "available": game_logic.pack_available(counts, key),
        }
        for key, spec in game_logic.PACK_TYPES.items()
        if spec["price"] is not None
    ]


@app.post("/shop/buy")
def shop_buy(payload: schemas.BuyShopItemRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    pack_type = payload.item[len("pack_"):] if payload.item.startswith("pack_") else None
    spec = game_logic.PACK_TYPES.get(pack_type)
    if not spec or spec["price"] is None:
        raise HTTPException(status_code=404, detail="Article inconnu")
    if not game_logic.pack_available(game_logic.tier_card_counts(db), pack_type):
        raise HTTPException(status_code=400, detail="Ce pack n'est pas encore disponible cette saison")
    qty = int(payload.quantity)
    if qty < 1 or qty > game_logic.SHOP_MAX_QTY:
        raise HTTPException(status_code=400, detail="Tu peux acheter de 1 à %d packs d'un coup" % game_logic.SHOP_MAX_QTY)
    unit = events.shop_price(db, spec["price"])
    price = unit * qty                                       # tout ou rien : le même prix unitaire (promotion comprise) pour chaque pack
    daily = _shop_daily(db, user, pack_type)
    if daily is not None and daily["left_today"] <= 0:
        raise HTTPException(status_code=400, detail="Tu as déjà acheté tes %d %s aujourd'hui, reviens demain" % (daily["daily_max"], spec["label"].replace("Pack ", "packs ")))
    if daily is not None and qty > daily["left_today"]:
        raise HTTPException(status_code=400, detail="Tu ne peux plus en acheter que %d aujourd'hui (%d par jour)" % (daily["left_today"], daily["daily_max"]))
    if user.credits < price:
        raise HTTPException(status_code=400, detail="Pas assez de crédits" + (" (il en faut %d)" % price if qty > 1 else ""))
    label = spec.get("label") or ("pack " + pack_type)
    credit_log.add(user, -price, "Shop", label + (" ×%d" % qty if qty > 1 else ""))
    if daily is not None:
        missions.daily_add(db, user, "shop_" + pack_type, qty)
    field = spec["token_field"]
    setattr(user.pack_state, field, getattr(user.pack_state, field) + qty)
    db.commit()
    return {
        "credits_total": user.credits,
        "pack_type": pack_type,
        "quantity": qty, "paid": price,
        "pack_tokens": pack_tokens_out(user),
        "shop_pack_tokens": user.pack_state.shop_pack_tokens,
    }


# --------------------------------------------------------- Classement -----

@app.get("/users/{pseudo}/versus")
def user_versus(pseudo: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Face-à-face, depuis toujours, entre toi et un autre joueur : tous vos matchs 1v1 (le tournoi ne compte pas)."""
    from .models import Duel
    other = db.query(User).filter_by(pseudo=pseudo).first()
    if not other:
        raise HTTPException(status_code=404, detail="Utilisateur introuvable")
    if other.id == user.id:
        raise HTTPException(status_code=400, detail="C'est ton propre profil")
    rows = db.query(Duel).filter(or_((Duel.challenger_id == user.id) & (Duel.defender_id == other.id), (Duel.challenger_id == other.id) & (Duel.defender_id == user.id))).order_by(Duel.created_at.desc()).all()
    games = []
    for d in rows:
        mine, theirs = (d.score_challenger, d.score_defender) if d.challenger_id == user.id else (d.score_defender, d.score_challenger)
        games.append({"date": d.created_at.isoformat(), "mine": mine, "theirs": theirs, "result": "victoire" if mine > theirs else ("défaite" if mine < theirs else "nul")})
    wins, losses, draws = (sum(1 for g in games if g["result"] == r) for r in ("victoire", "défaite", "nul"))
    best = max((g for g in games if g["result"] == "victoire"), key=lambda g: g["mine"] - g["theirs"], default=None)
    streak = 0
    for g in games:                                          # série en cours (du plus récent au plus ancien)
        if streak and g["result"] != games[0]["result"]:
            break
        streak += 1
    return {"pseudo": other.pseudo, "played": len(games), "wins": wins, "draws": draws, "losses": losses, "goals_for": sum(g["mine"] for g in games), "goals_against": sum(g["theirs"] for g in games),
            "last": games[0] if games else None, "best_win": best, "streak": {"type": games[0]["result"], "count": streak} if games else None, "recent": games[:5]}


@app.get("/users/{pseudo}/profile")
def user_profile(pseudo: str, db: Session = Depends(get_db), authorization: str | None = Header(default=None)):
    """Profil PUBLIC d'un joueur : collection en %, matchs 1v1, succès, vitrine. Ni crédits, ni nom de carte qu'il n'a pas.
    Pour un joueur connecté : les tendances de tactiques et de formations (pourcentages sur les 20 derniers matchs, tactic_trends)."""
    user = db.query(User).filter_by(pseudo=pseudo).first()
    if not user:
        raise HTTPException(status_code=404, detail="Utilisateur introuvable")
    rows = leaderboard(db)
    rank = next((i + 1 for i, r in enumerate(rows) if r["pseudo"] == user.pseudo), None)       # (aucun rang pour un compte de test)
    out = profiles.profile_out(db, user, rank=rank)
    cards, auto = profiles.showcase_cards(db, user)
    out["showcase"], out["showcase_auto"] = [card_out(c) for c in cards], auto
    out["podiums"] = seasons.podium_counts(db, user.id)
    out["avatar"] = avatars.user_stamp(db, user.id)
    out["title"], out["frame"] = cosmetics.user_display(db, user.id)
    out.update(battlepass.user_display(db, user.id))      # bannière, badge, couleur de pseudo, étoiles de prestige
    out["players_ranked"] = len(rows)
    dv = divisions.division_of(user.elo or 1000)
    out["division"] = {k: dv[k] for k in ("id", "name", "icon")}                        # division de saison 1v1 (d'après l'Elo, public comme lui)
    out["division_history"] = divisions.history(db, user.id)                             # meilleure division de chaque saison passée
    lb_row = next((r for r in rows if r["pseudo"] == user.pseudo), None)                          # (déjà calculée par le classement : on ne la recalcule pas)
    out["game_completion_pct"] = lb_row["game_completion_pct"] if lb_row and "game_completion_pct" in lb_row else card_levels.game_completion(db, [user.id]).get(user.id, 0.0)      # cartes ET niveaux (100 % = tout, évolué au max)
    viewer = None
    if authorization:
        try:
            viewer = get_current_user(authorization, db)
        except HTTPException:
            viewer = None
    out["tactic_trends"] = tactic_trends.trends(db, user.id) if viewer else None      # (visible par les joueurs connectés seulement)
    return out


@app.get("/leaderboard")
def leaderboard(db: Session = Depends(get_db)):
    total_cards = db.query(Card).filter(Card.tier.notin_(game_logic.hidden_collection_tiers(db))).count()      # 100 % = TOUTES les cartes du jeu, sans exception (éditions limitées et secrètes comprises) ; sauf les cartes « Saison » (podium)
    reserved = dict(duel_engine.reserved_credits(db))   # crédits séquestrés dans les défis ouverts : comptés dans le total public (le montant d'une enveloppe reste secret)
    for uid, amount in offers.reserved_credits(db).items():        # … et ceux mis de côté dans les offres d'achat
        reserved[uid] = reserved.get(uid, 0) + amount
    users = db.query(User).filter_by(is_test=False).all()
    achieved = dict(db.query(profiles.UserBadge.user_id, func.count()).group_by(profiles.UserBadge.user_id).all())      # niveaux de succès validés, par joueur
    total_levels = profiles.total_levels()
    avatar_stamps = avatars.stamps(db)                 # version de la photo de profil de chacun (le site l'affiche à côté du pseudo)
    cos = cosmetics.display_map(db)                    # titre et cadre choisis par chacun
    pdisp = battlepass.display_map(db)                 # badge, couleur de pseudo, bannière et étoiles du Pass
    game_pct = card_levels.game_completion(db, [u.id for u in users])      # complétion du jeu (cartes + niveaux), affichée à côté de la collection
    art_have, art_total = ({}, 0)                       # colonne « Puzzle Art » (11/12/2026) : seulement une fois les cartes Art ouvertes à tous
    try:
        if art_cards.allowed(db):
            art_have, art_total = art_cards.owned_counts(db, [u.id for u in users])
    except Exception:
        pass
    rows = []
    for u in users:
        owned_count = (
            db.query(OwnedCard).join(Card, Card.id == OwnedCard.card_id)
            .filter(OwnedCard.user_id == u.id, OwnedCard.quantity > 0, Card.tier.notin_(game_logic.hidden_collection_tiers(db)))
            .count()
        )
        completion = round(100 * owned_count / total_cards, 1) if total_cards else 0.0
        rows.append({"pseudo": u.pseudo, "completion_pct": completion, "game_completion_pct": game_pct.get(u.id, 0.0), "achievements": achieved.get(u.id, 0), "achievements_total": total_levels, "avatar": avatar_stamps.get(u.id), "title": cos.get(u.id, (None, None))[0], "frame": cos.get(u.id, (None, None))[1], "badge": pdisp.get(u.id, {}).get("badge"), "name_color": pdisp.get(u.id, {}).get("name_color"), "banner": pdisp.get(u.id, {}).get("banner"), "stars": pdisp.get(u.id, {}).get("stars", 0),
                     "credits": u.credits + reserved.get(u.id, 0), "art_owned": art_have.get(u.id, 0) if art_total else None, "art_total": art_total or None})
    rows.sort(key=lambda r: (-r["completion_pct"], -r["achievements"], -r["credits"]))      # à égalité de collection, les succès départagent (puis les crédits)
    return rows


# ---------------------------------------------------------------- Admin ---
# Toutes ces routes exigent l'en-tête  X-Admin-Key: <ta clé secrète>
# (définie dans Railway -> Variables -> ADMIN_KEY). Rien de tout ça n'est
# accessible depuis le site normal, uniquement par toi via /docs ou un appel direct.

def purge_card_rows(db: Session, card_ids: list):
    """Retire toute trace de ces cartes avant de les supprimer : défis 1v1 (annulés et remboursés),
    annonces du marché, exemplaires possédés, et anciennes équipes de l'ancien 1v1."""
    if not card_ids:
        return
    duel_engine.purge_card_references(db, card_ids)
    offers.refund_for_cards(db, card_ids)          # offres d'achat visant ces cartes : annulées et remboursées
    club_auctions.on_cards_deleted(db, card_ids)   # enchères du club sur ces cartes : marquées annulées
    auctions.cancel_for_cards(db, card_ids)        # enchères sur ces cartes : annulées, meilleur enchérisseur remboursé
    db.query(Listing).filter(Listing.card_id.in_(card_ids)).delete(synchronize_session=False)
    db.query(OwnedCard).filter(OwnedCard.card_id.in_(card_ids)).delete(synchronize_session=False)
    card_levels.on_cards_deleted(db, card_ids)          # niveaux de ces cartes
    fatigue.on_cards_deleted(db, card_ids)              # leur forme du jour
    player_packs.on_cards_deleted(db, card_ids)         # packs joueur : offres retirées, packs non ouverts remboursés
    communaute.on_cards_deleted(db, card_ids)           # carte de la communauté : sa proposition disparaît aussi
    card_levels.cleanup_orphans(db)                     # niveaux des annonces et enchères disparues
    db.query(TeamSlot).filter(TeamSlot.card_id.in_(card_ids)).delete(synchronize_session=False)      # ancien 1v1
    db.query(Team).filter(Team.fan_card_id.in_(card_ids)).update({"fan_card_id": None}, synchronize_session=False)


@app.post("/admin/delete-user", dependencies=[Depends(require_admin)])
def admin_delete_user(payload: schemas.AdminDeleteUserRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter_by(pseudo=payload.pseudo).first()
    if not user:
        raise HTTPException(status_code=404, detail="Utilisateur introuvable")
    numbered.on_user_deleted(db, user)          # D'ABORD : ses exemplaires numérotés (ventes et enchères annulées) vont au compte de réserve (ou refus clair)
    db.query(PushSubscription).filter_by(user_id=user.id).delete()
    db.query(NotifPref).filter_by(user_id=user.id).delete()
    db.query(NotifState).filter_by(user_id=user.id).delete()
    db.query(PushOutbox).filter_by(user_id=user.id).delete()
    db.query(missions.UserDaily).filter_by(user_id=user.id).delete()      # sa série et ses missions du jour
    for table in (profiles.UserBadge, profiles.UserCounter, profiles.UserProfile):      # ses succès, ses compteurs et sa vitrine
        db.query(table).filter_by(user_id=user.id).delete()
    db.query(offers.BuyOffer).filter_by(buyer_id=user.id).delete()                       # ses offres d'achat (le compte disparaît avec ses crédits)
    db.query(sessions.UserSession).filter_by(user_id=user.id).delete()                    # ses connexions
    db.query(avatars.UserAvatar).filter_by(user_id=user.id).delete()                      # sa photo de profil
    db.query(cosmetics.UserCosmetics).filter_by(user_id=user.id).delete()                 # son titre et son cadre
    db.query(chat.ChatMessage).filter_by(user_id=user.id).delete()                        # ses messages du chat
    db.query(chat.ChatMute).filter_by(user_id=user.id).delete()
    db.query(swaps.CardSwap).filter((swaps.CardSwap.proposer_id == user.id) | (swaps.CardSwap.target_id == user.id)).delete(synchronize_session=False)      # ses échanges de cartes
    db.query(prono.PronoBet).filter_by(user_id=user.id).delete()                          # ses pronostics
    tournament.on_user_deleted(db, user.id)                                               # ses inscriptions au tournoi
    battlepass.on_user_deleted(db, user.id)
    advent.on_user_deleted(db, user.id)                                                  # ses cases du calendrier de l'avent
    loup.on_user_deleted(db, user.id)                                                    # ses hurlements du Loup
    every_card.on_user_deleted(db, user.id)                                               # retiré de la liste « toutes les cartes »
    auctions.on_user_deleted(db, user.id)                                                 # ses enchères (et ses mises en tête)
    club_auctions.on_user_deleted(db, user.id)                                            # ses gains aux enchères du club (le pseudo reste dans l'historique)
    referral.on_user_deleted(db, user.id)                                                 # son code et ses parrainages
    hidden_coin.on_user_deleted(db, user.id)                                              # la pièce cachée qu'il a trouvée reste prise
    scratch.on_user_deleted(db, user.id)                                                  # ses tickets à gratter
    comeback.on_user_deleted(db, user.id)                                                 # ses bonus de retour
    art_survey.on_user_deleted(db, user.id)                                               # sa réponse au questionnaire des cartes Art
    minigame.on_user_deleted(db, user.id)                                                 # son mini-jeu du jour                                               # sa progression dans le Pass
    club.on_user_deleted(db, user.id)                                                     # ses matchs contre le club
    first_steps.on_user_deleted(db, user.id)                                              # sa récompense des Premiers pas
    shop_cosmetics.on_user_deleted(db, user.id)                                           # ses cosmétiques achetés au shop
    shop_sounds.on_user_deleted(db, user.id)                                              # ses sons achetés au shop
    draft.on_user_deleted(db, user.id)                                                    # ses parties et son classement draft
    motm.on_user_deleted(db, user.id)                                                     # ses bulletins des votes encore ouverts
    card_levels.on_user_deleted(db, user.id)                                              # ses cartes évoluées
    fatigue.on_user_deleted(db, user.id)                                                  # la forme de ses cartes
    player_packs.on_user_deleted(db, user.id)                                             # ses packs joueur pas encore ouverts
    edition_packs.on_user_deleted(db, user.id)
    banque.on_user_deleted(db, user.id)                                                   # banque : sa dette devient une perte partagée, sa part sort du pot
    collection_bonus.on_user_deleted(db, user.id)                                         # ses récompenses secrètes (une Couronne redevient libre)                                            # ses packs d'édition du Pass pas encore ouverts
    tactic_trends.on_user_deleted(db, user.id)                                            # ses tendances de tactiques
    inbox.on_user_deleted(db, user.id)                                                    # ses notifications du site
    communaute.on_user_deleted(db, user.id)                                               # ses voix et ses propositions pas encore sorties
    secret_achievements.on_user_deleted(db, user.id)                                      # ses succès secrets
    divisions.on_user_deleted(db, user.id)                                                # ses divisions de saison
    credit_log.on_user_deleted(db, user.id)                                               # son historique des crédits (après les remboursements ci-dessus)
    art_cards.on_user_deleted(db, user.id)                                                # ses tirages de cartes Art
    db.query(CardUsage).filter_by(user_id=user.id).delete()                               # ses cartes alignées (tournoi, défi du club), comme ses matchs 1v1
    db.query(challenges.DirectChallenge).filter_by(target_id=user.id).delete()           # les défis privés qui lui étaient adressés
    db.query(Listing).filter_by(seller_id=user.id).delete()
    for proposal in db.query(MatchProposal).filter_by(creator_id=user.id).all():
        db.delete(proposal)          # ses défis ouverts (le compte est supprimé, pas de remboursement utile)
    db.flush()
    db.query(Duel).filter(or_(Duel.challenger_id == user.id, Duel.defender_id == user.id)).delete(synchronize_session=False)
    db.query(TeamSlot).filter_by(user_id=user.id).delete()      # ancien 1v1
    db.query(Team).filter_by(user_id=user.id).delete()          # ancien 1v1
    db.delete(user)  # supprime en cascade ses cartes possédées et son pack_state
    db.commit()
    return {"status": "ok", "deleted": payload.pseudo}


def _plain(text: str) -> str:
    """Nom sans accents ni majuscules ni espaces en trop, pour repérer les quasi-doublons (Léo / Leo / léo)."""
    import unicodedata
    return " ".join("".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn").lower().split())


# ------------------------------------------------------ Éditions limitées ----

@app.get("/admin/editions", dependencies=[Depends(require_admin)])
def admin_list_editions(db: Session = Depends(get_db)):
    """Les éditions limitées : dates, état, et la liste des joueurs et fans qui ont une carte dans chacune."""
    out = []
    for key in game_logic.EDITIONS:
        if not game_logic.edition_configured(db, key):
            continue                                       # un emplacement libre pas encore créé n'est pas listé (voir « free_slots » ci-dessous)
        info = game_logic.edition_info(db, key)
        cards = db.query(Card).filter_by(tier=Tier(key)).all()
        info["joueurs"] = sorted(c.player.name for c in cards)
        info["part_des_cartes_classique_pct"] = round(100 * game_logic.EDITION_SHARE["classique"], 1)
        info["part_des_cartes_match_pct"] = round(100 * game_logic.EDITION_SHARE["match"], 1)
        out.append(info)
    return out


@app.get("/admin/edition-slots", dependencies=[Depends(require_admin)])
def admin_edition_slots(db: Session = Depends(get_db)):
    """Les 12 emplacements d'éditions libres : lesquels sont déjà créés, lesquels sont libres."""
    return [{"slot": k, "free": not game_logic.edition_configured(db, k), **{x: v for x, v in game_logic.edition_info(db, k).items() if x in ("label", "icon", "status", "cards")}}
            for k in game_logic.CUSTOM_EDITION_SLOTS]


@app.post("/admin/define-edition", dependencies=[Depends(require_admin)])
def admin_define_edition(payload: schemas_social.DefineEditionRequest, db: Session = Depends(get_db)):
    """Crée une nouvelle édition limitée (ex. Saint-Valentin, Pâques, Été…) dans un emplacement libre : nom, emoji, 2 couleurs, dates.
    Relançable : sur une édition qui n'a encore aucune carte, elle change le nom, l'emoji, les couleurs et les dates.
    Ensuite : « Créer les cartes d'une édition » avec l'emplacement obtenu (ed1…ed6)."""
    import re
    label, icon = " ".join(payload.label.split()), payload.icon.strip()
    if not (1 <= len(label) <= 24):
        raise HTTPException(status_code=400, detail="Le nom doit faire entre 1 et 24 caractères")
    if not (1 <= len(icon) <= 8):
        raise HTTPException(status_code=400, detail="L'emoji doit être un seul symbole (ex. 💘)")
    if not (re.fullmatch(r"#[0-9A-Fa-f]{6}", payload.color1) and re.fullmatch(r"#[0-9A-Fa-f]{6}", payload.color2)):
        raise HTTPException(status_code=400, detail="Les couleurs s'écrivent #RRGGBB (ex. #D6336C)")
    try:
        s_day, e_day = game_logic._parse_day(payload.start), game_logic._parse_day(payload.end)
    except ValueError:
        raise HTTPException(status_code=400, detail="Les dates s'écrivent AAAA-MM-JJ (ex. 2027-02-14)")
    if e_day < s_day:
        raise HTTPException(status_code=400, detail="La date de fin ne peut pas être avant la date de début")
    taken = {game_logic.edition_spec(db, k)["label"].lower() for k in game_logic.EDITIONS if game_logic.edition_configured(db, k)}
    slot = (payload.slot or "auto").strip().lower()
    if slot == "auto":
        slot = next((k for k in game_logic.CUSTOM_EDITION_SLOTS if not game_logic.edition_configured(db, k)), None)
        if slot is None:
            raise HTTPException(status_code=400, detail="Les 12 emplacements sont pris : supprime une ancienne édition (sans carte) avant d'en créer une autre")
    elif slot not in game_logic.CUSTOM_EDITION_SLOTS:
        raise HTTPException(status_code=400, detail="L'emplacement doit être auto, " + ", ".join(game_logic.CUSTOM_EDITION_SLOTS))
    if db.query(Card).filter_by(tier=Tier(slot)).count() > 0:
        raise HTTPException(status_code=400, detail="Cet emplacement a déjà des cartes : on ne change plus son nom. Choisis un autre emplacement (ou supprime d'abord ses cartes)")
    if label.lower() in taken - ({game_logic.edition_spec(db, slot)["label"].lower()} if game_logic.edition_configured(db, slot) else set()):
        raise HTTPException(status_code=400, detail="Une édition porte déjà ce nom")
    design = (payload.design or "").strip().lower()
    if design and design not in game_logic.EDITION_DESIGNS:
        raise HTTPException(status_code=400, detail="Habillage inconnu : " + ", ".join(game_logic.EDITION_DESIGNS))
    game_logic.define_edition(db, slot, label, icon, payload.color1.upper(), payload.color2.upper(), s_day.isoformat(), e_day.isoformat(), design or None)
    db.commit()
    return {"status": "ok", "slot": slot, "edition": game_logic.edition_info(db, slot),
            "suite": "Crée maintenant ses cartes : « Créer les cartes d'une édition » avec l'édition « %s »." % slot}


class EditionDesignRequest(BaseModel):
    edition: str                          # ed1 à ed12
    design: str = ""                      # game_logic.EDITION_DESIGNS (ex. « nouvel-an-chinois »), vide = retour aux 2 couleurs


@app.post("/admin/edition-design", dependencies=[Depends(require_admin)])
def admin_edition_design(payload: EditionDesignRequest, db: Session = Depends(get_db)):
    """Habillage dessiné d'une édition libre déjà créée, même si elle a déjà des cartes (seulement l'apparence : rien d'autre ne change)."""
    key, design = payload.edition.strip().lower(), (payload.design or "").strip().lower()
    if key not in game_logic.CUSTOM_EDITION_SLOTS or not game_logic.edition_configured(db, key):
        raise HTTPException(status_code=404, detail="Édition libre introuvable (ed1 à ed12, déjà créée)")
    if design and design not in game_logic.EDITION_DESIGNS:
        raise HTTPException(status_code=400, detail="Habillage inconnu : " + ", ".join(game_logic.EDITION_DESIGNS))
    game_logic.set_edition_design(db, key, design or None)
    db.commit()
    return {"status": "ok", "edition": game_logic.edition_info(db, key)}


@app.post("/admin/remove-edition", dependencies=[Depends(require_admin)])
def admin_remove_edition(payload: schemas_social.RemoveEditionRequest, db: Session = Depends(get_db)):
    """Supprime une édition libre qui n'a aucune carte (l'emplacement redevient libre). Halloween et Noël ne se suppriment pas."""
    slot = payload.edition.strip().lower()
    if slot not in game_logic.CUSTOM_EDITION_SLOTS or not game_logic.edition_configured(db, slot):
        raise HTTPException(status_code=404, detail="Aucune édition libre créée à cet emplacement")
    n = db.query(Card).filter_by(tier=Tier(slot)).count()
    if n:
        raise HTTPException(status_code=400, detail="Cette édition a encore %d carte(s) : supprime-les d'abord (« Supprimer une carte »)" % n)
    game_logic.remove_edition(db, slot)
    db.commit()
    return {"status": "ok", "slot": slot}


@app.post("/admin/create-edition-cards", dependencies=[Depends(require_admin)])
def admin_create_edition_cards(payload: schemas.AdminCreateEditionCardsRequest, db: Session = Depends(get_db)):
    """Crée les cartes d'une édition limitée pour la liste de joueurs et fans donnée (une carte par personne).
    Relançable sans risque : une carte qui existe déjà n'est pas recréée."""
    if payload.edition not in game_logic.EDITIONS or not game_logic.edition_configured(db, payload.edition):
        raise HTTPException(status_code=400, detail="edition doit être une édition existante : " + ", ".join(k for k in game_logic.EDITIONS if game_logic.edition_configured(db, k)) + " (pour une nouvelle, utilise d'abord « Créer une édition »)")
    names = list(dict.fromkeys(" ".join(n.split()) for n in payload.players if n and n.strip()))
    if not names:
        raise HTTPException(status_code=400, detail="La liste des joueurs est vide")
    players = {p.name: p for p in db.query(Player).filter(Player.name.in_(names)).all()}
    unknown = [n for n in names if n not in players]
    if unknown:
        raise HTTPException(status_code=404, detail="Joueur introuvable : " + ", ".join(unknown) + " (voir la commande 1.1 pour les noms exacts)")
    not_people = [n for n in names if game_logic.card_kind(players[n]) not in ("joueur", "fan")]
    if not_people:
        raise HTTPException(status_code=400, detail="Seuls les joueurs et les fans ont une carte d'édition : " + ", ".join(not_people))
    user = None
    if payload.grant_to_pseudo:
        user = db.query(User).filter_by(pseudo=payload.grant_to_pseudo).first()
        if not user:
            raise HTTPException(status_code=404, detail="Utilisateur introuvable pour grant_to_pseudo")
    tier = Tier(payload.edition)
    created, existing = [], []
    for n in names:
        card = db.query(Card).filter_by(player_id=players[n].id, tier=tier).first()
        if card is None:
            card = Card(player_id=players[n].id, tier=tier, vitesse=0, tir=0)
            db.add(card); db.flush(); created.append(n)
        else:
            existing.append(n)
        if user:
            game_logic.get_or_create_owned(db, user, card).quantity += 1
    db.commit()
    info = game_logic.edition_info(db, payload.edition)
    return {"status": "ok", "edition": info, "cartes_creees": created, "deja_existantes": existing, "granted_to": user.pseudo if user else None,
            "remarque": {"upcoming": "L'édition n'a pas encore commencé : ses cartes restent invisibles pour les joueurs jusqu'à son premier jour.",
                         "active": "L'édition est en cours : ses cartes sortent des packs dès maintenant.",
                         "ended": "L'édition est terminée : ses cartes ne sortent plus des packs (change les dates avec set-edition-dates)."}[info["status"]]}


@app.post("/admin/set-edition-dates", dependencies=[Depends(require_admin)])
def admin_set_edition_dates(payload: schemas.AdminSetEditionDatesRequest, db: Session = Depends(get_db)):
    """Change les dates d'une édition (prolonger, raccourcir, décaler, ou terminer tout de suite). reset: true = dates d'origine."""
    import json
    if payload.edition not in game_logic.EDITIONS or not game_logic.edition_configured(db, payload.edition):
        raise HTTPException(status_code=400, detail="edition doit être une édition existante : " + ", ".join(k for k in game_logic.EDITIONS if game_logic.edition_configured(db, k)))
    row = db.get(AppSetting, "edition_dates")
    data = {}
    if row is not None:
        try:
            data = json.loads(row.value)
        except ValueError:
            data = {}
    if payload.reset:
        data.pop(payload.edition, None)
    else:
        start, end = payload.start, payload.end
        try:
            s_day = game_logic._parse_day(start) if start else game_logic.edition_window(db, payload.edition)[0]
            e_day = game_logic._parse_day(end) if end else game_logic.edition_window(db, payload.edition)[1]
        except ValueError:
            raise HTTPException(status_code=400, detail="Les dates s'écrivent AAAA-MM-JJ (ex. 2026-11-30)")
        if e_day < s_day:
            raise HTTPException(status_code=400, detail="La date de fin ne peut pas être avant la date de début")
        data[payload.edition] = {"start": s_day.isoformat(), "end": e_day.isoformat()}
    value = json.dumps(data)
    if row is None:
        db.add(AppSetting(key="edition_dates", value=value))
    else:
        row.value = value
    db.commit()
    return {"status": "ok", "edition": game_logic.edition_info(db, payload.edition)}


def _clean_numero(value: str) -> str:
    v = (value or "").strip()
    if not re.fullmatch(r"[0-9]{1,3}", v):
        raise ValueError("Le numéro de maillot doit faire 1 à 3 chiffres (« 10 », « 007 »…) : « %s » n'est pas valide" % v)
    return v


def _clean_surnom(value: str) -> str:
    v = " ".join((value or "").split())
    if not v or len(v) > 30 or any(ord(ch) < 32 for ch in v):
        raise ValueError("Le surnom doit faire entre 1 et 30 caractères")
    return v


@app.post("/admin/set-player-info", dependencies=[Depends(require_admin)])
def admin_set_player_info(payload: schemas.AdminSetPlayerInfoRequest, db: Session = Depends(get_db)):
    """Enregistre le numéro de maillot et/ou le surnom de joueurs et de fans, plusieurs d'un coup. Le prénom est reconnu même
    avec des majuscules, des accents en plus ou en moins, ou un espace en trop. Ce qui est reconnu est enregistré ; le reste
    est listé dans la réponse (introuvables, ambigus, refusés), sans rien bloquer."""
    people = [p for p in db.query(Player).all() if game_logic.card_kind(p) in ("joueur", "fan")]
    done, missing, ambiguous, refused = [], [], [], []
    for item in payload.players:
        wanted = " ".join((item.name or "").split())
        found = [p for p in people if p.name == wanted] or [p for p in people if p.name.casefold() == wanted.casefold()] \
            or [p for p in people if _plain(p.name) == _plain(wanted)]
        if not found:
            missing.append(wanted); continue
        if len(found) > 1:
            ambiguous.append({"name": wanted, "possibles": sorted(p.name for p in found)}); continue
        p = found[0]
        try:
            new_num = p.numero if item.numero is None else (None if item.numero.strip() == "" else _clean_numero(item.numero))
            new_sur = p.surnom if item.surnom is None else (None if item.surnom.strip() == "" else _clean_surnom(item.surnom))
        except ValueError as e:
            refused.append({"name": p.name, "raison": str(e)}); continue
        if not payload.dry_run:
            p.numero, p.surnom = new_num, new_sur
        done.append({"name": p.name, "numero": new_num, "surnom": new_sur})
    if not payload.dry_run:
        db.commit()
    return {"status": "ok", "dry_run": payload.dry_run, "mis_a_jour": done, "introuvables": missing, "ambigus": ambiguous, "refuses": refused}


@app.post("/admin/create-player", dependencies=[Depends(require_admin)])
def admin_create_player(payload: schemas.AdminCreatePlayerRequest, db: Session = Depends(get_db)):
    """Ajoute un joueur ou un fan à l'effectif : ses cartes (commune, rare si demandé, et sa carte secrète) apparaissent
    chez tout le monde, et les joueurs abonnés sont prévenus par notification."""
    name = " ".join((payload.name or "").split())
    if not name or len(name) > 40:
        raise HTTPException(status_code=400, detail="Le nom doit faire entre 1 et 40 caractères")
    if "—" in name:
        raise HTTPException(status_code=400, detail="Le nom ne peut pas contenir le caractère « — » (réservé aux cartes gold)")
    try:
        poste = game_logic.normalize_poste(payload.poste)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if db.query(Player).filter_by(name=name).first():
        raise HTTPException(status_code=400, detail="« %s » existe déjà" % name)
    if not payload.force:
        close = [p.name for p in db.query(Player).all() if _plain(p.name) == _plain(name)]
        if close:
            raise HTTPException(status_code=400, detail="Un nom très proche existe déjà : %s. Si c'est bien une autre personne, coche « Forcer » (ou relance avec force: true)" % ", ".join(close))
    user = None
    if payload.grant_to_pseudo:
        user = db.query(User).filter_by(pseudo=payload.grant_to_pseudo).first()
        if not user:
            raise HTTPException(status_code=404, detail="Utilisateur introuvable pour grant_to_pseudo")

    is_fan = poste.startswith("FAN")
    with_rare = payload.with_rare if payload.with_rare is not None else (not is_fan)
    numero, surnom = None, None
    try:
        if payload.numero not in (None, ""): numero = _clean_numero(payload.numero)
        if payload.surnom not in (None, ""): surnom = _clean_surnom(payload.surnom)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    player = Player(name=name, poste=poste, photo_url=(payload.photo_url or None), numero=numero, surnom=surnom)
    db.add(player)
    db.flush()
    tiers = [Tier.commune] + ([Tier.rare] if with_rare else [])
    cards = []
    for tier in tiers:
        card = Card(player_id=player.id, tier=tier, vitesse=0, tir=0)
        db.add(card)
        db.flush()
        cards.append(card)
    if user:
        for card in cards:
            game_logic.get_or_create_owned(db, user, card).quantity += 1
    db.commit()
    game_logic.ensure_secret_cards(db)                       # sa carte secrète (fusion)
    black = club_auctions.ensure_series(db, player)          # sa série Édition Noire (22 exemplaires dans la réserve du club)
    db.commit()
    push.safe(db, push.notify_all, "cards", "Nouveau %s au club ⚽" % ("fan" if is_fan else "joueur"),
              "%s rejoint les cartes à collectionner." % name, url="/#collection", tag="cards")
    return {"status": "ok", "player": player.name, "poste": player.poste, "type": "fan" if is_fan else "joueur",
            "cards_created": [t.value for t in tiers] + ["secrete"], "photo_url": player.photo_url,
            "granted_to": user.pseudo if user else None, "edition_noire": bool(black)}


@app.get("/admin/players", dependencies=[Depends(require_admin)])
def admin_list_players(kind: str = None, db: Session = Depends(get_db)):
    """Liste de TOUTES les cartes-personnages avec leur nom exact, poste, photo et raretés existantes.
    Filtre facultatif : ?kind=joueur | fan | mascotte | equipement | stade | moment | ecusson."""
    order = {t: i for i, t in enumerate(game_logic.TIER_ORDER)}
    rows = []
    for p in db.query(Player).all():
        k = game_logic.card_kind(p)
        if kind and k != kind:
            continue
        rows.append({"name": p.name, "type": k, "poste": p.poste, "numero": p.numero, "surnom": p.surnom, "photo": p.photo_url,
                     "photos_par_rarete": game_logic.tier_photos(p),
                     "raretes": ", ".join(sorted((c.tier.value for c in p.cards), key=lambda t: order.get(t, 99))),
                     "buts": p.buts, "passes": p.passes_decisives, "matchs": p.matches_joues})
    rows.sort(key=lambda r: (r["type"], r["name"].lower()))
    return rows


@app.get("/admin/users", dependencies=[Depends(require_admin)])
def admin_list_users(db: Session = Depends(get_db)):
    """Liste des comptes : pseudo exact (pour les commandes), crédits, Elo, packs en stock, cartes possédées."""
    rows = []
    for u in db.query(User).order_by(User.pseudo).all():
        owned = db.query(OwnedCard).filter(OwnedCard.user_id == u.id, OwnedCard.quantity > 0).count()
        rows.append({"pseudo": u.pseudo, "credits": u.credits, "elo": u.elo, "test": bool(u.is_test),
                     "packs_gratuits": u.pack_state.stored_packs, "packs_bonus": pack_tokens_out(u),
                     "cartes_differentes": owned, "appareils_notifs": push.device_count(db, u.id)})
    return rows


@app.post("/admin/delete-player", dependencies=[Depends(require_admin)])
def admin_delete_player(payload: schemas.AdminDeletePlayerRequest, db: Session = Depends(get_db)):
    """Retire un joueur de l'effectif (ses cartes, les exemplaires possédés par
    tout le monde, et les annonces du marché le concernant disparaissent aussi)."""
    player = db.query(Player).filter_by(name=payload.player_name).first()
    if not player:
        raise HTTPException(status_code=404, detail="Joueur introuvable")
    # Un joueur qui apparaît dans un match enregistré (buts, passes, homme du match) ne peut pas disparaître :
    # il faut d'abord annuler ces matchs, sinon leur historique serait cassé.
    in_matches = {g.match_id for g in db.query(MatchGoal).filter_by(player_id=player.id).all()}
    in_matches |= {a.match_id for a in db.query(MatchAssist).filter_by(player_id=player.id).all()}
    in_matches |= {m.id for m in db.query(Match).filter_by(motm_player_id=player.id).all()}
    if in_matches:
        raise HTTPException(status_code=400, detail="%s apparaît dans %d match%s enregistré%s (buts, passes ou homme du match) : annule d'abord %s (commande 4.2 du guide), puis supprime-le"
                            % (player.name, len(in_matches), "s" if len(in_matches) > 1 else "", "s" if len(in_matches) > 1 else "",
                               "ces matchs" if len(in_matches) > 1 else "ce match"))
    card_ids = [c.id for c in player.cards]
    purge_card_rows(db, card_ids)
    db.query(MatchMoment).filter(MatchMoment.moment_player_id == player.id).delete(synchronize_session=False)
    db.flush()
    db.delete(player)  # cascade : supprime aussi ses Card (commune/rare/légendaire)
    db.commit()
    return {"status": "ok", "deleted_player": payload.player_name, "cards_removed": len(card_ids)}


def _photo_path(raw: str) -> str:
    """Adresse d'une photo : vide (= la retirer), une adresse http(s), ou un nom de fichier image. « clem.jpg » devient « /photos/clem.jpg » ; « clem » (sans extension) est refusé."""
    import re
    v = (raw or "").strip()
    if not v or v.lower().startswith(("http://", "https://")):
        return v
    v = re.sub(r"^/?frontend/", "/", v, flags=re.I)                           # « frontend » est le dossier du dépôt GitHub, pas une partie de l'adresse du site
    if not re.search(r"\.(jpe?g|png|webp|gif|avif)$", v, re.I):
        raise HTTPException(status_code=400, detail="« %s » n'est pas un nom de fichier image complet : il doit se terminer par .jpg, .jpeg, .png, .webp, .gif ou .avif (ex. /photos/clem.jpg). Le fichier doit aussi être dans frontend/photos/ sur GitHub." % v)
    if v.startswith("/"):
        return v if "/" in v[1:] else "/photos" + v                      # « /clem.jpg » -> « /photos/clem.jpg »
    return "/" + v if "/" in v else "/photos/" + v                          # « photos/clem.jpg » -> « /photos/clem.jpg » ; « clem.jpg » -> « /photos/clem.jpg »


@app.post("/admin/set-player-photo", dependencies=[Depends(require_admin)])
def admin_set_player_photo(payload: schemas.AdminSetPlayerPhotoRequest, db: Session = Depends(get_db)):
    player = db.query(Player).filter_by(name=payload.player_name).first()
    if not player:
        raise HTTPException(status_code=404, detail="Joueur introuvable")
    payload.photo_url = _photo_path(payload.photo_url)
    if payload.tier in collection_bonus.KINDS:          # carte Prisme / Couronne noire de cette personne (récompense secrète)
        game_logic.set_tier_photo(player, payload.tier, payload.photo_url)
        exists = collection_bonus.sync_photo(db, player, payload.tier)
        db.commit()
        return {"status": "ok", "player": player.name, "tier": payload.tier, "photo_url": payload.photo_url or None,
                "note": "carte déjà débloquée : photo mise à jour" if exists else "pas encore débloquée : la photo sera utilisée à sa création"}
    if payload.tier:
        if payload.tier not in game_logic.TIER_ORDER:
            raise HTTPException(status_code=400, detail="tier doit être : " + ", ".join(game_logic.TIER_ORDER))
        if payload.tier == "art" and game_logic.card_kind(player) not in art_cards.KINDS:
            raise HTTPException(status_code=400, detail="Une carte Art est réservée aux joueurs et aux fans du club")
        game_logic.set_tier_photo(player, payload.tier, payload.photo_url)
        if payload.tier == "art":
            art_cards.sync(db)                  # image posée : la carte Art du joueur est créée et entre dans le tirage
        db.commit()
        return {"status": "ok", "player": player.name, "tier": payload.tier, "photo_url": payload.photo_url or None,
                "photos_par_rarete": game_logic.tier_photos(player), "photo_par_defaut": player.photo_url}
    player.photo_url = payload.photo_url
    db.commit()
    return {"status": "ok", "player": player.name, "photo_url": player.photo_url, "photos_par_rarete": game_logic.tier_photos(player)}


PHOTO_SIZES = ("classique", "maxi")


class AdminCardPhotoSize(BaseModel):
    player_name: str
    tier: str
    size: str = "classique"


@app.post("/admin/card-photo-size", dependencies=[Depends(require_admin)])
def admin_card_photo_size(payload: AdminCardPhotoSize, db: Session = Depends(get_db)):
    """Taille de la photo sur UNE carte (joueur + rareté) : « classique » (recadrée sur la personne détourée, de l'air au-dessus de
    la tête) ou « maxi » (l'image remplit toute la carte de bas en haut, pour une photo qui a un fond)."""
    if payload.size not in PHOTO_SIZES:
        raise HTTPException(status_code=400, detail="Taille : classique ou maxi")
    player = db.query(Player).filter_by(name=payload.player_name).first()
    if not player:
        raise HTTPException(status_code=404, detail="Joueur introuvable")
    try:
        tier = Tier(payload.tier)
    except ValueError:
        raise HTTPException(status_code=400, detail="tier doit être : " + ", ".join(game_logic.TIER_ORDER))
    card = db.query(Card).filter_by(player_id=player.id, tier=tier).first()
    if card is None:
        raise HTTPException(status_code=404, detail="%s n'a pas de carte %s" % (player.name, tier.value))
    card.photo_size = None if payload.size == "classique" else payload.size
    db.commit()
    return {"status": "ok", "player": player.name, "tier": tier.value, "photo_size": payload.size}


def _checked_poste(player: Player, raw: str, label: str = None) -> str:
    """Poste normalisé, ou erreur 400 claire (rien n'est enregistré). Les mascottes, équipements, stades et
    moments gold ne sont pas des joueurs : leur poste ne se change pas ici."""
    prefix = (label + " : ") if label else ""
    if game_logic.card_kind(player) not in ("joueur", "fan"):
        raise HTTPException(status_code=400, detail=prefix + player.name + " n'est pas un joueur ni un fan : son poste ne se change pas")
    try:
        return game_logic.normalize_poste(raw)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=prefix + str(e))


@app.post("/admin/set-player-poste", dependencies=[Depends(require_admin)])
def admin_set_player_poste(payload: schemas.AdminSetPlayerPosteRequest, db: Session = Depends(get_db)):
    player = db.query(Player).filter_by(name=payload.player_name).first()
    if not player:
        raise HTTPException(status_code=404, detail="Joueur introuvable")
    player.poste = _checked_poste(player, payload.poste)
    db.commit()
    return {"status": "ok", "player": player.name, "poste": player.poste}


@app.post("/admin/set-notes-bulk", dependencies=[Depends(require_admin)])
def admin_set_notes_bulk(payload: schemas.AdminSetNotesBulkRequest, db: Session = Depends(get_db)):
    """Règle les 4 notes (attaquant/milieu/defenseur/gardien) de plusieurs joueurs
    en un seul appel. Chaque joueur n'affichera que celle de son propre poste —
    les 3 autres valeurs ne servent qu'en réserve si son poste change un jour."""
    updated = []
    for entry in payload.notes:
        player = db.query(Player).filter_by(name=entry.player_name).first()
        if not player:
            raise HTTPException(status_code=404, detail=f"Joueur introuvable : {entry.player_name}")
        player.note_attaquant = entry.note_attaquant
        player.note_milieu = entry.note_milieu
        player.note_defenseur = entry.note_defenseur
        player.note_gardien = entry.note_gardien
        updated.append(player.name)
    db.commit()
    return {"status": "ok", "updated": updated}


@app.post("/admin/set-postes-bulk", dependencies=[Depends(require_admin)])
def admin_set_postes_bulk(payload: schemas.AdminSetPostesBulkRequest, db: Session = Depends(get_db)):
    updated = []
    for entry in payload.postes:
        player = db.query(Player).filter_by(name=entry.player_name).first()
        if not player:
            raise HTTPException(status_code=404, detail=f"Joueur introuvable : {entry.player_name}")
        player.poste = _checked_poste(player, entry.poste, entry.player_name)
        updated.append({"player": player.name, "poste": player.poste})
    db.commit()
    return {"status": "ok", "updated": updated}


@app.post("/admin/set-player-notes", dependencies=[Depends(require_admin)])
def admin_set_player_notes(payload: schemas.AdminSetPlayerNotesRequest, db: Session = Depends(get_db)):
    player = db.query(Player).filter_by(name=payload.player_name).first()
    if not player:
        raise HTTPException(status_code=404, detail="Joueur introuvable")
    if payload.note_attaquant is not None: player.note_attaquant = payload.note_attaquant
    if payload.note_milieu is not None: player.note_milieu = payload.note_milieu
    if payload.note_defenseur is not None: player.note_defenseur = payload.note_defenseur
    if payload.note_gardien is not None: player.note_gardien = payload.note_gardien
    db.commit()
    return {
        "status": "ok", "player": player.name,
        "notes": {
            "attaquant": player.note_attaquant, "milieu": player.note_milieu,
            "defenseur": player.note_defenseur, "gardien": player.note_gardien,
        },
    }


def create_moment_card(db: Session, player_name: str, action: str, day: datetime) -> tuple:
    """Un moment mémorable donne naissance à une carte GOLD : une 'fiche' de poste MOMENT (« Petit pont — Mathis ») avec sa carte.
    Joueur ou fan (pas de mascotte). Même action pour le même joueur : on distingue par la date (« (12/10) »), puis par des « + ». Renvoie (fiche, joueur réel, action)."""
    actor = db.query(Player).filter_by(name=player_name).first()
    if not actor:
        raise HTTPException(status_code=404, detail=f"Joueur introuvable : {player_name}")
    if game_logic.card_kind(actor) not in ("joueur", "fan"):            # joueurs et fans (depuis le 26/11/2026) ; jamais mascotte, équipement…
        raise HTTPException(status_code=400, detail=player_name + " n'est pas un joueur ni un fan")
    action = " ".join((action or "").split())
    if not action:
        raise HTTPException(status_code=400, detail="Un moment mémorable doit avoir une action (ex. « Petit pont »)")
    name = action + " — " + actor.name
    if db.query(Player).filter_by(name=name).first():                    # même action, même joueur : on distingue par la date
        name = name + " (" + day.strftime("%d/%m") + ")"
    while db.query(Player).filter_by(name=name).first():
        name += "+"
    moment_player = Player(name=name, poste="MOMENT", photo_url=actor.photo_url)
    db.add(moment_player)
    db.flush()
    db.add(Card(player_id=moment_player.id, tier=Tier.gold, vitesse=0, tir=0))
    return moment_player, actor, action


@app.post("/admin/create-gold", dependencies=[Depends(require_admin)])
def admin_create_gold(payload: schemas.AdminCreateGoldRequest, db: Session = Depends(get_db)):
    """Ajoute des cartes GOLD (moments mémorables) sans enregistrer de match : même règle que les moments du formulaire
    d'un match (« Petit pont — Mathis », photo du joueur). Rien n'est créé si une ligne est invalide."""
    if not payload.moments:
        raise HTTPException(status_code=400, detail="Ajoute au moins un moment (joueur et action)")
    try:
        day = datetime.fromisoformat(payload.date) if payload.date else datetime.utcnow()
    except ValueError:
        raise HTTPException(status_code=400, detail="date doit être au format AAAA-MM-JJ")
    created = [create_moment_card(db, e.player_name, e.action, day)[0].name for e in payload.moments]
    db.commit()
    push.safe(db, push.notify_cards_from_match, [], [{"action": e.action, "player": e.player_name} for e in payload.moments], False, None)
    return {"status": "ok", "gold_cards_created": created, "total_gold": db.query(Card).filter_by(tier=Tier.gold).count()}


@app.post("/admin/create-crests", dependencies=[Depends(require_admin)])
def admin_create_crests(payload: schemas.AdminCreateCrestsRequest, db: Session = Depends(get_db)):
    """Ajoute des cartes GOLD « écusson » des clubs adverses : une fiche de poste ECUSSON au nom du club (avec l'image de
    son écusson) et sa carte gold. Cartes de collection : elles sortent des packs avec les gold, se vendent et s'échangent,
    mais ne jouent pas. Tout ou rien : un nom vide, déjà pris ou une image invalide et rien n'est créé."""
    if not payload.clubs:
        raise HTTPException(status_code=400, detail="Ajoute au moins un club")
    taken = {n.casefold() for (n,) in db.query(Player.name).all()}      # comparé en Python : le lower() de SQLite ignore les accents
    todo = []
    for e in payload.clubs:                                             # 1) tout vérifier…
        name = " ".join((e.name or "").split())
        if not name:
            raise HTTPException(status_code=400, detail="Un club doit avoir un nom")
        if name.casefold() in taken:
            raise HTTPException(status_code=400, detail="« %s » existe déjà (joueur, carte ou ligne en double) : choisis un autre nom" % name)
        taken.add(name.casefold())
        todo.append((name, _photo_path(e.photo_url) or None))
    created = []
    for name, photo in todo:                                            # 2) …puis tout créer
        crest = Player(name=name, poste="ECUSSON", photo_url=photo)
        db.add(crest)
        db.flush()
        db.add(Card(player_id=crest.id, tier=Tier.gold, vitesse=0, tir=0))
        created.append({"name": name, "photo_url": photo})
    db.commit()
    push.safe(db, push.notify_all, "cards", "Nouvelles cartes au club ! 🛡️", "Écussons gold : " + ", ".join(c["name"] for c in created), url="/#collection", tag="cards")
    return {"status": "ok", "crests_created": created, "total_gold": db.query(Card).filter_by(tier=Tier.gold).count()}


# Cartes libres : pas des joueurs. Le type donne le poste réservé (et donc le rôle de la carte) ; la gold sert de fourre-tout
# des souvenirs de l'année (événements). Un équipement ne peut être que commune, rare, épique ou légendaire (réduction de fatigue).
FREE_CARD_POSTES = {"evenement": "MOMENT", "equipement": "EQUIPEMENT", "fan": "FAN", "mascotte": "MASCOTTE", "stade": "STADE"}
FREE_CARD_TIERS = ["commune", "rare", "gold", "epique", "legendaire", "halloween", "noel"] + list(game_logic.CUSTOM_EDITION_SLOTS)


@app.post("/admin/create-free-cards", dependencies=[Depends(require_admin)])
def admin_create_free_cards(payload: schemas.AdminCreateFreeCardsRequest, db: Session = Depends(get_db)):
    """Crée des cartes qui ne sont pas des joueurs, dans la rareté voulue : événements (cartes de collection qui ne jouent pas,
    ex. « Blessure à l'entraînement — Intel » en gold), équipements, fans, mascottes, stades. Tout ou rien : un nom vide ou déjà pris,
    un type ou une rareté inconnus, et rien n'est créé. Les fans et mascottes reçoivent aussi leur carte secrète au prochain démarrage."""
    if not payload.cards:
        raise HTTPException(status_code=400, detail="Ajoute au moins une carte")
    taken = {n.casefold() for (n,) in db.query(Player.name).all()}
    todo = []
    for i, e in enumerate(payload.cards, 1):
        name = " ".join((e.name or "").split())
        kind = (e.kind or "").strip().lower().replace("é", "e").replace("è", "e")
        tier = (e.tier or "").strip().lower().replace("é", "e")
        if not name:
            raise HTTPException(status_code=400, detail="Ligne %d : la carte doit avoir un nom" % i)
        if name.casefold() in taken:
            raise HTTPException(status_code=400, detail="Ligne %d : « %s » existe déjà (joueur, carte ou ligne en double)" % (i, name))
        if kind not in FREE_CARD_POSTES:
            raise HTTPException(status_code=400, detail="Ligne %d : type « %s » inconnu (evenement, equipement, fan, mascotte ou stade)" % (i, e.kind))
        if tier not in FREE_CARD_TIERS:
            raise HTTPException(status_code=400, detail="Ligne %d : rareté « %s » inconnue (%s)" % (i, e.tier, ", ".join(FREE_CARD_TIERS)))
        if kind == "equipement" and tier not in game_logic.EQUIPMENT_FATIGUE_REDUCTION:
            raise HTTPException(status_code=400, detail="Ligne %d : un équipement est commune, rare, épique ou légendaire" % i)
        taken.add(name.casefold())
        todo.append((name, kind, tier, _photo_path(e.photo_url) or None))
    created = []
    for name, kind, tier, photo in todo:
        p = Player(name=name, poste=FREE_CARD_POSTES[kind], photo_url=photo)
        db.add(p); db.flush()
        db.add(Card(player_id=p.id, tier=Tier(tier), vitesse=0, tir=0))
        created.append({"name": name, "kind": kind, "tier": tier, "photo_url": photo})
    db.commit()
    push.safe(db, push.notify_all, "cards", "Nouvelles cartes au club ! 🃏", ", ".join("%s (%s)" % (c["name"], c["tier"]) for c in created), url="/#collection", tag="cards")
    return {"status": "ok", "cards_created": created}


# Bandeau en haut du site : un message de l'administration, affiché à tous (même sans compte). Réglage app_settings « site_banner ».
BANNER_STYLES = ("info", "fete", "alerte")


@app.get("/site-banner")
def site_banner(db: Session = Depends(get_db)):
    row = db.get(AppSetting, "site_banner")
    try:
        b = json.loads(row.value) if row is not None else {}
    except ValueError:
        b = {}
    if not b.get("enabled") or not (b.get("text") or "").strip():
        return {"text": None}
    return {"text": b["text"], "style": b.get("style", "info"), "id": b.get("id")}


@app.post("/admin/site-banner", dependencies=[Depends(require_admin)])
def admin_site_banner(payload: schemas.AdminSiteBannerRequest, db: Session = Depends(get_db)):
    """Affiche (ou retire) le bandeau du site. Un nouvel identifiant à chaque changement : le bandeau réapparaît chez ceux qui l'avaient fermé."""
    text = " ".join((payload.text or "").split())
    if len(text) > 300:
        raise HTTPException(status_code=400, detail="Le message fait plus de 300 caractères")
    style = payload.style if payload.style in BANNER_STYLES else "info"
    value = json.dumps({"text": text, "style": style, "enabled": bool(payload.enabled and text), "id": datetime.utcnow().strftime("%Y%m%d%H%M%S%f")}, ensure_ascii=False)
    row = db.get(AppSetting, "site_banner")
    if row is None:
        db.add(AppSetting(key="site_banner", value=value))
    else:
        row.value = value
    db.commit()
    return {"status": "ok", "banner": site_banner(db)}


@app.post("/admin/record-match", dependencies=[Depends(require_admin)])
def admin_record_match(payload: schemas.AdminRecordMatchRequest, db: Session = Depends(get_db)):
    try:
        match_date = datetime.fromisoformat(payload.date)
    except ValueError:
        raise HTTPException(status_code=400, detail="date doit être au format AAAA-MM-JJ")

    def find_player(name: str) -> Player:
        p = db.query(Player).filter_by(name=name).first()
        if not p:
            raise HTTPException(status_code=404, detail=f"Joueur introuvable : {name}")
        return p

    motm_player = find_player(payload.homme_du_match) if payload.homme_du_match else None
    if payload.open_vote:                                   # vote « homme du match » : vérifié avant de toucher à quoi que ce soit
        vote_players = motm.eligible_players(db, payload.lineup)
        if len(vote_players) < motm.MIN_PLAYERS:
            raise HTTPException(status_code=400, detail="Pour ouvrir le vote de l'homme du match, il faut au moins %d joueurs présents (fans, mascotte et équipements exclus) : il y en a %d." % (motm.MIN_PLAYERS, len(vote_players)))

    # Le stade : même nom (sans tenir compte des majuscules ni des espaces en trop) = même stade.
    # Un nouveau stade reçoit sa carte commune ; un stade déjà connu ne crée rien.
    stade_player, stade_created = None, False
    stade_name = " ".join((payload.stade or "").split())
    if stade_name:
        wanted = stade_name.lower()
        stade_player = next((p for p in db.query(Player).filter(Player.poste == "STADE").all()
                             if " ".join(p.name.split()).lower() == wanted), None)
        if stade_player is None:
            if db.query(Player).filter_by(name=stade_name).first():
                raise HTTPException(status_code=400, detail="Ce nom est déjà celui d'un joueur ou d'une carte : choisis un autre nom de stade")
            stade_player = Player(name=stade_name, poste="STADE")
            db.add(stade_player)
            db.flush()
            db.add(Card(player_id=stade_player.id, tier=Tier.commune, vitesse=0, tir=0))
            stade_created = True

    match = Match(
        date=match_date, opponent=payload.opponent,
        score_us=payload.score_us, score_them=payload.score_them,
        motm_player_id=motm_player.id if motm_player else None,
        stade=stade_player.name if stade_player else None, stade_created=stade_created,
    )
    db.add(match)
    db.flush()
    if stade_player:
        stade_player.matches_joues += 1       # nombre de matchs joués dans ce stade
    match.lineup_json = json.dumps(payload.lineup, ensure_ascii=False)
    match.yellow_json = json.dumps(payload.cartons_jaunes, ensure_ascii=False)
    match.red_json = json.dumps(payload.cartons_rouges, ensure_ascii=False)

    for name in payload.lineup:
        find_player(name).matches_joues += 1

    # Moments mémorables : chacun donne naissance à une carte GOLD (une 'fiche' de poste MOMENT, avec sa carte).
    moment_cards = []
    for entry in payload.moments:
        moment_player, actor, action = create_moment_card(db, entry.player_name, entry.action, match_date)
        db.add(MatchMoment(match_id=match.id, moment_player_id=moment_player.id, real_player_name=actor.name, action=action))
        moment_cards.append(moment_player.name)

    epics_created = []
    scorers_notes = {}
    involved = []                                                    # buteurs et passeurs, dans l'ordre
    for entry in payload.buteurs:
        p = find_player(entry.player_name)
        p.buts += entry.count
        db.add(MatchGoal(match_id=match.id, player_id=p.id, count=entry.count))
        if p not in involved:
            involved.append(p)

    for entry in payload.passeurs:
        p = find_player(entry.player_name)
        p.passes_decisives += entry.count
        db.add(MatchAssist(match_id=match.id, player_id=p.id, count=entry.count))
        if p not in involved:
            involved.append(p)

    # un buteur OU un passeur débloque sa carte épique (créée une seule fois, ensuite tirable dans les packs) :
    # un but +2, une passe décisive +1 sur sa note (branche epique-passes)
    for p in involved:
        if game_logic.ensure_epic_card(db, p):
            epics_created.append(p.name)
        scorers_notes[p.name] = game_logic.epic_note(p.buts, p.passes_decisives)

    for name in payload.cartons_jaunes:
        find_player(name).cartons_jaunes += 1

    for name in payload.cartons_rouges:
        find_player(name).cartons_rouges += 1

    # un carton : toutes les cartes du joueur suspendues en 1v1 (jaune 1 jour, rouge 3 jours) à partir de maintenant, annonce dans le chat
    suspended = suspensions.record(db, match.id, payload.cartons_jaunes, payload.cartons_rouges)

    if motm_player:
        motm_player.homme_du_match_count += 1

    match.epics_json = json.dumps(epics_created, ensure_ascii=False)
    vote = motm.open_vote(db, match, payload.lineup) if payload.open_vote else None      # 24 h exactement à partir de maintenant

    # ce match n'est plus "à venir" : on retire l'annonce correspondante (même jour, même adversaire)
    removed_upcoming = 0
    for upcoming in db.query(UpcomingMatch).all():
        if upcoming.date.date() == match_date.date() and upcoming.opponent.strip().lower() == payload.opponent.strip().lower():
            prono.settle(db, upcoming.id, payload.score_us, payload.score_them)      # les pronostics de ce match sont réglés (cagnotte partagée)
            match_lineups.to_match(upcoming, match)                                    # la compo reste dans l'historique
            db.delete(upcoming)
            removed_upcoming += 1

    db.commit()
    if vote is not None:
        motm.notify_opened(db, vote)
    push.safe(db, push.notify_cards_from_match, epics_created,
              [{"action": e.action, "player": e.player_name} for e in payload.moments] if moment_cards else [],
              stade_created, stade_player.name if stade_player else None)
    return {"status": "ok", "match_id": match.id, "epic_cards_created": epics_created,
            "epic_notes": scorers_notes,  # note actuelle de la carte épique de chaque buteur et passeur
            "upcoming_removed": removed_upcoming,
            "stade": stade_player.name if stade_player else None, "stade_card_created": stade_created,
            "gold_cards_created": moment_cards,
            "suspensions": suspended,                 # joueurs suspendus en 1v1 après un carton (jusqu'à quand)
            "motm_vote": {"id": vote.id, "closes_at": vote.closes_at.isoformat(), "players": json.loads(vote.players_json)} if vote is not None else None}


def _find_by_day_and_opponent(rows, date_str, opponent):
    day = None
    if date_str:
        try:
            day = datetime.fromisoformat(date_str).date()
        except ValueError:
            raise HTTPException(status_code=400, detail="date doit être au format AAAA-MM-JJ")
    found = [r for r in rows
             if (day is None or r.date.date() == day)
             and (not opponent or r.opponent.strip().lower() == opponent.strip().lower())]
    return found


@app.post("/admin/delete-match", dependencies=[Depends(require_admin)])
def admin_delete_match(payload: schemas.AdminDeleteMatchRequest, db: Session = Depends(get_db)):
    """Annule un match réel enregistré : retire le match et remet les stats des joueurs comme avant
    (buts, passes, homme du match, matchs joués, cartons). La carte épique d'un buteur ou passeur de ce match
    est supprimée si le joueur n'a plus aucun but ni aucune passe décisive."""
    if payload.match_id:
        match = db.get(Match, payload.match_id)
        found = [match] if match else []
    elif payload.date or payload.opponent:
        found = _find_by_day_and_opponent(db.query(Match).all(), payload.date, payload.opponent)
    else:
        raise HTTPException(status_code=400, detail="Indique match_id, ou la date et l'adversaire")
    if not found:
        raise HTTPException(status_code=404, detail="Match introuvable")
    if len(found) > 1:
        raise HTTPException(status_code=400, detail="Plusieurs matchs correspondent : précise la date et l'adversaire, ou utilise match_id")
    match = found[0]
    label = match.opponent + " (" + match.date.date().isoformat() + ")"

    reverted = {"buts": {}, "passes_decisives": {}, "matches_joues": [], "cartons_jaunes": [], "cartons_rouges": []}
    for goal in match.goals:
        goal.player.buts = max(0, goal.player.buts - goal.count)
        reverted["buts"][goal.player.name] = goal.count
    for assist in match.assists:
        assist.player.passes_decisives = max(0, assist.player.passes_decisives - assist.count)
        reverted["passes_decisives"][assist.player.name] = assist.count
    if match.motm_player:
        match.motm_player.homme_du_match_count = max(0, match.motm_player.homme_du_match_count - 1)
        reverted["homme_du_match"] = match.motm_player.name
    if motm.cancel_for_match(db, match.id):                  # vote encore ouvert : annulé (un vote clôturé reste acquis)
        reverted["vote_homme_du_match"] = "annulé"
    if suspensions.remove_for_match(db, match.id):           # les suspensions des cartons de ce match sont levées
        reverted["suspensions"] = "levées"

    warnings = []
    if match.lineup_json is None:
        warnings.append("Ce match avait été enregistré avant la mise à jour : les « matchs joués » et les cartons "
                        "n'ont pas pu être remis à zéro (buts, passes et homme du match l'ont été).")
    else:
        for field, attr, key in (("lineup_json", "matches_joues", "matches_joues"),
                                 ("yellow_json", "cartons_jaunes", "cartons_jaunes"),
                                 ("red_json", "cartons_rouges", "cartons_rouges")):
            for name in json.loads(getattr(match, field) or "[]"):
                player = db.query(Player).filter_by(name=name).first()
                if player:
                    setattr(player, attr, max(0, getattr(player, attr) - 1))
                    reverted[key].append(name)

    # Règle du jeu : seul un joueur qui a marqué ou fait une passe décisive cette saison possède une carte épique.
    # Les buteurs et passeurs de ce match qui retombent à zéro but et zéro passe perdent donc la leur
    # (quel que soit le match qui l'avait créée).
    candidates = [goal.player.name for goal in match.goals]
    candidates += [a.player.name for a in match.assists if a.player.name not in candidates]
    candidates += [n for n in json.loads(match.epics_json or "[]") if n not in candidates]
    epic_deleted = []
    for name in candidates:
        player = db.query(Player).filter_by(name=name).first()
        epic = db.query(Card).filter_by(player_id=player.id, tier=Tier.epique).first() if player else None
        if epic and not player.unique_card and not game_logic.has_epic_right(player):      # (carte unique épique : jamais retirée)
            purge_card_rows(db, [epic.id])
            db.flush()
            db.delete(epic)
            epic_deleted.append(name)

    # Le stade : un match de moins joué ici. Si CE match avait créé la carte du stade et qu'aucun autre
    # match n'y a eu lieu, la carte du stade disparaît aussi.
    stade_deleted = None
    if match.stade:
        stade_player = db.query(Player).filter_by(name=match.stade, poste="STADE").first()
        if stade_player:
            others = (db.query(Match).filter(Match.id != match.id, Match.stade == match.stade)
                      .order_by(Match.date, Match.created_at).all())
            if match.stade_created and not others:
                purge_card_rows(db, [c.id for c in stade_player.cards])
                db.flush()
                db.delete(stade_player)
                stade_deleted = match.stade
            else:
                stade_player.matches_joues = max(0, stade_player.matches_joues - 1)
                if match.stade_created and others:
                    others[0].stade_created = True     # un autre match garde la « paternité » de la carte du stade

    # Les cartes gold (moments mémorables) créées par ce match disparaissent avec lui.
    gold_deleted = []
    for mm in list(match.moments):
        moment_player = mm.moment_player
        db.delete(mm)
        db.flush()
        if moment_player is not None:
            purge_card_rows(db, [c.id for c in moment_player.cards])
            db.flush()
            gold_deleted.append(moment_player.name)
            db.delete(moment_player)

    db.delete(match)     # supprime aussi ses lignes de buteurs et de passeurs
    db.commit()
    return {"status": "ok", "deleted_match": label, "reverted": reverted,
            "epic_cards_deleted": epic_deleted, "stade_card_deleted": stade_deleted,
            "gold_cards_deleted": gold_deleted, "warnings": warnings}


@app.post("/admin/add-upcoming-match", dependencies=[Depends(require_admin)])
def admin_add_upcoming_match(payload: schemas.AdminAddUpcomingMatchRequest, db: Session = Depends(get_db)):
    try:
        date = datetime.fromisoformat(payload.date)
    except ValueError:
        raise HTTPException(status_code=400, detail="date doit être au format AAAA-MM-JJ (ou AAAA-MM-JJ HH:MM)")
    upcoming = UpcomingMatch(date=date, opponent=payload.opponent, location=payload.location)
    db.add(upcoming)
    db.commit()
    return {"status": "ok", "id": upcoming.id}


@app.post("/admin/delete-upcoming-match", dependencies=[Depends(require_admin)])
def admin_delete_upcoming_match(payload: schemas.AdminDeleteUpcomingMatchRequest, db: Session = Depends(get_db)):
    if payload.upcoming_id:
        row = db.get(UpcomingMatch, payload.upcoming_id)
        found = [row] if row else []
    elif payload.date or payload.opponent:
        found = _find_by_day_and_opponent(db.query(UpcomingMatch).all(), payload.date, payload.opponent)
    else:
        raise HTTPException(status_code=400, detail="Indique upcoming_id, ou la date et l'adversaire")
    if not found:
        raise HTTPException(status_code=404, detail="Match à venir introuvable")
    if len(found) > 1:
        raise HTTPException(status_code=400, detail="Plusieurs matchs correspondent : précise la date et l'adversaire")
    label = found[0].opponent + " (" + found[0].date.date().isoformat() + ")"
    prono.refund_match(db, found[0].id)          # match supprimé sans résultat : les pronostics sont remboursés
    db.delete(found[0])
    db.commit()
    return {"status": "ok", "deleted": label}


@app.post("/admin/set-password", dependencies=[Depends(require_admin)])
def admin_set_password(payload: schemas.AdminSetPasswordRequest, db: Session = Depends(get_db)):
    """Mot de passe oublié : donne un nouveau mot de passe à un compte existant (sa collection, ses crédits et le reste ne changent pas).
    Tous ses appareils sont déconnectés : il se reconnecte avec le nouveau mot de passe. Le mot de passe n'est jamais écrit dans le journal."""
    user = db.query(User).filter_by(pseudo=payload.pseudo).first()
    if not user:
        raise HTTPException(status_code=404, detail="Utilisateur introuvable (le pseudo doit être exact : majuscules et accents compris)")
    user.password_hash = hash_password(payload.new_password)
    closed = db.query(sessions.UserSession).filter_by(user_id=user.id).delete()
    user.token = None
    db.commit()
    return {"status": "ok", "pseudo": user.pseudo, "appareils_deconnectes": closed}


@app.post("/admin/set-test-account", dependencies=[Depends(require_admin)])
def admin_set_test_account(payload: schemas.AdminSetTestAccountRequest, db: Session = Depends(get_db)):
    """Marque (ou démarque) un compte comme compte de test :
    packs illimités, exclu du classement. N'affecte en rien les autres comptes."""
    user = db.query(User).filter_by(pseudo=payload.pseudo).first()
    if not user:
        raise HTTPException(status_code=404, detail="Utilisateur introuvable")
    user.is_test = payload.is_test
    db.commit()
    return {"status": "ok", "pseudo": user.pseudo, "is_test": user.is_test}


@app.post("/admin/create-card", dependencies=[Depends(require_admin)])
def admin_create_card(payload: schemas.AdminCreateCardRequest, db: Session = Depends(get_db)):
    """Crée la carte d'une rareté donnée pour un joueur (si elle n'existe pas déjà),
    et peut en offrir directement un exemplaire à un compte."""
    try:
        tier = Tier(payload.tier)
    except ValueError:
        raise HTTPException(status_code=400, detail="tier doit être : " + ", ".join(game_logic.TIER_ORDER))
    player = db.query(Player).filter_by(name=payload.player_name).first()
    if not player:
        raise HTTPException(status_code=404, detail="Joueur introuvable")
    if (game_logic.card_kind(player) in ("trophee", "prisme", "couronne")) != (tier == Tier.saison):
        raise HTTPException(status_code=400, detail="La rareté « saison » est réservée aux trophées de saison (créés automatiquement à la clôture d'une saison), et un trophée n'existe qu'en rareté « saison »")
    card = db.query(Card).filter_by(player_id=player.id, tier=tier).first()
    created = False
    if not card:
        card = Card(player_id=player.id, tier=tier, vitesse=0, tir=0,
                    note=game_logic.SPECIAL_BASE_NOTE if tier == Tier.speciale else None)
        db.add(card)
        db.flush()
        created = True
    granted_to = None
    if payload.grant_to_pseudo:
        user = db.query(User).filter_by(pseudo=payload.grant_to_pseudo).first()
        if not user:
            raise HTTPException(status_code=404, detail="Utilisateur introuvable pour grant_to_pseudo")
        game_logic.get_or_create_owned(db, user, card).quantity += payload.quantity
        granted_to = user.pseudo
    db.commit()
    return {"status": "ok", "created": created, "card_id": card.id, "granted_to": granted_to, "quantity": payload.quantity if granted_to else 0}


# Carte unique (13/11/2026) : une nouvelle personne (joueur ou fan) qui n'existe que dans UNE rareté, au choix. Aucune autre variante n'est créée,
# ni à la création ni plus tard : ni commune / rare / secrète, ni série Édition Noire, ni spéciale du vendredi, ni épique d'un premier but,
# ni légendaire de l'homme du match (Player.unique_card). Elle se comporte ensuite comme toute carte de sa rareté (packs, match, marché…).
UNIQUE_CARD_TIERS = ["commune", "rare", "epique", "legendaire", "speciale", "halloween", "noel"] + list(game_logic.CUSTOM_EDITION_SLOTS)


@app.post("/admin/create-unique-card", dependencies=[Depends(require_admin)])
def admin_create_unique_card(payload: schemas.AdminCreateUniqueCardRequest, db: Session = Depends(get_db)):
    """Crée une personne (joueur ou fan) avec UNE seule carte, dans la rareté choisie, sans aucune autre variante (voir UNIQUE_CARD_TIERS)."""
    name = " ".join((payload.name or "").split())
    tier = (payload.tier or "").strip().lower().replace("é", "e")
    if not name:
        raise HTTPException(status_code=400, detail="Donne un nom à la carte")
    if db.query(Player).filter(func.lower(Player.name) == name.lower()).first():
        raise HTTPException(status_code=400, detail="« %s » existe déjà (joueur ou carte)" % name)
    if tier not in UNIQUE_CARD_TIERS:
        raise HTTPException(status_code=400, detail="Rareté « %s » impossible pour une carte unique (%s)" % (payload.tier, ", ".join(UNIQUE_CARD_TIERS)))
    try:
        poste = game_logic.normalize_poste(payload.poste or "X")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if poste.upper() in ("MASCOTTE", "EQUIPEMENT", "STADE", "MOMENT", "ECUSSON", "NUMEROTEE", "TROPHEE", "COMMUNAUTE", "PRISME", "COURONNE"):
        raise HTTPException(status_code=400, detail="Une carte unique est un joueur ou un fan (poste GB, DEF, MC, ATT, X ou FAN)")
    user = None
    if payload.grant_to_pseudo:
        user = db.query(User).filter_by(pseudo=payload.grant_to_pseudo.strip()).first()
        if user is None:
            raise HTTPException(status_code=404, detail="Utilisateur introuvable pour « Offrir à »")
    player = Player(name=name, poste=poste, photo_url=_photo_path(payload.photo_url) or None, numero=(payload.numero or None), surnom=(payload.surnom or None), unique_card=True)
    db.add(player); db.flush()
    card = Card(player_id=player.id, tier=Tier(tier), vitesse=0, tir=0, note=game_logic.SPECIAL_BASE_NOTE if tier == "speciale" else None)
    db.add(card); db.flush()
    if user is not None:
        game_logic.get_or_create_owned(db, user, card).quantity += 1
    db.commit()
    return {"status": "ok", "name": name, "poste": poste, "tier": tier, "card_id": card.id, "note": game_logic.card_note(player, tier, card) if game_logic.card_kind(player) == "joueur" else None,
            "granted_to": user.pseudo if user else None}


@app.post("/admin/create-mascot", dependencies=[Depends(require_admin)])
def admin_create_mascot(payload: schemas.AdminCreateMascotRequest, db: Session = Depends(get_db)):
    """Crée la mascotte du club : une carte « Mascotte » dans les 4 raretés de packs (commune, rare, épique,
    légendaire), plus sa carte secrète. Elle a son propre emplacement « Loup » en 1v1 (des crédits après chaque match, game_logic.LOUP_CREDITS_BY_TIER),
    distinct de l'emplacement Fan. Peut être relancée sans risque : elle ne crée que ce qui manque, et passe
    une ancienne mascotte « FAN/Mascotte » au nouveau format."""
    player = db.query(Player).filter_by(name=payload.name).first()
    created_player = False
    if player is None:
        player = Player(name=payload.name, poste="MASCOTTE")
        db.add(player)
        db.flush()
        created_player = True
    elif game_logic.card_kind(player) != "mascotte":
        raise HTTPException(status_code=400, detail="Ce nom est déjà celui d'un joueur de l'effectif : choisis un autre nom pour la mascotte")
    else:
        player.poste = "MASCOTTE"        # ancien format « FAN/Mascotte » -> nouveau

    created, cards = [], []
    for tier in (Tier.commune, Tier.rare, Tier.epique, Tier.legendaire):
        card = db.query(Card).filter_by(player_id=player.id, tier=tier).first()
        if card is None:
            card = Card(player_id=player.id, tier=tier, vitesse=0, tir=0)
            db.add(card)
            db.flush()
            created.append(tier.value)
        cards.append(card)

    granted_to = None
    if payload.grant_to_pseudo:
        user = db.query(User).filter_by(pseudo=payload.grant_to_pseudo).first()
        if not user:
            raise HTTPException(status_code=404, detail="Utilisateur introuvable pour grant_to_pseudo")
        for card in cards:
            game_logic.get_or_create_owned(db, user, card).quantity += 1
        granted_to = user.pseudo

    db.commit()
    game_logic.ensure_secret_cards(db)         # sa carte secrète (fusion) est créée aussi
    if created_player:
        push.safe(db, push.notify_all, "cards", "Nouvelle carte : %s 🐺" % player.name,
                  "La mascotte du club est arrivée dans les packs.", url="/#collection", tag="cards")
    return {"status": "ok", "mascot": player.name, "player_created": created_player,
            "cards_created": created, "granted_to": granted_to}


@app.post("/admin/create-equipment", dependencies=[Depends(require_admin)])
def admin_create_equipment(payload: schemas.AdminCreateEquipmentRequest, db: Session = Depends(get_db)):
    """Crée les cartes Équipement (bonus d'équipe en 1v1 : +1 % commune, +2 % rare, +3 % épique, +5 % légendaire).
    Sans `items`, crée la liste officielle du club. Relançable sans risque : ne crée que ce qui manque.
    Avec `items` : [{name, tier}] pour en ajouter d'autres plus tard."""
    items = [(i.name.strip(), i.tier) for i in payload.items] if payload.items else list(game_logic.EQUIPMENT_CATALOG)
    for name, tier in items:
        if not name:
            raise HTTPException(status_code=400, detail="Un équipement n'a pas de nom")
        try:
            Tier(tier)
        except ValueError:
            raise HTTPException(status_code=400, detail="Rareté inconnue pour « %s » : %s (commune, rare, gold, secrete, speciale, epique, legendaire)" % (name, tier))
    user = None
    if payload.grant_to_pseudo:
        user = db.query(User).filter_by(pseudo=payload.grant_to_pseudo).first()
        if not user:
            raise HTTPException(status_code=404, detail="Utilisateur introuvable pour grant_to_pseudo")

    created, cards = [], []
    for name, tier in items:
        player = db.query(Player).filter_by(name=name).first()
        if player is None:
            player = Player(name=name, poste="EQUIPEMENT")
            db.add(player)
            db.flush()
        elif not game_logic.is_equipment(player):
            raise HTTPException(status_code=400, detail="« %s » est déjà le nom d'un joueur ou d'une autre carte : choisis un autre nom" % name)
        card = db.query(Card).filter_by(player_id=player.id, tier=Tier(tier)).first()
        if card is None:
            card = Card(player_id=player.id, tier=Tier(tier), vitesse=0, tir=0)
            db.add(card)
            db.flush()
            created.append("%s (%s)" % (name, tier))
        cards.append(card)
    if user:
        for card in cards:
            game_logic.get_or_create_owned(db, user, card).quantity += 1
    db.commit()
    if created:
        names = ", ".join(created[:4]) + ("…" if len(created) > 4 else "")
        push.safe(db, push.notify_all, "cards", "%d nouvelle%s carte%s équipement 🎒" % (len(created), "s" if len(created) > 1 else "", "s" if len(created) > 1 else ""),
                  names, url="/#collection", tag="cards")
    return {"status": "ok", "cards_created": created, "already_existing": len(cards) - len(created),
            "granted_to": user.pseudo if user else None}


@app.post("/admin/reset-1v1", dependencies=[Depends(require_admin)])
def admin_reset_1v1(payload: schemas.AdminReset1v1Request, db: Session = Depends(get_db)):
    """Efface des matchs 1v1 (ceux des comptes de test, ou tous) et recalcule l'Elo à partir des matchs restants.
    Par défaut en ESSAI À BLANC (dry_run: true) : la réponse montre ce qui serait supprimé, sans rien changer.
    Les classements « cartes stars » et les prochaines cartes spéciales se recalculent d'eux-mêmes (ils lisent ces matchs).
    Les crédits et les packs gagnés pendant ces matchs ne sont PAS repris (voir grant-credits)."""
    if payload.scope not in ("test", "all", "none"):
        raise HTTPException(status_code=400, detail="scope doit être « test », « all » ou « none »")
    return duel_engine.reset_duels(db, payload.scope, payload.recompute_elo, payload.dry_run)


@app.post("/admin/run-weekly-specials", dependencies=[Depends(require_admin)])
def admin_run_weekly_specials(payload: schemas.AdminRunWeeklyRequest, db: Session = Depends(get_db)):
    """Lance À LA MAIN la tâche du vendredi 17h sur les N derniers jours de matchs 1v1 (essai ou rattrapage).
    Avec dry_run=true : montre qui gagnerait, sans rien créer. Ne décale pas le vrai créneau du vendredi."""
    now = datetime.utcnow()
    return weekly.run_weekly_specials(db, now - timedelta(days=payload.days), now, dry_run=payload.dry_run)


@app.post("/admin/push-broadcast", dependencies=[Depends(require_admin)])
def admin_push_broadcast(payload: schemas.AdminPushBroadcastRequest, db: Session = Depends(get_db)):
    """Envoie une notification de ton choix à tous les appareils abonnés, ou à un seul compte (pseudo).
    Elle part dans la minute, même la nuit, sans compter dans le plafond quotidien."""
    if payload.pseudo:
        user = db.query(User).filter_by(pseudo=payload.pseudo).first()
        if not user:
            raise HTTPException(status_code=404, detail="Utilisateur introuvable")
        ids = [user.id]
    else:
        ids = [r[0] for r in db.query(PushSubscription.user_id).distinct().all()]
    queued = push.notify_users(db, ids, "admin", payload.title, payload.body, url=payload.url, tag="admin", force=True)
    db.commit()
    return {"status": "ok", "queued": queued, "devices_reached_by_name": len(ids)}


@app.post("/admin/delete-card", dependencies=[Depends(require_admin)])
def admin_delete_card(payload: schemas.AdminDeleteCardRequest, db: Session = Depends(get_db)):
    """Supprime UNE carte précise (un tier d'un joueur), sans toucher au reste
    de son effectif. Utile par ex. pour retirer les versions rares des Fan."""
    try:
        tier = Tier(payload.tier)
    except ValueError:
        raise HTTPException(status_code=400, detail="tier doit être : " + ", ".join(game_logic.TIER_ORDER))
    card = (
        db.query(Card).join(Player)
        .filter(Player.name == payload.player_name, Card.tier == tier)
        .first()
    )
    if not card:
        raise HTTPException(status_code=404, detail="Carte introuvable pour ce joueur/tier")
    purge_card_rows(db, [card.id])
    db.flush()
    db.delete(card)
    db.commit()
    return {"status": "ok", "deleted": payload.player_name + " (" + payload.tier + ")"}


@app.post("/admin/update-card-stats", dependencies=[Depends(require_admin)])
def admin_update_card_stats(payload: schemas.AdminUpdateCardStatsRequest, db: Session = Depends(get_db)):
    try:
        tier = Tier(payload.tier)
    except ValueError:
        raise HTTPException(status_code=400, detail="tier doit être : " + ", ".join(game_logic.TIER_ORDER))
    card = (
        db.query(Card)
        .join(Player)
        .filter(Player.name == payload.player_name, Card.tier == tier)
        .first()
    )
    if not card:
        raise HTTPException(status_code=404, detail="Carte introuvable pour ce joueur/tier")
    card.vitesse = payload.vitesse
    card.tir = payload.tir
    db.commit()
    return {"status": "ok", "card_id": card.id, "vitesse": card.vitesse, "tir": card.tir}


@app.post("/admin/grant-legendary", dependencies=[Depends(require_admin)])
def admin_grant_legendary(payload: schemas.AdminGrantLegendaryRequest, db: Session = Depends(get_db)):
    player = db.query(Player).filter_by(name=payload.player_name).first()
    if not player:
        raise HTTPException(status_code=404, detail="Joueur introuvable")

    legend = db.query(Card).filter_by(player_id=player.id, tier=Tier.legendaire).first()
    if not legend:
        legend = Card(player_id=player.id, tier=Tier.legendaire, vitesse=payload.vitesse, tir=payload.tir)
        db.add(legend)
        db.flush()
    else:
        legend.vitesse = payload.vitesse
        legend.tir = payload.tir

    granted_to = None
    if payload.grant_to_pseudo:
        user = db.query(User).filter_by(pseudo=payload.grant_to_pseudo).first()
        if not user:
            raise HTTPException(status_code=404, detail="Utilisateur introuvable pour grant_to_pseudo")
        owned = game_logic.get_or_create_owned(db, user, legend)
        owned.quantity += 1
        granted_to = user.pseudo

    db.commit()
    return {"status": "ok", "card_id": legend.id, "granted_to": granted_to}


class AdminResetMissionsRequest(BaseModel):
    pseudo: str


@app.post("/admin/reset-missions", dependencies=[Depends(require_admin)])
def admin_reset_missions(payload: AdminResetMissionsRequest, db: Session = Depends(get_db)):
    """Remet à zéro la série de connexion et les missions du jour d'un joueur (pour tes essais). Ne touche ni à ses crédits ni à ses packs."""
    user = db.query(User).filter_by(pseudo=payload.pseudo).first()
    if not user:
        raise HTTPException(status_code=404, detail="Utilisateur introuvable")
    row = db.query(missions.UserDaily).filter_by(user_id=user.id).first()
    if row:
        db.delete(row)
        db.commit()
    return {"status": "ok", "pseudo": user.pseudo}


@app.post("/admin/grant-credits", dependencies=[Depends(require_admin)])
def admin_grant_credits(payload: schemas.AdminGrantCreditsRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter_by(pseudo=payload.pseudo).first()
    if not user:
        raise HTTPException(status_code=404, detail="Utilisateur introuvable")
    credit_log.add(user, payload.amount, "Administration")
    db.commit()
    return {"status": "ok", "pseudo": user.pseudo, "credits_total": user.credits}


@app.post("/admin/grant-packs", dependencies=[Depends(require_admin)])
def admin_grant_packs(payload: schemas.AdminGrantPacksRequest, db: Session = Depends(get_db)):
    """
    Ajoute des packs à un joueur SANS toucher au cap de 3 packs gratuits —
    ils atterrissent dans ses jetons (illimités), utilisables à tout moment.
    pack_type : classique (défaut), rare, epique ou legendaire.
    Idéal pour offrir des packs aux supporters présents un jour de match.
    """
    spec = game_logic.PACK_TYPES.get(payload.pack_type)
    if not spec:
        raise HTTPException(status_code=400, detail="pack_type doit être classique, rare, epique, legendaire, ultra ou match")
    user = db.query(User).filter_by(pseudo=payload.pseudo).first()
    if not user:
        raise HTTPException(status_code=404, detail="Utilisateur introuvable")
    field = spec["token_field"]
    setattr(user.pack_state, field, getattr(user.pack_state, field) + payload.count)
    db.commit()
    return {"status": "ok", "pseudo": user.pseudo, "pack_type": payload.pack_type, "pack_tokens": pack_tokens_out(user)}

# ------------------------------------------------- Démarrage + tâches planifiées ----

def _tick(fn):
    db = SessionLocal()
    try:
        fn(db)
    except Exception as exc:                # une erreur ici ne doit jamais faire tomber le site
        db.rollback()
        print("Tâche de fond : erreur ignorée :", exc)
    finally:
        db.close()


def _background_tick():
    _tick(weekly.check_and_run)             # cartes spéciales du vendredi 17h
    _tick(auctions.tick)                    # fin des enchères
    _tick(club_auctions.tick)               # enchères du club : résultats, lot du jour à 17h00 (à partir de la date de démarrage)
    _tick(advent.tick)                      # calendrier de l'avent : notification du matin (8 h)
    _tick(loup.tick)                        # le Loup : annonce des nuits de pleine lune (la veille 18 h, le jour 8 h)
    _tick(every_card.tick)                   # comptes « toutes les cartes » : chaque nouvelle carte donnée tout de suite
    _tick(motm.tick)                        # fin des votes « homme du match » (24 h)
    _tick(suspensions.backfill)             # cartons d'un match déjà enregistré sans suspension (encore dans leur délai)
    _tick(stats_center.tick)                # radar des statistiques : comparaison aux joueurs actifs refaite une fois par jour (dès 5 h)
    _tick(art_cards.tick)                   # cartes Art : la carte d'un joueur dont l'image vient d'être posée
    _tick(communaute.tick)                  # cartes de la communauté : résultat du vote du jour (20 h)
    _tick(draft.tick)                       # mode draft : parties abandonnées, tours écoulés
    _tick(draft_week.tick)                  # semaine draft du mois : tirage, annonce 48 h avant, ouverture, podium à la fermeture
    _tick(banque.tick)                      # banque des joueurs : échéances des prêts (dette), rappels
    _tick(credit_log.tick)                  # historique des crédits : lignes de plus de 90 jours effacées
    _tick(backup.tick)                      # sauvegarde automatique (une fois par jour, à partir de 4h)
    _tick(battlepass.tick)                  # étoiles du Pass de la saison qui vient de finir
    _tick(tournament.tick)                  # tournoi mensuel : tirage, tours de 24 h, forfaits, cagnotte
    _tick(seasons.run_scheduled)            # fin de saison 1v1 (chaque 1er du mois) : podium, récompenses, Elo remis à zéro
    if push.AVAILABLE:
        _tick(push.check_packs)             # packs gratuits prêts
        _tick(push.check_editions)          # annonce d'une édition limitée (début, dernier jour)
        _tick(push.process_outbox)          # envoi des notifications en attente


async def _weekly_loop():
    """Toutes les minutes : cartes spéciales du vendredi 17h, puis notifications."""
    while True:
        try:
            await asyncio.get_running_loop().run_in_executor(None, _background_tick)
        except Exception as exc:
            print("Tâche de fond : erreur ignorée :", exc)
        await asyncio.sleep(60)


@app.on_event("startup")
async def _startup():
    db = SessionLocal()
    try:
        created = game_logic.ensure_secret_cards(db)      # chaque joueur / fan / mascotte a sa carte secrète
        if created:
            print("Cartes secrètes créées :", created)
    except Exception as exc:
        print("Cartes secrètes : erreur ignorée au démarrage :", exc)
    finally:
        db.close()
    db = SessionLocal()
    try:
        game_logic.lower_legendary_notes(db)              # légendaires de 95 à 90 : -5 sur leur propre note, une seule fois
    except Exception:
        db.rollback()
    finally:
        db.close()
    db = SessionLocal()
    try:
        n = game_logic.backfill_epic_assists(db)          # passes décisives (10/12/2026) : épique des passeurs des matchs déjà joués, une seule fois
        if n:
            print("Épiques créées pour les passeurs :", n)
    except Exception as exc:
        db.rollback(); print("Épiques des passeurs : erreur ignorée au démarrage :", exc)
    finally:
        db.close()
    db = SessionLocal()
    try:
        n = photo_renames.run_once(db)                    # photos renommées (25/11/2026) : les cartes suivent leurs nouveaux noms, une seule fois
        if n:
            print("Photos renommées : %d adresses mises à jour" % n)
    except Exception as exc:
        db.rollback(); print("Photos renommées : erreur ignorée au démarrage :", exc)
    finally:
        db.close()
    db = SessionLocal()
    try:
        n = art_cards.webp_once(db)                       # images des cartes Art en .webp (09/12/2026), une seule fois
        if n:
            print("Cartes Art : %d images passées en .webp" % n)
    except Exception as exc:
        db.rollback(); print("Cartes Art .webp : erreur ignorée au démarrage :", exc)
    finally:
        db.close()
    tactic_trends.run_backfill(SessionLocal)              # tendances des tactiques : reprise des anciens matchs (une seule fois)
    loup.run_backfill(SessionLocal)                       # la meute : matchs déjà joués avec un Loup (une seule fois)
    comeback.run_backfill(SessionLocal)                   # bonus de retour : dernier jour de visite repris des connexions (une seule fois)
    asyncio.create_task(_weekly_loop())
