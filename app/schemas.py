from typing import List, Optional

from pydantic import BaseModel, Field


class RegisterRequest(BaseModel):
    pseudo: str = Field(min_length=2, max_length=24)
    password: str = Field(min_length=4, max_length=72)
    referral_code: Optional[str] = Field(default=None, max_length=12)      # code d'invitation d'un parrain (facultatif)
    src: Optional[str] = Field(default=None, max_length=40)                # d'où vient le compte (ex. « affiche » : ?src=affiche du QR code)


class LoginRequest(BaseModel):
    pseudo: str
    password: str


class OpenPackRequest(BaseModel):
    use_shop_token: bool = False          # ancien paramètre : équivaut à pack_type="classique"
    pack_type: Optional[str] = None       # None = pack gratuit ; sinon classique / rare / epique / legendaire / joueur
    player_pack_id: Optional[str] = None  # pack_type « joueur » : le pack joueur de la réserve à ouvrir (player_packs)
    edition_pack_id: Optional[str] = None # pack_type « edition » : le pack d'édition du Pass à ouvrir (edition_packs)


class SellDuplicateRequest(BaseModel):
    card_id: str
    all: bool = False          # vendre TOUS les doublons de cette carte (on garde 1 exemplaire)


class CreateListingRequest(BaseModel):
    card_id: str
    price: int = Field(gt=0)
    evolved: bool = False        # vendre sa copie évoluée (niveau) plutôt qu'un doublon normal ; la dernière copie part toujours avec son niveau


class BuyShopItemRequest(BaseModel):
    item: str
    quantity: int = 1                     # plusieurs packs du même type en un clic (1 à game_logic.SHOP_MAX_QTY), tout ou rien


# ------------------------------------------------------- Équipes & duels -----

class TeamSlotEntry(BaseModel):
    card_id: str
    slot_category: str  # GB / DEF / MC / ATT


class TeamPayload(BaseModel):
    formation: str                      # "2-1-1" | "1-2-1" | "1-1-2"
    tactic: str                         # "pressing" | "possession" | "contre"
    slots: List[TeamSlotEntry]          # 5 cartes, chacune avec son emplacement
    captain_card_id: Optional[str] = None
    fan_card_id: Optional[str] = None
    equipment_card_ids: List[str] = []   # 1 carte Équipement au maximum (bonus d'équipe)
    mascot_card_id: Optional[str] = None  # carte Loup (la mascotte) : emplacement distinct du Fan
    referee_bid: int = Field(default=0, ge=0, le=1000000)   # enveloppe pour l'arbitre (crédits, 0 = aucune) : le plus gros montant gagne +2 % (duel_engine.REFEREE_BONUS)


class CreateProposalRequest(TeamPayload):
    stake: int = Field(ge=1, le=10)


# ----------------------------------------------------------- Admin -----

class AdminDeleteUserRequest(BaseModel):
    pseudo: str


class AdminDeletePlayerRequest(BaseModel):
    player_name: str


class AdminCreateCardRequest(BaseModel):
    player_name: str
    tier: str  # "commune" | "rare" | "gold" | "secrete" | "speciale" | "epique" | "legendaire"
    grant_to_pseudo: Optional[str] = None
    quantity: int = Field(default=1, ge=1, le=500)       # nombre d'exemplaires offerts (1 par défaut)


class AdminCreateUniqueCardRequest(BaseModel):
    name: str
    tier: str
    poste: str = "X"                     # GB, DEF, MC, ATT, X ou FAN
    photo_url: Optional[str] = None
    numero: Optional[str] = None
    surnom: Optional[str] = None
    grant_to_pseudo: Optional[str] = None


class AdminDeleteCardRequest(BaseModel):
    player_name: str
    tier: str  # "commune" | "rare" | "epique" | "legendaire"


class AdminSetPlayerPhotoRequest(BaseModel):
    player_name: str
    photo_url: str  # ex: "/photos/mathis.jpg" ou une URL complète ; "" pour retirer
    tier: Optional[str] = None  # sans tier : photo par défaut du joueur ; avec tier ("commune", "rare", "speciale"...) : photo de cette rareté seulement


class AdminSetPasswordRequest(BaseModel):
    pseudo: str
    new_password: str = Field(min_length=4, max_length=72)     # mêmes limites qu'à la création d'un compte


class AdminSetTestAccountRequest(BaseModel):
    pseudo: str
    is_test: bool = True


class AdminSetPlayerPosteRequest(BaseModel):
    player_name: str
    poste: str  # ATT, MC, DEF, GB (ou X / FAN...)


