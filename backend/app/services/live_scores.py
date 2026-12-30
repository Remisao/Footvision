"""Service de scores en direct, statistiques de match et alertes 'Grosse occasion'.

Architecture honnête (sans scraping ni données inventées) :
1. `football-data.org` v4 (déjà configuré gratuitement) fournit les scores et statuts
   (avec léger délai possible sur le plan gratuit, cache serveur 60 s).
2. Les matchs stockés en base Neon complètent la liste (SC0, T1, G1, SWZ, CZ1, etc.)
   et exposent leurs vraies stats de match terminés (tirs, corners, cartons) si présentes.
3. Optionnel : `PITCHAPI_API_KEY` (pitchapi.dev) ajoute les stats avancées (xG, possession,
   grosses occasions) : gratuit après match, et en direct + alertes 'Grosse occasion pour X'
   sur l'offre Pro (4,99 €/mois) via `/matches/{id}/live`.
"""

import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.config import get_settings
from app.models.db_models import Match, Team
from app.services.ingestion.football_data_org import _norm_name

# Caches mémoire légers (évitent d'épuiser les quotas API gratuits lors des rafraîchissements)
_BOARD_CACHE: Dict[str, Tuple[float, dict]] = {}
_PREV_BIG_CHANCES: Dict[str, Tuple[int, int]] = {}
_ACTIVE_ALERTS: Dict[str, List[Tuple[float, dict]]] = {}
_PITCHAPI_LIVE_BLOCKED_UNTIL: float = 0.0
_ALERT_TTL_SEC = 180.0

_PITCHAPI_STAT_MAP = [
    ("possession", "Possession", "Possession", "%", ("ball possession", "possession")),
    ("xg", "Expected goals (xG)", "Expected goals (xG)", "", ("expected goals", "xg")),
    ("shots", "Tirs totaux", "Total shots", "", ("total shots", "shots")),
    ("shots_on_target", "Tirs cadrés", "Shots on target", "", ("shots on target",)),
    ("big_chances", "Grosses occasions", "Big chances", "", ("big chances",)),
    ("big_chances_missed", "Grosses occasions manquées", "Big chances missed", "", ("big chances missed",)),
    ("corners", "Corners", "Corners", "", ("corner kicks", "corners")),
    ("fouls", "Fautes", "Fouls", "", ("fouls",)),
    ("yellow_cards", "Cartons jaunes", "Yellow cards", "", ("yellow cards",)),
    ("red_cards", "Cartons rouges", "Red cards", "", ("red cards",)),
]

_STATUS_SORT_ORDER = {
    "IN_PLAY": 0,
    "PAUSED": 0,
    "LIVE": 0,
    "TIMED": 1,
    "SCHEDULED": 1,
    "FINISHED": 2,
    "POSTPONED": 3,
    "CANCELLED": 3,
    "SUSPENDED": 3,
}


def _to_float(val) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    raw = str(val).strip().rstrip("%").replace(",", ".")
    try:
        return float(raw)
    except ValueError:
        return None


def _to_int(val) -> Optional[int]:
    f = _to_float(val)
    return int(round(f)) if f is not None else None


def build_db_match_stats(match: Match) -> List[dict]:
    """Construit les statistiques réelles déjà stockées en base pour un match terminé."""
    rows: List[dict] = []
    if match.home_shots is not None and match.away_shots is not None:
        rows.append({
            "key": "shots", "label_fr": "Tirs totaux", "label_en": "Total shots",
            "home_value": float(match.home_shots), "away_value": float(match.away_shots), "unit": "",
        })
    if match.home_shots_on_target is not None and match.away_shots_on_target is not None:
        rows.append({
            "key": "shots_on_target", "label_fr": "Tirs cadrés", "label_en": "Shots on target",
            "home_value": float(match.home_shots_on_target), "away_value": float(match.away_shots_on_target), "unit": "",
        })
    if match.home_corners is not None and match.away_corners is not None:
        rows.append({
            "key": "corners", "label_fr": "Corners", "label_en": "Corners",
            "home_value": float(match.home_corners), "away_value": float(match.away_corners), "unit": "",
        })
    if match.home_yellow_cards is not None and match.away_yellow_cards is not None:
        rows.append({
            "key": "yellow_cards", "label_fr": "Cartons jaunes", "label_en": "Yellow cards",
            "home_value": float(match.home_yellow_cards), "away_value": float(match.away_yellow_cards), "unit": "",
        })
    if match.home_red_cards is not None and match.away_red_cards is not None:
        rows.append({
            "key": "red_cards", "label_fr": "Cartons rouges", "label_en": "Red cards",
            "home_value": float(match.home_red_cards), "away_value": float(match.away_red_cards), "unit": "",
        })
    return rows


