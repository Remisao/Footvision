"""Client REST optimisé pour football-data.org (plan gratuit : 12 compétitions, 10 req/min).

Relie intelligemment les clubs football-data.org avec l'historique football-data.co.uk
(et précharge les équipes/alias/matchs en mémoire pour une exécution rapide sur Neon).
"""

import re
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Set, Tuple

import httpx
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.db_models import Competition, Match, Team, TeamAlias
from app.services.ingestion.cache import (
    get_cached_payload,
    log_sync,
    respect_rate_limit,
    set_cached_payload,
)

# Les 12 compétitions couvertes gratuitement par football-data.org (vérifié fin 2026)
FREE_COMPETITIONS = [
    {"code": "PL", "name": "Premier League", "country": "England", "priority": 1, "co_uk": "E0"},
    {"code": "PD", "name": "La Liga", "country": "Spain", "priority": 2, "co_uk": "SP1"},
    {"code": "BL1", "name": "Bundesliga", "country": "Germany", "priority": 3, "co_uk": "D1"},
    {"code": "SA", "name": "Serie A", "country": "Italy", "priority": 4, "co_uk": "I1"},
    {"code": "FL1", "name": "Ligue 1", "country": "France", "priority": 5, "co_uk": "F1"},
    {"code": "CL", "name": "UEFA Champions League", "country": "Europe", "priority": 6, "co_uk": None},
    {"code": "PPL", "name": "Primeira Liga", "country": "Portugal", "priority": 7, "co_uk": "P1"},
    {"code": "DED", "name": "Eredivisie", "country": "Netherlands", "priority": 8, "co_uk": "N1"},
    {"code": "ELC", "name": "Championship", "country": "England", "priority": 9, "co_uk": "E1"},
    {"code": "BSA", "name": "Brasileirão Série A", "country": "Brazil", "priority": 10, "co_uk": "BRA"},
    {"code": "EC", "name": "UEFA Euro", "country": "Europe", "priority": 11, "co_uk": None},
    {"code": "WC", "name": "FIFA World Cup", "country": "World", "priority": 12, "co_uk": None},
]

