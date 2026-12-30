"""Enrichissement légal et automatique des logos de clubs et championnats.

Sources utilisées (sans scraping Google Images ni stockage binaire dans Git) :
1. `football-logos.cc` (`image-sitemap.xml.gz`, autorisé par `robots.txt` et la licence
   pour un projet gratuit/éducatif/fan avec mention de crédit dans le pied de page).
2. `football-logos/football-crests` (`index.json` sur GitHub, 7 800+ logos clubs & ligues
   mondiaux dont Côte d'Ivoire, Mali, Sénégal, RDC, Angola, Kenya, Rwanda, Ouganda,
   Afrique du Sud, Nigeria, Tanzanie, Écosse, etc., usage informatif/fan).
3. `JoseArroyave/football-logos` (dépôt GitHub sous licence MIT, 4 700+ SVG vectoriels
   mondiaux dont divisions inférieures, Amérique du Sud, Afrique, Turquie, Grèce, Tchéquie).
4. `TheSportsDB` (API JSON publique, clé gratuite `123`) avec débit prudent pour le reliquat
   (ex. Cameroun `Coton Sport de Garoua`, Mali `Djoliba AC`, etc.).

Les logos officiels déjà fournis par `crests.football-data.org` ne sont jamais écrasés.
"""

import gzip
import os
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from typing import Dict, List, Optional, Set, Tuple

import httpx
from sqlalchemy import desc, select
from sqlalchemy.orm import Session, joinedload

from app.models.db_models import Competition, Match, Team
from app.services.ingestion.cache import log_sync
from app.services.ingestion.football_data_org import _norm_name

# Correspondance Team.country / Competition.country -> slug pays football-logos.cc / JoseArroyave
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
    "Cyprus": "cyprus",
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

# Variantes de dossiers pays spécifiques à JoseArroyave/football-logos
JOSEARROYAVE_COUNTRY_OVERRIDES: Dict[str, str] = {
    "Ireland": "republic-of-ireland",
}

# Dossiers clubs/{cc}/ dans football-logos/football-crests (ATTENTION : "cam" = Cambodge, pas Cameroun !)
COUNTRY_TO_CRESTS_CC: Dict[str, List[str]] = {
    "England": ["eng", "eng2", "eng3", "eng4"],
    "Spain": ["esp", "esp2"],
    "Germany": ["ger", "ger2"],
    "Italy": ["ita", "ita2", "ita3", "ita4"],
    "France": ["fra", "fra2"],
    "Portugal": ["por"],
    "Netherlands": ["ned", "ned2"],
    "Scotland": ["sco"],
    "Belgium": ["bel", "bel2"],
    "Turkey": ["tur"],
    "Greece": ["gre"],
    "Austria": ["aut", "aut2"],
    "Switzerland": ["sui"],
    "Denmark": ["den"],
    "Sweden": ["swe"],
    "Norway": ["nor"],
    "Poland": ["pol"],
    "Russia": ["rus"],
    "Romania": ["rou"],
    "Finland": ["fin"],
    "Ireland": ["irl"],
    "Czech Republic": ["cze"],
    "Cyprus": ["cyp"],
    "Brazil": ["bra"],
    "Argentina": ["arg"],
    "Colombia": ["col"],
    "Ecuador": ["ecu"],
    "Paraguay": ["par"],
    "USA": ["usa"],
    "Mexico": ["mex"],
    "Japan": ["jpn"],
    "China": ["chn"],
    "Saudi Arabia": ["ksa"],
    "Côte d'Ivoire": ["civ"],
    "Ivory Coast": ["civ"],
    "Mali": ["mli"],
    "Senegal": ["sen"],
    "Morocco": ["mar"],
    "Egypt": ["egy"],
    "Algeria": ["alg"],
    "South Africa": ["rsa"],
    "Nigeria": ["nga"],
    "Tunisia": ["tun"],
    "DR Congo": ["cod"],
    "Angola": ["ang"],
    "Kenya": ["ken"],
    "Tanzania": ["tan"],
    "Rwanda": ["rwa"],
    "Uganda": ["uga"],
    "Ethiopia": ["eth"],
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

# Alias fréquents des abréviations football-data.co.uk vers les slugs standard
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
    "st. mirren": "st mirren",
    "st. johnstone": "st johnstone",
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
    "fk bodo glimt": "bodo glimt",
    "bodo/glimt": "bodo glimt",
    "young africans sc": "young africans",
    "remo stars fc": "remo stars",
    "stella club d adjame": "stella club d adjame",
    "stade d abidjan": "stade d abidjan",
}