def parse_pitchapi_stat_periods(periods: object) -> List[dict]:
    """Extrait les statistiques clés d'une réponse PitchAPI (`/stats` ou `/live`)."""
    if not isinstance(periods, list) or not periods:
        return []
    # Choisit la période globale ("ALL" / "full") sinon la première période disponible
    chosen = periods[0]
    for p in periods:
        p_name = str(p.get("period") or p.get("name") or "").lower()
        if p_name in ("all", "full", "total", "match"):
            chosen = p
            break

    items: List[dict] = []
    for group in (chosen.get("groups") or chosen.get("stats") or []):
        if isinstance(group, dict) and isinstance(group.get("statisticsItems") or group.get("items"), list):
            items.extend(group.get("statisticsItems") or group.get("items") or [])
        elif isinstance(group, dict) and ("name" in group or "key" in group):
            items.append(group)

    by_name: Dict[str, Tuple[Optional[float], Optional[float]]] = {}
    for it in items:
        label = str(it.get("name") or it.get("label") or it.get("key") or "").strip().lower()
        if not label:
            continue
        hv = _to_float(it.get("home") if "home" in it else it.get("home_value"))
        av = _to_float(it.get("away") if "away" in it else it.get("away_value"))
        if hv is None and av is None:
            continue
        by_name[label] = (hv, av)

    rows: List[dict] = []
    for key, l_fr, l_en, unit, aliases in _PITCHAPI_STAT_MAP:
        for alias in aliases:
            if alias in by_name:
                hv, av = by_name[alias]
                rows.append({
                    "key": key,
                    "label_fr": l_fr,
                    "label_en": l_en,
                    "home_value": hv,
                    "away_value": av,
                    "unit": unit,
                })
                break
    return rows