# Championnats additionnels couverts gratuitement par football-data.co.uk (et openfootball quand disponible)
EXTRA_COMPETITIONS = [
    # Ligues européennes principales (CSV complets : corners, cartons, tirs, xG, cotes)
    {"code": "SC0", "name": "Scottish Premiership", "country": "Scotland", "region": "Europe", "priority": 13, "co_uk": "SC0", "has_halftime": True, "has_referee": True},
    {"code": "B1", "name": "Jupiler Pro League", "country": "Belgium", "region": "Europe", "priority": 14, "co_uk": "B1", "has_halftime": True, "has_referee": False},
    {"code": "T1", "name": "Süper Lig", "country": "Turkey", "region": "Europe", "priority": 15, "co_uk": "T1", "has_halftime": True, "has_referee": False},
    {"code": "G1", "name": "Super League Greece", "country": "Greece", "region": "Europe", "priority": 16, "co_uk": "G1", "has_halftime": True, "has_referee": False},
    {"code": "SC1", "name": "Scottish Championship", "country": "Scotland", "region": "Europe", "priority": 25, "co_uk": "SC1", "has_halftime": True, "has_referee": True},
    {"code": "D2", "name": "2. Bundesliga", "country": "Germany", "region": "Europe", "priority": 26, "co_uk": "D2", "has_halftime": True, "has_referee": False},
    {"code": "I2", "name": "Serie B", "country": "Italy", "region": "Europe", "priority": 27, "co_uk": "I2", "has_halftime": True, "has_referee": False},
    {"code": "SP2", "name": "La Liga 2", "country": "Spain", "region": "Europe", "priority": 28, "co_uk": "SP2", "has_halftime": True, "has_referee": False},
    {"code": "F2", "name": "Ligue 2", "country": "France", "region": "Europe", "priority": 29, "co_uk": "F2", "has_halftime": True, "has_referee": False},
    {"code": "E2", "name": "EFL League One", "country": "England", "region": "Europe", "priority": 30, "co_uk": "E2", "has_halftime": True, "has_referee": True},
    {"code": "E3", "name": "EFL League Two", "country": "England", "region": "Europe", "priority": 31, "co_uk": "E3", "has_halftime": True, "has_referee": True},
    # Ligues mondiales extra (football-data.co.uk/new : résultats + cotes, sans corners/cartons)
    {"code": "ARG", "name": "Liga Profesional", "country": "Argentina", "region": "South America", "priority": 17, "co_uk": "ARG", "has_halftime": False, "has_referee": False},
    {"code": "NOR", "name": "Eliteserien", "country": "Norway", "region": "Europe", "priority": 18, "co_uk": "NOR", "has_halftime": False, "has_referee": False},
    {"code": "RUS", "name": "Russian Premier League", "country": "Russia", "region": "Europe", "priority": 19, "co_uk": "RUS", "has_halftime": False, "has_referee": False},
    {"code": "AUT", "name": "Austrian Bundesliga", "country": "Austria", "region": "Europe", "priority": 20, "co_uk": "AUT", "has_halftime": False, "has_referee": False},
    {"code": "DNK", "name": "Danish Superliga", "country": "Denmark", "region": "Europe", "priority": 21, "co_uk": "DNK", "has_halftime": False, "has_referee": False},
    {"code": "SWZ", "name": "Swiss Super League", "country": "Switzerland", "region": "Europe", "priority": 22, "co_uk": "SWZ", "has_halftime": False, "has_referee": False},
    {"code": "SWE", "name": "Allsvenskan", "country": "Sweden", "region": "Europe", "priority": 23, "co_uk": "SWE", "has_halftime": False, "has_referee": False},
    {"code": "POL", "name": "Ekstraklasa", "country": "Poland", "region": "Europe", "priority": 24, "co_uk": "POL", "has_halftime": False, "has_referee": False},
    {"code": "ROU", "name": "SuperLiga", "country": "Romania", "region": "Europe", "priority": 32, "co_uk": "ROU", "has_halftime": False, "has_referee": False},
    {"code": "FIN", "name": "Veikkausliiga", "country": "Finland", "region": "Europe", "priority": 33, "co_uk": "FIN", "has_halftime": False, "has_referee": False},
    {"code": "IRL", "name": "Premier Division", "country": "Ireland", "region": "Europe", "priority": 34, "co_uk": "IRL", "has_halftime": False, "has_referee": False},
    {"code": "USA", "name": "Major League Soccer", "country": "USA", "region": "North America", "priority": 35, "co_uk": "USA", "has_halftime": False, "has_referee": False},
    {"code": "MEX", "name": "Liga MX", "country": "Mexico", "region": "North America", "priority": 36, "co_uk": "MEX", "has_halftime": False, "has_referee": False},
    {"code": "JPN", "name": "J1 League", "country": "Japan", "region": "Asia", "priority": 37, "co_uk": "JPN", "has_halftime": False, "has_referee": False},
    {"code": "CHN", "name": "Chinese Super League", "country": "China", "region": "Asia", "priority": 38, "co_uk": "CHN", "has_halftime": False, "has_referee": False},
    # Championnats africains, Moyen-Orient, Amérique du Sud & Europe (openfootball CC0 — domaine public)
    {"code": "CI1", "name": "Ligue 1 Côte d'Ivoire", "country": "Côte d'Ivoire", "region": "Africa", "priority": 39, "co_uk": None, "has_halftime": False, "has_referee": False},
    {"code": "ML1", "name": "Première Division Mali", "country": "Mali", "region": "Africa", "priority": 40, "co_uk": None, "has_halftime": False, "has_referee": False},
    {"code": "SN1", "name": "Ligue 1 Sénégal", "country": "Senegal", "region": "Africa", "priority": 41, "co_uk": None, "has_halftime": False, "has_referee": False},
    {"code": "MA1", "name": "Botola Pro", "country": "Morocco", "region": "Africa", "priority": 42, "co_uk": None, "has_halftime": True, "has_referee": False},
    {"code": "EG1", "name": "Egyptian Premier League", "country": "Egypt", "region": "Africa", "priority": 43, "co_uk": None, "has_halftime": True, "has_referee": False},
    {"code": "DZ1", "name": "Ligue Professionnelle 1 Algérie", "country": "Algeria", "region": "Africa", "priority": 44, "co_uk": None, "has_halftime": False, "has_referee": False},
    {"code": "ZA1", "name": "South African Premier Division", "country": "South Africa", "region": "Africa", "priority": 45, "co_uk": None, "has_halftime": True, "has_referee": False},
    {"code": "CM1", "name": "Elite One Cameroun", "country": "Cameroon", "region": "Africa", "priority": 46, "co_uk": None, "has_halftime": False, "has_referee": False},
    {"code": "NG1", "name": "NPFL Nigeria", "country": "Nigeria", "region": "Africa", "priority": 47, "co_uk": None, "has_halftime": False, "has_referee": False},
    {"code": "GH1", "name": "Ghana Premier League", "country": "Ghana", "region": "Africa", "priority": 48, "co_uk": None, "has_halftime": True, "has_referee": False},
    {"code": "TN1", "name": "Ligue Professionnelle 1 Tunisie", "country": "Tunisia", "region": "Africa", "priority": 49, "co_uk": None, "has_halftime": False, "has_referee": False},
    {"code": "BF1", "name": "Première Division Burkina Faso", "country": "Burkina Faso", "region": "Africa", "priority": 50, "co_uk": None, "has_halftime": False, "has_referee": False},
    {"code": "GN1", "name": "Ligue 1 Pro Guinée", "country": "Guinea", "region": "Africa", "priority": 51, "co_uk": None, "has_halftime": False, "has_referee": False},
    {"code": "CD1", "name": "Linafoot Ligue 1 RD Congo", "country": "DR Congo", "region": "Africa", "priority": 52, "co_uk": None, "has_halftime": False, "has_referee": False},
    {"code": "TG1", "name": "Championnat National D1 Togo", "country": "Togo", "region": "Africa", "priority": 53, "co_uk": None, "has_halftime": False, "has_referee": False},
    {"code": "BJ1", "name": "Ligue Pro Bénin", "country": "Benin", "region": "Africa", "priority": 54, "co_uk": None, "has_halftime": False, "has_referee": False},
    {"code": "GA1", "name": "National Foot 1 Gabon", "country": "Gabon", "region": "Africa", "priority": 55, "co_uk": None, "has_halftime": False, "has_referee": False},
    {"code": "AO1", "name": "Girabola Angola", "country": "Angola", "region": "Africa", "priority": 56, "co_uk": None, "has_halftime": False, "has_referee": False},
    {"code": "MR1", "name": "Super D1 Mauritanie", "country": "Mauritania", "region": "Africa", "priority": 57, "co_uk": None, "has_halftime": False, "has_referee": False},
    {"code": "NE1", "name": "Ligue 1 Niger", "country": "Niger", "region": "Africa", "priority": 58, "co_uk": None, "has_halftime": False, "has_referee": False},
    {"code": "KE1", "name": "FKF Premier League Kenya", "country": "Kenya", "region": "Africa", "priority": 59, "co_uk": None, "has_halftime": False, "has_referee": False},
    {"code": "TZ1", "name": "Ligi Kuu Bara Tanzanie", "country": "Tanzania", "region": "Africa", "priority": 60, "co_uk": None, "has_halftime": False, "has_referee": False},
    {"code": "ZM1", "name": "Super League Zambie", "country": "Zambia", "region": "Africa", "priority": 61, "co_uk": None, "has_halftime": False, "has_referee": False},
    {"code": "RW1", "name": "Premier League Rwanda", "country": "Rwanda", "region": "Africa", "priority": 62, "co_uk": None, "has_halftime": False, "has_referee": False},
    {"code": "UG1", "name": "Uganda Premier League", "country": "Uganda", "region": "Africa", "priority": 63, "co_uk": None, "has_halftime": False, "has_referee": False},
    {"code": "ET1", "name": "Ethiopian Premier League", "country": "Ethiopia", "region": "Africa", "priority": 64, "co_uk": None, "has_halftime": False, "has_referee": False},
    {"code": "ZW1", "name": "Zimbabwe Premier Soccer League", "country": "Zimbabwe", "region": "Africa", "priority": 65, "co_uk": None, "has_halftime": False, "has_referee": False},
    {"code": "SA1", "name": "Saudi Pro League", "country": "Saudi Arabia", "region": "Asia", "priority": 66, "co_uk": None, "has_halftime": True, "has_referee": False},
    {"code": "CO1", "name": "Categoría Primera A", "country": "Colombia", "region": "South America", "priority": 67, "co_uk": None, "has_halftime": True, "has_referee": False},
    {"code": "EC1", "name": "LigaPro Serie A", "country": "Ecuador", "region": "South America", "priority": 68, "co_uk": None, "has_halftime": False, "has_referee": False},
    {"code": "PY1", "name": "División Profesional", "country": "Paraguay", "region": "South America", "priority": 69, "co_uk": None, "has_halftime": False, "has_referee": False},
    {"code": "CZ1", "name": "Czech First League", "country": "Czech Republic", "region": "Europe", "priority": 70, "co_uk": None, "has_halftime": True, "has_referee": False},
]

