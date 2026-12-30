"""Client REST pour football-data.org (plan gratuit : 12 compétitions, 10 req/min)."""

from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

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
    {"code": "PL", "name": "Premier League", "country": "England", "priority": 1, "co_uk": "E0", "has_rich": True},
    {"code": "PD", "name": "La Liga", "country": "Spain", "priority": 2, "co_uk": "SP1", "has_rich": True},
    {"code": "BL1", "name": "Bundesliga", "country": "Germany", "priority": 3, "co_uk": "D1", "has_rich": True},
    {"code": "SA", "name": "Serie A", "country": "Italy", "priority": 4, "co_uk": "I1", "has_rich": True},
    {"code": "FL1", "name": "Ligue 1", "country": "France", "priority": 5, "co_uk": "F1", "has_rich": True},
    {"code": "CL", "name": "UEFA Champions League", "country": "Europe", "priority": 6, "co_uk": None, "has_rich": False},
    {"code": "PPL", "name": "Primeira Liga", "country": "Portugal", "priority": 7, "co_uk": "P1", "has_rich": True},
    {"code": "DED", "name": "Eredivisie", "country": "Netherlands", "priority": 8, "co_uk": "N1", "has_rich": True},
    {"code": "ELC", "name": "Championship", "country": "England", "priority": 9, "co_uk": "E1", "has_rich": True},
    {"code": "BSA", "name": "Brasileirão Série A", "country": "Brazil", "priority": 10, "co_uk": None, "has_rich": False},
    {"code": "EC", "name": "UEFA Euro", "country": "Europe", "priority": 11, "co_uk": None, "has_rich": False},
    {"code": "WC", "name": "FIFA World Cup", "country": "World", "priority": 12, "co_uk": None, "has_rich": False},
]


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

        # Le plan gratuit autorise 10 requêtes/minute : on garde une marge à 9/min
        respect_rate_limit("football_data_org", max_per_minute=9)
        headers = {"X-Auth-Token": self.token}
        with httpx.Client(base_url=self.BASE_URL, headers=headers, timeout=20.0) as client:
            response = client.get(path, params=params)
            response.raise_for_status()
            payload = response.json()

        set_cached_payload(db, cache_key, "football_data_org", payload, ttl or self.cache_ttl)
        return payload

    def upsert_competitions(self, db: Session) -> Dict[str, Competition]:
        """Crée ou met à jour les 12 compétitions du plan gratuit."""
        result: Dict[str, Competition] = {}
        for item in FREE_COMPETITIONS:
            comp = db.scalar(select(Competition).where(Competition.code == item["code"]))
            if comp is None:
                comp = Competition(
                    code=item["code"],
                    name=item["name"],
                    country=item["country"],
                    priority=item["priority"],
                    region="South America" if item["code"] == "BSA" else ("World" if item["code"] == "WC" else "Europe"),
                    has_halftime=True,
                    has_corners=False,  # Non fourni sur le plan gratuit football-data.org (vient des CSV co.uk)
                    has_cards=False,
                    has_shots=False,
                    has_odds=False,
                    has_referee=True,
                    football_data_co_uk_code=item["co_uk"],
                )
                db.add(comp)
                db.flush()
            result[item["code"]] = comp
        db.commit()
        return result

    def _upsert_team(self, db: Session, raw: dict, country: str) -> Team:
        ext_id = f"fd:{raw['id']}"
        team = db.scalar(select(Team).where(Team.external_id == ext_id))
        if team is None:
            # Essaie de rattacher par nom exact si déjà créé via CSV historique
            team = db.scalar(select(Team).where(Team.name == raw["name"]))
        if team is None:
            team = Team(
                external_id=ext_id,
                name=raw["name"],
                short_name=raw.get("shortName") or raw.get("tla") or raw["name"],
                country=country,
                logo_url=raw.get("crest"),
                is_demo=False,
            )
            db.add(team)
            db.flush()
        else:
            team.external_id = ext_id
            team.logo_url = raw.get("crest") or team.logo_url
            team.is_demo = False

        # Ajoute l'alias normalisé pour faciliter la fusion avec football-data.co.uk
        for candidate in {raw.get("name"), raw.get("shortName")}:
            if candidate:
                existing_alias = db.scalar(
                    select(TeamAlias).where(TeamAlias.alias == candidate, TeamAlias.source == "football_data_org")
                )
                if existing_alias is None:
                    db.add(TeamAlias(team_id=team.id, alias=candidate, source="football_data_org"))
        return team

    def sync_competition_matches(
        self,
        db: Session,
        competition_code: str,
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
    ) -> int:
        """Synchronise les matchs d'une compétition (priorité aux résultats récents et 14 prochains jours)."""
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
        matches_raw: List[dict] = payload.get("matches", [])
        count = 0

        for m in matches_raw:
            home_raw = m.get("homeTeam") or {}
            away_raw = m.get("awayTeam") or {}
            if not home_raw.get("id") or not away_raw.get("id"):
                continue

            home_team = self._upsert_team(db, home_raw, comp.country)
            away_team = self._upsert_team(db, away_raw, comp.country)

            ext_id = f"fd:{m['id']}"
            kickoff = datetime.fromisoformat(m["utcDate"].replace("Z", "+00:00"))
            score = m.get("score") or {}
            full_time = score.get("fullTime") or {}
            half_time = score.get("halfTime") or {}
            season_start = (m.get("season") or {}).get("startDate", "2026")[:4]
            referees = m.get("referees") or []
            referee_name = referees[0].get("name") if referees else None

            match = db.scalar(select(Match).where(Match.external_id == ext_id))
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
                db.add(match)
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
            count += 1

        db.commit()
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
                stats[code] = -1
                log_sync(db, "football_data_org", "error", requests_used=1, message=f"{code}: {exc}")
        return stats
