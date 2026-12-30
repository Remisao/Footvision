"""Parseur CC0 (domaine public) pour les calendriers 2026-27 de openfootball/europe.

Permet d'obtenir gratuitement les prochains matchs (sans clé ni quota) pour les
championnats absents du plan gratuit de football-data.org (Écosse, Turquie,
Grèce, Suisse), tout en laissant les résultats officiels à football-data.co.uk.
"""

import re
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Set, Tuple

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.db_models import Competition, Match, Team, TeamAlias
from app.services.ingestion.cache import log_sync
from app.services.ingestion.football_data_org import _norm_name

# Fichiers 2026-27 disponibles publiquement dans openfootball/europe (prochains matchs live)
OPENFOOTBALL_SCHEDULES: Dict[str, Tuple[str, str]] = {
    "SC0": ("scotland/2026-27_sco1.txt", "2627"),
    "T1": ("turkey/2026-27_tr1.txt", "2627"),
    "G1": ("greece/2026-27_gr1.txt", "2627"),
    "SWZ": ("switzerland/2026-27_ch1.txt", "2026/2027"),
    "CZ1": ("czech-republic/2026-27_cz1.txt", "2627"),
}

# Catalogue vérifié de fichiers CC0 (openfootball/world, openfootball/south-america, openfootball/europe)
# Format : code -> liste de (repo, rel_path, season_label)
OPENFOOTBALL_WORLD_CATALOG: Dict[str, List[Tuple[str, str, str]]] = {
    "CI1": [
        ("world", "africa/ivory-coast/2023-24_ci1.txt", "2324"),
        ("world", "africa/ivory-coast/2024-25_ci1.txt", "2425"),
        ("world", "africa/ivory-coast/2025-26_ci1.txt", "2526"),
    ],
    "ML1": [
        ("world", "africa/mali/2023-24_ml1.txt", "2324"),
        ("world", "africa/mali/2024-25_ml1.txt", "2425"),
        ("world", "africa/mali/2025-26_ml1.txt", "2526"),
    ],
    "SN1": [
        ("world", "africa/senegal/2023-24_sn1.txt", "2324"),
        ("world", "africa/senegal/2024-25_sn1.txt", "2425"),
        ("world", "africa/senegal/2025-26_sn1.txt", "2526"),
    ],
    "MA1": [
        ("world", "africa/morocco/2022-23_ma1.txt", "2223"),
        ("world", "africa/morocco/2023-24_ma1.txt", "2324"),
        ("world", "africa/morocco/2024-25_ma1.txt", "2425"),
    ],
    "EG1": [
        ("world", "africa/egypt/2022-23_eg1.txt", "2223"),
        ("world", "africa/egypt/2023-24_eg1.txt", "2324"),
        ("world", "africa/egypt/2024-25_eg1.txt", "2425"),
    ],
    "DZ1": [
        ("world", "africa/algeria/2023-24_dz1.txt", "2324"),
        ("world", "africa/algeria/2024-25_dz1.txt", "2425"),
        ("world", "africa/algeria/2025-26_dz1.txt", "2526"),
    ],
    "ZA1": [
        ("world", "africa/south-africa/2022-23_za1.txt", "2223"),
        ("world", "africa/south-africa/2023-24_za1.txt", "2324"),
        ("world", "africa/south-africa/2024-25_za1.txt", "2425"),
    ],
    "CM1": [
        ("world", "africa/cameroon/2019-20_cm1.txt", "1920"),
        ("world", "africa/cameroon/2024-25_cm1.txt", "2425"),
    ],
    "NG1": [
        ("world", "africa/nigeria/2025-26_ng1.txt", "2526"),
    ],
    "GH1": [
        ("world", "africa/ghana/2023-24_gh1.txt", "2324"),
        ("world", "africa/ghana/2024-25_gh1.txt", "2425"),
        ("world", "africa/ghana/2025-26_gh1.txt", "2526"),
    ],
    "TN1": [
        ("world", "africa/tunisia/2024-25_tn1.txt", "2425"),
        ("world", "africa/tunisia/2025-26_tn1.txt", "2526"),
    ],
    "BF1": [
        ("world", "africa/burkina-faso/2023-24_bf1.txt", "2324"),
        ("world", "africa/burkina-faso/2024-25_bf1.txt", "2425"),
    ],
    "GN1": [
        ("world", "africa/guinea/2024-25_gn1.txt", "2425"),
        ("world", "africa/guinea/2025-26_gn1.txt", "2526"),
    ],
    "CD1": [
        ("world", "africa/dr-congo/2023-24_cd1.txt", "2324"),
        ("world", "africa/dr-congo/2024-25_cd1.txt", "2425"),
    ],
    "TG1": [
        ("world", "africa/togo/2024-25_tg1.txt", "2425"),
        ("world", "africa/togo/2025-26_tg1.txt", "2526"),
    ],
    "BJ1": [
        ("world", "africa/benin/2025-26_bj1.txt", "2526"),
    ],
    "GA1": [
        ("world", "africa/gabon/2024-25_ga1.txt", "2425"),
        ("world", "africa/gabon/2026_ga1.txt", "2026"),
    ],
    "AO1": [
        ("world", "africa/angola/2024-25_ao1.txt", "2425"),
        ("world", "africa/angola/2025-26_ao1.txt", "2526"),
    ],
    "MR1": [
        ("world", "africa/mauritania/2024-25_mr1.txt", "2425"),
        ("world", "africa/mauritania/2025-26_mr1.txt", "2526"),
    ],
    "NE1": [
        ("world", "africa/niger/2024-25_ne1.txt", "2425"),
        ("world", "africa/niger/2025-26_ne1.txt", "2526"),
    ],
    "KE1": [
        ("world", "africa/kenya/2024-25_ke1.txt", "2425"),
        ("world", "africa/kenya/2025-26_ke1.txt", "2526"),
    ],
    "TZ1": [
        ("world", "africa/tanzania/2024-25_tz1.txt", "2425"),
        ("world", "africa/tanzania/2025-26_tz1.txt", "2526"),
    ],
    "ZM1": [
        ("world", "africa/zambia/2024-25_zm1.txt", "2425"),
        ("world", "africa/zambia/2025-26_zm1.txt", "2526"),
    ],
    "RW1": [
        ("world", "africa/rwanda/2024-25_rw1.txt", "2425"),
        ("world", "africa/rwanda/2025-26_rw1.txt", "2526"),
    ],
    "UG1": [
        ("world", "africa/uganda/2024-25_ug1.txt", "2425"),
        ("world", "africa/uganda/2025-26_ug1.txt", "2526"),
    ],
    "ET1": [
        ("world", "africa/ethiopia/2024-25_et1.txt", "2425"),
        ("world", "africa/ethiopia/2025-26_et1.txt", "2526"),
    ],
    "ZW1": [
        ("world", "africa/zimbabwe/2025_zw1.txt", "2025"),
        ("world", "africa/zimbabwe/2026_zw1.txt", "2026"),
    ],
    "SA1": [
        ("world", "middle-east/saudi-arabia/2024-25_sa1.txt", "2425"),
    ],
    "CO1": [
        ("south-america", "colombia/2023_co1.txt", "2023"),
        ("south-america", "colombia/2024_co1.txt", "2024"),
        ("south-america", "colombia/2025_co1.txt", "2025"),
    ],
    "EC1": [
        ("south-america", "ecuador/2025_ec1.txt", "2025"),
    ],
    "PY1": [
        ("south-america", "paraguay/2025_py1.txt", "2025"),
    ],
    "CZ1": [
        ("europe", "czech-republic/2026-27_cz1.txt", "2627"),
    ],
}