# Logos officiels vérifiés (HTTP 200) sur crests.football-data.org
COMPETITION_EMBLEMS: Dict[str, str] = {
    "PL": "https://crests.football-data.org/PL.png",
    "PD": "https://crests.football-data.org/PD.png",
    "BL1": "https://crests.football-data.org/BL1.png",
    "SA": "https://crests.football-data.org/SA.png",
    "FL1": "https://crests.football-data.org/FL1.png",
    "CL": "https://crests.football-data.org/CL.png",
    "PPL": "https://crests.football-data.org/PPL.png",
    "DED": "https://crests.football-data.org/ED.png",
    "ELC": "https://crests.football-data.org/ELC.png",
    "BSA": "https://crests.football-data.org/bsa.png",
    "EC": "https://crests.football-data.org/ec.png",
    "WC": "https://crests.football-data.org/qatar.png",
}


def backfill_competition_logos(db: Session) -> int:
    """Remplit les logos officiels manquants sur les compétitions déjà en base."""
    comps = db.scalars(select(Competition)).all()
    updated = 0
    for c in comps:
        if not c.logo_url and c.code in COMPETITION_EMBLEMS:
            c.logo_url = COMPETITION_EMBLEMS[c.code]
            updated += 1
    if updated:
        db.commit()
    return updated