class BulkNoteEntry(BaseModel):
    player_name: str
    note_attaquant: int = Field(default=50, ge=0, le=99)
    note_milieu: int = Field(default=50, ge=0, le=99)
    note_defenseur: int = Field(default=50, ge=0, le=99)
    note_gardien: int = Field(default=50, ge=0, le=99)


class AdminSetNotesBulkRequest(BaseModel):
    notes: List[BulkNoteEntry]


class BulkPosteEntry(BaseModel):
    player_name: str
    poste: str


class AdminSetPostesBulkRequest(BaseModel):
    postes: List[BulkPosteEntry]


class AdminSetPlayerNotesRequest(BaseModel):
    player_name: str
    note_attaquant: Optional[int] = Field(default=None, ge=0, le=99)
    note_milieu: Optional[int] = Field(default=None, ge=0, le=99)
    note_defenseur: Optional[int] = Field(default=None, ge=0, le=99)
    note_gardien: Optional[int] = Field(default=None, ge=0, le=99)


class GoalEntry(BaseModel):
    player_name: str
    count: int = Field(default=1, ge=1)


class AssistEntry(BaseModel):
    player_name: str
    count: int = Field(default=1, ge=1)


class MomentEntry(BaseModel):
    player_name: str         # le joueur qui a fait l'action
    action: str              # "Petit pont", "Dribble", "Sauvetage", "Fausse touche"...


class AdminRecordMatchRequest(BaseModel):
    date: str  # "2026-10-12"
    opponent: str
    score_us: int = Field(ge=0)
    score_them: int = Field(ge=0)
    buteurs: List[GoalEntry] = []
    passeurs: List[AssistEntry] = []
    homme_du_match: Optional[str] = None
    lineup: List[str] = []          # joueurs ayant joué ce match (pour matches_joues)
    cartons_jaunes: List[str] = []
    cartons_rouges: List[str] = []
    stade: Optional[str] = None     # nom du stade ; sa carte (commune) est créée s'il n'existe pas encore
    moments: List["MomentEntry"] = []   # moments mémorables : chacun crée une carte GOLD
    open_vote: bool = False             # match officiel : ouvre le vote « homme du match » (24 h) parmi les joueurs présents


class CrestEntry(BaseModel):
    name: str                       # le nom du club adverse (ex. « AS Saint-Étienne »)
    photo_url: Optional[str] = None # l'image de l'écusson (ex. /photos/asse.webp), facultative


class FreeCardEntry(BaseModel):
    name: str                       # ex. « Blessure à l'entraînement — Intel », « Gourde dorée »
    kind: str = "evenement"         # evenement, equipement, fan, mascotte, stade
    tier: str = "gold"              # commune, rare, gold, epique, legendaire, halloween, noel, ed1…ed12
    photo_url: Optional[str] = None


class AdminCreateFreeCardsRequest(BaseModel):
    cards: List[FreeCardEntry] = []  # cartes libres (pas des joueurs) : événements, équipements, fans, mascottes, stades


class AdminSiteBannerRequest(BaseModel):
    text: str = ""                   # le message (vide : plus de bandeau)
    style: str = "info"              # info, fete, alerte
    enabled: bool = True


class AdminCreateCrestsRequest(BaseModel):
    clubs: List[CrestEntry] = []    # chaque club crée une carte GOLD « écusson » (carte de collection)


class AdminCreateGoldRequest(BaseModel):
    moments: List[MomentEntry] = []     # chaque moment (joueur + action) crée une carte GOLD, sans match
    date: Optional[str] = None          # AAAA-MM-JJ, sert seulement à distinguer deux moments identiques (aujourd'hui par défaut)


class AdminUpdateCardStatsRequest(BaseModel):
    player_name: str
    tier: str  # "commune" | "rare" | "epique" | "legendaire"
    vitesse: int = Field(ge=0, le=99)
    tir: int = Field(ge=0, le=99)


class AdminGrantLegendaryRequest(BaseModel):
    player_name: str
    vitesse: int = Field(default=0, ge=0, le=99)  # n'est plus utilisé (note unique par rareté)
    tir: int = Field(default=0, ge=0, le=99)      # n'est plus utilisé (note unique par rareté)
    grant_to_pseudo: Optional[str] = None  # si fourni, donne aussi 1 exemplaire à ce joueur


class AdminGrantCreditsRequest(BaseModel):
    pseudo: str
    amount: int


class AdminGrantPacksRequest(BaseModel):
    pseudo: str
    count: int = Field(gt=0)  # ajoutés aux jetons, hors cap des 3 packs gratuits
    pack_type: str = "classique"  # classique / rare / epique / legendaire / ultra / match


