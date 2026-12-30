"""Client optionnel pour The Odds API (offre gratuite : 500 crédits/mois)."""

from typing import Dict, List, Optional

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.db_models import Match, OddsSnapshot
from app.services.ingestion.cache import (
    get_cached_payload,
    log_sync,
    monthly_requests_used,
    set_cached_payload,
)

# Correspondance code interne -> sport_key The Odds API
ODDS_SPORT_KEYS: Dict[str, str] = {
    "PL": "soccer_epl",
    "PD": "soccer_spain_la_liga",
    "BL1": "soccer_germany_bundesliga",
    "SA": "soccer_italy_serie_a",
    "FL1": "soccer_france_ligue_one",
    "CL": "soccer_uefa_champs_league",
    "ELC": "soccer_efl_champ",
    "E2": "soccer_england_league1",
    "E3": "soccer_england_league2",
    "F2": "soccer_france_ligue_two",
    "SP2": "soccer_spain_segunda_division",
    "D2": "soccer_germany_bundesliga2",
    "I2": "soccer_italy_serie_b",
    "PPL": "soccer_portugal_primeira_liga",
    "DED": "soccer_netherlands_eredivisie",
    "SC0": "soccer_spl",
    "B1": "soccer_belgium_first_div",
    "T1": "soccer_turkey_super_league",
    "G1": "soccer_greece_super_league",
    "AUT": "soccer_austria_bundesliga",
    "SWZ": "soccer_switzerland_superleague",
    "DNK": "soccer_denmark_superliga",
    "SWE": "soccer_sweden_allsvenskan",
    "NOR": "soccer_norway_eliteserien",
    "POL": "soccer_poland_ekstraklasa",
    "BSA": "soccer_brazil_campeonato",
    "ARG": "soccer_argentina_primera_division",
    "USA": "soccer_usa_mls",
    "MEX": "soccer_mexico_ligamx",
    "JPN": "soccer_japan_j_league",
    "CHN": "soccer_china_superleague",
}


class OddsApiClient:
    """Récupère les cotes en protégeant strictement le budget mensuel gratuit."""

    BASE_URL = "https://api.the-odds-api.com/v4"

    def __init__(self, api_key: Optional[str] = None):
        settings = get_settings()
        self.api_key = (api_key if api_key is not None else settings.odds_api_key).strip()
        self.monthly_budget = settings.odds_api_monthly_budget
        self.cache_ttl = settings.cache_ttl_odds_sec

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key)

    def fetch_league_h2h_odds(self, db: Session, competition_code: str) -> int:
        """Charge les cotes 1/N/2 (région EU = 1 crédit seulement par appel)."""
        if not self.is_configured:
            return 0
        sport_key = ODDS_SPORT_KEYS.get(competition_code)
        if not sport_key:
            return 0

        used = monthly_requests_used(db, "the_odds_api")
        if used >= self.monthly_budget:
            log_sync(db, "the_odds_api", "skipped", message=f"Budget mensuel atteint ({used}/{self.monthly_budget})")
            return 0

        cache_key = f"odds:{sport_key}:eu:h2h"
        cached = get_cached_payload(db, cache_key)
        quota_remaining: Optional[int] = None

        if cached is not None:
            events: List[dict] = cached
        else:
            params = {
                "apiKey": self.api_key,
                "regions": "eu",
                "markets": "h2h",
                "oddsFormat": "decimal",
            }
            with httpx.Client(base_url=self.BASE_URL, timeout=20.0) as client:
                resp = client.get(f"/sports/{sport_key}/odds", params=params)
                resp.raise_for_status()
                events = resp.json()
                rem_hdr = resp.headers.get("x-requests-remaining")
                if rem_hdr and rem_hdr.isdigit():
                    quota_remaining = int(rem_hdr)
            set_cached_payload(db, cache_key, "the_odds_api", events, self.cache_ttl)
            log_sync(
                db,
                "the_odds_api",
                "ok",
                requests_used=1,
                quota_remaining=quota_remaining,
                message=f"{competition_code}: {len(events)} matchs avec cotes",
            )

        stored = 0
        upcoming = db.scalars(select(Match).where(Match.status.in_(["SCHEDULED", "TIMED"]))).all()
        for ev in events:
            home_name = (ev.get("home_team") or "").lower()
            away_name = (ev.get("away_team") or "").lower()
            match = next(
                (
                    m
                    for m in upcoming
                    if home_name[:6] in m.home_team.name.lower() and away_name[:6] in m.away_team.name.lower()
                ),
                None,
            )
            if match is None:
                continue

            bookmakers = ev.get("bookmakers") or []
            if not bookmakers:
                continue
            # Moyenne des cotes sur les bookmakers disponibles
            sums = {"H": [], "D": [], "A": []}
            for bm in bookmakers:
                for mk in bm.get("markets", []):
                    if mk.get("key") != "h2h":
                        continue
                    for outcome in mk.get("outcomes", []):
                        o_name = (outcome.get("name") or "").lower()
                        price = float(outcome.get("price", 0))
                        if price <= 1.0:
                            continue
                        if o_name == "draw":
                            sums["D"].append(price)
                        elif o_name == home_name:
                            sums["H"].append(price)
                        elif o_name == away_name:
                            sums["A"].append(price)

            for sel, prices in sums.items():
                if prices:
                    avg_odd = round(sum(prices) / len(prices), 3)
                    db.add(
                        OddsSnapshot(
                            match_id=match.id,
                            bookmaker="odds_api_eu_avg",
                            market="1x2",
                            selection=sel,
                            odds_value=avg_odd,
                            source="the_odds_api",
                        )
                    )
                    stored += 1

        db.commit()
        return stored
