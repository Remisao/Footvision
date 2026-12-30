"""Enrichissement légal et automatique des logos de clubs et championnats.

Sources utilisées (sans scraping Google Images ni stockage binaire dans Git) :
1. `football-logos.cc` (`image-sitemap.xml.gz`, autorisé par `robots.txt` et la licence
   pour un projet gratuit/éducatif/fan avec mention de crédit dans le pied de page).
2. `TheSportsDB` (API JSON publique, clé gratuite `123`) avec débit très prudent
   pour compléter les ligues africaines absentes du sitemap (Côte d'Ivoire, Mali,
   Sénégal, Cameroun, etc.).

Les logos officiels déjà fournis par `crests.football-data.org` ne sont jamais écrasés.
"""

import gzip
import re
import time
import xml.etree.ElementTree as ET
from typing import Dict, List, Optional, Set, Tuple

import httpx
from sqlalchemy import desc, select
from sqlalchemy.orm import Session, joinedload

from app.models.db_models import Competition, Match, Team
from app.services.ingestion.cache import log_sync
from app.services.ingestion.football_data_org import _norm_name

# Correspondance Team.country / Competition.country -> slug pays football-logos.cc
COUNTRY_TO_SLUG: Dict[str, str] = {
    "England": "england",
    "Spain": "spain",
    "Germany": "germany",
    "Italy": "italy",
    "France": "france",
    "Portugal": "portugal",
    "Netherlands": "netherlands",
    "Scotland": "scotland",
    "Belgium": "belgium",
    "Turkey": "turkey",
    "Greece": "greece",
    "Austria": "austria",
    "Switzerland": "switzerland",
    "Denmark": "denmark",
    "Sweden": "sweden",
    "Norway": "norway",
    "Poland": "poland",
    "Russia": "russia",
    "Romania": "romania",
    "Finland": "finland",
    "Ireland": "ireland",
    "Czech Republic": "czech-republic",
    "Brazil": "brazil",
    "Argentina": "argentina",
    "Colombia": "colombia",
    "Ecuador": "ecuador",
    "Paraguay": "paraguay",
    "USA": "usa",
    "Mexico": "mexico",
    "Japan": "japan",
    "China": "china",
    "Saudi Arabia": "saudi-arabia",
    "Côte d'Ivoire": "cote-d-ivoire",
    "Ivory Coast": "cote-d-ivoire",
    "Mali": "mali",
    "Senegal": "senegal",
    "Morocco": "morocco",
    "Egypt": "egypt",
    "Algeria": "algeria",
    "South Africa": "south-africa",
    "Cameroon": "cameroon",
    "Nigeria": "nigeria",
    "Ghana": "ghana",
    "Tunisia": "tunisia",
    "Burkina Faso": "burkina-faso",
    "Guinea": "guinea",
    "DR Congo": "congo-dr",
    "Togo": "togo",
    "Benin": "benin",
    "Gabon": "gabon",
    "Angola": "angola",
    "Mauritania": "mauritania",
    "Niger": "niger",
    "Kenya": "kenya",
    "Tanzania": "tanzania",
    "Zambia": "zambia",
    "Rwanda": "rwanda",
    "Uganda": "uganda",
    "Ethiopia": "ethiopia",
    "Zimbabwe": "zimbabwe",
}

# Pays acceptés par TheSportsDB (certaines variantes diffèrent de nos labels)
THESPORTSDB_COUNTRY_ALIASES: Dict[str, Set[str]] = {
    "Côte d'Ivoire": {"ivory coast", "cote d'ivoire", "cote divoire"},
    "DR Congo": {"dr congo", "democratic republic of the congo", "congo dr"},
    "USA": {"united states", "usa"},
    "England": {"england", "united kingdom"},
    "Scotland": {"scotland", "united kingdom"},
    "Turkey": {"turkey", "turkiye"},
    "Czech Republic": {"czech republic", "czechia"},
}

# Alias fréquents des abréviations football-data.co.uk vers les slugs football-logos.cc
LOGO_NAME_OVERRIDES: Dict[str, str] = {
    "buyuksehyr": "istanbul basaksehir",
    "goztep": "goztepe",
    "sp lisbon": "sporting cp",
    "nott'm forest": "nottingham forest",
    "ein frankfurt": "eintracht frankfurt",
    "m'gladbach": "borussia monchengladbach",
    "man united": "manchester united",
    "man city": "manchester city",
    "ath madrid": "atletico madrid",
    "ath bilbao": "athletic bilbao",
    "sociedad": "real sociedad",
    "betis": "real betis",
    "celta": "celta vigo",
    "alaves": "deportivo alaves",
    "paris sg": "paris saint germain",
    "st johnstone": "st johnstone",
    "st mirren": "st mirren",
    "st gallen": "st gallen",
    "hearts": "heart of midlothian",
    "fcsb": "fcsb",
    "olympiakos": "olympiacos",
    "paok": "paok",
    "aek": "aek athens",
    "atletico mg": "atletico mineiro",
    "athletico pr": "athletico paranaense",
    "flamengo": "flamengo",
    "botafogo rj": "botafogo",
    "vasco": "vasco da gama",
    "krasnodar": "fc krasnodar",
    "zenit": "zenit saint petersburg",
    "spartak moscow": "spartak moscow",
    "cska moscow": "cska moscow",
    "lokomotiv moscow": "lokomotiv moscow",
    "dinamo moscow": "dynamo moscow",
    "bodo glimt": "bodo glimt",
}