# Slugs directs de ligues sur football-logos.cc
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

# Logos de compétitions dans football-logos/football-crests
COMPETITION_CRESTS_MAP: Dict[str, str] = {
    "SC0": "comps/scottish-premiership.png",
    "CZ1": "comps/chance-liga.png",
    "SWZ": "comps/super-league.png",
    "T1": "comps/super-lig.png",
    "B1": "comps/jupiler-pro-league.png",
    "AUT": "comps/austrian-bundesliga.png",
    "DNK": "comps/superliga.png",
    "SWE": "comps/allsvenskan.png",
    "NOR": "comps/eliteserien.png",
    "RUS": "comps/premier-liga.png",
    "POL": "comps/ekstraklasa.png",
    "ROU": "comps/superliga-rou.png",
    "FIN": "comps/veikkausliiga.png",
    "IRL": "comps/premier-division.png",
    "USA": "comps/mls.png",
    "MEX": "comps/liga-mx.png",
    "JPN": "comps/j1-league.png",
    "CHN": "comps/chinese-super-league.png",
    "ARG": "comps/liga-profesional.png",
    "BSA": "comps/serie-a-bra.png",
    "CO1": "comps/categoria-primera-a.png",
    "SA1": "comps/saudi-pro-league.png",
    "CI1": "comps/ligue-1-civ.png",
    "ML1": "comps/malian-premiere-division-mli.png",
    "SN1": "comps/ligue-1-sen.png",
    "MA1": "comps/botola-pro.png",
    "EG1": "comps/egyptian-premier-league.png",
    "DZ1": "comps/ligue-professionnelle-1-alg.png",
    "TN1": "comps/ligue-professionnelle-1-tun.png",
    "ZA1": "comps/south-african-premiership.png",
    "NG1": "comps/nigerian-premier-football-league.png",
    "GN1": "comps/ligue-1-gui.png",
    "CD1": "comps/linafoot-cod.png",
    "AO1": "comps/girabola-ang.png",
    "KE1": "comps/kenyan-premier-league-ken.png",
    "TZ1": "comps/ligi-kuu-bara-tan.png",
    "RW1": "comps/rwanda-premier-league-rwa.png",
    "UG1": "comps/uganda-premier-league-uga.png",
    "ET1": "comps/ethiopian-premier-league-eth.png",
    "D2": "comps/2-bundesliga.png",
    "F2": "comps/ligue-2.png",
    "SP2": "comps/la-liga-2.png",
    "I2": "comps/serie-b.png",
    "E2": "comps/league-one.png",
    "E3": "comps/league-two.png",
    "ELC": "comps/championship.png",
    "DED": "comps/eredivisie.png",
    "PPL": "comps/liga-portugal.png",
    "FL1": "comps/ligue-1.png",
    "PD": "comps/la-liga.png",
    "BL1": "comps/bundesliga.png",
    "SA": "comps/serie-a.png",
    "PL": "comps/premier-league.png",
}

# Logos de compétitions complémentaires dans JoseArroyave/football-logos
COMPETITION_JOSEARROYAVE_MAP: Dict[str, str] = {
    "EC1": "logos/ecuador/Liga_Pro_Serie_A.svg",
    "PY1": "logos/paraguay/Copa_de_Primera.svg",
    "GH1": "logos/ghana/Ghana_Premier_League.svg",
    "SC0": "logos/scotland/Scottish_Premiership.svg",
    "SC1": "logos/scotland/Scottish_Championship.svg",
    "CZ1": "logos/czech-republic/Chance_Liga.svg",
    "TZ1": "logos/tanzania/NBC_Premier_League.svg",
    "TN1": "logos/tunisia/Ligue_1.svg",
    "DZ1": "logos/algeria/Ligue_1.svg",
    "CO1": "logos/colombia/Categoria_Primera_A.svg",
}