_MONTHS = {
    "Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6,
    "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12,
}

_DATE_RE = re.compile(
    r"^(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+(\d{1,2})(?:\s+(\d{4}))?"
)
_TIME_PREFIX_RE = re.compile(r"^(\d{1,2}:\d{2})\s+(.*)$")
_VS_SPLIT_RE = re.compile(r"\s+v\s+")
_SCORE_RE = re.compile(r"^(.+?)\s+(\d+)-(\d+)(?:\s*\(\d+-\d+\))?\s+(.+?)$")
_HEADER_SEASON_RE = re.compile(r"(\d{4})/(\d{2,4})")


def parse_openfootball_txt(text: str, default_start_year: int = 2026) -> List[dict]:
    """Extrait les rencontres (à venir ou jouées) depuis un fichier Football.TXT."""
    fixtures: List[dict] = []
    current_date: Optional[Tuple[int, int, int]] = None  # (year, month, day)
    current_time: Tuple[int, int] = (15, 0)
    current_year_hint = default_start_year

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("="):
            m_season = _HEADER_SEASON_RE.search(line)
            if m_season:
                current_year_hint = int(m_season.group(1))
            continue
        if line.startswith("#") or line.startswith("▪") or line.startswith("(") or line.startswith("["):
            continue

        m_date = _DATE_RE.match(line)
        if m_date:
            month = _MONTHS[m_date.group(1)]
            day = int(m_date.group(2))
            if m_date.group(3):
                year = int(m_date.group(3))
                current_year_hint = year if month >= 7 else year - 1
            else:
                year = current_year_hint if month >= 7 else current_year_hint + 1
            current_date = (year, month, day)
            current_time = (15, 0)
            continue

        if current_date is None:
            continue

        # Ignore les lignes de buteurs indentées qui ne contiennent ni " v " ni score "X-Y"
        if " v " not in line and not re.search(r"\s\d+-\d+\s", line):
            continue

        m_time = _TIME_PREFIX_RE.match(line)
        rest = line
        if m_time:
            hh, mm = m_time.group(1).split(":")
            current_time = (int(hh), int(mm))
            rest = m_time.group(2).strip()

        home_name = away_name = None
        if _VS_SPLIT_RE.search(rest):
            parts = _VS_SPLIT_RE.split(rest, maxsplit=1)
            if len(parts) == 2:
                home_name = parts[0].strip()
                away_name = parts[1].strip()
        else:
            m_score = _SCORE_RE.match(rest)
            if m_score:
                home_name = m_score.group(1).strip()
                away_name = m_score.group(4).strip()

        if not home_name or not away_name:
            continue

        # Nettoyage des annotations éventuelles en fin de ligne (ex. "@" ou "[...]")
        away_name = re.sub(r"\s*(?:@|\[).*$", "", away_name).strip()
        if not away_name:
            continue

        kickoff = datetime(
            current_date[0], current_date[1], current_date[2],
            current_time[0], current_time[1],
            tzinfo=timezone.utc,
        )
        fixtures.append({
            "kickoff_at": kickoff,
            "home_name": home_name,
            "away_name": away_name,
        })

    return fixtures