# Correspondances connues (normalisées) entre football-data.org, openfootball et football-data.co.uk
KNOWN_NAME_MAP: Dict[str, str] = {
    "paris saint germain": "paris sg",
    "psg": "paris sg",
    "olympique de marseille": "marseille",
    "olympique lyonnais": "lyon",
    "losc lille": "lille",
    "stade rennais": "rennes",
    "stade brestois": "brest",
    "stade brestois 29": "brest",
    "rc strasbourg alsace": "strasbourg",
    "ogc nice": "nice",
    "as monaco": "monaco",
    "manchester city": "man city",
    "manchester united": "man united",
    "tottenham hotspur": "tottenham",
    "wolverhampton wanderers": "wolves",
    "nottingham forest": "nott'm forest",
    "nottingham": "nott'm forest",
    "brighton hove albion": "brighton",
    "west ham united": "west ham",
    "newcastle united": "newcastle",
    "leicester city": "leicester",
    "ipswich town": "ipswich",
    "club atletico de madrid": "ath madrid",
    "atleti": "ath madrid",
    "athletic club": "ath bilbao",
    "real sociedad de futbol": "sociedad",
    "real betis balompie": "betis",
    "rc celta de vigo": "celta",
    "deportivo alaves": "alaves",
    "bayern munchen": "bayern munich",
    "bayer 04 leverkusen": "leverkusen",
    "borussia dortmund": "dortmund",
    "eintracht frankfurt": "ein frankfurt",
    "borussia monchengladbach": "m'gladbach",
    "internazionale milano": "inter",
    "inter milan": "inter",
    "ac milan": "milan",
    "as roma": "roma",
    "ss lazio": "lazio",
    "ssc napoli": "napoli",
    "sporting clube de portugal": "sp lisbon",
    "sporting cp": "sp lisbon",
    "sl benfica": "benfica",
    "fc porto": "porto",
    "psv": "psv eindhoven",
    "afc ajax": "ajax",
    # Écosse (openfootball -> co.uk SC0)
    "heart of midlothian": "hearts",
    "saint johnstone": "st johnstone",
    "st johnstone": "st johnstone",
    "st mirren": "st mirren",
    # Turquie (openfootball -> co.uk T1)
    "aytemiz alanyaspor": "alanyaspor",
    "amed": "amedspor",
    "istanbul basaksehir": "buyuksehyr",
    "basaksehir": "buyuksehyr",
    "bb erzurumspor": "erzurumspor",
    "goztepe": "goztep",
    "atiker konyaspor": "konyaspor",
    "caykur rizespor": "rizespor",
    # Grèce (openfootball -> co.uk G1)
    "aris thessaloniki": "aris",
    "iraklis 1908": "iraklis",
    "levadiakos": "levadeiakos",
    "ofi": "ofi crete",
    "olympiakos piraeus": "olympiakos",
    "paok thessaloniki": "paok",
    "volos": "volos nfc",
    "pae aek": "aek",
    "aek athens": "aek",
    "aek athenes": "aek",
    # Suisse (openfootball -> co.uk SWZ)
    "lausanne sport": "lausanne",
    "lausanne-sport": "lausanne",
    "sankt gallen": "st gallen",
    "st gallen": "st gallen",
    "zurich": "zurich",
    # Brésil (football-data.org -> co.uk BRA)
    "flamengo regatas": "flamengo",
    "flamengo rj": "flamengo",
    "cr flamengo": "flamengo",
    "se palmeiras": "palmeiras",
    "sc corinthians paulista": "corinthians",
    "sao paulo": "sao paulo",
    "cr vasco da gama": "vasco",
    "vasco da gama": "vasco",
    "botafogo fr": "botafogo",
    "botafogo": "botafogo rj",
    "atletico mineiro": "atletico mg",
    "clube atletico mineiro": "atletico mg",
    "atletico-mg": "atletico mg",
    "ca mineiro": "atletico mg",
    "mineiro": "atletico mg",
    "athletico paranaense": "athletico pr",
    "atletico paranaense": "athletico pr",
    "athletico-pr": "athletico pr",
    "ca paranaense": "athletico pr",
    "paranaense": "athletico pr",
    "clube do remo": "remo",
    "gremio fbpa": "gremio",
    "sc internacional": "internacional",
    "fluminense": "fluminense",
    "ec bahia": "bahia",
    "ec vitoria": "vitoria",
    "fortaleza ec": "fortaleza",
    "red bull bragantino": "bragantino",
    "santos": "santos",
    "cruzeiro ec": "cruzeiro",
}

