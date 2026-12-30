"""Modèle statistique Poisson / Dixon-Coles avec pondération temporelle.

Référence : Dixon & Coles (1997), "Modelling Association Football Scores
and Inefficiencies in the Football Betting Market".
"""

import math
from typing import Dict, List, Optional, Tuple

import numpy as np
from scipy.optimize import minimize
from scipy.stats import poisson


def _tau(x: int, y: int, lam: float, mu: float, rho: float) -> float:
    """Facteur de correction Dixon-Coles sur les petits scores (0-0, 1-0, 0-1, 1-1)."""
    if x == 0 and y == 0:
        return max(1e-6, 1.0 - lam * mu * rho)
    if x == 0 and y == 1:
        return max(1e-6, 1.0 + lam * rho)
    if x == 1 and y == 0:
        return max(1e-6, 1.0 + mu * rho)
    if x == 1 and y == 1:
        return max(1e-6, 1.0 - rho)
    return 1.0


class DixonColesModel:
    """Estime les forces d'attaque, de défense, l'avantage domicile et rho."""

    def __init__(self, xi: float = 0.0020, reg: float = 0.08, max_goals: int = 8):
        self.xi = xi          # Décroissance exponentielle selon l'ancienneté (par jour)
        self.reg = reg        # Régularisation L2 (évite la surestimation des écarts sur petits échantillons)
        self.max_goals = max_goals
        self.attack: Dict[int, float] = {}
        self.defense: Dict[int, float] = {}
        self.home_adv: float = 0.25
        self.rho: float = -0.08
        self.league_avg_goals: float = 1.38
        self.ht_goal_share: float = 0.44
        self.fitted: bool = False

    def fit(self, matches: List[dict], reference_timestamp: Optional[float] = None) -> "DixonColesModel":
        """Ajuste les paramètres par maximum de vraisemblance pénalisée."""
        if len(matches) < 20:
            # Fallback simple sur la moyenne observée si l'historique est trop court
            if matches:
                self.league_avg_goals = float(
                    np.mean([(m["home_goals"] + m["away_goals"]) / 2.0 for m in matches])
                )
            self.fitted = False
            return self

        teams = sorted({m["home_team_id"] for m in matches} | {m["away_team_id"] for m in matches})
        team_idx = {t: i for i, t in enumerate(teams)}
        n_teams = len(teams)

        if reference_timestamp is None:
            reference_timestamp = max(m["timestamp"] for m in matches)

        home_i = np.array([team_idx[m["home_team_id"]] for m in matches], dtype=np.int32)
        away_i = np.array([team_idx[m["away_team_id"]] for m in matches], dtype=np.int32)
        hg = np.array([m["home_goals"] for m in matches], dtype=np.int32)
        ag = np.array([m["away_goals"] for m in matches], dtype=np.int32)
        days_ago = np.maximum(0.0, (reference_timestamp - np.array([m["timestamp"] for m in matches])) / 86400.0)
        weights = np.exp(-self.xi * days_ago)

        self.league_avg_goals = float(np.clip(np.average((hg + ag) / 2.0, weights=weights), 0.7, 2.3))

        # Ratio réel de buts en 1re mi-temps si disponible
        ht_ratios = []
        for m in matches:
            total = m["home_goals"] + m["away_goals"]
            h_ht = m.get("home_ht_goals")
            a_ht = m.get("away_ht_goals")
            if total > 0 and h_ht is not None and a_ht is not None:
                ht_ratios.append((h_ht + a_ht) / total)
        if len(ht_ratios) >= 20:
            self.ht_goal_share = float(np.clip(np.mean(ht_ratios), 0.35, 0.55))

        # Vecteur de paramètres : [attack (n), defense (n), home_adv (1), rho (1)]
        x0 = np.zeros(2 * n_teams + 2, dtype=np.float64)
        x0[2 * n_teams] = 0.25
        x0[2 * n_teams + 1] = -0.06

        def neg_log_likelihood(params: np.ndarray) -> float:
            atk = params[:n_teams]
            dfn = params[n_teams : 2 * n_teams]
            h_adv = params[2 * n_teams]
            rho = np.clip(params[2 * n_teams + 1], -0.25, 0.25)

            lam = np.exp(np.clip(atk[home_i] + dfn[away_i] + h_adv, -2.5, 2.2))
            mu = np.exp(np.clip(atk[away_i] + dfn[home_i], -2.5, 2.2))

            # Log-vraisemblance Poisson (terme log(k!) constant ignoré pour l'optimisation)
            ll = hg * np.log(lam + 1e-12) - lam + ag * np.log(mu + 1e-12) - mu

            # Correction Dixon-Coles vectorisée sur les 4 scores bas
            tau = np.ones_like(lam)
            m00 = (hg == 0) & (ag == 0)
            m01 = (hg == 0) & (ag == 1)
            m10 = (hg == 1) & (ag == 0)
            m11 = (hg == 1) & (ag == 1)
            tau[m00] = np.maximum(1e-6, 1.0 - lam[m00] * mu[m00] * rho)
            tau[m01] = np.maximum(1e-6, 1.0 + lam[m01] * rho)
            tau[m10] = np.maximum(1e-6, 1.0 + mu[m10] * rho)
            tau[m11] = np.maximum(1e-6, 1.0 - rho)
            ll += np.log(tau)

            # Contrainte douce : moyenne des attaques proche de 0 + régularisation L2 adaptée à la taille
            effective_reg = self.reg * max(1.0, len(matches) / 80.0)
            penalty = effective_reg * (np.sum(atk**2) + np.sum(dfn**2)) + 2.0 * (np.mean(atk) ** 2)
            return float(-np.sum(weights * ll) + penalty)

        bounds = [(-1.6, 1.6)] * (2 * n_teams) + [(-0.2, 0.8), (-0.22, 0.22)]
        res = minimize(
            neg_log_likelihood,
            x0,
            method="L-BFGS-B",
            bounds=bounds,
            options={"maxiter": 160, "ftol": 1e-6},
        )

        atk_opt = res.x[:n_teams]
        dfn_opt = res.x[n_teams : 2 * n_teams]
        # Centre les attaques pour une meilleure interprétabilité
        shift = float(np.mean(atk_opt))
        atk_opt = atk_opt - shift
        dfn_opt = dfn_opt + shift

        self.attack = {t: float(atk_opt[i]) for t, i in team_idx.items()}
        self.defense = {t: float(dfn_opt[i]) for t, i in team_idx.items()}
        self.home_adv = float(res.x[2 * n_teams])
        self.rho = float(np.clip(res.x[2 * n_teams + 1], -0.22, 0.22))
        self.fitted = True
        return self

    def expected_goals(self, home_id: int, away_id: int) -> Tuple[float, float]:
        """Retourne (lambda_home, lambda_away) — buts attendus pour ce match."""
        if not self.fitted:
            return (self.league_avg_goals * 1.12, self.league_avg_goals * 0.88)

        base_atk = 0.0
        base_def = float(np.mean(list(self.defense.values()))) if self.defense else 0.25
        atk_h = self.attack.get(home_id, base_atk)
        def_h = self.defense.get(home_id, base_def)
        atk_a = self.attack.get(away_id, base_atk)
        def_a = self.defense.get(away_id, base_def)

        lam = math.exp(max(-1.8, min(1.8, atk_h + def_a + self.home_adv)))
        mu = math.exp(max(-1.8, min(1.8, atk_a + def_h)))
        return (round(max(0.2, min(lam, 4.8)), 4), round(max(0.2, min(mu, 4.5)), 4))

    def score_matrix(self, lam: float, mu: float) -> np.ndarray:
        """Matrice normalisée P(home=i, away=j) pour i, j de 0 à max_goals-1."""
        k = np.arange(self.max_goals)
        p_h = poisson.pmf(k, lam)
        p_a = poisson.pmf(k, mu)
        mat = np.outer(p_h, p_a)

        for x in (0, 1):
            for y in (0, 1):
                mat[x, y] *= _tau(x, y, lam, mu, self.rho)

        mat = np.maximum(mat, 0.0)
        total = mat.sum()
        return mat / total if total > 0 else mat

    def derive_markets(self, lam: float, mu: float) -> dict:
        """Calcule tous les marchés de buts à partir de la matrice Dixon-Coles."""
        mat = self.score_matrix(lam, mu)
        n = mat.shape[0]
        idx_h, idx_a = np.indices((n, n))
        total_goals = idx_h + idx_a
        goal_diff = idx_h - idx_a

        p_home = float(mat[idx_h > idx_a].sum())
        p_draw = float(mat[idx_h == idx_a].sum())
        p_away = float(mat[idx_h < idx_a].sum())

        markets = {
            "1x2": {"H": p_home, "D": p_draw, "A": p_away},
            "double_chance": {
                "1X": p_home + p_draw,
                "X2": p_draw + p_away,
                "12": p_home + p_away,
            },
            "over_under": {
                "O0.5": float(mat[total_goals > 0].sum()),
                "U0.5": float(mat[total_goals == 0].sum()),
                "O1.5": float(mat[total_goals >= 2].sum()),
                "U1.5": float(mat[total_goals <= 1].sum()),
                "O2.5": float(mat[total_goals >= 3].sum()),
                "U2.5": float(mat[total_goals <= 2].sum()),
                "O3.5": float(mat[total_goals >= 4].sum()),
                "U3.5": float(mat[total_goals <= 3].sum()),
                "O4.5": float(mat[total_goals >= 5].sum()),
                "U4.5": float(mat[total_goals <= 4].sum()),
            },
            "btts": {
                "YES": float(mat[(idx_h >= 1) & (idx_a >= 1)].sum()),
                "NO": float(mat[(idx_h == 0) | (idx_a == 0)].sum()),
            },
            "handicap": {
                "H-1.5": float(mat[goal_diff >= 2].sum()),
                "H-0.5": float(mat[goal_diff >= 1].sum()),
                "H+0.5": float(mat[goal_diff >= 0].sum()),
                "H+1.5": float(mat[goal_diff >= -1].sum()),
                "H+2.5": float(mat[goal_diff >= -2].sum()),
                "A-1.5": float(mat[goal_diff <= -2].sum()),
                "A+1.5": float(mat[goal_diff <= 1].sum()),
                "A+2.5": float(mat[goal_diff <= 2].sum()),
            },
            "total_goals_band": {
                "0-1": float(mat[total_goals <= 1].sum()),
                "2-3": float(mat[(total_goals >= 2) & (total_goals <= 3)].sum()),
                "4+": float(mat[total_goals >= 4].sum()),
            },
        }

        # Top 5 des scores exacts classés du plus probable au moins probable
        flat = []
        for i in range(n):
            for j in range(n):
                flat.append((i, j, float(mat[i, j])))
        flat.sort(key=lambda item: item[2], reverse=True)
        scenarios = [{"home": h, "away": a, "prob": p} for h, a, p in flat[:5]]

        # Mi-temps / Fin de match (indépendance approximative MT + 2e MT pondérée)
        s = self.ht_goal_share
        m_ht = self.score_matrix(lam * s, mu * s)
        m_2h = self.score_matrix(lam * (1.0 - s), mu * (1.0 - s))
        ht_ft = {f"{a}/{b}": 0.0 for a in ("H", "D", "A") for b in ("H", "D", "A")}
        for h1 in range(min(5, n)):
            for a1 in range(min(5, n)):
                p1 = float(m_ht[h1, a1])
                if p1 < 1e-4:
                    continue
                res_ht = "H" if h1 > a1 else ("D" if h1 == a1 else "A")
                for h2 in range(min(5, n)):
                    for a2 in range(min(5, n)):
                        p2 = float(m_2h[h2, a2])
                        fh, fa = h1 + h2, a1 + a2
                        res_ft = "H" if fh > fa else ("D" if fh == fa else "A")
                        ht_ft[f"{res_ht}/{res_ft}"] += p1 * p2
        ht_sum = sum(ht_ft.values())
        if ht_sum > 0:
            ht_ft = {k: v / ht_sum for k, v in ht_ft.items()}

        return {
            "markets": markets,
            "ht_ft": ht_ft,
            "scenarios": scenarios,
            "expected_home": lam,
            "expected_away": mu,
        }


def derive_count_markets(expected_total: float, lines: List[float], prefix: str) -> dict:
    """Calcule des marchés Over/Under Poisson pour corners ou cartons si historique dispo."""
    out = {}
    lam = max(0.5, expected_total)
    for line in lines:
        k_floor = int(math.floor(line))
        p_under = float(poisson.cdf(k_floor, lam))
        p_over = max(0.0, 1.0 - p_under)
        out[f"{prefix}_O{line}"] = p_over
        out[f"{prefix}_U{line}"] = p_under
    return out