def fetch_openfootball_schedule(rel_path: str) -> str:
    """Télécharge un fichier texte public depuis openfootball/europe."""
    url = f"https://raw.githubusercontent.com/openfootball/europe/master/{rel_path}"
    with httpx.Client(timeout=20.0, follow_redirects=True) as client:
        resp = client.get(url, headers={"User-Agent": "Footvision/1.0"})
        resp.raise_for_status()
    return resp.text


def sync_openfootball_upcoming(
    db: Session,
    codes: Optional[List[str]] = None,
    days_ahead: int = 35,
) -> Dict[str, int]:
    """Importe les matchs à venir (-1j à +days_ahead) sans écraser les résultats officiels."""
    now = datetime.now(timezone.utc)
    min_dt = now - timedelta(days=1)
    max_dt = now + timedelta(days=days_ahead)

    target_codes = codes or list(OPENFOOTBALL_SCHEDULES.keys())
    comps_by_code = {c.code: c for c in db.scalars(select(Competition)).all()}

    all_teams = db.scalars(select(Team)).all()
    teams_by_norm: Dict[str, Team] = {}
    for t in all_teams:
        teams_by_norm.setdefault(_norm_name(t.name), t)
        teams_by_norm.setdefault(_norm_name(t.short_name), t)
    existing_alias_keys: Set[Tuple[str, str]] = {
        (a.alias, a.source) for a in db.scalars(select(TeamAlias)).all()
    }

    summary: Dict[str, int] = {}
    for code in target_codes:
        entry = OPENFOOTBALL_SCHEDULES.get(code)
        comp = comps_by_code.get(code)
        if not entry or comp is None:
            continue
        rel_path, season_label = entry
        try:
            text = fetch_openfootball_schedule(rel_path)
            parsed = parse_openfootball_txt(text)
            window_fixtures = [f for f in parsed if min_dt <= f["kickoff_at"] <= max_dt]

            existing_matches = db.scalars(
                select(Match).where(Match.competition_id == comp.id)
            ).all()
            existing_by_ext: Dict[str, Match] = {
                m.external_id: m for m in existing_matches if m.external_id
            }
            finished_keys: Set[Tuple[int, int, str]] = set()
            for m in existing_matches:
                if m.status == "FINISHED":
                    for delta in (-1, 0, 1):
                        d_str = (m.kickoff_at + timedelta(days=delta)).strftime("%Y%m%d")
                        finished_keys.add((m.home_team_id, m.away_team_id, d_str))

            new_teams: List[Team] = []
            pending_aliases: List[Tuple[Team, str]] = []

            def resolve_team(name: str) -> Team:
                norm = _norm_name(name)
                team = teams_by_norm.get(norm)
                if team is None:
                    team = Team(
                        external_id=None,
                        name=name,
                        short_name=name[:30],
                        country=comp.country,
                        is_demo=False,
                    )
                    db.add(team)
                    new_teams.append(team)
                    teams_by_norm[norm] = team
                key = (name, "openfootball")
                if key not in existing_alias_keys:
                    existing_alias_keys.add(key)
                    pending_aliases.append((team, name))
                return team

            resolved = [(f, resolve_team(f["home_name"]), resolve_team(f["away_name"])) for f in window_fixtures]
            if new_teams:
                db.flush()
            for team, alias_str in pending_aliases:
                db.add(TeamAlias(team_id=team.id, alias=alias_str, source="openfootball"))

            new_matches: List[Match] = []
            added_or_updated = 0
            for f, home_team, away_team in resolved:
                ko = f["kickoff_at"]
                date_key = ko.strftime("%Y%m%d")
                if (home_team.id, away_team.id, date_key) in finished_keys:
                    continue
                ext_id = f"of:{code}:{season_label}:{home_team.id}:{away_team.id}:{date_key}"
                existing = existing_by_ext.get(ext_id)
                if existing is not None:
                    if existing.status != "FINISHED":
                        existing.kickoff_at = ko
                        added_or_updated += 1
                    continue
                match = Match(
                    external_id=ext_id,
                    competition_id=comp.id,
                    season=season_label,
                    kickoff_at=ko,
                    status="SCHEDULED",
                    home_team_id=home_team.id,
                    away_team_id=away_team.id,
                    source="openfootball",
                    is_demo=False,
                )
                new_matches.append(match)
                existing_by_ext[ext_id] = match
                added_or_updated += 1

            if new_matches:
                db.add_all(new_matches)
            db.commit()
            summary[code] = added_or_updated
            log_sync(
                db,
                provider="openfootball",
                status="ok",
                requests_used=1,
                message=f"{code}: {added_or_updated} matchs à venir synchronisés",
            )
            print(f"[openfootball] {code} -> {added_or_updated} matchs à venir synchronisés", flush=True)
        except Exception as exc:
            db.rollback()
            summary[code] = -1
            print(f"[openfootball] {code} erreur : {exc}", flush=True)
            log_sync(db, "openfootball", "error", requests_used=1, message=f"{code}: {exc}")

    return summary