# Slugs directs de ligues sur football-logos.cc (complète COMPETITION_EMBLEMS)
COMPETITION_SITEMAP_HINTS: Dict[str, List[str]] = {
    "SC0": ["scotland/scottish-premiership", "scotland/premiership"],
    "SC1": ["scotland/scottish-championship"],
    "B1": ["belgium/pro-league", "belgium/jupiler-pro-league"],
    "T1": ["turkey/super-lig"],
    "G1": ["greece/super-league"],
    "ARG": ["argentina/argentina-primera-division", "argentina/liga-profesional"],
    "NOR": ["norway/eliteserien"],
    "RUS": ["russia/russian-premier-league", "russia/premier-league"],
    "AUT": ["austria/austrian-bundesliga", "austria/bundesliga"],
    "DNK": ["denmark/danish-superliga", "denmark/superliga"],
    "SWZ": ["switzerland/swiss-super-league", "switzerland/super-league"],
    "SWE": ["sweden/allsvenskan"],
    "POL": ["poland/ekstraklasa"],
    "ROU": ["romania/superliga", "romania/liga-1"],
    "FIN": ["finland/veikkausliiga"],
    "IRL": ["ireland/league-of-ireland", "ireland/premier-division"],
    "USA": ["usa/mls", "usa/major-league-soccer"],
    "MEX": ["mexico/liga-mx"],
    "JPN": ["japan/j1-league", "japan/j-league"],
    "CHN": ["china/chinese-super-league", "china/super-league"],
    "MA1": ["morocco/botola-pro", "morocco/botola"],
    "EG1": ["egypt/egyptian-premier-league", "egypt/premier-league"],
    "DZ1": ["algeria/ligue-1"],
    "ZA1": ["south-africa/premier-soccer-league", "south-africa/psl"],
    "TN1": ["tunisia/ligue-1"],
    "SA1": ["saudi-arabia/saudi-pro-league", "saudi-arabia/pro-league"],
    "CO1": ["colombia/categoria-primera-a", "colombia/primera-a"],
    "CZ1": ["czech-republic/czech-first-league", "czech-republic/chance-liga", "czech-republic/1-liga"],
    "D2": ["germany/2-bundesliga"],
    "F2": ["france/ligue-2"],
    "SP2": ["spain/segunda-division", "spain/laliga-2", "spain/laliga2"],
    "I2": ["italy/serie-b"],
    "E2": ["england/efl-league-one", "england/league-one"],
    "E3": ["england/efl-league-two", "england/league-two"],
}

_VARIANT_SKIP = ("--white", "--black", "--dark", "--monochrome", "--unofficial", "--old", "--retro", "--outline")
_SITEMAP_NS = {
    "s": "http://www.sitemaps.org/schemas/sitemap/0.9",
    "i": "http://www.google.com/schemas/sitemap-image/1.1",
}


def _logo_norm(name: str) -> str:
    base = _norm_name(name)
    if base in LOGO_NAME_OVERRIDES:
        return _norm_name(LOGO_NAME_OVERRIDES[base])
    cleaned = re.sub(r"\([^)]*\)", " ", name or "")
    cleaned = cleaned.replace("-", " ")
    n = _norm_name(cleaned)
    return _norm_name(LOGO_NAME_OVERRIDES.get(n, n))


def _pick_clean_image_loc(url_el: ET.Element) -> Optional[str]:
    candidates = [
        img.findtext("i:loc", "", _SITEMAP_NS).strip()
        for img in url_el.findall("i:image", _SITEMAP_NS)
    ]
    candidates = [c for c in candidates if c.startswith("https://")]
    if not candidates:
        return None
    for c in candidates:
        low = c.lower()
        if not any(tag in low for tag in _VARIANT_SKIP):
            return c
    return candidates[0]


