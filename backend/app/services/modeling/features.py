"""Feature engineering chronologique (strictement SANS fuite de données futures)."""

from collections import defaultdict
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

import numpy as np

from app.services.modeling.elo import EloTracker


def _to_utc_ts(dt: datetime) -> float:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _points_from_score(gf: int, ga: int) -> int:
    if gf > ga:
        return 3
    if gf == ga:
        return 1
    return 0


def _result_letter(gf: int, ga: int) -> str:
    if gf > ga:
        return "W"
    if gf == ga:
        return "D"
    return "L"


def _xg_proxy_from_shots(shots: Optional[int], sot: Optional[int]) -> Optional[float]:
    """Proxy simple de xG basé sur les tirs et tirs cadrés (0.04 par tir + 0.28 par tir cadré)."""
    if shots is None and sot is None:
        return None
    s = float(shots or 0)
    st = float(sot or 0)
    off_target = max(0.0, s - st)
    return round(st * 0.28 + off_target * 0.04, 3)


def _compute_motivation(pos: Optional[int], n_teams: int, matchday: Optional[int]) -> str:
    """Proxy objectif d'enjeu basé sur le classement et l'avancée de la saison."""
    if pos is None or n_teams < 4:
        return "mid_table"
    late = (matchday or 0) >= max(16, int(n_teams * 1.3))
    if pos <= 2:
        return "title_race"
    if pos <= max(4, n_teams // 3):
        return "europe_race"
    if pos >= n_teams - 2:
        return "relegation_fight" if late else "lower_table"
    return "mid_table"


class HistoricalFeatureBuilder:
    """Maintient l'état cumulé des équipes et produit les features AVANT chaque match."""

    def __init__(self):
        self.elo = EloTracker()
        self.team_history: Dict[int, List[dict]] = defaultdict(list)
        self.team_home_history: Dict[int, List[dict]] = defaultdict(list)
        self.team_away_history: Dict[int, List[dict]] = defaultdict(list)
        self.h2h_history: Dict[Tuple[int, int], List[dict]] = defaultdict(list)
        self.league_points: Dict[Tuple[int, str], Dict[int, int]] = defaultdict(lambda: defaultdict(int))
        self.referee_cards: Dict[str, List[float]] = defaultdict(list)
        self.league_corners_avg: Dict[int, List[float]] = defaultdict(list)
        self.league_cards_avg: Dict[int, List[float]] = defaultdict(list)

    def _standings_position(self, comp_id: int, season: str, team_id: int) -> Tuple[Optional[int], int]:
        table = self.league_points.get((comp_id, season), {})
        if not table:
            return None, 0
        sorted_teams = sorted(table.items(), key=lambda x: x[1], reverse=True)
        for rank, (tid, _pts) in enumerate(sorted_teams, start=1):
            if tid == team_id:
                return rank, len(sorted_teams)
        return len(sorted_teams) + 1, len(sorted_teams) + 1

    def _team_snapshot(
        self,
        team_id: int,
        comp_id: int,
        season: str,
        matchday: Optional[int],
        kickoff_ts: float,
        is_home: bool,
    ) -> dict:
        hist = self.team_history[team_id]
        venue_hist = self.team_home_history[team_id] if is_home else self.team_away_history[team_id]
        last5 = hist[-5:]
        last10 = hist[-10:]
        venue_last5 = venue_hist[-5:] if venue_hist else last5

        def _avg(seq: List[dict], key: str, default: float) -> float:
            vals = [x[key] for x in seq if x.get(key) is not None]
            return float(np.mean(vals)) if vals else default

        rest_days: Optional[int] = None
        if hist:
            diff_days = (kickoff_ts - hist[-1]["ts"]) / 86400.0
            rest_days = max(1, int(round(diff_days)))

        matches_14d = sum(1 for x in hist[-6:] if (kickoff_ts - x["ts"]) <= 14 * 86400.0)
        pos, n_teams = self._standings_position(comp_id, season, team_id)

        xg_for_vals = [x["xg_for"] for x in last10 if x.get("xg_for") is not None]
        xg_ag_vals = [x["xg_against"] for x in last10 if x.get("xg_against") is not None]

        return {
            "form_5_points": round(_avg(last5, "pts", 1.2), 2),
            "form_5_string": "".join(x["res"] for x in last5) if last5 else "-",
            "form_10_points": round(_avg(last10, "pts", 1.2), 2),
            "goals_scored_avg": round(_avg(last10, "gf", 1.3), 2),
            "goals_conceded_avg": round(_avg(last10, "ga", 1.3), 2),
            "venue_goals_scored_avg": round(_avg(venue_last5, "gf", 1.35 if is_home else 1.1), 2),
            "venue_goals_conceded_avg": round(_avg(venue_last5, "ga", 1.1 if is_home else 1.45), 2),
            "corners_for_avg": _avg(last10, "corners_for", None) if any(x.get("corners_for") is not None for x in last10) else None,
            "corners_against_avg": _avg(last10, "corners_against", None) if any(x.get("corners_against") is not None for x in last10) else None,
            "cards_avg": _avg(last10, "cards_total", None) if any(x.get("cards_total") is not None for x in last10) else None,
            "xg_proxy_for": round(float(np.mean(xg_for_vals)), 2) if xg_for_vals else None,
            "xg_proxy_against": round(float(np.mean(xg_ag_vals)), 2) if xg_ag_vals else None,
            "rest_days": rest_days,
            "matches_last_14d": matches_14d,
            "league_position": pos,
            "motivation_tag": _compute_motivation(pos, n_teams, matchday),
            "elo_rating": round(self.elo.get(team_id), 1),
        }

    def extract_match_features(self, match: dict) -> dict:
        """Construit les features AVANT le match (aucune donnée du match lui-même)."""
        hid = match["home_team_id"]
        aid = match["away_team_id"]
        comp_id = match["competition_id"]
        season = match.get("season", "")
        kickoff_ts = match["timestamp"]

        h = self._team_snapshot(hid, comp_id, season, match.get("matchday"), kickoff_ts, is_home=True)
        a = self._team_snapshot(aid, comp_id, season, match.get("matchday"), kickoff_ts, is_home=False)

        pair_key = (min(hid, aid), max(hid, aid))
        h2h = self.h2h_history[pair_key][-5:]
        h2h_hw = h2h_d = h2h_aw = 0
        for rec in h2h:
            if rec["hg"] == rec["ag"]:
                h2h_d += 1
            elif (rec["home_id"] == hid and rec["hg"] > rec["ag"]) or (rec["home_id"] == aid and rec["ag"] > rec["hg"]):
                h2h_hw += 1
            else:
                h2h_aw += 1

        ref_name = match.get("referee_name")
        ref_cards_list = self.referee_cards.get(ref_name, []) if ref_name else []
        ref_avg = round(float(np.mean(ref_cards_list)), 2) if ref_cards_list else None

        # Probabilités Elo pures
        elo_ph, elo_pd, elo_pa = self.elo.predict_1x2_prior(hid, aid)

        # Features numériques pour LightGBM (ordre stable)
        numeric = {
            "elo_diff": h["elo_rating"] - a["elo_rating"],
            "elo_prob_h": elo_ph,
            "elo_prob_d": elo_pd,
            "elo_prob_a": elo_pa,
            "h_form5": h["form_5_points"],
            "a_form5": a["form_5_points"],
            "h_form10": h["form_10_points"],
            "a_form10": a["form_10_points"],
            "h_gf_avg": h["goals_scored_avg"],
            "h_ga_avg": h["goals_conceded_avg"],
            "a_gf_avg": a["goals_scored_avg"],
            "a_ga_avg": a["goals_conceded_avg"],
            "h_venue_gf": h["venue_goals_scored_avg"],
            "h_venue_ga": h["venue_goals_conceded_avg"],
            "a_venue_gf": a["venue_goals_scored_avg"],
            "a_venue_ga": a["venue_goals_conceded_avg"],
            "h_rest_days": float(h["rest_days"] if h["rest_days"] is not None else 7),
            "a_rest_days": float(a["rest_days"] if a["rest_days"] is not None else 7),
            "h_congestion": float(h["matches_last_14d"]),
            "a_congestion": float(a["matches_last_14d"]),
            "h_xg_proxy_diff": float((h["xg_proxy_for"] or 1.3) - (h["xg_proxy_against"] or 1.3)),
            "a_xg_proxy_diff": float((a["xg_proxy_for"] or 1.3) - (a["xg_proxy_against"] or 1.3)),
            "h2h_home_rate": float(h2h_hw / len(h2h)) if h2h else 0.42,
            "weather_precip": float(match.get("weather_precip_mm") or 0.0),
            "odds_move_h": float(match.get("odds_move_h") or 0.0),
            "odds_move_a": float(match.get("odds_move_a") or 0.0),
        }

        return {
            "numeric": numeric,
            "home_context": h,
            "away_context": a,
            "h2h_matches": len(h2h),
            "h2h_home_wins": h2h_hw,
            "h2h_draws": h2h_d,
            "h2h_away_wins": h2h_aw,
            "referee_name": ref_name,
            "referee_avg_cards": ref_avg,
            "league_corners_avg": float(np.mean(self.league_corners_avg[comp_id])) if self.league_corners_avg[comp_id] else None,
            "league_cards_avg": float(np.mean(self.league_cards_avg[comp_id])) if self.league_cards_avg[comp_id] else None,
        }

    def update_with_result(self, match: dict) -> None:
        """Met à jour les compteurs historiques APRÈS avoir extrait les features."""
        hg = match.get("home_goals")
        ag = match.get("away_goals")
        if hg is None or ag is None:
            return

        hid = match["home_team_id"]
        aid = match["away_team_id"]
        ts = match["timestamp"]
        comp_id = match["competition_id"]
        season = match.get("season", "")

        h_xg = _xg_proxy_from_shots(match.get("home_shots"), match.get("home_shots_on_target"))
        a_xg = _xg_proxy_from_shots(match.get("away_shots"), match.get("away_shots_on_target"))

        h_corners = match.get("home_corners")
        a_corners = match.get("away_corners")
        h_cards = (
            (match.get("home_yellow_cards") or 0) + (match.get("home_red_cards") or 0) * 2
            if match.get("home_yellow_cards") is not None
            else None
        )
        a_cards = (
            (match.get("away_yellow_cards") or 0) + (match.get("away_red_cards") or 0) * 2
            if match.get("away_yellow_cards") is not None
            else None
        )

        h_rec = {
            "ts": ts,
            "gf": hg,
            "ga": ag,
            "pts": _points_from_score(hg, ag),
            "res": _result_letter(hg, ag),
            "xg_for": h_xg,
            "xg_against": a_xg,
            "corners_for": h_corners,
            "corners_against": a_corners,
            "cards_total": h_cards,
        }
        a_rec = {
            "ts": ts,
            "gf": ag,
            "ga": hg,
            "pts": _points_from_score(ag, hg),
            "res": _result_letter(ag, hg),
            "xg_for": a_xg,
            "xg_against": h_xg,
            "corners_for": a_corners,
            "corners_against": h_corners,
            "cards_total": a_cards,
        }

        self.team_history[hid].append(h_rec)
        self.team_home_history[hid].append(h_rec)
        self.team_history[aid].append(a_rec)
        self.team_away_history[aid].append(a_rec)

        pair_key = (min(hid, aid), max(hid, aid))
        self.h2h_history[pair_key].append({"home_id": hid, "away_id": aid, "hg": hg, "ag": ag})

        self.league_points[(comp_id, season)][hid] += h_rec["pts"]
        self.league_points[(comp_id, season)][aid] += a_rec["pts"]

        if h_corners is not None and a_corners is not None:
            self.league_corners_avg[comp_id].append(float(h_corners + a_corners))
        if h_cards is not None and a_cards is not None:
            total_c = float(h_cards + a_cards)
            self.league_cards_avg[comp_id].append(total_c)
            if match.get("referee_name"):
                self.referee_cards[match["referee_name"]].append(total_c)

        self.elo.update(hid, aid, hg, ag, season=season)


def serialize_match_for_model(match, odds_move: Tuple[Optional[float], Optional[float]] = (None, None)) -> dict:
    """Transforme un objet ORM Match en dictionnaire simple et sûr."""
    return {
        "id": match.id,
        "competition_id": match.competition_id,
        "season": match.season,
        "matchday": match.matchday,
        "timestamp": _to_utc_ts(match.kickoff_at),
        "home_team_id": match.home_team_id,
        "away_team_id": match.away_team_id,
        "home_goals": match.home_goals,
        "away_goals": match.away_goals,
        "home_ht_goals": match.home_ht_goals,
        "away_ht_goals": match.away_ht_goals,
        "home_shots": match.home_shots,
        "away_shots": match.away_shots,
        "home_shots_on_target": match.home_shots_on_target,
        "away_shots_on_target": match.away_shots_on_target,
        "home_corners": match.home_corners,
        "away_corners": match.away_corners,
        "home_yellow_cards": match.home_yellow_cards,
        "away_yellow_cards": match.away_yellow_cards,
        "home_red_cards": match.home_red_cards,
        "away_red_cards": match.away_red_cards,
        "referee_name": match.referee_name,
        "weather_precip_mm": match.weather_precip_mm,
        "odds_move_h": odds_move[0],
        "odds_move_a": odds_move[1],
    }