_SINGLE_YEAR_HEADER_RE = re.compile(r"\b(20\d{2})\b")
_TRAILING_SCORE_RE = re.compile(r"^(.+?)\s+(\d+)-(\d+)(?:\s*\((\d+)-(\d+)\))?$")
_MID_SCORE_RE = re.compile(r"^(.+?)\s+(\d+)-(\d+)(?:\s*\((\d+)-(\d+)\))?\s+(.+?)$")
_SKIP_MARKERS = ("[cancelled]", "[postponed]", "[abandoned]", "[awarded]", "[void]", "[suspended]")


def parse_openfootball_results(text: str, default_start_year: int = 2025) -> List[dict]:
    """Parse les résultats terminés Football.TXT (formats `world`, `south-america` et `europe`)."""
    results: List[dict] = []
    current_date: Optional[Tuple[int, int, int]] = None
    current_time: Tuple[int, int] = (15, 0)
    current_year_hint = default_start_year
    is_single_year_season = False

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("="):
            m_split = _HEADER_SEASON_RE.search(line)
            if m_split:
                current_year_hint = int(m_split.group(1))
                is_single_year_season = False
            else:
                m_single = _SINGLE_YEAR_HEADER_RE.search(line)
                if m_single:
                    current_year_hint = int(m_single.group(1))
                    is_single_year_season = True
            continue
        if line.startswith("#") or line.startswith("▪") or line.startswith("(") or line.startswith("["):
            continue

        m_date = _DATE_RE.match(line)
        if m_date:
            month = _MONTHS[m_date.group(1)]
            day = int(m_date.group(2))
            if m_date.group(3):
                year = int(m_date.group(3))
                current_year_hint = year if (is_single_year_season or month >= 7) else year - 1
            else:
                year = current_year_hint if (is_single_year_season or month >= 7) else current_year_hint + 1
            current_date = (year, month, day)
            current_time = (15, 0)
            continue

        if current_date is None:
            continue

        lower_line = line.lower()
        if any(marker in lower_line for marker in _SKIP_MARKERS):
            continue
        # Ignore les lignes de buteurs qui ne contiennent aucun score de match
        if not re.search(r"\b\d+-\d+\b", line):
            continue

        m_time = _TIME_PREFIX_RE.match(line)
        rest = line
        if m_time:
            hh, mm = m_time.group(1).split(":")
            current_time = (int(hh), int(mm))
            rest = m_time.group(2).strip()

        # Retire les annotations de stade/note éventuelles en fin de ligne
        rest = re.sub(r"\s*(?:@|\[).*$", "", rest).strip()

        home_name = away_name = None
        home_goals = away_goals = None
        home_ht = away_ht = None

        if _VS_SPLIT_RE.search(rest):
            parts = _VS_SPLIT_RE.split(rest, maxsplit=1)
            if len(parts) == 2:
                home_name = parts[0].strip()
                m_tail = _TRAILING_SCORE_RE.match(parts[1].strip())
                if m_tail:
                    away_name = m_tail.group(1).strip()
                    home_goals = int(m_tail.group(2))
                    away_goals = int(m_tail.group(3))
                    if m_tail.group(4) is not None and m_tail.group(5) is not None:
                        home_ht = int(m_tail.group(4))
                        away_ht = int(m_tail.group(5))
        else:
            m_mid = _MID_SCORE_RE.match(rest)
            if m_mid:
                home_name = m_mid.group(1).strip()
                home_goals = int(m_mid.group(2))
                away_goals = int(m_mid.group(3))
                if m_mid.group(4) is not None and m_mid.group(5) is not None:
                    home_ht = int(m_mid.group(4))
                    away_ht = int(m_mid.group(5))
                away_name = m_mid.group(6).strip()

        if (
            not home_name
            or not away_name
            or home_goals is None
            or away_goals is None
            or home_name == away_name
        ):
            continue

        kickoff = datetime(
            current_date[0], current_date[1], current_date[2],
            current_time[0], current_time[1],
            tzinfo=timezone.utc,
        )
        results.append({
            "kickoff_at": kickoff,
            "home_name": home_name[:115],
            "away_name": away_name[:115],
            "home_goals": home_goals,
            "away_goals": away_goals,
            "home_ht_goals": home_ht,
            "away_ht_goals": away_ht,
        })

    return results


