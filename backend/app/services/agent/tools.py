"""Adaptateurs d'outils MVP (réutilisent directement les fonctions existantes de Footvision)."""

import json
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import asc, or_, select
from sqlalchemy.orm import Session, joinedload

from app.config import get_settings
from app.models.db_models import Match
from app.routers.matches import browse_fixtures
from app.routers.teams import get_team_upcoming_matches, search_teams
from app.schemas.api_schemas import MatchAnalysisResponse
from app.services.agent.tools_extra import (
    run_check_market_availability,
    run_compare_players,
    run_daily_picks,
    run_get_injuries,
    run_get_live_scores,
    run_get_player_stats,
    run_get_standings,
    run_get_transfer_news,
    run_simulate_league,
)
from app.services.modeling.predictor import prediction_service


class _TTLCache:
    """Cache mémoire léger pour éviter les requêtes répétitives pendant le chat."""

    def __init__(self, ttl_sec: int = 60, max_entries: int = 200) -> None:
        self._ttl = max(5, int(ttl_sec))
        self._max = max_entries
        self._store: Dict[str, Tuple[float, Dict[str, Any], List[Dict[str, Any]]]] = {}
        self._lock = threading.Lock()

    def get(self, key: str) -> Optional[Tuple[Dict[str, Any], List[Dict[str, Any]]]]:
        now = time.monotonic()
        with self._lock:
            entry = self._store.get(key)
            if not entry:
                return None
            expires_at, payload, cards = entry
            if now >= expires_at:
                self._store.pop(key, None)
                return None
            return payload, cards

    def set(self, key: str, payload: Dict[str, Any], cards: List[Dict[str, Any]]) -> None:
        now = time.monotonic()
        with self._lock:
            if len(self._store) >= self._max:
                oldest_key = min(self._store, key=lambda k: self._store[k][0])
                self._store.pop(oldest_key, None)
            self._store[key] = (now + self._ttl, payload, cards)


_tool_cache = _TTLCache(ttl_sec=get_settings().agent_tool_cache_ttl_sec)


def clear_agent_tool_cache() -> None:
    """Vide le cache d'outils (utile dans les tests unitaires)."""
    from app.services.agent.tools_extra import clear_extra_tool_cache
    with _tool_cache._lock:
        _tool_cache._store.clear()
    clear_extra_tool_cache()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _compact_match_analysis(analysis: Dict[str, Any]) -> Dict[str, Any]:
    """Réduit un MatchAnalysis complet en payload JSON précis et économe en tokens."""
    markets = analysis.get("markets") or {}
    one_x_two = [
        {
            "selection": o["selection"],
            "label_fr": o["label_fr"],
            "label_en": o["label_en"],
            "calibrated_probability": o["calibrated_probability"],
            "odds": o["odds"],
            "odds_bookmaker": o.get("odds_bookmaker"),
            "odds_is_estimated": o["odds_is_estimated"],
        }
        for o in markets.get("one_x_two", [])
    ]
    best = analysis.get("best_bet")
    ctx = analysis.get("context") or {}
    return {
        "match_id": analysis["match_id"],
        "kickoff_at": analysis["kickoff_at"],
        "status": analysis["status"],
        "competition": analysis["competition_name"],
        "competition_code": analysis["competition_code"],
        "home_team": analysis["home_team"]["name"],
        "away_team": analysis["away_team"]["name"],
        "model_version": analysis["model_version"],
        "expected_goals": {
            "home": ctx.get("expected_home_goals"),
            "away": ctx.get("expected_away_goals"),
        },
        "one_x_two": one_x_two,
        "double_chance": [
            {
                "selection": o["selection"],
                "calibrated_probability": o["calibrated_probability"],
                "odds": o["odds"],
            }
            for o in markets.get("double_chance", [])
        ],
        "over_under": [
            {
                "selection": o["selection"],
                "calibrated_probability": o["calibrated_probability"],
                "odds": o["odds"],
            }
            for o in markets.get("over_under", [])
            if o["selection"] in ("O1.5", "U1.5", "O2.5", "U2.5", "O3.5", "U3.5")
        ],
        "btts": [
            {
                "selection": o["selection"],
                "calibrated_probability": o["calibrated_probability"],
                "odds": o["odds"],
            }
            for o in markets.get("btts", [])
        ],
        "top_scenarios": analysis.get("top_scenarios", [])[:5],
        "best_bet": (
            {
                "market": best["market"],
                "selection": best["selection"],
                "label_fr": best["label_fr"],
                "label_en": best["label_en"],
                "calibrated_probability": best["calibrated_probability"],
                "odds": best["odds"],
                "odds_bookmaker": best.get("odds_bookmaker"),
                "odds_is_estimated": best["odds_is_estimated"],
                "confidence_tier": best["confidence_tier"],
            }
            if best
            else None
        ),
        "explanation_fr": analysis.get("explanation_fr"),
        "explanation_en": analysis.get("explanation_en"),
        "data_availability": analysis.get("data_availability"),
        "h2h": {
            "matches": ctx.get("h2h_matches"),
            "home_wins": ctx.get("h2h_home_wins"),
            "draws": ctx.get("h2h_draws"),
            "away_wins": ctx.get("h2h_away_wins"),
        },
        "home_context": ctx.get("home"),
        "away_context": ctx.get("away"),
    }


