"""Outils additionnels de l'étape 3 (réutilisent le backend existant + sources gratuites légales).

Inclut : scores en direct, pari du jour filtré, disponibilité des cotes/marchés (sans connexion
à un compte bookmaker), classements, simulation Monte Carlo, buteurs/comparaison joueurs,
blessures (limite honnête) et actualités transferts RSS (anti-injection).
"""

import re
import time
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx
import numpy as np
from sqlalchemy import desc, select
from sqlalchemy.orm import Session, joinedload

from app.config import get_settings
from app.models.db_models import Competition, Match, OddsSnapshot
from app.services.agent.guardrails import sanitize_untrusted_text
from app.services.daily_picks import generate_daily_picks
from app.services.ingestion.football_data_org import FREE_COMPETITIONS
from app.services.live_scores import get_live_board

_FREE_FD_CODES = {c["code"] for c in FREE_COMPETITIONS}
_UNAVAILABLE_STATUSES = {"IN_PLAY", "PAUSED", "LIVE", "FINISHED", "CANCELLED", "POSTPONED", "SUSPENDED", "AWARDED"}

_LEAGUE_ALIASES: Dict[str, str] = {
    "pl": "PL", "premier league": "PL", "angleterre": "PL", "england": "PL", "epl": "PL",
    "fl1": "FL1", "ligue 1": "FL1", "france": "FL1", "l1": "FL1",
    "pd": "PD", "la liga": "PD", "liga": "PD", "espagne": "PD", "spain": "PD",
    "bl1": "BL1", "bundesliga": "BL1", "allemagne": "BL1", "germany": "BL1",
    "sa": "SA", "serie a": "SA", "italie": "SA", "italy": "SA",
    "cl": "CL", "champions league": "CL", "ldc": "CL", "ligue des champions": "CL",
    "ppl": "PPL", "primeira liga": "PPL", "portugal": "PPL", "liga portugal": "PPL",
    "ded": "DED", "eredivisie": "DED", "pays-bas": "DED", "netherlands": "DED",
    "elc": "ELC", "championship": "ELC",
    "bsa": "BSA", "brasileirao": "BSA", "brésil": "BSA", "bresil": "BSA", "brazil": "BSA",
    "sc0": "SC0", "scottish premiership": "SC0", "ecosse": "SC0", "écosse": "SC0", "scotland": "SC0",
    "b1": "B1", "jupiler": "B1", "belgique": "B1", "belgium": "B1",
    "t1": "T1", "super lig": "T1", "süper lig": "T1", "turquie": "T1", "turkey": "T1",
    "g1": "G1", "grèce": "G1", "grece": "G1", "greece": "G1",
    "ci1": "CI1", "côte d'ivoire": "CI1", "cote d'ivoire": "CI1", "ivoire": "CI1",
    "ml1": "ML1", "mali": "ML1",
    "sn1": "SN1", "sénégal": "SN1", "senegal": "SN1",
    "ma1": "MA1", "botola": "MA1", "maroc": "MA1", "morocco": "MA1",
    "eg1": "EG1", "egypte": "EG1", "égypte": "EG1", "egypt": "EG1",
    "dz1": "DZ1", "algérie": "DZ1", "algerie": "DZ1", "algeria": "DZ1",
    "za1": "ZA1", "afrique du sud": "ZA1", "south africa": "ZA1",
}

_EXT_CACHE: Dict[str, Tuple[float, Any]] = {}


def clear_extra_tool_cache() -> None:
    _EXT_CACHE.clear()


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_now_iso() -> str:
    return _utc_now().isoformat().replace("+00:00", "Z")


def _cache_get(key: str, ttl_sec: int) -> Optional[Any]:
    entry = _EXT_CACHE.get(key)
    if not entry:
        return None
    ts, val = entry
    if time.monotonic() - ts > ttl_sec:
        _EXT_CACHE.pop(key, None)
        return None
    return val


def _cache_set(key: str, val: Any) -> None:
    _EXT_CACHE[key] = (time.monotonic(), val)


def _resolve_competition(db: Session, query: Optional[str]) -> Optional[Competition]:
    raw = (query or "").strip()
    if not raw:
        return db.scalar(select(Competition).where(Competition.code == "PL")) or db.scalar(
            select(Competition).order_by(Competition.priority.asc()).limit(1)
        )
    low = raw.lower()
    if low in _LEAGUE_ALIASES:
        comp = db.scalar(select(Competition).where(Competition.code == _LEAGUE_ALIASES[low]))
        if comp:
            return comp
    # Correspondance exacte de code puis recherche par nom / pays
    comp = db.scalar(select(Competition).where(Competition.code == raw.upper()))
    if comp:
        return comp
    for alias, code in _LEAGUE_ALIASES.items():
        if alias in low:
            comp = db.scalar(select(Competition).where(Competition.code == code))
            if comp:
                return comp
    all_comps = db.scalars(select(Competition).order_by(Competition.priority.asc())).all()
    for c in all_comps:
        if low in (c.name or "").lower() or low in (c.country or "").lower():
            return c
    return None