def parse_football_logos_sitemap(xml_bytes: bytes) -> Tuple[Dict[Tuple[str, str], str], Dict[str, str]]:
    """Indexe le sitemap XML de football-logos.cc.

    Retourne :
    - `club_map`: `{(country_slug, normalized_club_name): png_url}`
    - `page_map`: `{"country-slug/page-slug": png_url}` (utilisé pour les ligues)
    """
    root = ET.fromstring(xml_bytes)
    club_map: Dict[Tuple[str, str], str] = {}
    page_map: Dict[str, str] = {}

    for url_el in root.findall("s:url", _SITEMAP_NS):
        loc = url_el.findtext("s:loc", "", _SITEMAP_NS).strip()
        m = re.match(r"https://football-logos\.cc/([^/]+)/([^/]+)/?$", loc)
        if not m:
            continue
        c_slug, p_slug = m.group(1), m.group(2)
        if p_slug.endswith("-national-team") or c_slug in ("national-teams", "brands", "video-games", "collections"):
            continue
        img_url = _pick_clean_image_loc(url_el)
        if not img_url:
            continue

        page_map[f"{c_slug}/{p_slug}"] = img_url
        slug_norm = _logo_norm(p_slug.replace("-", " "))
        if slug_norm:
            club_map.setdefault((c_slug, slug_norm), img_url)

        title = url_el.findtext("i:image/i:title", "", _SITEMAP_NS).strip()
        if title:
            t_clean = re.sub(r"\s+logo.*$", "", title, flags=re.IGNORECASE).strip()
            t_norm = _logo_norm(t_clean)
            if t_norm:
                club_map.setdefault((c_slug, t_norm), img_url)

    return club_map, page_map


def match_club_logo(
    team_name: str,
    short_name: str,
    country: str,
    aliases: List[str],
    club_map: Dict[Tuple[str, str], str],
) -> Optional[str]:
    """Trouve le logo exact d'un club dans l'index football-logos.cc (isolé par pays)."""
    c_slug = COUNTRY_TO_SLUG.get(country)
    keys_to_try: List[str] = []
    for raw in [team_name, short_name] + aliases:
        if not raw:
            continue
        for variant in (raw, re.sub(r"\s*\([^)]*\)", "", raw).strip()):
            n = _logo_norm(variant)
            if n and n not in keys_to_try:
                keys_to_try.append(n)
            # Essaie aussi sans mot "united/city/town/sport/sporting" seulement si >= 7 chars
            alt = re.sub(r"\b(de|da|do|du|del|la|le|les|el|al|ac|fc|sc|us|as|rc|ca|cs|cd|sd|athletic|sporting|clube|club|sport|football)\b", " ", n)
            alt = re.sub(r"\s+", " ", alt).strip()
            if len(alt) >= 5 and alt not in keys_to_try:
                keys_to_try.append(alt)

    if c_slug:
        for k in keys_to_try:
            hit = club_map.get((c_slug, k))
            if hit:
                return hit
        # Repli prudent par mot-clé complet (>= 7 chars, chevauchement fort) DANS le même pays uniquement
        country_entries = [(k, url) for (cs, k), url in club_map.items() if cs == c_slug and len(k) >= 7]
        for query_k in keys_to_try:
            if len(query_k) < 7:
                continue
            for cand_k, url in country_entries:
                if query_k == cand_k:
                    return url
                shorter, longer = (query_k, cand_k) if len(query_k) <= len(cand_k) else (cand_k, query_k)
                if len(shorter) >= 7 and (len(shorter) / len(longer)) >= 0.65 and re.search(rf"\b{re.escape(shorter)}\b", longer):
                    return url
    return None


def sync_logos_from_sitemap(db: Session) -> Dict[str, int]:
    """Met à jour en une seule requête HTTP tous les logos clubs/ligues manquants."""
    url = "https://football-logos.cc/image-sitemap.xml.gz"
    with httpx.Client(timeout=25.0, follow_redirects=True) as client:
        resp = client.get(url, headers={"User-Agent": "CalibreFootballApp/1.0 (+https://footvision.tiecoura806.workers.dev)"})
        resp.raise_for_status()
        xml_bytes = gzip.decompress(resp.content)

    club_map, page_map = parse_football_logos_sitemap(xml_bytes)

    # 1. Compétitions sans logo
    comps_updated = 0
    for comp in db.scalars(select(Competition).where(Competition.logo_url.is_(None))).all():
        hints = COMPETITION_SITEMAP_HINTS.get(comp.code, [])
        found = next((page_map[h] for h in hints if h in page_map), None)
        if not found:
            c_slug = COUNTRY_TO_SLUG.get(comp.country)
            if c_slug:
                for pkey, img in page_map.items():
                    if pkey.startswith(f"{c_slug}/") and _logo_norm(pkey.split("/", 1)[1].replace("-", " ")) == _logo_norm(comp.name):
                        found = img
                        break
        if found:
            comp.logo_url = found
            comps_updated += 1

    # 2. Clubs sans logo (les crests officiels football-data.org ne sont jamais remplacés)
    teams = db.scalars(
        select(Team).options(joinedload(Team.aliases)).where(Team.logo_url.is_(None))
    ).unique().all()

    teams_updated = 0
    for team in teams:
        aliases = [a.alias for a in team.aliases]
        hit = match_club_logo(team.name, team.short_name, team.country, aliases, club_map)
        if hit:
            team.logo_url = hit
            teams_updated += 1

    if comps_updated or teams_updated:
        db.commit()
    log_sync(
        db,
        "football_logos_cc",
        "ok",
        requests_used=1,
        message=f"Logos ajoutés : {teams_updated} clubs, {comps_updated} ligues",
    )
    print(f"[logos] football-logos.cc -> {teams_updated} clubs, {comps_updated} ligues mis à jour", flush=True)
    return {"teams_updated": teams_updated, "comps_updated": comps_updated}