def _run_get_fixtures(db: Session, params: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    days_raw = params.get("days", 1)
    try:
        days = max(1, min(28, int(days_raw)))
    except (TypeError, ValueError):
        days = 1

    date_str = params.get("date")
    if isinstance(date_str, str):
        date_str = date_str.strip() or None
        if date_str:
            try:
                datetime.strptime(date_str, "%Y-%m-%d")
            except ValueError:
                return (
                    {"ok": False, "error": "Format de date invalide (attendu YYYY-MM-DD).", "as_of": _utc_now_iso()},
                    [],
                )
    else:
        date_str = None

    needle = str(params.get("team_or_league") or "").strip().lower()
    browse = browse_fixtures(days=days, date=date_str, db=db)
    as_of = _utc_now_iso()

    flat_matches: List[Dict[str, Any]] = []
    for country in browse.countries:
        for comp in country.competitions:
            for m in comp.matches:
                haystack = f"{country.country} {comp.name} {comp.code} {m.home_team} {m.away_team}".lower()
                if needle and needle not in haystack:
                    continue
                flat_matches.append(
                    {
                        "match_id": m.match_id,
                        "kickoff_at": m.kickoff_at.isoformat(),
                        "is_today": m.is_today,
                        "status": m.status,
                        "country": country.country,
                        "competition_code": comp.code,
                        "competition_name": comp.name,
                        "competition_logo_url": comp.logo_url,
                        "home_team": m.home_team,
                        "home_team_logo_url": m.home_team_logo_url,
                        "away_team": m.away_team,
                        "away_team_logo_url": m.away_team_logo_url,
                        "home_goals": m.home_goals,
                        "away_goals": m.away_goals,
                    }
                )

    total_filtered = len(flat_matches)
    shown_matches = flat_matches[:20]

    payload = {
        "ok": True,
        "source": "Base Footvision (football-data.org + flux gratuits synchronisés)",
        "as_of": as_of,
        "start_date": browse.start_date,
        "days": browse.days,
        "filter": needle or None,
        "total_matches_db_window": browse.total_matches,
        "today_matches_db_window": browse.today_matches,
        "matching_count": total_filtered,
        "matches_shown": shown_matches,
    }
    card = {
        "card_type": "fixtures_list",
        "data": {
            "start_date": browse.start_date,
            "days": browse.days,
            "filter": needle or None,
            "total_count": total_filtered,
            "source": payload["source"],
            "as_of": as_of,
            "matches": shown_matches[:12],
        },
    }
    return payload, [card] if shown_matches else []


def _run_get_team_form(db: Session, params: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    team_name = str(params.get("team_name") or "").strip()
    if len(team_name) < 2:
        return ({"ok": False, "error": "Nom d'équipe trop court (min 2 caractères).", "as_of": _utc_now_iso()}, [])

    try:
        upcoming_limit = max(1, min(5, int(params.get("upcoming_limit", 5))))
    except (TypeError, ValueError):
        upcoming_limit = 5

    found = search_teams(q=team_name, limit=5, db=db)
    as_of = _utc_now_iso()
    if not found:
        return (
            {
                "ok": False,
                "error": f"Aucune équipe trouvée pour '{team_name}' dans la base Footvision.",
                "source": "Base Footvision",
                "as_of": as_of,
            },
            [],
        )

    best_team = found[0]
    resp = get_team_upcoming_matches(team_id=best_team.id, limit=upcoming_limit, db=db)
    data = resp.model_dump(mode="json")

    upcoming_compact = [
        {
            "match_id": m["match_id"],
            "kickoff_at": m["kickoff_at"],
            "competition_name": m["competition_name"],
            "competition_logo_url": m.get("competition_logo_url"),
            "home_team": m["home_team"]["short_name"] or m["home_team"]["name"],
            "home_team_logo_url": m["home_team"].get("logo_url"),
            "away_team": m["away_team"]["short_name"] or m["away_team"]["name"],
            "away_team_logo_url": m["away_team"].get("logo_url"),
            "is_home_for_search": m["is_home_for_search"],
            "best_bet_label_fr": m["best_bet"]["label_fr"] if m.get("best_bet") else None,
            "best_bet_label_en": m["best_bet"]["label_en"] if m.get("best_bet") else None,
            "best_bet_prob": m["best_bet"]["calibrated_probability"] if m.get("best_bet") else None,
        }
        for m in data["matches"]
    ]

    payload = {
        "ok": True,
        "source": "Base Footvision (résultats historiques & matchs synchronisés)",
        "as_of": as_of,
        "team": data["team"],
        "other_matches_found": [t.name for t in found[1:4]],
        "team_profile": data.get("team_profile"),
        "recent_matches": data.get("recent_matches", []),
        "upcoming_count": data["count"],
        "upcoming_matches": upcoming_compact,
    }
    card = {
        "card_type": "team_form",
        "data": {
            "team": data["team"],
            "team_profile": data.get("team_profile"),
            "recent_matches": data.get("recent_matches", []),
            "upcoming_matches": upcoming_compact,
            "source": payload["source"],
            "as_of": as_of,
        },
    }
    return payload, [card]


def _resolve_match_for_prediction(
    db: Session,
    match_id: Optional[int],
    home_team: Optional[str],
    away_team: Optional[str],
) -> Tuple[Optional[Match], Optional[str]]:
    if match_id is not None:
        match = db.scalar(
            select(Match)
            .options(
                joinedload(Match.competition),
                joinedload(Match.home_team),
                joinedload(Match.away_team),
                joinedload(Match.odds_snapshots),
            )
            .where(Match.id == match_id)
        )
        if match is None:
            return None, f"Match #{match_id} introuvable dans la base."
        return match, None

    t1_hits = search_teams(q=home_team.strip(), limit=5, db=db) if home_team and len(home_team.strip()) >= 2 else []
    t2_hits = search_teams(q=away_team.strip(), limit=5, db=db) if away_team and len(away_team.strip()) >= 2 else []

    if not t1_hits and not t2_hits:
        return None, "Précisez au moins un nom d'équipe présent en base (ou un match_id)."

    now = datetime.now(timezone.utc)
    ids1 = [t.id for t in t1_hits]
    ids2 = [t.id for t in t2_hits]

    base_stmt = (
        select(Match)
        .options(
            joinedload(Match.competition),
            joinedload(Match.home_team),
            joinedload(Match.away_team),
            joinedload(Match.odds_snapshots),
        )
        .where(Match.status.in_(["SCHEDULED", "TIMED"]))
    )

    if ids1 and ids2:
        # Cherche d'abord un affrontement direct à venir (dans un sens ou dans l'autre)
        match = db.scalar(
            base_stmt.where(
                or_(
                    (Match.home_team_id.in_(ids1) & Match.away_team_id.in_(ids2)),
                    (Match.home_team_id.in_(ids2) & Match.away_team_id.in_(ids1)),
                ),
                Match.kickoff_at >= now,
            ).order_by(asc(Match.kickoff_at))
        )
        if match is not None:
            return match, None
        return (
            None,
            f"Aucun match à venir trouvé entre '{home_team}' et '{away_team}' dans le calendrier synchronisé.",
        )

    target_ids = ids1 or ids2
    match = db.scalar(
        base_stmt.where(
            or_(Match.home_team_id.in_(target_ids), Match.away_team_id.in_(target_ids)),
            Match.kickoff_at >= now,
        ).order_by(asc(Match.kickoff_at))
    )
    if match is None:
        label = home_team or away_team
        return None, f"Aucun match à venir trouvé pour '{label}' dans le calendrier synchronisé."
    return match, None


def _run_predict_match(db: Session, params: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    match_id_raw = params.get("match_id")
    match_id: Optional[int] = None
    if match_id_raw is not None:
        try:
            match_id = int(match_id_raw)
        except (TypeError, ValueError):
            return ({"ok": False, "error": "match_id invalide (entier attendu).", "as_of": _utc_now_iso()}, [])

    home_team = str(params.get("home_team") or "").strip() or None
    away_team = str(params.get("away_team") or "").strip() or None
    as_of = _utc_now_iso()

    match, err = _resolve_match_for_prediction(db, match_id, home_team, away_team)
    if match is None:
        return ({"ok": False, "error": err, "source": "Modèle Footvision", "as_of": as_of}, [])

    raw_analysis = prediction_service.analyze_match(db, match)
    validated = MatchAnalysisResponse(**raw_analysis).model_dump(mode="json")
    compact = _compact_match_analysis(validated)

    payload = {
        "ok": True,
        "source": f"Modèle Footvision ({validated['model_version']} : Dixon-Coles + Elo + LightGBM calibré)",
        "as_of": as_of,
        "prediction": compact,
    }
    card = {
        "card_type": "match_prediction",
        "data": {
            "source": payload["source"],
            "as_of": as_of,
            "match": validated,
        },
    }
    return payload, [card]


_NO_CACHE_TOOLS = {"get_live_scores", "check_market_availability", "daily_picks"}


def execute_tool(
    db: Session,
    tool_name: str,
    raw_input: Optional[Dict[str, Any]],
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Exécute l'un des 12 outils autorisés (étape 3) avec validation et cache TTL court."""
    params = raw_input if isinstance(raw_input, dict) else {}
    use_cache = tool_name not in _NO_CACHE_TOOLS
    cache_key = f"{tool_name}:{json.dumps(params, sort_keys=True, ensure_ascii=False, default=str)}"
    if use_cache:
        cached = _tool_cache.get(cache_key)
        if cached is not None:
            return cached

    dispatch = {
        "get_fixtures": _run_get_fixtures,
        "get_team_form": _run_get_team_form,
        "predict_match": _run_predict_match,
        "get_live_scores": run_get_live_scores,
        "check_market_availability": run_check_market_availability,
        "daily_picks": run_daily_picks,
        "get_standings": run_get_standings,
        "simulate_league": run_simulate_league,
        "get_player_stats": run_get_player_stats,
        "compare_players": run_compare_players,
        "get_injuries": run_get_injuries,
        "get_transfer_news": run_get_transfer_news,
    }

    handler = dispatch.get(tool_name)
    if handler is None:
        return (
            {
                "ok": False,
                "error": f"Outil '{tool_name}' non disponible à l'étape 3 (RAG prévu à l'étape 4).",
                "as_of": _utc_now_iso(),
            },
            [],
        )

    try:
        payload, cards = handler(db, params)
    except Exception as exc:
        return (
            {
                "ok": False,
                "error": f"Erreur lors de l'exécution de '{tool_name}' ({type(exc).__name__}).",
                "as_of": _utc_now_iso(),
            },
            [],
        )

    if use_cache and payload.get("ok"):
        _tool_cache.set(cache_key, payload, cards)
    return payload, cards