_CHAR_TRANSLATIONS = str.maketrans({
    "ü": "u", "ö": "o", "ä": "a", "é": "e", "è": "e", "ê": "e", "ë": "e",
    "á": "a", "à": "a", "ã": "a", "â": "a", "ă": "a", "å": "a",
    "í": "i", "ì": "i", "î": "i", "ï": "i", "ı": "i", "İ": "i",
    "ó": "o", "ò": "o", "õ": "o", "ô": "o", "ø": "o",
    "ú": "u", "ù": "u", "û": "u",
    "ñ": "n", "ń": "n",
    "ç": "c", "ć": "c", "ğ": "g", "ş": "s", "ś": "s", "ș": "s", "ț": "t",
    "ł": "l", "ź": "z", "ż": "z",
})


def _norm_name(name: str) -> str:
    s = (name or "").translate(_CHAR_TRANSLATIONS).lower().replace("\u0307", "").strip()
    s = s.replace("&", " ").replace(".", " ").translate(_CHAR_TRANSLATIONS)
    s = re.sub(r"\b(fc|afc|cf|sc|ac|as|ss|rc|ud|cd|sd|sv|vfb|vfl|tsg|fsv|bsc|rb|fk|sk|bv|cr|se|ec)\b", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return KNOWN_NAME_MAP.get(s, s)


_GENERIC_COUNTRIES = {"Europe", "World", "Unknown", ""}


def deduplicate_teams(db: Session) -> int:
    """Fusionne les doublons d'équipes avérés (même nom normalisé et pays compatible).

    Conserve le club ayant le plus de matchs historiques, récupère son logo/external_id
    officiel football-data.org si absent, et réassigne matchs et alias sans erreur d'unicité.
    """
    teams = db.scalars(select(Team).order_by(Team.id.asc())).all()
    if not teams:
        return 0

    home_counts = dict(db.execute(select(Match.home_team_id, func.count()).group_by(Match.home_team_id)).all())
    away_counts = dict(db.execute(select(Match.away_team_id, func.count()).group_by(Match.away_team_id)).all())
    match_count = {t.id: int(home_counts.get(t.id, 0)) + int(away_counts.get(t.id, 0)) for t in teams}

    groups: Dict[str, List[Team]] = {}
    for t in teams:
        groups.setdefault(_norm_name(t.name), []).append(t)

    merged = 0
    for norm_key, group in groups.items():
        if len(group) < 2 or not norm_key:
            continue
        # Vérifie la compatibilité des pays pour ne jamais fusionner deux clubs homonymes de pays distincts
        specific_countries = {t.country for t in group if t.country not in _GENERIC_COUNTRIES}
        if len(specific_countries) > 1:
            continue

        # Choisit l'équipe principale : celle qui a le plus de matchs (puis Elo non-neutre, puis logo)
        group.sort(
            key=lambda t: (match_count.get(t.id, 0), 1 if t.elo_rating != 1500.0 else 0, 1 if t.logo_url else 0, -t.id),
            reverse=True,
        )
        keeper = group[0]
        keeper_aliases: Set[Tuple[str, str]] = {
            (a.alias, a.source)
            for a in db.scalars(select(TeamAlias).where(TeamAlias.team_id == keeper.id)).all()
        }

        for dup in group[1:]:
            if dup.id == keeper.id:
                continue
            # Vérifie qu'aucun match n'oppose keeper à dup
            self_match = db.scalar(
                select(Match.id).where(
                    ((Match.home_team_id == keeper.id) & (Match.away_team_id == dup.id))
                    | ((Match.home_team_id == dup.id) & (Match.away_team_id == keeper.id))
                ).limit(1)
            )
            if self_match is not None:
                continue

            if not keeper.logo_url and dup.logo_url:
                keeper.logo_url = dup.logo_url
            if keeper.country in _GENERIC_COUNTRIES and dup.country not in _GENERIC_COUNTRIES:
                keeper.country = dup.country
            if not keeper.external_id and dup.external_id:
                ext_to_copy = dup.external_id
                dup.external_id = None
                db.flush()  # Libère la contrainte UNIQUE avant réattribution
                keeper.external_id = ext_to_copy

            db.execute(update(Match).where(Match.home_team_id == dup.id).values(home_team_id=keeper.id))
            db.execute(update(Match).where(Match.away_team_id == dup.id).values(away_team_id=keeper.id))

            dup_aliases = db.scalars(select(TeamAlias).where(TeamAlias.team_id == dup.id)).all()
            for alias in dup_aliases:
                key = (alias.alias, alias.source)
                if key in keeper_aliases:
                    db.execute(delete(TeamAlias).where(TeamAlias.id == alias.id))
                else:
                    keeper_aliases.add(key)
                    db.execute(update(TeamAlias).where(TeamAlias.id == alias.id).values(team_id=keeper.id))

            # Enregistre le nom brut du doublon comme alias pour bloquer toute recréation future
            extra_key = (dup.name, "merged_dedup")
            if extra_key not in keeper_aliases:
                keeper_aliases.add(extra_key)
                db.add(TeamAlias(team_id=keeper.id, alias=dup.name, source="merged_dedup"))

            db.flush()
            print(f"[dedup] Fusion '{dup.name}' (#{dup.id}) -> '{keeper.name}' (#{keeper.id})", flush=True)
            db.execute(delete(Team).where(Team.id == dup.id))
            merged += 1

    if merged:
        db.commit()
    return merged


class FootballDataOrgClient:
    """Client HTTP sécurisé (clé dans l'en-tête X-Auth-Token, jamais côté client)."""

    BASE_URL = "https://api.football-data.org/v4"

    def __init__(self, token: Optional[str] = None):
        settings = get_settings()
        self.token = (token if token is not None else settings.football_data_api_token).strip()
        self.cache_ttl = settings.cache_ttl_fixtures_sec

    @property
    def is_configured(self) -> bool:
        return bool(self.token)

    def _get(self, db: Session, path: str, params: Optional[dict] = None, ttl: Optional[int] = None) -> dict:
        if not self.is_configured:
            raise RuntimeError("FOOTBALL_DATA_API_TOKEN manquant dans .env")

        query_key = "&".join(f"{k}={v}" for k, v in sorted((params or {}).items()))
        cache_key = f"fd:{path}?{query_key}"
        cached = get_cached_payload(db, cache_key)
        if cached is not None:
            return cached

        respect_rate_limit("football_data_org", max_per_minute=9)
        headers = {"X-Auth-Token": self.token}
        with httpx.Client(base_url=self.BASE_URL, headers=headers, timeout=20.0) as client:
            response = client.get(path, params=params)
            response.raise_for_status()
            payload = response.json()

        set_cached_payload(db, cache_key, "football_data_org", payload, ttl or self.cache_ttl)
        return payload

    def upsert_competitions(self, db: Session) -> Dict[str, Competition]:
        existing = {c.code: c for c in db.scalars(select(Competition)).all()}
        changed = False
        for item in FREE_COMPETITIONS:
            code = item["code"]
            if code not in existing:
                comp = Competition(
                    code=code,
                    name=item["name"],
                    country=item["country"],
                    priority=item["priority"],
                    region="South America" if code == "BSA" else ("World" if code == "WC" else "Europe"),
                    logo_url=COMPETITION_EMBLEMS.get(code),
                    has_halftime=True,
                    has_corners=False,
                    has_cards=False,
                    has_shots=False,
                    has_odds=False,
                    has_referee=True,
                    football_data_co_uk_code=item["co_uk"],
                )
                db.add(comp)
                existing[code] = comp
                changed = True
            else:
                if not existing[code].logo_url and code in COMPETITION_EMBLEMS:
                    existing[code].logo_url = COMPETITION_EMBLEMS[code]
                    changed = True
                if not existing[code].football_data_co_uk_code and item["co_uk"]:
                    existing[code].football_data_co_uk_code = item["co_uk"]
                    changed = True

        for item in EXTRA_COMPETITIONS:
            code = item["code"]
            if code not in existing:
                comp = Competition(
                    code=code,
                    name=item["name"],
                    country=item["country"],
                    priority=item["priority"],
                    region=item["region"],
                    logo_url=COMPETITION_EMBLEMS.get(code),
                    has_halftime=bool(item.get("has_halftime", False)),
                    has_corners=False,
                    has_cards=False,
                    has_shots=False,
                    has_odds=False,
                    has_referee=bool(item.get("has_referee", False)),
                    football_data_co_uk_code=item["co_uk"],
                )
                db.add(comp)
                existing[code] = comp
                changed = True
        if changed:
            db.commit()
        return existing

    def sync_competition_matches(
        self,
        db: Session,
        competition_code: str,
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
    ) -> int:
        """Synchronise les matchs d'une compétition en mémoire + écriture groupée."""
        comps = self.upsert_competitions(db)
        comp = comps.get(competition_code)
        if comp is None:
            raise ValueError(f"Compétition non incluse dans le plan gratuit : {competition_code}")

        params: dict = {}
        if date_from:
            params["dateFrom"] = date_from
        if date_to:
            params["dateTo"] = date_to

        payload = self._get(db, f"/competitions/{competition_code}/matches", params=params)
        emblem = (payload.get("competition") or {}).get("emblem")
        if emblem:
            comp.logo_url = emblem
        elif not comp.logo_url:
            comp.logo_url = COMPETITION_EMBLEMS.get(competition_code)
        matches_raw: List[dict] = payload.get("matches", [])

        # Précharge l'état existant en mémoire (évite les doublons & les requêtes N+1 sur Neon)
        all_teams = db.scalars(select(Team)).all()
        teams_by_ext: Dict[str, Team] = {t.external_id: t for t in all_teams if t.external_id}
        teams_by_norm: Dict[str, Team] = {}
        for t in all_teams:
            teams_by_norm.setdefault(_norm_name(t.name), t)
            teams_by_norm.setdefault(_norm_name(t.short_name), t)

        existing_aliases: Set[Tuple[str, str]] = {
            (a.alias, a.source) for a in db.scalars(select(TeamAlias)).all()
        }
        existing_matches: Dict[str, Match] = {
            m.external_id: m
            for m in db.scalars(
                select(Match).where(Match.competition_id == comp.id, Match.external_id.is_not(None))
            ).all()
        }

        new_teams: List[Team] = []
        pending_aliases: List[Tuple[Team, str]] = []

        def resolve_team(raw: dict) -> Team:
            ext_id = f"fd:{raw['id']}"
            team = teams_by_ext.get(ext_id)
            if team is None:
                for cand in (raw.get("shortName"), raw.get("name"), raw.get("tla")):
                    if cand:
                        hit = teams_by_norm.get(_norm_name(cand))
                        if hit is not None:
                            team = hit
                            break
            if team is None:
                team = Team(
                    external_id=ext_id,
                    name=raw["name"],
                    short_name=raw.get("shortName") or raw.get("tla") or raw["name"],
                    country=comp.country,
                    logo_url=raw.get("crest"),
                    is_demo=False,
                )
                db.add(team)
                new_teams.append(team)
            else:
                team.external_id = ext_id
                if raw.get("crest"):
                    team.logo_url = raw["crest"]
                team.is_demo = False

            teams_by_ext[ext_id] = team
            for cand in (raw.get("name"), raw.get("shortName")):
                if cand:
                    teams_by_norm.setdefault(_norm_name(cand), team)
                    key = (cand, "football_data_org")
                    if key not in existing_aliases:
                        existing_aliases.add(key)
                        pending_aliases.append((team, cand))
            return team

        resolved_pairs: List[Tuple[dict, Team, Team]] = []
        for m in matches_raw:
            h_raw = m.get("homeTeam") or {}
            a_raw = m.get("awayTeam") or {}
            if not h_raw.get("id") or not a_raw.get("id"):
                continue
            resolved_pairs.append((m, resolve_team(h_raw), resolve_team(a_raw)))

        if new_teams:
            db.flush()  # Assigne les team.id aux nouvelles équipes en un seul aller-retour

        for team, alias_str in pending_aliases:
            db.add(TeamAlias(team_id=team.id, alias=alias_str, source="football_data_org"))

        new_matches: List[Match] = []
        for m, home_team, away_team in resolved_pairs:
            ext_id = f"fd:{m['id']}"
            kickoff = datetime.fromisoformat(m["utcDate"].replace("Z", "+00:00"))
            score = m.get("score") or {}
            full_time = score.get("fullTime") or {}
            half_time = score.get("halfTime") or {}
            season_start = (m.get("season") or {}).get("startDate", "2026")[:4]
            referees = m.get("referees") or []
            referee_name = referees[0].get("name") if referees else None

            match = existing_matches.get(ext_id)
            if match is None:
                match = Match(
                    external_id=ext_id,
                    competition_id=comp.id,
                    season=f"{season_start}",
                    matchday=m.get("matchday"),
                    kickoff_at=kickoff,
                    status=m.get("status", "SCHEDULED"),
                    home_team_id=home_team.id,
                    away_team_id=away_team.id,
                    home_goals=full_time.get("home"),
                    away_goals=full_time.get("away"),
                    home_ht_goals=half_time.get("home"),
                    away_ht_goals=half_time.get("away"),
                    referee_name=referee_name,
                    source="football_data_org",
                    is_demo=False,
                )
                new_matches.append(match)
                existing_matches[ext_id] = match
            else:
                match.kickoff_at = kickoff
                match.status = m.get("status", match.status)
                match.home_goals = full_time.get("home")
                match.away_goals = full_time.get("away")
                match.home_ht_goals = half_time.get("home")
                match.away_ht_goals = half_time.get("away")
                match.referee_name = referee_name or match.referee_name
                match.source = "football_data_org"
                match.is_demo = False

        if new_matches:
            db.add_all(new_matches)

        db.commit()
        count = len(resolved_pairs)
        log_sync(
            db,
            provider="football_data_org",
            status="ok",
            requests_used=1,
            message=f"{competition_code}: {count} matchs synchronisés",
        )
        return count

    def sync_all_free_competitions(self, db: Session, codes: Optional[List[str]] = None) -> Dict[str, int]:
        """Synchronise les championnats prioritaires sur une fenêtre glissante (-120j / +28j)."""
        now = datetime.now(timezone.utc)
        date_from = (now - timedelta(days=120)).strftime("%Y-%m-%d")
        date_to = (now + timedelta(days=28)).strftime("%Y-%m-%d")
        target_codes = codes or [c["code"] for c in FREE_COMPETITIONS[:10]]
        stats: Dict[str, int] = {}
        for code in target_codes:
            try:
                stats[code] = self.sync_competition_matches(db, code, date_from=date_from, date_to=date_to)
            except Exception as exc:
                db.rollback()  # Indispensable sous PostgreSQL après une erreur SQL
                stats[code] = -1
                print(f"[fd.org] {code} erreur : {exc}", flush=True)
                log_sync(db, "football_data_org", "error", requests_used=1, message=f"{code}: {exc}")
        return stats