_VARIANT_SKIP = ("--white", "--black", "--dark", "--monochrome", "--unofficial", "--old", "--retro", "--outline")
_EXT_PRIORITY = {".png": 0, ".svg": 1, ".webp": 2, ".jpg": 3, ".jpeg": 3, ".gif": 4}
_SITEMAP_NS = {
    "s": "http://www.sitemaps.org/schemas/sitemap/0.9",
    "i": "http://www.google.com/schemas/sitemap-image/1.1",
}
_CRESTS_BASE = "https://raw.githubusercontent.com/football-logos/football-crests/main/"
_JOSE_BASE = "https://raw.githubusercontent.com/JoseArroyave/football-logos/refs/heads/main/"


def _logo_norm(name: str) -> str:
    base = _norm_name(name)
    if base in LOGO_NAME_OVERRIDES:
        return _norm_name(LOGO_NAME_OVERRIDES[base])
    cleaned = re.sub(r"\([^)]*\)", " ", name or "")
    cleaned = re.sub(r"[-_./']+", " ", cleaned)
    n = _norm_name(cleaned)
    return _norm_name(LOGO_NAME_OVERRIDES.get(n, n))


def _name_variants(team_name: str, short_name: str, aliases: List[str]) -> List[str]:
    keys_to_try: List[str] = []
    for raw in [team_name, short_name] + aliases:
        if not raw:
            continue
        for variant in (raw, re.sub(r"\s*\([^)]*\)", "", raw).strip()):
            n = _logo_norm(variant)
            if n and n not in keys_to_try:
                keys_to_try.append(n)
            # Variantes sans préfixes/suffixes génériques fréquents
            alt = re.sub(
                r"\b(de|da|do|du|del|la|le|les|el|al|ac|fc|fk|sk|sc|us|as|rc|ca|cs|cd|sd|bsc|afc|ssc|athletic|sporting|clube|club|sport|football)\b",
                " ",
                n,
            )
            alt = re.sub(r"\s+", " ", alt).strip()
            if len(alt) >= 4 and alt not in keys_to_try:
                keys_to_try.append(alt)
    return keys_to_try


def _match_in_club_map(
    team_name: str,
    short_name: str,
    country_keys: List[str],
    aliases: List[str],
    club_map: Dict[Tuple[str, str], str],
) -> Optional[str]:
    """Recherche stricte isolée par pays dans un index `{(country_key, norm_name): url}`."""
    if not country_keys:
        return None
    keys_to_try = _name_variants(team_name, short_name, aliases)
    for ck in country_keys:
        for k in keys_to_try:
            hit = club_map.get((ck, k))
            if hit:
                return hit

    for ck in country_keys:
        country_entries = [(k, url) for (cs, k), url in club_map.items() if cs == ck and len(k) >= 7]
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
    """Indexe le sitemap XML de football-logos.cc."""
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
    return _match_in_club_map(team_name, short_name, [c_slug] if c_slug else [], aliases, club_map)


def parse_football_crests_index(index_data: Dict[str, str]) -> Tuple[Dict[Tuple[str, str], str], Set[str]]:
    """Indexe `index.json` de `football-logos/football-crests`.

    Retourne `(club_map, available_paths)` avec priorité `.png > .svg > .webp > .gif`.
    """
    best_entries: Dict[Tuple[str, str], Tuple[int, str]] = {}
    available_paths = set(index_data.keys())

    for path in available_paths:
        parts = path.split("/")
        if len(parts) != 3 or parts[0] != "clubs":
            continue
        cc, fname = parts[1], parts[2]
        stem, ext = os.path.splitext(fname)
        ext = ext.lower()
        if stem.isdigit() or stem.startswith("hist-") or ext not in _EXT_PRIORITY:
            continue

        prio = _EXT_PRIORITY[ext]
        url = _CRESTS_BASE + urllib.parse.quote(path, safe="/")
        candidate_stems = [stem]
        if stem.startswith(f"{cc}-"):
            candidate_stems.append(stem[len(cc) + 1 :])

        for st in candidate_stems:
            for key_raw in (st, re.sub(r"-(fc|sc|ac|cf|fk|sk)$", "", st, flags=re.IGNORECASE)):
                norm_k = _logo_norm(key_raw)
                if not norm_k:
                    continue
                map_key = (cc, norm_k)
                cur = best_entries.get(map_key)
                if cur is None or prio < cur[0]:
                    best_entries[map_key] = (prio, url)

    club_map = {k: url for k, (_, url) in best_entries.items()}
    return club_map, available_paths


