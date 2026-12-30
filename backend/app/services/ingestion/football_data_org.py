"""Client REST optimisé pour football-data.org (plan gratuit : 12 compétitions, 10 req/min).

Relie intelligemment les clubs football-data.org avec l'historique football-data.co.uk
(et précharge les équipes/alias/matchs en mémoire pour une exécution rapide sur Neon).
"""

import re
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Set, Tuple

import httpx
from sqlalchemy import select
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
    {"code": "BSA", "name": "Brasileirão Série A", "country": "Brazil", "priority": 10, "co_uk": None},
    {"code": "EC", "name": "UEFA Euro", "country": "Europe", "priority": 11, "co_uk": None},
    {"code": "WC", "name": "FIFA World Cup", "country": "World", "priority": 12, "co_uk": None},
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

# Correspondances connues football-data.org (normalisé) -> football-data.co.uk (normalisé)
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
}


def _norm_name(name: str) -> str:
    s = (name or "").lower().strip()
    s = s.replace("&", " ").replace("ü", "u").replace("ö", "o").replace("é", "e").replace("è", "e").replace("á", "a").replace("í", "i").replace("ó", "o").replace("ñ", "n")
    s = re.sub(r"\b(fc|afc|cf|sc|ac|as|ss|rc|ud|cd|sd|sv|vfb|vfl|tsg|fsv|bsc|rb|fk|sk|bv)\b", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return KNOWN_NAME_MAP.get(s, s)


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
            elif not existing[code].logo_url and code in COMPETITION_EMBLEMS:
                existing[code].logo_url = COMPETITION_EMBLEMS[code]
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
        """Synchronise les championnats prioritaires sur une fenêtre glissante (-120j / +21j)."""
        now = datetime.now(timezone.utc)
        date_from = (now - timedelta(days=120)).strftime("%Y-%m-%d")
        date_to = (now + timedelta(days=21)).strftime("%Y-%m-%d")
        target_codes = codes or [c["code"] for c in FREE_COMPETITIONS[:9]]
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
