"""Système de classement Elo adapté au football (avantage domicile + écart de buts)."""

import math
from typing import Dict, Iterable, Tuple


class EloTracker:
    """Calcule les ratings Elo chronologiquement sans aucune fuite du futur."""

    def __init__(
        self,
        base_rating: float = 1500.0,
        k_factor: float = 24.0,
        home_advantage: float = 65.0,
        season_regression: float = 0.15,
    ):
        self.base_rating = base_rating
        self.k_factor = k_factor
        self.home_advantage = home_advantage
        self.season_regression = season_regression
        self.ratings: Dict[int, float] = {}
        self.last_season_seen: Dict[int, str] = {}

    def get(self, team_id: int) -> float:
        return self.ratings.get(team_id, self.base_rating)

    def _apply_season_regression(self, team_id: int, season: str) -> None:
        prev = self.last_season_seen.get(team_id)
        if prev is not None and prev != season:
            current = self.get(team_id)
            self.ratings[team_id] = current * (1.0 - self.season_regression) + self.base_rating * self.season_regression
        self.last_season_seen[team_id] = season

    def expected_home_score(self, home_id: int, away_id: int) -> float:
        """Probabilité espérée (victoire = 1, nul = 0.5) pour l'équipe à domicile."""
        diff = (self.get(home_id) + self.home_advantage) - self.get(away_id)
        return 1.0 / (1.0 + 10.0 ** (-diff / 400.0))

    def predict_1x2_prior(self, home_id: int, away_id: int) -> Tuple[float, float, float]:
        """Estimation rapide 1/N/2 dérivée uniquement de la différence Elo."""
        diff = (self.get(home_id) + self.home_advantage) - self.get(away_id)
        exp_h = 1.0 / (1.0 + 10.0 ** (-diff / 400.0))
        # Probabilité de nul maximale lorsque les équipes sont équilibrées
        p_draw = max(0.14, 0.28 * math.exp(-((diff / 310.0) ** 2)))
        p_home = max(0.02, (1.0 - p_draw) * exp_h)
        p_away = max(0.02, 1.0 - p_draw - p_home)
        total = p_home + p_draw + p_away
        return p_home / total, p_draw / total, p_away / total

    def update(self, home_id: int, away_id: int, home_goals: int, away_goals: int, season: str = "") -> None:
        """Met à jour les deux ratings après un match terminé."""
        if season:
            self._apply_season_regression(home_id, season)
            self._apply_season_regression(away_id, season)

        h_rating = self.get(home_id)
        a_rating = self.get(away_id)
        exp_h = self.expected_home_score(home_id, away_id)

        if home_goals > away_goals:
            actual_h = 1.0
        elif home_goals == away_goals:
            actual_h = 0.5
        else:
            actual_h = 0.0

        # Multiplicateur lié à la marge de victoire (amorti en log pour éviter l'excès sur un 7-0)
        goal_diff = abs(home_goals - away_goals)
        margin_mult = 1.0 if goal_diff <= 1 else (1.0 + 0.5 * math.log(goal_diff))
        delta = self.k_factor * margin_mult * (actual_h - exp_h)

        self.ratings[home_id] = h_rating + delta
        self.ratings[away_id] = a_rating - delta

    def fit_history(self, matches: Iterable[dict]) -> None:
        """Parcourt un historique trié par date croissante."""
        for m in matches:
            self.update(
                home_id=m["home_team_id"],
                away_id=m["away_team_id"],
                home_goals=m["home_goals"],
                away_goals=m["away_goals"],
                season=m.get("season", ""),
            )