def detect_big_chance_alerts(
    match_key: str,
    home_team: str,
    away_team: str,
    stats: List[dict],
    events: List[dict],
    minute: Optional[int] = None,
    now_mono: Optional[float] = None,
    track_state: bool = True,
) -> List[dict]:
    """Détecte les vraies grosses occasions à partir des événements ou d'une hausse de `big_chances`.

    Ne génère JAMAIS d'alerte inventée : si aucune donnée live n'est fournie, retourne `[]`.
    """
    now = now_mono if now_mono is not None else time.monotonic()
    alerts: List[dict] = []

    # 1. Alertes explicites issues du flux d'événements live
    for ev in events:
        ev_type = str(ev.get("event_type") or "").lower()
        detail = str(ev.get("detail") or "").lower()
        is_big = ev_type == "big_chance" or "big chance" in detail or "grosse occasion" in detail
        if not is_big:
            continue
        side = ev.get("team_side")
        if side not in ("home", "away"):
            continue
        t_name = home_team if side == "home" else away_team
        alerts.append({
            "team_side": side,
            "team_name": t_name,
            "minute": ev.get("minute") if ev.get("minute") is not None else minute,
            "label_fr": f"Grosse occasion pour {t_name}",
            "label_en": f"Big chance for {t_name}",
            "source": "pitchapi_event",
        })

    # 2. Hausse du compteur réel `big_chances` par rapport à l'instantané précédent
    bc_row = next((s for s in stats if s.get("key") == "big_chances"), None)
    if bc_row is not None and track_state:
        cur_h = _to_int(bc_row.get("home_value")) or 0
        cur_a = _to_int(bc_row.get("away_value")) or 0
        prev = _PREV_BIG_CHANCES.get(match_key)
        _PREV_BIG_CHANCES[match_key] = (cur_h, cur_a)
        if prev is not None:
            prev_h, prev_a = prev
            if cur_h > prev_h:
                alerts.append({
                    "team_side": "home",
                    "team_name": home_team,
                    "minute": minute,
                    "label_fr": f"Grosse occasion pour {home_team}",
                    "label_en": f"Big chance for {home_team}",
                    "source": "pitchapi_delta",
                })
            if cur_a > prev_a:
                alerts.append({
                    "team_side": "away",
                    "team_name": away_team,
                    "minute": minute,
                    "label_fr": f"Grosse occasion pour {away_team}",
                    "label_en": f"Big chance for {away_team}",
                    "source": "pitchapi_delta",
                })

    if not track_state:
        return alerts

    # Conserve brièvement les alertes actives (3 min) entre deux rafraîchissements de 60 s
    kept = [(ts, a) for ts, a in _ACTIVE_ALERTS.get(match_key, []) if now - ts <= _ALERT_TTL_SEC]
    for a in alerts:
        sig = (a["team_side"], a.get("minute"), a["source"])
        if not any((old["team_side"], old.get("minute"), old["source"]) == sig for _, old in kept):
            kept.append((now, a))
    _ACTIVE_ALERTS[match_key] = kept
    return [a for _, a in kept]


def _normalize_fd_status(status: Optional[str]) -> str:
    raw = (status or "SCHEDULED").upper()
    if raw == "LIVE":
        return "IN_PLAY"
    return raw


def _parse_iso(val: Optional[str]) -> Optional[datetime]:
    if not val:
        return None
    try:
        dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _parse_pitchapi_events(raw_events: object, home_team: str, away_team: str) -> List[dict]:
    if not isinstance(raw_events, list):
        return []
    out: List[dict] = []
    for ev in raw_events:
        if not isinstance(ev, dict):
            continue
        raw_type = str(ev.get("type") or ev.get("event_type") or "other").lower()
        side_raw = str(ev.get("side") or ev.get("team_side") or ("home" if ev.get("is_home") is True else ("away" if ev.get("is_home") is False else ""))).lower()
        side = side_raw if side_raw in ("home", "away") else None
        team_name = home_team if side == "home" else (away_team if side == "away" else None)
        minute = _to_int(ev.get("minute") or ev.get("time"))
        detail = str(ev.get("detail") or ev.get("description") or ev.get("player") or raw_type).strip()

        ev_type = "other"
        if "goal" in raw_type or raw_type == "penalty_scored":
            ev_type = "goal"
        elif "big_chance" in raw_type or "big chance" in detail.lower():
            ev_type = "big_chance"
        elif "red" in raw_type:
            ev_type = "red_card"
        elif "yellow" in raw_type or "card" in raw_type:
            ev_type = "yellow_card"
        elif "sub" in raw_type:
            ev_type = "substitution"

        out.append({
            "minute": minute,
            "team_side": side,
            "team_name": team_name,
            "event_type": ev_type,
            "detail": detail[:120],
        })
    out.sort(key=lambda e: (e["minute"] is None, e["minute"] or 0), reverse=True)
    return out


def _fetch_fd_day_matches(token: str, date_str: str) -> List[dict]:
    """Récupère les matchs du jour depuis football-data.org v4 (1 seul appel)."""
    day_dt = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    next_str = (day_dt + timedelta(days=1)).strftime("%Y-%m-%d")
    with httpx.Client(
        base_url="https://api.football-data.org/v4",
        headers={"X-Auth-Token": token},
        timeout=12.0,
    ) as client:
        resp = client.get("/matches", params={"dateFrom": date_str, "dateTo": next_str})
        resp.raise_for_status()
        payload = resp.json()
    return [m for m in payload.get("matches", []) if str(m.get("utcDate") or "").startswith(date_str)]