def fetch_openfootball_file(repo: str, rel_path: str) -> str:
    """Télécharge un fichier texte CC0 depuis github.com/openfootball/<repo>."""
    url = f"https://raw.githubusercontent.com/openfootball/{repo}/master/{rel_path}"
    with httpx.Client(timeout=25.0, follow_redirects=True) as client:
        resp = client.get(url, headers={"User-Agent": "Footvision/1.0"})
        resp.raise_for_status()
    return resp.text


def sync_openfootball_world_results(
    db: Session,
    codes: Optional[List[str]] = None,
) -> Dict[str, int]:
    """Importe les résultats historiques CC0 des championnats africains et mondiaux (openfootball)."""
    target_codes = codes or list(OPENFOOTBALL_WORLD_CATALOG.keys())
    comps_by_code = {c.code: c for c in db.scalars(select(Competition)).all()}

    # Indexe les équipes par (pays, nom normalisé) afin d'éviter toute collision entre continents
    all_teams = db.scalars(select(Team)).all()
    teams_by_country_norm: Dict[Tuple[str, str], Team] = {}
    for t in all_teams:
        teams_by_country_norm.setdefault((t.country, _norm_name(t.name)), t)
        teams_by_country_norm.setdefault((t.country, _norm_name(t.short_name)), t)
    existing_alias_keys: Set[Tuple[str, str]] = {
        (a.alias, a.source) for a in db.scalars(select(TeamAlias)).all()
    }

    summary: Dict[str, int] = {}
    for code in target_codes:
        entries = OPENFOOTBALL_WORLD_CATALOG.get(code)
        comp = comps_by_code.get(code)
        if not entries or comp is None:
            continue

        total_added = 0
        has_any_ht = comp.has_halftime
        try:
            existing_matches = db.scalars(select(Match).where(Match.competition_id == comp.id)).all()
            existing_by_ext: Dict[str, Match] = {m.external_id: m for m in existing_matches if m.external_id}
            existing_keys: Set[Tuple[int, int, str]] = set()
            for m in existing_matches:
                for delta in (-1, 0, 1):
                    existing_keys.add((m.home_team_id, m.away_team_id, (m.kickoff_at + timedelta(days=delta)).strftime("%Y%m%d")))

            for repo, rel_path, season_label in entries:
                try:
                    text = fetch_openfootball_file(repo, rel_path)
                except Exception as fetch_exc:
                    print(f"[openfootball_world] {code} {rel_path} ignoré : {fetch_exc}", flush=True)
                    continue

                parsed = parse_openfootball_results(text)
                if not parsed:
                    continue

                new_teams: List[Team] = []
                pending_aliases: List[Tuple[Team, str]] = []
                alias_source = f"openfootball_{code.lower()}"

                def resolve_team(name: str) -> Team:
                    norm = _norm_name(name)
                    c_key = (comp.country, norm)
                    team = teams_by_country_norm.get(c_key)
                    if team is None:
                        team = Team(
                            external_id=None,
                            name=name,
                            short_name=name[:30],
                            country=comp.country,
                            is_demo=False,
                        )
                        db.add(team)
                        new_teams.append(team)
                        teams_by_country_norm[c_key] = team
                    alias_key = (name, alias_source)
                    if alias_key not in existing_alias_keys:
                        existing_alias_keys.add(alias_key)
                        pending_aliases.append((team, name))
                    return team

                resolved = [(f, resolve_team(f["home_name"]), resolve_team(f["away_name"])) for f in parsed]
                if new_teams:
                    db.flush()
                for team, alias_str in pending_aliases:
                    db.add(TeamAlias(team_id=team.id, alias=alias_str, source=alias_source))

                new_matches: List[Match] = []
                for f, home_team, away_team in resolved:
                    ko = f["kickoff_at"]
                    date_key = ko.strftime("%Y%m%d")
                    if f["home_ht_goals"] is not None:
                        has_any_ht = True
                    ext_id = f"ofw:{code}:{season_label}:{home_team.id}:{away_team.id}:{date_key}"
                    if ext_id in existing_by_ext or (home_team.id, away_team.id, date_key) in existing_keys:
                        continue
                    match = Match(
                        external_id=ext_id,
                        competition_id=comp.id,
                        season=season_label,
                        kickoff_at=ko,
                        status="FINISHED",
                        home_team_id=home_team.id,
                        away_team_id=away_team.id,
                        home_goals=f["home_goals"],
                        away_goals=f["away_goals"],
                        home_ht_goals=f["home_ht_goals"],
                        away_ht_goals=f["away_ht_goals"],
                        source="openfootball_world",
                        is_demo=False,
                    )
                    new_matches.append(match)
                    existing_by_ext[ext_id] = match
                    existing_keys.add((home_team.id, away_team.id, date_key))

                if new_matches:
                    db.add_all(new_matches)
                    total_added += len(new_matches)

            comp.has_halftime = bool(has_any_ht)
            db.commit()
            summary[code] = total_added
            print(f"[openfootball_world] {code} ({comp.country}) -> {total_added} matchs importés", flush=True)
            log_sync(db, "openfootball_world", "ok", requests_used=len(entries), message=f"{code}: {total_added} matchs importés")
        except Exception as exc:
            db.rollback()
            summary[code] = -1
            print(f"[openfootball_world] {code} erreur : {exc}", flush=True)
            log_sync(db, "openfootball_world", "error", requests_used=len(entries), message=f"{code}: {exc}")

    return summary

