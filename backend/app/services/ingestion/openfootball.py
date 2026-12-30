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

# Fichiers 2026-27 disponibles publiquement dans openfootball/europe
OPENFOOTBALL_SCHEDULES: Dict[str, Tuple[str, str]] = {
    "SC0": ("scotland/2026-27_sco1.txt", "2627"),
    "T1": ("turkey/2026-27_tr1.txt", "2627"),
    "G1": ("greece/2026-27_gr1.txt", "2627"),
    "SWZ": ("switzerland/2026-27_ch1.txt", "2026/2027"),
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