def _fetch_pitchapi_day(api_key: str, date_str: str) -> List[dict]:
    with httpx.Client(
        base_url="https://api.pitchapi.dev/v1",
        headers={"X-API-KEY": api_key},
        timeout=12.0,
    ) as client:
        resp = client.get(f"/date/{date_str}")
        resp.raise_for_status()
        data = resp.json().get("data") or {}
    return data.get("matches") or []


def get_live_board(db: Session, target_date_str: Optional[str] = None) -> dict:
    """Construit le tableau 'En direct' du jour avec cache court (60 s par défaut)."""
    global _PITCHAPI_LIVE_BLOCKED_UNTIL

    settings = get_settings()
    now = datetime.now(timezone.utc)
    if target_date_str:
        day_start = datetime.strptime(target_date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    else:
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        target_date_str = day_start.strftime("%Y-%m-%d")
    day_end = day_start + timedelta(days=1)

    now_mono = time.monotonic()
    cached = _BOARD_CACHE.get(target_date_str)
    if cached is not None and (now_mono - cached[0]) < max(15, settings.cache_ttl_live_sec):
        return cached[1]

    # 1. Charge les matchs du jour présents en base Neon (liens vers analyse + stats terminées + ligues extra)
    local_rows = db.scalars(
        select(Match)
        .options(
            joinedload(Match.competition),
            joinedload(Match.home_team).joinedload(Team.aliases),
            joinedload(Match.away_team).joinedload(Team.aliases),
        )
        .where(Match.kickoff_at >= day_start, Match.kickoff_at < day_end)
        .order_by(Match.kickoff_at.asc())
    ).unique().all()

    items_by_pair: Dict[Tuple[str, str], dict] = {}
    items_list: List[dict] = []

    for m in local_rows:
        db_stats = build_db_match_stats(m) if m.status == "FINISHED" else []
        entry = {
            "external_key": m.external_id or f"db:{m.id}",
            "local_match_id": m.id,
            "kickoff_at": m.kickoff_at,
            "status": m.status,
            "minute": None,
            "competition_code": m.competition.code,
            "competition_name": m.competition.name,
            "competition_logo_url": m.competition.logo_url,
            "home_team": m.home_team.name,
            "home_team_logo_url": m.home_team.logo_url,
            "away_team": m.away_team.name,
            "away_team_logo_url": m.away_team.logo_url,
            "home_goals": m.home_goals,
            "away_goals": m.away_goals,
            "home_ht_goals": m.home_ht_goals,
            "away_ht_goals": m.away_ht_goals,
            "stats_available": bool(db_stats),
            "stats": db_stats,
            "events": [],
            "big_chance_alerts": [],
            "source": "database",
        }
        items_list.append(entry)
        items_by_pair[(_norm_name(m.home_team.name), _norm_name(m.away_team.name))] = entry
        items_by_pair[(_norm_name(m.home_team.short_name), _norm_name(m.away_team.short_name))] = entry

    feed_mode = "db_fallback"
    fd_token = settings.football_data_api_token.strip()
    if fd_token:
        try:
            fd_matches = _fetch_fd_day_matches(fd_token, target_date_str)
            if fd_matches or local_rows:
                feed_mode = "football_data_delayed"
            for fm in fd_matches:
                comp = fm.get("competition") or {}
                home = fm.get("homeTeam") or {}
                away = fm.get("awayTeam") or {}
                h_name = home.get("name") or home.get("shortName") or "Home"
                a_name = away.get("name") or away.get("shortName") or "Away"
                score = fm.get("score") or {}
                ft = score.get("fullTime") or {}
                ht = score.get("halfTime") or {}
                status = _normalize_fd_status(fm.get("status"))
                kick = _parse_iso(fm.get("utcDate")) or day_start
                pair = (_norm_name(h_name), _norm_name(a_name))
                pair_short = (_norm_name(home.get("shortName") or ""), _norm_name(away.get("shortName") or ""))
                existing = items_by_pair.get(pair) or items_by_pair.get(pair_short)

                if existing is not None:
                    existing["status"] = status
                    existing["minute"] = _to_int(fm.get("minute"))
                    if ft.get("home") is not None:
                        existing["home_goals"] = int(ft["home"])
                    if ft.get("away") is not None:
                        existing["away_goals"] = int(ft["away"])
                    if ht.get("home") is not None:
                        existing["home_ht_goals"] = int(ht["home"])
                    if ht.get("away") is not None:
                        existing["away_ht_goals"] = int(ht["away"])
                    existing["source"] = "football_data_org"
                else:
                    entry = {
                        "external_key": f"fd:{fm.get('id')}",
                        "local_match_id": None,
                        "kickoff_at": kick,
                        "status": status,
                        "minute": _to_int(fm.get("minute")),
                        "competition_code": comp.get("code") or "FD",
                        "competition_name": comp.get("name") or "Football",
                        "competition_logo_url": comp.get("emblem"),
                        "home_team": h_name,
                        "home_team_logo_url": home.get("crest"),
                        "away_team": a_name,
                        "away_team_logo_url": away.get("crest"),
                        "home_goals": _to_int(ft.get("home")),
                        "away_goals": _to_int(ft.get("away")),
                        "home_ht_goals": _to_int(ht.get("home")),
                        "away_ht_goals": _to_int(ht.get("away")),
                        "stats_available": False,
                        "stats": [],
                        "events": [],
                        "big_chance_alerts": [],
                        "source": "football_data_org",
                    }
                    items_list.append(entry)
                    items_by_pair[pair] = entry
        except Exception:
            # Repli gracieux sur les matchs stockés en base Neon
            pass

    # 3. Enrichissement optionnel PitchAPI (stats avancées gratuites après match + live/alertes sur Pro)
    pitch_key = settings.pitchapi_api_key.strip()
    big_chances_supported = False
    scores_may_be_delayed = True

    if pitch_key:
        try:
            p_matches = _fetch_pitchapi_day(pitch_key, target_date_str)
            p_live_any = False
            p_stats_any = False

            with httpx.Client(
                base_url="https://api.pitchapi.dev/v1",
                headers={"X-API-KEY": pitch_key},
                timeout=10.0,
            ) as p_client:
                for pm in p_matches[:25]:
                    pid = pm.get("id")
                    if not pid:
                        continue
                    h_obj = pm.get("home_team") or {}
                    a_obj = pm.get("away_team") or {}
                    h_name = h_obj.get("name") or "Home"
                    a_name = a_obj.get("name") or "Away"
                    pair = (_norm_name(h_name), _norm_name(a_name))
                    entry = items_by_pair.get(pair)
                    if entry is None:
                        continue

                    status_up = entry["status"].upper()
                    if status_up in ("IN_PLAY", "PAUSED") and now_mono >= _PITCHAPI_LIVE_BLOCKED_UNTIL:
                        r_live = p_client.get(f"/matches/{pid}/live")
                        if r_live.status_code == 403:
                            _PITCHAPI_LIVE_BLOCKED_UNTIL = now_mono + 600.0
                        elif r_live.status_code == 200:
                            ld = (r_live.json().get("data") or {})
                            entry["minute"] = _to_int(ld.get("clock"))
                            if ld.get("score_home") is not None:
                                entry["home_goals"] = _to_int(ld.get("score_home"))
                            if ld.get("score_away") is not None:
                                entry["away_goals"] = _to_int(ld.get("score_away"))
                            p_stats = parse_pitchapi_stat_periods(ld.get("stats_halves") or ld.get("stats") or [])
                            p_events = _parse_pitchapi_events(ld.get("events"), entry["home_team"], entry["away_team"])
                            if p_stats:
                                entry["stats"] = p_stats
                                entry["stats_available"] = True
                            entry["events"] = p_events
                            entry["big_chance_alerts"] = detect_big_chance_alerts(
                                match_key=entry["external_key"],
                                home_team=entry["home_team"],
                                away_team=entry["away_team"],
                                stats=p_stats,
                                events=p_events,
                                minute=entry["minute"],
                                now_mono=now_mono,
                            )
                            entry["source"] = "pitchapi"
                            p_live_any = True
                            p_stats_any = True
                            big_chances_supported = True
                            scores_may_be_delayed = False
                    elif status_up == "FINISHED":
                        r_st = p_client.get(f"/matches/{pid}/stats")
                        if r_st.status_code == 200:
                            sd = r_st.json().get("data") or {}
                            p_stats = parse_pitchapi_stat_periods(sd.get("periods") or [])
                            if p_stats:
                                entry["stats"] = p_stats
                                entry["stats_available"] = True
                                entry["source"] = "pitchapi"
                                p_stats_any = True

            if p_live_any:
                feed_mode = "pitchapi_live"
            elif p_stats_any:
                feed_mode = "pitchapi_post_match"
        except Exception:
            pass

    items_list.sort(
        key=lambda x: (
            _STATUS_SORT_ORDER.get(x["status"].upper(), 4),
            x["kickoff_at"],
        )
    )

    live_count = sum(1 for m in items_list if m["status"].upper() in ("IN_PLAY", "PAUSED"))
    finished_count = sum(1 for m in items_list if m["status"].upper() == "FINISHED")
    upcoming_count = sum(1 for m in items_list if m["status"].upper() in ("TIMED", "SCHEDULED"))

    if feed_mode == "pitchapi_live":
        msg_fr = "Scores, statistiques en direct et alertes « Grosse occasion » alimentés par PitchAPI Pro."
        msg_en = "Live scores, in-play statistics, and 'Big chance' alerts powered by PitchAPI Pro."
    elif feed_mode == "pitchapi_post_match":
        msg_fr = (
            "Scores via football-data.org (plan gratuit) et statistiques avancées d'après-match (xG, grosses occasions) via PitchAPI gratuit. "
            "Les alertes « Grosse occasion » en direct nécessitent PitchAPI Pro (4,99 €/mois)."
        )
        msg_en = (
            "Scores via football-data.org (free) and post-match advanced stats (xG, big chances) via PitchAPI free tier. "
            "In-play 'Big chance' alerts require PitchAPI Pro (€4.99/mo)."
        )
    elif feed_mode == "football_data_delayed":
        msg_fr = (
            "Scores et statuts issus de football-data.org (plan gratuit : léger délai possible). "
            "Aucune statistique en direct ni alerte « Grosse occasion » n'est fournie gratuitement : nous n'inventons aucun chiffre. "
            "Connectez PITCHAPI_API_KEY (gratuit après match, Pro 4,99 €/mois en direct) pour activer xG, possession et alertes."
        )
        msg_en = (
            "Scores and statuses from football-data.org (free tier: scores may be delayed). "
            "No live stats or 'Big chance' alerts exist on free legal APIs — we never invent numbers. "
            "Connect PITCHAPI_API_KEY (free post-match, Pro €4.99/mo live) to unlock xG, possession, and alerts."
        )
    else:
        msg_fr = "Affichage des matchs stockés en base (repli temporaire)."
        msg_en = "Showing matches stored in database (temporary fallback)."

    result = {
        "date": target_date_str,
        "fetched_at": now,
        "live_feed_mode": feed_mode,
        "scores_may_be_delayed": scores_may_be_delayed,
        "live_stats_configured": bool(pitch_key),
        "big_chance_alerts_supported": big_chances_supported,
        "live_count": live_count,
        "finished_count": finished_count,
        "upcoming_count": upcoming_count,
        "message_fr": msg_fr,
        "message_en": msg_en,
        "matches": items_list,
    }
    _BOARD_CACHE[target_date_str] = (now_mono, result)
    return result