def parse_josearroyave_tree(paths: List[str]) -> Tuple[Dict[Tuple[str, str], str], Set[str]]:
    """Indexe l'arborescence Git de `JoseArroyave/football-logos` (SVG sous licence MIT)."""
    club_map: Dict[Tuple[str, str], str] = {}
    available_paths = set(paths)

    for path in paths:
        if not path.startswith("logos/") or not path.lower().endswith(".svg"):
            continue
        parts = path.split("/")
        if len(parts) != 3:
            continue
        c_slug, fname = parts[1], parts[2]
        if c_slug in ("tournaments", "collections"):
            continue
        stem = fname[:-4]
        low_stem = stem.lower()
        if any(tok in low_stem for tok in ("national_team", "football_association", "federation")):
            continue

        url = _JOSE_BASE + urllib.parse.quote(path, safe="/")
        raw_norm = _logo_norm(stem)
        if raw_norm:
            club_map.setdefault((c_slug, raw_norm), url)
        stripped = re.sub(r"\b(fc|sc|ac|cf|fk|sk)\b", " ", raw_norm)
        stripped = re.sub(r"\s+", " ", stripped).strip()
        if len(stripped) >= 4:
            club_map.setdefault((c_slug, stripped), url)

    return club_map, available_paths


def sync_logos_from_sitemap(db: Session) -> Dict[str, int]:
    """Met à jour en une seule requête HTTP tous les logos clubs/ligues manquants via football-logos.cc."""
    url = "https://football-logos.cc/image-sitemap.xml.gz"
    with httpx.Client(timeout=25.0, follow_redirects=True) as client:
        resp = client.get(url, headers={"User-Agent": "CalibreFootballApp/1.0 (+https://footvision.tiecoura806.workers.dev)"})
        resp.raise_for_status()
        xml_bytes = gzip.decompress(resp.content)

    club_map, page_map = parse_football_logos_sitemap(xml_bytes)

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


def sync_logos_from_football_crests(db: Session) -> Dict[str, int]:
    """Complète les clubs & ligues manquants (CIV, Mali, Sénégal, RDC, Écosse, etc.) via football-crests."""
    with httpx.Client(timeout=25.0, follow_redirects=True) as client:
        resp = client.get(
            _CRESTS_BASE + "index.json",
            headers={"User-Agent": "CalibreFootballApp/1.0 (+https://footvision.tiecoura806.workers.dev)"},
        )
        resp.raise_for_status()
        index_data = resp.json()

    club_map, available_paths = parse_football_crests_index(index_data)

    comps_updated = 0
    for comp in db.scalars(select(Competition).where(Competition.logo_url.is_(None))).all():
        rel = COMPETITION_CRESTS_MAP.get(comp.code)
        if rel and rel in available_paths:
            comp.logo_url = _CRESTS_BASE + urllib.parse.quote(rel, safe="/")
            comps_updated += 1

    teams = db.scalars(
        select(Team).options(joinedload(Team.aliases)).where(Team.logo_url.is_(None))
    ).unique().all()

    teams_updated = 0
    for team in teams:
        cc_list = COUNTRY_TO_CRESTS_CC.get(team.country, [])
        aliases = [a.alias for a in team.aliases]
        hit = _match_in_club_map(team.name, team.short_name, cc_list, aliases, club_map)
        if hit:
            team.logo_url = hit
            teams_updated += 1

    if comps_updated or teams_updated:
        db.commit()
    log_sync(
        db,
        "football_crests_github",
        "ok",
        requests_used=1,
        message=f"Logos ajoutés : {teams_updated} clubs, {comps_updated} ligues",
    )
    print(f"[logos] football-crests -> {teams_updated} clubs, {comps_updated} ligues mis à jour", flush=True)
    return {"teams_updated": teams_updated, "comps_updated": comps_updated}