class AdminDeleteMatchRequest(BaseModel):
    """Identifie le match réel à annuler : soit son id, soit sa date + son adversaire."""
    match_id: Optional[str] = None
    date: Optional[str] = None       # "2026-10-12"
    opponent: Optional[str] = None


class AdminAddUpcomingMatchRequest(BaseModel):
    date: str                        # "2026-10-12" ou "2026-10-12 14:30"
    opponent: str
    location: Optional[str] = None


class AdminDeleteUpcomingMatchRequest(BaseModel):
    upcoming_id: Optional[str] = None
    date: Optional[str] = None
    opponent: Optional[str] = None


class AdminCreateMascotRequest(BaseModel):
    name: str = "Le Loup"                       # nom affiché sur les cartes
    grant_to_pseudo: Optional[str] = None       # si fourni : offre 1 exemplaire de chaque rareté à ce compte


class EquipmentItem(BaseModel):
    name: str
    tier: str = "commune"           # commune | rare | epique | legendaire


class AdminCreateEquipmentRequest(BaseModel):
    items: Optional[List[EquipmentItem]] = None     # vide : crée la liste officielle du club
    grant_to_pseudo: Optional[str] = None           # offre 1 exemplaire de chaque carte traitée à ce compte


class UnlockSecretRequest(BaseModel):
    card_id: str


class AdminRunWeeklyRequest(BaseModel):
    days: int = Field(default=7, ge=1, le=60)       # fenêtre de matchs 1v1 examinée (les N derniers jours)
    dry_run: bool = False                           # True : montre qui gagnerait, sans rien créer


class PushKeys(BaseModel):
    p256dh: str = Field(min_length=20, max_length=200)
    auth: str = Field(min_length=8, max_length=100)


class PushSubscribeRequest(BaseModel):
    endpoint: str = Field(min_length=20, max_length=1000)
    keys: PushKeys


class PushUnsubscribeRequest(BaseModel):
    endpoint: str = Field(min_length=20, max_length=1000)


class PushPrefsRequest(BaseModel):
    packs: Optional[bool] = None
    cards: Optional[bool] = None
    duels: Optional[bool] = None
    market: Optional[bool] = None


class AdminPushBroadcastRequest(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    body: str = Field(min_length=1, max_length=250)
    url: str = "/"
    pseudo: Optional[str] = None       # vide : tous les appareils abonnés


class AdminCreatePlayerRequest(BaseModel):
    name: str
    poste: str = "X"                       # ATT, MC, DEF, GB, X (pas encore défini) ou FAN (FAN/Rôle possible)
    photo_url: Optional[str] = None        # ex. "/photos/mathis.jpg"
    with_rare: Optional[bool] = None       # carte rare ? par défaut : oui pour un joueur, non pour un fan
    grant_to_pseudo: Optional[str] = None  # offre 1 exemplaire de chaque carte créée à ce compte
    force: bool = False                    # True : crée même si un nom très proche existe (Léo / Leo)
    numero: Optional[str] = None           # numéro de maillot (1 à 3 chiffres, ex. "10" ou "007")
    surnom: Optional[str] = None           # surnom, écrit sur la carte secrète


class AdminReset1v1Request(BaseModel):
    scope: str = "test"            # "test" : les matchs où un compte de test a joué ; "all" : tous les matchs ; "none" : aucun (recalcule seulement l'Elo)
    recompute_elo: bool = True     # recalcule l'Elo de tout le monde à partir des matchs qui restent
    dry_run: bool = True           # True (par défaut) : montre ce qui serait fait, sans rien modifier


class AdminCreateEditionCardsRequest(BaseModel):
    edition: str                         # "halloween" ou "noel"
    players: List[str]                   # les joueurs et fans qui ont une carte dans cette édition (noms exacts)
    grant_to_pseudo: Optional[str] = None   # offre 1 exemplaire de chaque carte de la liste à ce compte


class AdminSetEditionDatesRequest(BaseModel):
    edition: str
    start: Optional[str] = None          # "AAAA-MM-JJ" : premier jour où les cartes sortent des packs
    end: Optional[str] = None            # "AAAA-MM-JJ" : dernier jour (compris)
    reset: bool = False                  # True : revient aux dates d'origine


class AdminPlayerInfoItem(BaseModel):
    name: str                              # le prénom tel qu'il est dans le jeu (majuscules et accents sans importance)
    numero: Optional[str] = None           # numéro de maillot ; absent = on n'y touche pas ; "" = on l'efface
    surnom: Optional[str] = None           # surnom ; absent = on n'y touche pas ; "" = on l'efface


class AdminSetPlayerInfoRequest(BaseModel):
    players: List[AdminPlayerInfoItem]
    dry_run: bool = False                  # True : montre ce qui serait changé sans rien enregistrer