def _fetch_fd_json(path: str, cache_ttl: int = 900) -> Optional[dict]:
    """Requête football-data.org mise en cache pour préserver le quota gratuit (10 req/min)."""
    token = get_settings().football_data_api_token.strip()
    if not token:
        return None
    ck = f"fd:{path}"
    cached = _cache_get(ck, cache_ttl)
    if cached is not None:
        return cached
    try:
        with httpx.Client(timeout=10.0) as client:
            resp = client.get(
                f"https://api.football-data.org/v4{path}",
                headers={"X-Auth-Token": token},
            )
            if resp.status_code != 200:
                return None
            data = resp.json()
            _cache_set(ck, data)
            return data
    except Exception:
        return None


def run_get_live_scores(db: Session, params: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    date_str = str(params.get("date") or "").strip() or None
    if date_str:
        try:
            datetime.strptime(date_str, "%Y-%m-%d")
        except ValueError:
            return ({"ok": False, "error": "Format de date invalide (attendu YYYY-MM-DD).", "as_of": _utc_now_iso()}, [])

    status_filter = str(params.get("status_filter") or "all").strip().lower()
    board = get_live_board(db, target_date_str=date_str)
    as_of = _utc_now_iso()
    matches = board.get("matches") or []

    if status_filter == "live":
        matches = [m for m in matches if m["status"] in ("IN_PLAY", "PAUSED", "LIVE")]
    elif status_filter == "finished":
        matches = [m for m in matches if m["status"] == "FINISHED"]
    elif status_filter == "upcoming":
        matches = [m for m in matches if m["status"] in ("SCHEDULED", "TIMED")]

    compact = [
        {
            "local_match_id": m.get("local_match_id"),
            "kickoff_at": str(m["kickoff_at"]),
            "status": m["status"],
            "minute": m.get("minute"),
            "competition_name": m["competition_name"],
            "competition_logo_url": m.get("competition_logo_url"),
            "home_team": m["home_team"],
            "home_team_logo_url": m.get("home_team_logo_url"),
            "away_team": m["away_team"],
            "away_team_logo_url": m.get("away_team_logo_url"),
            "home_goals": m.get("home_goals"),
            "away_goals": m.get("away_goals"),
            "big_chance_alerts": m.get("big_chance_alerts") or [],
            "source": m.get("source"),
        }
        for m in matches[:18]
    ]

    source = f"Tableau En direct Footvision (flux : {board.get('live_feed_mode')})"
    payload = {
        "ok": True,
        "source": source,
        "as_of": as_of,
        "date": board["date"],
        "live_feed_mode": board["live_feed_mode"],
        "scores_may_be_delayed": board.get("scores_may_be_delayed", True),
        "live_count": board.get("live_count", 0),
        "finished_count": board.get("finished_count", 0),
        "upcoming_count": board.get("upcoming_count", 0),
        "matches_shown": compact,
    }
    card = {
        "card_type": "live_scores",
        "data": {
            "date": board["date"],
            "feed_mode": board["live_feed_mode"],
            "scores_may_be_delayed": board.get("scores_may_be_delayed", True),
            "live_count": board.get("live_count", 0),
            "finished_count": board.get("finished_count", 0),
            "upcoming_count": board.get("upcoming_count", 0),
            "source": source,
            "as_of": as_of,
            "matches": compact[:12],
        },
    }
    return payload, [card] if compact else []


def check_matches_availability(
    db: Session,
    match_ids: Optional[List[int]] = None,
    target_date: Optional[str] = None,
    now_dt: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Vérifie quels matchs sont encore ouverts pré-match et disposent de cotes publiées.

    Aucune connexion à un compte bookmaker (Betclic.ci / Betmomo) : utilise uniquement
    le statut des matchs en base + les instantanés The Odds API (si ODDS_API_KEY est configurée).
    """
    settings = get_settings()
    now = now_dt or _utc_now()
    as_of = now.isoformat().replace("+00:00", "Z")
    odds_api_configured = bool(settings.odds_api_key.strip())

    stmt = select(Match).options(
        joinedload(Match.competition),
        joinedload(Match.home_team),
        joinedload(Match.away_team),
        joinedload(Match.odds_snapshots),
    )
    if match_ids:
        stmt = stmt.where(Match.id.in_(match_ids))
    elif target_date:
        day_start = datetime.strptime(target_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        from datetime import timedelta
        day_end = day_start + timedelta(days=1)
        stmt = stmt.where(Match.kickoff_at >= day_start, Match.kickoff_at < day_end)
    else:
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        from datetime import timedelta
        day_end = day_start + timedelta(days=1)
        stmt = stmt.where(Match.kickoff_at >= day_start, Match.kickoff_at < day_end)

    rows = db.scalars(stmt.order_by(Match.kickoff_at.asc())).unique().all()
    available: List[Dict[str, Any]] = []
    removed: List[Dict[str, Any]] = []

    for m in rows:
        ko = m.kickoff_at if m.kickoff_at.tzinfo else m.kickoff_at.replace(tzinfo=timezone.utc)
        reason = None
        if m.status in _UNAVAILABLE_STATUSES:
            reason = f"status_{m.status.lower()}"
        elif ko <= now:
            reason = "already_started"

        real_snaps = [
            s for s in (m.odds_snapshots or [])
            if (s.bookmaker or "").lower() in ("betclic_fr", "odds_api_eu_avg")
        ]
        # Si l'API de cotes est active ET aucun prix réel n'existe pour ce match -> retire
        if reason is None and odds_api_configured and not real_snaps:
            reason = "no_live_odds_quote"

        entry = {
            "match_id": m.id,
            "home_team": m.home_team.short_name or m.home_team.name,
            "away_team": m.away_team.short_name or m.away_team.name,
            "competition_name": m.competition.name,
            "kickoff_at": ko.isoformat(),
            "status": m.status,
            "has_real_odds": bool(real_snaps),
            "bookmaker_source": real_snaps[0].bookmaker if real_snaps else "estimated",
        }
        if reason is not None:
            entry["reason"] = reason
            removed.append(entry)
        else:
            available.append(entry)

    return {
        "ok": True,
        "source": (
            "Statut matchs Neon + The Odds API (Betclic FR)"
            if odds_api_configured
            else "Statut matchs Neon (ODDS_API_KEY non configurée — cotes bookmaker temps réel non vérifiées)"
        ),
        "as_of": as_of,
        "odds_api_configured": odds_api_configured,
        "available_count": len(available),
        "removed_count": len(removed),
        "available_match_ids": [a["match_id"] for a in available],
        "available": available[:25],
        "removed": removed[:25],
        "note_fr": (
            "Aucun compte bookmaker n'est connecté. Les cotes affichées peuvent légèrement différer "
            "de celles sur Betclic.ci / Betmomo : vérifiez et placez toujours vous-même la mise."
        ),
        "note_en": (
            "No bookmaker account is connected. Displayed odds may differ slightly from your "
            "bookmaker site: always verify and place any wager manually."
        ),
    }


def run_check_market_availability(db: Session, params: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    raw_ids = params.get("match_ids")
    match_ids: Optional[List[int]] = None
    if isinstance(raw_ids, list) and raw_ids:
        match_ids = [int(x) for x in raw_ids if str(x).isdigit()][:50]

    date_str = str(params.get("date") or "").strip() or None
    if date_str:
        try:
            datetime.strptime(date_str, "%Y-%m-%d")
        except ValueError:
            return ({"ok": False, "error": "Format de date invalide (attendu YYYY-MM-DD).", "as_of": _utc_now_iso()}, [])

    res = check_matches_availability(db, match_ids=match_ids, target_date=date_str)
    return res, []


def run_daily_picks(db: Session, params: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    date_str = str(params.get("date") or "").strip() or None
    if date_str:
        try:
            datetime.strptime(date_str, "%Y-%m-%d")
        except ValueError:
            return ({"ok": False, "error": "Format de date invalide (attendu YYYY-MM-DD).", "as_of": _utc_now_iso()}, [])

    tier = str(params.get("tier") or "5-15").strip().lower()
    tier_map = {
        "5-15": "main_combo", "5_15": "main_combo", "main": "main_combo",
        "15-25": "combo_15_25", "15_25": "combo_15_25",
        "25-35": "combo_25_35", "25_35": "combo_25_35",
        "100+": "combo_100_plus", "100": "combo_100_plus", "100_plus": "combo_100_plus",
        "safe": "safe_combo", "securise": "safe_combo", "sécurisé": "safe_combo",
    }
    combo_field = tier_map.get(tier, "main_combo")

    dp = generate_daily_picks(db, target_date_str=date_str)
    as_of = _utc_now_iso()
    combo = dp.get(combo_field) or dp.get("main_combo")

    # Exécute automatiquement check_market_availability avant affichage si date == aujourd'hui/futur
    today_str = _utc_now().strftime("%Y-%m-%d")
    filtered_removed: List[Dict[str, Any]] = []
    odds_api_configured = bool(get_settings().odds_api_key.strip())
    is_past = dp["date"] < today_str

    kept_picks: List[dict] = []
    if combo:
        raw_picks = combo.get("picks") or []
        if is_past:
            kept_picks = raw_picks
        else:
            ids = [int(p["match_id"]) for p in raw_picks if int(p.get("match_id") or 0) > 0]
            avail = check_matches_availability(db, match_ids=ids) if ids else {"available_match_ids": [], "removed": []}
            avail_set = set(avail.get("available_match_ids") or [])
            filtered_removed = avail.get("removed") or []
            for p in raw_picks:
                mid = int(p.get("match_id") or 0)
                if mid in avail_set:
                    kept_picks.append(p)

    # Recalcule la cote / proba réelle des matchs encore ouverts (sans modifier l'archive en DB)
    import math
    if kept_picks and not is_past and len(kept_picks) != len((combo or {}).get("picks") or []):
        re_odds = round(math.prod(float(p["pick"]["odds"] or 1.0) for p in kept_picks), 2)
        re_prob = round(math.prod(float(p["pick"]["calibrated_probability"]) for p in kept_picks), 6)
    elif combo:
        re_odds = combo["combined_odds"]
        re_prob = combo["real_combined_probability"]
    else:
        re_odds, re_prob = 0.0, 0.0

    # Format JSON sérialisable propre
    picks_json = [
        {
            "match_id": p["match_id"],
            "kickoff_at": p["kickoff_at"].isoformat() if hasattr(p["kickoff_at"], "isoformat") else str(p["kickoff_at"]),
            "competition_name": p["competition_name"],
            "competition_logo_url": p.get("competition_logo_url"),
            "home_team": p["home_team"],
            "home_team_logo_url": p.get("home_team_logo_url"),
            "away_team": p["away_team"],
            "away_team_logo_url": p.get("away_team_logo_url"),
            "label_fr": p["pick"]["label_fr"],
            "label_en": p["pick"]["label_en"],
            "calibrated_probability": p["pick"]["calibrated_probability"],
            "odds": p["pick"]["odds"],
            "odds_bookmaker": p["pick"].get("odds_bookmaker"),
            "odds_is_estimated": p["pick"].get("odds_is_estimated", True),
            "outcome_status": p.get("outcome_status", "pending"),
            "actual_score": p.get("actual_score"),
        }
        for p in kept_picks
    ]

    source = f"Optimiseur libre Footvision ({dp.get('selection_strategy', 'smart_ai_log_optimizer')})"
    payload = {
        "ok": True,
        "source": source,
        "as_of": as_of,
        "date": dp["date"],
        "tier": tier,
        "analyzed_matches_count": dp["analyzed_matches_count"],
        "is_snapshot": dp.get("is_snapshot", False),
        "odds_api_configured": odds_api_configured,
        "picks_count": len(picks_json),
        "removed_unavailable_count": len(filtered_removed),
        "removed_matches": filtered_removed[:8],
        "combined_odds": re_odds,
        "real_combined_probability": re_prob,
        "picks": picks_json,
        "disclaimer_note": (
            "Cotes de référence issues de la source de données (Betclic FR si ODDS_API_KEY est configurée, "
            "sinon estimées). La cote réelle sur votre site peut légèrement différer : aucune mise automatique."
        ),
    }
    card = {
        "card_type": "daily_picks",
        "data": {
            "date": dp["date"],
            "tier": tier,
            "is_snapshot": dp.get("is_snapshot", False),
            "odds_api_configured": odds_api_configured,
            "picks_count": len(picks_json),
            "removed_unavailable_count": len(filtered_removed),
            "combined_odds": re_odds,
            "real_combined_probability": re_prob,
            "source": source,
            "as_of": as_of,
            "picks": picks_json,
        },
    }
    return payload, [card] if picks_json else []


def _compute_db_standings(db: Session, comp: Competition) -> Tuple[str, List[Dict[str, Any]]]:
    """Calcule le classement réel depuis les matchs terminés de la saison la plus récente en DB."""
    latest_match = db.scalar(
        select(Match)
        .where(Match.competition_id == comp.id, Match.status == "FINISHED", Match.home_goals.is_not(None))
        .order_by(desc(Match.kickoff_at))
        .limit(1)
    )
    if latest_match is None:
        return "", []
    season = latest_match.season

    rows = db.scalars(
        select(Match)
        .options(joinedload(Match.home_team), joinedload(Match.away_team))
        .where(
            Match.competition_id == comp.id,
            Match.season == season,
            Match.status == "FINISHED",
            Match.home_goals.is_not(None),
            Match.away_goals.is_not(None),
        )
    ).all()

    table: Dict[int, Dict[str, Any]] = {}
    for m in rows:
        for side_team, gf, ga in (
            (m.home_team, int(m.home_goals), int(m.away_goals)),
            (m.away_team, int(m.away_goals), int(m.home_goals)),
        ):
            rec = table.setdefault(
                side_team.id,
                {
                    "team_id": side_team.id,
                    "team_name": side_team.short_name or side_team.name,
                    "logo_url": side_team.logo_url,
                    "elo": float(side_team.elo_rating or 1500.0),
                    "played": 0, "won": 0, "draw": 0, "lost": 0,
                    "gf": 0, "ga": 0, "gd": 0, "points": 0,
                },
            )
            rec["played"] += 1
            rec["gf"] += gf
            rec["ga"] += ga
            if gf > ga:
                rec["won"] += 1
                rec["points"] += 3
            elif gf == ga:
                rec["draw"] += 1
                rec["points"] += 1
            else:
                rec["lost"] += 1

    standings = list(table.values())
    for r in standings:
        r["gd"] = r["gf"] - r["ga"]
    standings.sort(key=lambda r: (r["points"], r["gd"], r["gf"]), reverse=True)
    for idx, r in enumerate(standings, start=1):
        r["position"] = idx
    return season, standings


def run_get_standings(db: Session, params: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    league_q = str(params.get("league") or "Premier League").strip()
    comp = _resolve_competition(db, league_q)
    as_of = _utc_now_iso()
    if comp is None:
        return (
            {"ok": False, "error": f"Compétition introuvable pour '{league_q}'.", "source": "Base Footvision", "as_of": as_of},
            [],
        )

    # 1) Essaie football-data.org pour les 12 ligues gratuites si token présent
    if comp.code in _FREE_FD_CODES:
        fd_data = _fetch_fd_json(f"/competitions/{comp.code}/standings", cache_ttl=900)
        if fd_data and fd_data.get("standings"):
            total_tbl = next((s for s in fd_data["standings"] if s.get("type") == "TOTAL"), fd_data["standings"][0])
            fd_rows = [
                {
                    "position": int(r.get("position", 0)),
                    "team_name": (r.get("team") or {}).get("shortName") or (r.get("team") or {}).get("name") or "",
                    "logo_url": (r.get("team") or {}).get("crest"),
                    "played": int(r.get("playedGames", 0)),
                    "won": int(r.get("won", 0)),
                    "draw": int(r.get("draw", 0)),
                    "lost": int(r.get("lost", 0)),
                    "gf": int(r.get("goalsFor", 0)),
                    "ga": int(r.get("goalsAgainst", 0)),
                    "gd": int(r.get("goalDifference", 0)),
                    "points": int(r.get("points", 0)),
                }
                for r in (total_tbl.get("table") or [])
            ]
            if fd_rows:
                season_lbl = str((fd_data.get("season") or {}).get("startDate", ""))[:4]
                source = "football-data.org (API officielle gratuite)"
                payload = {
                    "ok": True, "source": source, "as_of": as_of,
                    "competition_code": comp.code, "competition_name": comp.name,
                    "season": season_lbl, "table": fd_rows[:20],
                }
                card = {
                    "card_type": "standings",
                    "data": {
                        "competition_code": comp.code, "competition_name": comp.name,
                        "competition_logo_url": comp.logo_url, "season": season_lbl,
                        "source": source, "as_of": as_of, "table": fd_rows[:20],
                    },
                }
                return payload, [card]

    # 2) Repli propre : calcul local sur les matchs terminés de la base Footvision
    season, table = _compute_db_standings(db, comp)
    if not table:
        return (
            {
                "ok": False,
                "error": f"Aucun classement disponible en base ni sur le flux gratuit pour {comp.name}.",
                "source": "Base Footvision",
                "as_of": as_of,
            },
            [],
        )

    source = "Base Footvision (calculé depuis les matchs terminés synchronisés)"
    clean_rows = [{k: v for k, v in r.items() if k not in ("team_id", "elo")} for r in table]
    payload = {
        "ok": True, "source": source, "as_of": as_of,
        "competition_code": comp.code, "competition_name": comp.name,
        "season": season, "table": clean_rows[:20],
    }
    card = {
        "card_type": "standings",
        "data": {
            "competition_code": comp.code, "competition_name": comp.name,
            "competition_logo_url": comp.logo_url, "season": season,
            "source": source, "as_of": as_of, "table": clean_rows[:20],
        },
    }
    return payload, [card]


def run_simulate_league(db: Session, params: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Simulation Monte Carlo locale vectorisée (titre, top 4, relégation) à partir des ratings Elo."""
    league_q = str(params.get("league") or "Premier League").strip()
    comp = _resolve_competition(db, league_q)
    as_of = _utc_now_iso()
    if comp is None:
        return ({"ok": False, "error": f"Compétition introuvable pour '{league_q}'.", "as_of": as_of}, [])

    try:
        n_sims = max(100, min(2000, int(params.get("simulations", 1000))))
    except (TypeError, ValueError):
        n_sims = 1000

    season, table = _compute_db_standings(db, comp)
    if len(table) < 4:
        return (
            {
                "ok": False,
                "error": f"Pas assez de matchs terminés en base pour simuler {comp.name}.",
                "source": "Base Footvision",
                "as_of": as_of,
            },
            [],
        )

    team_ids = [r["team_id"] for r in table]
    idx_of = {tid: i for i, tid in enumerate(team_ids)}
    n_teams = len(table)

    base_pts = np.array([r["points"] for r in table], dtype=np.float64)
    base_gd = np.array([r["gd"] for r in table], dtype=np.float64)
    elos = np.array([r["elo"] for r in table], dtype=np.float64)

    now_dt = _utc_now()
    remaining = db.scalars(
        select(Match).where(
            Match.competition_id == comp.id,
            Match.status.in_(["SCHEDULED", "TIMED"]),
            Match.kickoff_at >= now_dt,
            Match.home_team_id.in_(team_ids),
            Match.away_team_id.in_(team_ids),
        )
    ).all()

    if not remaining:
        return (
            {
                "ok": False,
                "error": (
                    f"Aucun match futur n'est encore synchronisé en base pour {comp.name} "
                    f"(impossible de lancer une simulation Monte Carlo honnête)."
                ),
                "source": "Base Footvision",
                "as_of": as_of,
            },
            [],
        )

    pts = np.broadcast_to(base_pts, (n_sims, n_teams)).copy()
    gd = np.broadcast_to(base_gd, (n_sims, n_teams)).copy()

    rng = np.random.default_rng(42)
    for m in remaining:
        hi = idx_of[m.home_team_id]
        ai = idx_of[m.away_team_id]
        diff = (elos[hi] - elos[ai] + 55.0) / 400.0  # avantage domicile léger
        lam_h = float(np.clip(1.42 * (10.0 ** (diff * 0.45)), 0.45, 3.3))
        lam_a = float(np.clip(1.16 * (10.0 ** (-diff * 0.45)), 0.35, 3.0))
        hg = rng.poisson(lam_h, size=n_sims)
        ag = rng.poisson(lam_a, size=n_sims)
        pts[:, hi] += np.where(hg > ag, 3.0, np.where(hg == ag, 1.0, 0.0))
        pts[:, ai] += np.where(ag > hg, 3.0, np.where(hg == ag, 1.0, 0.0))
        delta = hg - ag
        gd[:, hi] += delta
        gd[:, ai] -= delta

    # Classement par (points + tie-breaker léger diff de buts + bruit infinitésimal)
    tie_score = pts + gd * 0.001 + rng.uniform(0.0, 1e-6, size=pts.shape)
    order = np.argsort(-tie_score, axis=1)
    ranks = np.empty_like(order)
    rows_idx = np.arange(n_sims)[:, None]
    ranks[rows_idx, order] = np.arange(1, n_teams + 1)

    top_n = min(4, n_teams)
    rel_cut = max(1, n_teams - 2)  # 3 derniers

    sim_rows = []
    for i, r in enumerate(table):
        title_p = float(np.mean(ranks[:, i] == 1))
        top4_p = float(np.mean(ranks[:, i] <= top_n))
        rel_p = float(np.mean(ranks[:, i] >= rel_cut))
        avg_pts = float(np.mean(pts[:, i]))
        sim_rows.append({
            "team_name": r["team_name"],
            "logo_url": r["logo_url"],
            "current_points": r["points"],
            "current_played": r["played"],
            "avg_final_points": round(avg_pts, 1),
            "title_prob": round(title_p, 4),
            "top4_prob": round(top4_p, 4),
            "relegation_prob": round(rel_p, 4),
        })

    sim_rows.sort(key=lambda x: (x["title_prob"], x["top4_prob"], x["avg_final_points"]), reverse=True)
    source = f"Simulation Monte Carlo locale ({n_sims} tirages · Poisson + Elo Footvision)"
    payload = {
        "ok": True,
        "source": source,
        "as_of": as_of,
        "competition_code": comp.code,
        "competition_name": comp.name,
        "season": season,
        "simulations": n_sims,
        "remaining_matches_simulated": len(remaining),
        "results": sim_rows[:12],
        "relegation_watch": sorted(sim_rows, key=lambda x: x["relegation_prob"], reverse=True)[:5],
        "note": (
            f"Estimation statistique basée sur les ratings Elo et les {len(remaining)} match(s) à venir "
            f"synchronisés en base (ne couvre pas forcément toute la fin de saison ni les blessures/mercato)."
        ),
    }
    card = {
        "card_type": "simulation",
        "data": {
            "competition_name": comp.name,
            "competition_logo_url": comp.logo_url,
            "season": season,
            "simulations": n_sims,
            "remaining_matches_simulated": len(remaining),
            "source": source,
            "as_of": as_of,
            "results": sim_rows[:10],
        },
    }
    return payload, [card]


def _load_scorers_for_code(code: str) -> List[Dict[str, Any]]:
    data = _fetch_fd_json(f"/competitions/{code}/scorers?limit=25", cache_ttl=1800)
    if not data:
        return []
    comp_name = (data.get("competition") or {}).get("name") or code
    out = []
    for item in data.get("scorers") or []:
        pl = item.get("player") or {}
        tm = item.get("team") or {}
        played = int(item.get("playedMatches") or 0)
        goals = int(item.get("goals") or 0)
        assists = item.get("assists")
        penalties = item.get("penalties")
        out.append({
            "player_name": pl.get("name") or "",
            "nationality": pl.get("nationality") or "",
            "position": pl.get("section") or pl.get("position") or "",
            "team_name": tm.get("shortName") or tm.get("name") or "",
            "team_logo_url": tm.get("crest"),
            "competition_code": code,
            "competition_name": comp_name,
            "played_matches": played,
            "goals": goals,
            "assists": int(assists) if assists is not None else None,
            "penalties": int(penalties) if penalties is not None else None,
            "goals_per_match": round(goals / played, 2) if played > 0 else 0.0,
        })
    return out


def run_get_player_stats(db: Session, params: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    as_of = _utc_now_iso()
    league_q = str(params.get("league") or "PL").strip()
    comp = _resolve_competition(db, league_q)
    code = comp.code if (comp and comp.code in _FREE_FD_CODES) else "PL"
    player_q = str(params.get("player_name") or "").strip().lower()
    team_q = str(params.get("team_name") or "").strip().lower()

    if not get_settings().football_data_api_token.strip():
        return (
            {
                "ok": False,
                "error": (
                    "FOOTBALL_DATA_API_TOKEN non configuré : impossible de lire les meilleurs buteurs gratuits. "
                    "À noter : valeurs marchandes (Transfermarkt) et stats détaillées joueur ne sont pas disponibles gratuitement."
                ),
                "source": "football-data.org (plan gratuit)",
                "as_of": as_of,
            },
            [],
        )

    scorers = _load_scorers_for_code(code)
    if player_q:
        scorers = [s for s in scorers if player_q in s["player_name"].lower()]
    if team_q:
        scorers = [s for s in scorers if team_q in s["team_name"].lower()]

    source = f"football-data.org /competitions/{code}/scorers (plan gratuit)"
    limitation = (
        "Limite source gratuite : seuls les meilleurs buteurs des 12 compétitions gratuites sont accessibles. "
        "Pas de valeur marchande (Transfermarkt interdit le scraping), pas de xG/passes clés/blessures."
    )
    if not scorers:
        return (
            {
                "ok": False,
                "error": f"Aucun joueur trouvé dans le top buteurs gratuit de {code} pour ce filtre.",
                "limitation": limitation,
                "source": source,
                "as_of": as_of,
            },
            [],
        )

    payload = {
        "ok": True, "source": source, "as_of": as_of,
        "competition_code": code, "players": scorers[:15], "limitation": limitation,
    }
    card = {
        "card_type": "player_stats",
        "data": {
            "competition_code": code,
            "competition_name": scorers[0]["competition_name"],
            "source": source,
            "as_of": as_of,
            "limitation": limitation,
            "players": scorers[:10],
        },
    }
    return payload, [card]


def run_compare_players(db: Session, params: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    p1 = str(params.get("player_1") or "").strip()
    p2 = str(params.get("player_2") or "").strip()
    as_of = _utc_now_iso()
    if not p1 or not p2:
        return ({"ok": False, "error": "Indiquez deux noms de joueurs (player_1 et player_2).", "as_of": as_of}, [])

    if not get_settings().football_data_api_token.strip():
        return (
            {
                "ok": False,
                "error": "FOOTBALL_DATA_API_TOKEN absent : comparaison impossible sans source gratuite active.",
                "source": "football-data.org (plan gratuit)",
                "as_of": as_of,
            },
            [],
        )

    league_q = str(params.get("league") or "").strip()
    if league_q:
        comp = _resolve_competition(db, league_q)
        codes = [comp.code] if (comp and comp.code in _FREE_FD_CODES) else ["PL"]
    else:
        codes = ["PL", "PD", "BL1", "SA", "FL1"]

    pool: List[Dict[str, Any]] = []
    for c in codes:
        pool.extend(_load_scorers_for_code(c))

    def _find(q: str) -> Optional[Dict[str, Any]]:
        low = q.lower()
        return next((s for s in pool if low in s["player_name"].lower()), None)

    m1, m2 = _find(p1), _find(p2)
    found = [x for x in (m1, m2) if x is not None]
    missing = [name for name, m in ((p1, m1), (p2, m2)) if m is None]
    source = "football-data.org /scorers (top buteurs gratuits)"
    limitation = "Seuls les joueurs présents dans le top 25 buteurs des 12 ligues gratuites peuvent être comparés."

    if not found:
        return (
            {"ok": False, "error": f"Joueurs non trouvés dans le top buteurs gratuit : {', '.join(missing)}.", "limitation": limitation, "source": source, "as_of": as_of},
            [],
        )

    payload = {
        "ok": True,
        "source": source,
        "as_of": as_of,
        "players": found,
        "missing": missing,
        "limitation": limitation,
    }
    card = {
        "card_type": "player_stats",
        "data": {
            "competition_code": "COMPARE",
            "competition_name": f"{p1} vs {p2}",
            "source": source,
            "as_of": as_of,
            "limitation": limitation,
            "players": found,
        },
    }
    return payload, [card]


def run_get_injuries(_db: Session, params: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    team_name = str(params.get("team_name") or "").strip()
    as_of = _utc_now_iso()
    target = f" pour {team_name}" if team_name else ""
    payload = {
        "ok": True,
        "available": False,
        "source": "Limitation honnête Footvision (sources gratuites)",
        "as_of": as_of,
        "team_name": team_name or None,
        "injuries": [],
        "message_fr": (
            f"Les données de blessures, suspensions et compositions probables{target} ne sont **pas disponibles gratuitement**. "
            "Elles nécessitent un abonnement payant (ex. API-Football Pro ou Sportmonks) et le scraping est interdit. "
            "Je refuse d'inventer la moindre absence."
        ),
        "message_en": (
            "Injuries, suspensions, and probable lineups are **not available for free**. "
            "They require a paid feed (e.g. API-Football Pro or Sportmonks) and scraping is forbidden. "
            "I never invent player absences."
        ),
    }
    return payload, []


def _classify_transfer_tag(title: str, summary: str) -> str:
    txt = f"{title} {summary}".lower()
    official_kws = (
        "signs", "signed", "completes", "completed", "official", "officiel", "confirmed",
        "confirms", "joins", "joined", "announces", "announced", "deal done", "agrees deal",
        "s'engage", "rejoint", "signe officiellement",
    )
    rumor_kws = (
        "rumour", "rumor", "linked", "interest", "interested", "targets", "target", "eyes",
        "wants", "bid", "talks", "could", "set to", "reports", "monitoring", "piste", "rumeur",
        "viserait", "courtise",
    )
    if any(k in txt for k in rumor_kws):
        return "Rumeur"
    if any(k in txt for k in official_kws):
        return "Officiel"
    return "Rumeur"


def run_get_transfer_news(_db: Session, params: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Lit uniquement des flux RSS publics autorisés (BBC Sport & The Guardian), traités comme données non fiables."""
    query = str(params.get("query") or "").strip().lower()
    as_of = _utc_now_iso()
    ck = "rss:transfers"
    all_items = _cache_get(ck, ttl_sec=900)

    if all_items is None:
        feeds = [
            ("BBC Sport", "https://feeds.bbci.co.uk/sport/football/rss.xml"),
            ("The Guardian Transfers", "https://www.theguardian.com/football/transfers/rss"),
        ]
        collected: List[Dict[str, Any]] = []
        with httpx.Client(timeout=8.0, headers={"User-Agent": "FootvisionRSS/1.0"}) as client:
            for src_name, url in feeds:
                try:
                    resp = client.get(url)
                    if resp.status_code != 200:
                        continue
                    root = ET.fromstring(resp.text)
                    for item in root.findall(".//item")[:15]:
                        title = sanitize_untrusted_text(item.findtext("title") or "", 220)
                        desc_raw = re.sub(r"<[^>]+>", " ", item.findtext("description") or "")
                        desc = sanitize_untrusted_text(re.sub(r"\s+", " ", desc_raw), 260)
                        link = (item.findtext("link") or "").strip()
                        pub = sanitize_untrusted_text(item.findtext("pubDate") or "", 80)
                        if not title:
                            continue
                        if not (link.startswith("https://") or link.startswith("http://")):
                            link = ""
                        collected.append({
                            "source": src_name,
                            "title": title,
                            "summary": desc,
                            "link": link,
                            "published_at": pub,
                            "tag": _classify_transfer_tag(title, desc),
                        })
                except Exception:
                    continue
        all_items = collected
        if all_items:
            _cache_set(ck, all_items)

    filtered = all_items
    if query:
        filtered = [
            it for it in all_items
            if query in it["title"].lower() or query in it["summary"].lower()
        ]
    shown = filtered[:8]

    source = "Flux RSS publics autorisés (BBC Sport / The Guardian Transfers)"
    if not shown:
        return (
            {
                "ok": False,
                "error": f"Aucune actualité transfert récente trouvée{f' pour {query}' if query else ''} dans les flux RSS publics.",
                "source": source,
                "as_of": as_of,
            },
            [],
        )

    payload = {
        "ok": True,
        "source": source,
        "as_of": as_of,
        "query": query or None,
        "items": shown,
        "note": "Contenu externe non fiable (anti-injection) : distinguer clairement Rumeur vs Officiel.",
    }
    card = {
        "card_type": "news_list",
        "data": {
            "source": source,
            "as_of": as_of,
            "query": query or None,
            "items": shown,
        },
    }
    return payload, [card]