def _thesportsdb_country_matches(api_country: str, db_country: str) -> bool:
    ac = (api_country or "").strip().lower()
    dc = (db_country or "").strip().lower()
    if not ac or not dc:
        return False
    if ac == dc:
        return True
    accepted = THESPORTSDB_COUNTRY_ALIASES.get(db_country)
    return bool(accepted and ac in accepted)


def backfill_logos_from_thesportsdb(
    db: Session,
    max_teams: int = 20,
    delay_sec: float = 3.5,
) -> int:
    """Complète prudemment quelques clubs restants (ex. CI, Mali, Sénégal, Cameroun) via TheSportsDB.

    Respecte strictement les limites de la clé gratuite `123` : s'arrête immédiatement
    en cas de HTTP 429 ou blocage Cloudflare 1015.
    """
    if max_teams <= 0:
        return 0

    # Priorité aux clubs ayant des matchs à venir, puis aux plus gros ratings Elo
    upcoming_ids = set(
        db.scalars(select(Match.home_team_id).where(Match.status.in_(["SCHEDULED", "TIMED"]))).all()
    ) | set(
        db.scalars(select(Match.away_team_id).where(Match.status.in_(["SCHEDULED", "TIMED"]))).all()
    )

    missing = db.scalars(
        select(Team).where(Team.logo_url.is_(None)).order_by(desc(Team.elo_rating))
    ).all()
    if not missing:
        return 0

    # Met d'abord les clubs avec matchs à venir, puis Côte d'Ivoire / Mali / Sénégal / Afrique / reste
    prio_countries = {"Côte d'Ivoire", "Mali", "Senegal", "Cameroon", "Nigeria", "Ghana", "Morocco", "Egypt", "Algeria", "South Africa"}
    missing.sort(
        key=lambda t: (
            0 if t.id in upcoming_ids else (1 if t.country in prio_countries else 2),
            -float(t.elo_rating),
        )
    )

    updated = 0
    checked = 0
    with httpx.Client(base_url="https://www.thesportsdb.com/api/v1/json/123", timeout=12.0) as client:
        for team in missing[:max_teams]:
            checked += 1
            query_name = re.sub(r"\s*\([^)]*\)", "", team.name).strip()
            try:
                resp = client.get("/searchteams.php", params={"t": query_name})
                if resp.status_code in (403, 429) or "error code: 1015" in resp.text:
                    print(f"[logos] TheSportsDB limite atteinte après {checked} appels — arrêt propre.", flush=True)
                    break
                if resp.status_code != 200:
                    continue
                payload = resp.json()
            except Exception:
                continue

            best_badge: Optional[str] = None
            target_norm = _logo_norm(query_name)
            for cand in payload.get("teams") or []:
                if (cand.get("strSport") or "").lower() != "soccer":
                    continue
                if not _thesportsdb_country_matches(cand.get("strCountry") or "", team.country):
                    continue
                badge = (cand.get("strBadge") or cand.get("strTeamBadge") or "").strip()
                if not badge.startswith("https://"):
                    continue
                c_norm = _logo_norm(cand.get("strTeam") or "")
                if c_norm == target_norm:
                    best_badge = badge
                    break
                if (
                    best_badge is None
                    and len(target_norm) >= 4
                    and len(c_norm) >= 4
                    and (target_norm in c_norm or c_norm in target_norm)
                ):
                    best_badge = badge

            if best_badge:
                team.logo_url = best_badge
                updated += 1
            if checked < max_teams:
                time.sleep(delay_sec)

    if updated:
        db.commit()
    log_sync(db, "thesportsdb_logos", "ok", requests_used=checked, message=f"{updated}/{checked} logos ajoutés")
    print(f"[logos] TheSportsDB -> {updated}/{checked} clubs mis à jour", flush=True)
    return updated
