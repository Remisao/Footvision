"""Client optionnel pour The Odds API (offre gratuite : 500 crédits/mois).

Priorise officiellement Betclic FR (`betclic_fr`) inclus dans la région `eu`
(1 crédit par marché), avec repli honnête sur la moyenne européenne si Betclic
n'affiche pas ce match. Aucun scraping n'est effectué.
"""

from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Set, Tuple

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.config import get_settings
from app.models.db_models import Competition, Match, OddsSnapshot, Team
from app.services.ingestion.cache import (
    get_cached_payload,
    log_sync,
    monthly_requests_used,
    set_cached_payload,
)
from app.services.ingestion.football_data_org import _norm_name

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

SUPPORTED_TOTAL_LINES = {0.5, 1.5, 2.5, 3.5, 4.5}


def _parse_iso_utc(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _team_norm_keys(team: Team) -> Set[str]:
    keys = {_norm_name(team.name), _norm_name(team.short_name)}
    for alias in getattr(team, "aliases", []) or []:
        keys.add(_norm_name(alias.alias))
    return {k for k in keys if k}


def _match_api_event(event: dict, candidates: List[Tuple[Match, Set[str], Set[str]]]) -> Optional[Match]:
    """Relie un match The Odds API à un match en base via noms normalisés + date."""
    home_norm = _norm_name(event.get("home_team") or "")
    away_norm = _norm_name(event.get("away_team") or "")
    if not home_norm or not away_norm:
        return None

    commence = _parse_iso_utc(event.get("commence_time"))

    def _matches_side(api_norm: str, db_keys: Set[str]) -> bool:
        if api_norm in db_keys:
            return True
        # Repli prudent si l'API ajoute un suffixe/préfixe city/region, en évitant les collisions courtes
        if len(api_norm) >= 6:
            return any(len(k) >= 6 and (api_norm in k or k in api_norm) for k in db_keys)
        return False

    best_match: Optional[Match] = None
    best_diff_sec = float("inf")

    for match, home_keys, away_keys in candidates:
        if not (_matches_side(home_norm, home_keys) and _matches_side(away_norm, away_keys)):
            continue
        if commence is not None:
            kick = match.kickoff_at
            if kick.tzinfo is None:
                kick = kick.replace(tzinfo=timezone.utc)
            diff_sec = abs((kick.astimezone(timezone.utc) - commence).total_seconds())
            if diff_sec > 36 * 3600:
                continue
        else:
            diff_sec = 0.0

        # Privilégie la correspondance exacte et la date la plus proche
        exact_bonus = 0.0 if (home_norm in home_keys and away_norm in away_keys) else 3600.0
        score = diff_sec + exact_bonus
        if score < best_diff_sec:
            best_diff_sec = score
            best_match = match

    return best_match


def extract_event_odds(
    event: dict,
    preferred_bookmaker: str = "betclic_fr",
) -> List[dict]:
    """Extrait les cotes 1/N/2 et Plus/Moins de buts d'un événement The Odds API.

    Pour chaque couple (marché, sélection) :
    - Si `preferred_bookmaker` (Betclic FR par défaut) propose une cote valide,
      cette cote exacte est conservée telle quelle.
    - Sinon, repli sur la moyenne des autres bookmakers retournés (`odds_api_eu_avg`).
    """
    home_raw = (event.get("home_team") or "").strip().lower()
    away_raw = (event.get("away_team") or "").strip().lower()
    home_norm = _norm_name(home_raw)
    away_norm = _norm_name(away_raw)
    pref_key = preferred_bookmaker.strip().lower()

    preferred_quotes: Dict[Tuple[str, str], float] = {}
    fallback_buckets: Dict[Tuple[str, str], List[float]] = {}

    for bm in event.get("bookmakers") or []:
        bm_key = (bm.get("key") or "").strip().lower()
        is_preferred = bool(pref_key and bm_key == pref_key)

        for mk in bm.get("markets") or []:
            mk_key = mk.get("key")
            for outcome in mk.get("outcomes") or []:
                try:
                    price = float(outcome.get("price", 0))
                except (TypeError, ValueError):
                    continue
                if price <= 1.0:
                    continue

                o_raw = (outcome.get("name") or "").strip().lower()
                pair: Optional[Tuple[str, str]] = None

                if mk_key == "h2h":
                    o_norm = _norm_name(o_raw)
                    if o_raw == "draw" or o_norm == "draw":
                        pair = ("1x2", "D")
                    elif o_raw == home_raw or (home_norm and o_norm == home_norm):
                        pair = ("1x2", "H")
                    elif o_raw == away_raw or (away_norm and o_norm == away_norm):
                        pair = ("1x2", "A")
                elif mk_key == "totals":
                    point_raw = outcome.get("point")
                    try:
                        point = round(float(point_raw), 2)
                    except (TypeError, ValueError):
                        continue
                    if point not in SUPPORTED_TOTAL_LINES:
                        continue
                    line_str = f"{point:.1f}"
                    if o_raw == "over":
                        pair = ("over_under", f"O{line_str}")
                    elif o_raw == "under":
                        pair = ("over_under", f"U{line_str}")

                if pair is None:
                    continue

                if is_preferred:
                    preferred_quotes[pair] = round(price, 3)
                else:
                    fallback_buckets.setdefault(pair, []).append(price)

    all_keys = set(preferred_quotes.keys()) | set(fallback_buckets.keys())
    results: List[dict] = []
    for market, selection in sorted(all_keys):
        if (market, selection) in preferred_quotes:
            results.append({
                "market": market,
                "selection": selection,
                "odds_value": preferred_quotes[(market, selection)],
                "bookmaker": pref_key,
            })
        else:
            prices = fallback_buckets[(market, selection)]
            if prices:
                results.append({
                    "market": market,
                    "selection": selection,
                    "odds_value": round(sum(prices) / len(prices), 3),
                    "bookmaker": "odds_api_eu_avg",
                })
    return results


class OddsApiClient:
    """Récupère les cotes Betclic FR (+ repli EU) en protégeant le budget mensuel gratuit."""

    BASE_URL = "https://api.the-odds-api.com/v4"

    def __init__(self, api_key: Optional[str] = None):
        settings = get_settings()
        self.api_key = (api_key if api_key is not None else settings.odds_api_key).strip()
        self.monthly_budget = settings.odds_api_monthly_budget
        self.cache_ttl = settings.cache_ttl_odds_sec
        self.preferred_bookmaker = settings.odds_preferred_bookmaker.strip().lower() or "betclic_fr"
        self.regions = settings.odds_api_regions.strip().lower() or "eu"
        self.markets = settings.odds_api_markets.strip().lower() or "h2h,totals"
        self.days_ahead = max(1, int(settings.odds_api_days_ahead))

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key)

    def fetch_league_odds(self, db: Session, competition_code: str) -> int:
        """Charge les cotes Betclic FR (repli EU) uniquement si la ligue a des matchs proches."""
        if not self.is_configured:
            return 0
        sport_key = ODDS_SPORT_KEYS.get(competition_code)
        if not sport_key:
            return 0

        now = datetime.now(timezone.utc)
        horizon = now + timedelta(days=self.days_ahead)
        upcoming = db.scalars(
            select(Match)
            .join(Competition, Competition.id == Match.competition_id)
            .options(
                joinedload(Match.home_team).joinedload(Team.aliases),
                joinedload(Match.away_team).joinedload(Team.aliases),
            )
            .where(
                Competition.code == competition_code,
                Match.status.in_(["SCHEDULED", "TIMED"]),
                Match.kickoff_at >= now - timedelta(hours=2),
                Match.kickoff_at <= horizon,
            )
        ).unique().all()

        if not upcoming:
            return 0

        regions_list = [r.strip() for r in self.regions.split(",") if r.strip()]
        markets_list = [m.strip() for m in self.markets.split(",") if m.strip()]
        est_cost = max(1, len(regions_list) * len(markets_list))

        used = monthly_requests_used(db, "the_odds_api")
        if used + est_cost > self.monthly_budget:
            log_sync(
                db,
                "the_odds_api",
                "skipped",
                message=f"Budget mensuel préservé ({used}/{self.monthly_budget}, coût estimé {est_cost})",
            )
            return 0

        cache_key = f"odds:{sport_key}:{self.regions}:{self.markets}"
        cached = get_cached_payload(db, cache_key)
        quota_remaining: Optional[int] = None
        credits_charged = 0

        if cached is not None:
            events: List[dict] = cached
        else:
            params = {
                "apiKey": self.api_key,
                "regions": self.regions,
                "markets": self.markets,
                "oddsFormat": "decimal",
            }
            with httpx.Client(base_url=self.BASE_URL, timeout=20.0) as client:
                resp = client.get(f"/sports/{sport_key}/odds", params=params)
                resp.raise_for_status()
                events = resp.json()
                rem_hdr = resp.headers.get("x-requests-remaining")
                if rem_hdr and rem_hdr.isdigit():
                    quota_remaining = int(rem_hdr)
                last_hdr = resp.headers.get("x-requests-last")
                if last_hdr and last_hdr.isdigit():
                    credits_charged = int(last_hdr)
                else:
                    credits_charged = est_cost if events else 0
            set_cached_payload(db, cache_key, "the_odds_api", events, self.cache_ttl)
            log_sync(
                db,
                "the_odds_api",
                "ok",
                requests_used=credits_charged,
                quota_remaining=quota_remaining,
                message=f"{competition_code}: {len(events)} matchs récupérés ({self.markets}, prio {self.preferred_bookmaker})",
            )

        candidates = [(m, _team_norm_keys(m.home_team), _team_norm_keys(m.away_team)) for m in upcoming]
        stored = 0
        betclic_matches = 0
        fallback_matches = 0

        for ev in events:
            match = _match_api_event(ev, candidates)
            if match is None:
                continue

            quotes = extract_event_odds(ev, preferred_bookmaker=self.preferred_bookmaker)
            if not quotes:
                continue

            has_pref = any(q["bookmaker"] == self.preferred_bookmaker for q in quotes)
            if has_pref:
                betclic_matches += 1
            else:
                fallback_matches += 1

            for q in quotes:
                db.add(
                    OddsSnapshot(
                        match_id=match.id,
                        bookmaker=q["bookmaker"],
                        market=q["market"],
                        selection=q["selection"],
                        odds_value=q["odds_value"],
                        source="the_odds_api",
                    )
                )
                stored += 1

        db.commit()
        if stored:
            log_sync(
                db,
                "the_odds_api_store",
                "ok",
                requests_used=0,
                message=f"{competition_code}: {stored} cotes ({betclic_matches} matchs {self.preferred_bookmaker}, {fallback_matches} repli EU)",
            )
        return stored

    def fetch_league_h2h_odds(self, db: Session, competition_code: str) -> int:
        """Alias rétro-compatible redirigeant vers la collecte complète (`h2h,totals`)."""
        return self.fetch_league_odds(db, competition_code)