def sync_logos_from_josearroyave(db: Session) -> Dict[str, int]:
    """Complète les logos manquants via les 4 700+ SVG MIT de JoseArroyave/football-logos."""
    headers = {
        "User-Agent": "CalibreFootballApp/1.0 (+https://footvision.tiecoura806.workers.dev)",
        "Accept": "application/vnd.github+json",
    }
    gh_token = os.getenv("GITHUB_TOKEN")
    if gh_token:
        headers["Authorization"] = f"Bearer {gh_token}"

    with httpx.Client(timeout=25.0, follow_redirects=True) as client:
        resp = client.get(
            "https://api.github.com/repos/JoseArroyave/football-logos/git/trees/main?recursive=1",
            headers=headers,
        )
        resp.raise_for_status()
        tree = resp.json().get("tree", [])

    paths = [item["path"] for item in tree if item.get("type") == "blob" and "path" in item]
    club_map, available_paths = parse_josearroyave_tree(paths)

    comps_updated = 0
    for comp in db.scalars(select(Competition).where(Competition.logo_url.is_(None))).all():
        rel = COMPETITION_JOSEARROYAVE_MAP.get(comp.code)
        if rel and rel in available_paths:
            comp.logo_url = _JOSE_BASE + urllib.parse.quote(rel, safe="/")
            comps_updated += 1

    teams = db.scalars(
        select(Team).options(joinedload(Team.aliases)).where(Team.logo_url.is_(None))
    ).unique().all()

    teams_updated = 0
    for team in teams:
        c_slug = JOSEARROYAVE_COUNTRY_OVERRIDES.get(team.country) or COUNTRY_TO_SLUG.get(team.country)
        aliases = [a.alias for a in team.aliases]
        hit = _match_in_club_map(team.name, team.short_name, [c_slug] if c_slug else [], aliases, club_map)
        if hit:
            team.logo_url = hit
            teams_updated += 1

    if comps_updated or teams_updated:
        db.commit()
    log_sync(
        db,
        "josearroyave_logos_mit",
        "ok",
        requests_used=1,
        message=f"Logos ajoutés : {teams_updated} clubs, {comps_updated} ligues",
    )
    print(f"[logos] JoseArroyave (MIT SVG) -> {teams_updated} clubs, {comps_updated} ligues mis à jour", flush=True)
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


def _thesportsdb_query_name(team_name: str) -> str:
    """Nettoie les sigles génériques pour maximiser la correspondance en 1 seule requête."""
    q = re.sub(r"\s*\([^)]*\)", "", team_name or "").strip()
    words = q.split()
    if len(words) >= 3:
        # Ex. "Coton Sport FC Garoua" -> "Coton Sport Garoua" (retrouve "Coton Sport de Garoua")
        filtered = [w for w in words if w.lower() not in {"fc", "sc", "ac", "cf", "fk", "sk", "afc", "ssc"}]
        if len(filtered) >= 2:
            q = " ".join(filtered)
    return q


def backfill_logos_from_thesportsdb(
    db: Session,
    max_teams: int = 20,
    delay_sec: float = 3.5,
) -> int:
    """Complète prudemment quelques clubs restants (ex. Cameroun, Mali, etc.) via TheSportsDB.

    Respecte strictement les limites de la clé gratuite `123` : s'arrête immédiatement
    en cas de HTTP 403/429 ou blocage Cloudflare 1015.
    """
    if max_teams <= 0:
        return 0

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
            query_name = _thesportsdb_query_name(team.name)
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
            target_core = re.sub(r"\s+", " ", re.sub(r"\b(de|du|des|da|do|la|le|les|el|al|fc|sc|ac|cf|fk|sk)\b", " ", target_norm)).strip()
            for cand in payload.get("teams") or []:
                if (cand.get("strSport") or "").lower() != "soccer":
                    continue
                if not _thesportsdb_country_matches(cand.get("strCountry") or "", team.country):
                    continue
                badge = (cand.get("strBadge") or cand.get("strTeamBadge") or "").strip()
                if not badge.startswith("https://"):
                    continue
                c_norm = _logo_norm(cand.get("strTeam") or "")
                c_core = re.sub(r"\s+", " ", re.sub(r"\b(de|du|des|da|do|la|le|les|el|al|fc|sc|ac|cf|fk|sk)\b", " ", c_norm)).strip()
                if c_norm == target_norm or (target_core and c_core == target_core):
                    best_badge = badge
                    break
                if (
                    best_badge is None
                    and len(target_core) >= 4
                    and len(c_core) >= 4
                    and (target_core in c_core or c_core in target_core)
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
