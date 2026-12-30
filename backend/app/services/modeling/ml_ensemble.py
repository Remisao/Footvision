"""Ensemble ML (LightGBM + Dixon-Coles + Elo), calibration (Platt/Isotonique) et backtest walk-forward."""

from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import joblib
import lightgbm as lgb
import numpy as np
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, log_loss

from app.services.modeling.dixon_coles import DixonColesModel
from app.services.modeling.features import HistoricalFeatureBuilder

MODEL_VERSION = "dc-elo-lgbm-v1"
FEATURE_KEYS = [
    "elo_diff",
    "elo_prob_h",
    "elo_prob_d",
    "elo_prob_a",
    "h_form5",
    "a_form5",
    "h_form10",
    "a_form10",
    "h_gf_avg",
    "h_ga_avg",
    "a_gf_avg",
    "a_ga_avg",
    "h_venue_gf",
    "h_venue_ga",
    "a_venue_gf",
    "a_venue_ga",
    "h_rest_days",
    "a_rest_days",
    "h_congestion",
    "a_congestion",
    "h_xg_proxy_diff",
    "a_xg_proxy_diff",
    "h2h_home_rate",
    "weather_precip",
    "odds_move_h",
    "odds_move_a",
]


def _clamp_prob(p: np.ndarray | float) -> np.ndarray | float:
    return np.clip(p, 0.015, 0.985)


def compute_calibration_buckets(probs: np.ndarray, outcomes: np.ndarray) -> List[dict]:
    """Compare la probabilité annoncée au taux de réussite réel par tranche."""
    edges = [(0.0, 0.50, "< 50 %"), (0.50, 0.60, "50-60 %"), (0.60, 0.70, "60-70 %"),
             (0.70, 0.80, "70-80 %"), (0.80, 0.90, "80-90 %"), (0.90, 1.01, "90-100 %")]
    buckets = []
    for lo, hi, label in edges:
        mask = (probs >= lo) & (probs < hi)
        count = int(mask.sum())
        if count == 0:
            continue
        buckets.append({
            "bucket": label,
            "count": count,
            "predicted_avg": round(float(probs[mask].mean()), 4),
            "actual_hit_rate": round(float(outcomes[mask].mean()), 4),
        })
    return buckets


class ProbabilityCalibrator:
    """Calibration Platt (régression logistique) ou isotonique."""

    def __init__(self, method: str = "platt"):
        self.method = method
        self.model = None

    def fit(self, raw_probs: np.ndarray, y_true: np.ndarray) -> "ProbabilityCalibrator":
        raw_probs = np.clip(raw_probs, 1e-4, 1.0 - 1e-4)
        if len(raw_probs) < 35 or len(np.unique(y_true)) < 2:
            self.model = None
            return self
        if self.method == "isotonic" and len(raw_probs) >= 80:
            iso = IsotonicRegression(y_min=0.02, y_max=0.98, out_of_bounds="clip")
            iso.fit(raw_probs, y_true)
            self.model = iso
        else:
            # Platt scaling sur logit(p) avec garde-fou anti-surconfiance :
            # on refuse une pente > 1.0 qui pousserait artificiellement 90 % vers 97 %.
            logits = np.log(raw_probs / (1.0 - raw_probs)).reshape(-1, 1)
            lr = LogisticRegression(alpha=1.0)
            lr.fit(logits, y_true)
            coef = float(lr.coef_[0, 0])
            if coef > 1.0:
                self.model = None
                self.method = "identity_safe"
            else:
                self.model = lr
                self.method = "platt"
        return self

    def transform(self, p: float) -> float:
        p_c = float(np.clip(p, 1e-4, 1.0 - 1e-4))
        if self.model is None:
            return round(float(np.clip(p_c, 0.02, 0.94)), 4)
        if isinstance(self.model, IsotonicRegression):
            val = float(self.model.predict([p_c])[0])
        else:
            logit = np.array([[np.log(p_c / (1.0 - p_c))]])
            val = float(self.model.predict_proba(logit)[0, 1])
        return round(float(np.clip(val, 0.02, 0.94)), 4)


def _new_lgbm_binary() -> lgb.LGBMClassifier:
    return lgb.LGBMClassifier(
        objective="binary",
        n_estimators=120,
        learning_rate=0.04,
        num_leaves=15,
        min_child_samples=20,
        subsample=0.85,
        colsample_bytree=0.85,
        reg_alpha=0.5,
        reg_lambda=1.0,
        random_state=42,
        verbose=-1,
        n_jobs=1,
    )


def _build_feature_row(feat_numeric: dict, dc_markets: dict, lam: float, mu: float) -> List[float]:
    base = [float(feat_numeric.get(k, 0.0)) for k in FEATURE_KEYS]
    m = dc_markets["markets"]
    extra = [
        lam,
        mu,
        m["1x2"]["H"],
        m["1x2"]["D"],
        m["1x2"]["A"],
        m["over_under"]["O1.5"],
        m["over_under"]["O2.5"],
        m["over_under"]["U3.5"],
        m["btts"]["YES"],
    ]
    return base + extra


class EnsembleTrainer:
    """Entraîne Dixon-Coles + Elo + LightGBM avec validation chronologique (walk-forward)."""

    def __init__(self, artifacts_dir: Path, calibration_method: str = "platt"):
        self.artifacts_dir = artifacts_dir
        self.calibration_method = calibration_method

    def train_and_backtest(self, finished_matches: List[dict]) -> dict:
        """Exécute un backtest chronologique honnête puis entraîne le modèle final."""
        sorted_matches = sorted(finished_matches, key=lambda m: m["timestamp"])
        if len(sorted_matches) < 80:
            raise ValueError("Il faut au moins 80 matchs terminés pour entraîner et backtester le modèle.")

        # 1. Construction séquentielle des features (zéro fuite temporelle)
        builder = HistoricalFeatureBuilder()
        league_buffers: Dict[int, List[dict]] = {}
        league_dc: Dict[int, DixonColesModel] = {}

        rows_X: List[List[float]] = []
        rows_dc_1x2: List[List[float]] = []
        rows_dc_o25: List[float] = []
        rows_dc_o15: List[float] = []
        rows_dc_u35: List[float] = []
        rows_dc_btts: List[float] = []

        y_1x2: List[int] = []  # 0=H, 1=D, 2=A
        y_o25: List[int] = []
        y_o15: List[int] = []
        y_u35: List[int] = []
        y_btts: List[int] = []

        for idx, m in enumerate(sorted_matches):
            cid = m["competition_id"]
            buf = league_buffers.setdefault(cid, [])

            # Ré-ajuste Dixon-Coles régulièrement sur le passé uniquement (pas sur le match courant)
            if len(buf) >= 25 and (cid not in league_dc or len(buf) % 120 == 0):
                dc_model = DixonColesModel()
                dc_model.fit(buf[-400:], reference_timestamp=m["timestamp"])
                league_dc[cid] = dc_model

            feat = builder.extract_match_features(m)
            dc_model = league_dc.get(cid)
            if dc_model is not None and dc_model.fitted:
                lam, mu = dc_model.expected_goals(m["home_team_id"], m["away_team_id"])
                dc_out = dc_model.derive_markets(lam, mu)
            else:
                tmp_dc = DixonColesModel()
                lam, mu = 1.48, 1.15
                dc_out = tmp_dc.derive_markets(lam, mu)

            # On ignore le tout début de l'historique (période de chauffe des ratings)
            if idx >= max(35, int(len(sorted_matches) * 0.12)):
                rows_X.append(_build_feature_row(feat["numeric"], dc_out, lam, mu))
                p1x2 = dc_out["markets"]["1x2"]
                rows_dc_1x2.append([p1x2["H"], p1x2["D"], p1x2["A"]])
                rows_dc_o25.append(dc_out["markets"]["over_under"]["O2.5"])
                rows_dc_o15.append(dc_out["markets"]["over_under"]["O1.5"])
                rows_dc_u35.append(dc_out["markets"]["over_under"]["U3.5"])
                rows_dc_btts.append(dc_out["markets"]["btts"]["YES"])

                hg, ag = m["home_goals"], m["away_goals"]
                y_1x2.append(0 if hg > ag else (1 if hg == ag else 2))
                y_o25.append(1 if (hg + ag) >= 3 else 0)
                y_o15.append(1 if (hg + ag) >= 2 else 0)
                y_u35.append(1 if (hg + ag) <= 3 else 0)
                y_btts.append(1 if (hg >= 1 and ag >= 1) else 0)

            # Mise à jour APRÈS extraction des features
            builder.update_with_result(m)
            buf.append(m)

        X = np.array(rows_X, dtype=np.float32)
        y_1x2_arr = np.array(y_1x2, dtype=np.int32)
        y_o25_arr = np.array(y_o25, dtype=np.int32)
        y_o15_arr = np.array(y_o15, dtype=np.int32)
        y_u35_arr = np.array(y_u35, dtype=np.int32)
        y_btts_arr = np.array(y_btts, dtype=np.int32)

        dc_1x2_arr = np.array(rows_dc_1x2, dtype=np.float64)
        dc_o25_arr = np.array(rows_dc_o25, dtype=np.float64)
        dc_o15_arr = np.array(rows_dc_o15, dtype=np.float64)
        dc_u35_arr = np.array(rows_dc_u35, dtype=np.float64)
        dc_btts_arr = np.array(rows_dc_btts, dtype=np.float64)

        # 2. Séparation chronologique stricte : 70 % train / 30 % test (backtest)
        split = int(len(X) * 0.70)
        X_train, X_test = X[:split], X[split:]

        # Modèle multiclasse 1/N/2
        lgb_1x2 = lgb.LGBMClassifier(
            objective="multiclass",
            num_class=3,
            n_estimators=120,
            learning_rate=0.04,
            num_leaves=15,
            min_child_samples=20,
            subsample=0.85,
            colsample_bytree=0.85,
            reg_alpha=0.5,
            reg_lambda=1.0,
            random_state=42,
            verbose=-1,
            n_jobs=1,
        )
        lgb_1x2.fit(X_train, y_1x2_arr[:split])
        raw_ml_1x2 = lgb_1x2.predict_proba(X_test)
        # Mélange prudent : 65 % Dixon-Coles (très stable) + 35 % LightGBM
        blend_1x2 = 0.65 * dc_1x2_arr[split:] + 0.35 * raw_ml_1x2
        blend_1x2 = blend_1x2 / blend_1x2.sum(axis=1, keepdims=True)

        # Modèles binaires sur les marchés majeurs
        binary_specs = [
            ("O2.5", y_o25_arr, dc_o25_arr),
            ("O1.5", y_o15_arr, dc_o15_arr),
            ("U3.5", y_u35_arr, dc_u35_arr),
            ("BTTS", y_btts_arr, dc_btts_arr),
        ]
        lgb_binaries: Dict[str, lgb.LGBMClassifier] = {}
        calibrators: Dict[str, ProbabilityCalibrator] = {}

        # Pour calibrer sans fuite, on utilise la 1re moitié du test pour calibrer, la 2e pour évaluer
        cal_split = max(35, len(X_test) // 2)
        all_bucket_probs = []
        all_bucket_y = []
        metrics_by_market = {}

        for name, y_arr, dc_arr in binary_specs:
            clf = _new_lgbm_binary()
            clf.fit(X_train, y_arr[:split])
            lgb_binaries[name] = clf

            p_ml = clf.predict_proba(X_test)[:, 1]
            p_blend = _clamp_prob(0.65 * dc_arr[split:] + 0.35 * p_ml)

            cal = ProbabilityCalibrator(method=self.calibration_method)
            cal.fit(p_blend[:cal_split], y_arr[split : split + cal_split])
            calibrators[name] = cal

            eval_raw = p_blend[cal_split:]
            eval_y = y_arr[split + cal_split :]
            eval_cal = np.array([cal.transform(float(p)) for p in eval_raw])

            metrics_by_market[name] = {
                "brier_raw": round(float(brier_score_loss(eval_y, eval_raw)), 4),
                "brier_calibrated": round(float(brier_score_loss(eval_y, eval_cal)), 4),
                "log_loss": round(float(log_loss(eval_y, np.clip(eval_cal, 1e-4, 1 - 1e-4))), 4),
                "hit_rate_at_80": (
                    round(float(eval_y[eval_cal >= 0.80].mean()), 4)
                    if (eval_cal >= 0.80).any()
                    else None
                ),
                "count_at_80": int((eval_cal >= 0.80).sum()),
            }
            all_bucket_probs.extend(eval_cal.tolist())
            all_bucket_y.extend(eval_y.tolist())

        # Ajoute la calibration du marché 1/N/2 (chaque issue traitée en binaire one-vs-rest)
        y_eval_1x2 = y_1x2_arr[split:]
        brier_1x2_classes = []
        for cls_i in range(3):
            y_bin = (y_eval_1x2 == cls_i).astype(int)
            brier_1x2_classes.append(brier_score_loss(y_bin, blend_1x2[:, cls_i]))
            all_bucket_probs.extend(blend_1x2[cal_split:, cls_i].tolist())
            all_bucket_y.extend(y_bin[cal_split:].tolist())

        brier_1x2_val = round(float(np.mean(brier_1x2_classes)), 4)
        ll_1x2_val = round(float(log_loss(y_eval_1x2, np.clip(blend_1x2, 1e-4, 1 - 1e-4), labels=[0, 1, 2])), 4)

        # Calibration globale (utilisée aussi pour Double Chance / Handicap dans l'inférence)
        global_cal = ProbabilityCalibrator(method=self.calibration_method)
        dc_probs_cal = blend_1x2[:cal_split].ravel()
        dc_y_cal = np.eye(3)[y_eval_1x2[:cal_split]].ravel()
        global_cal.fit(dc_probs_cal, dc_y_cal)
        calibrators["global"] = global_cal

        calibration_buckets = compute_calibration_buckets(
            np.array(all_bucket_probs), np.array(all_bucket_y)
        )

        # 3. Ré-entraînement final sur 100 % de l'historique pour les prédictions futures
        final_dc_by_league: Dict[int, DixonColesModel] = {}
        last_ts = max(m["timestamp"] for m in sorted_matches)
        for cid, buf in league_buffers.items():
            dc_final = DixonColesModel()
            dc_final.fit(buf[-500:], reference_timestamp=last_ts)
            final_dc_by_league[cid] = dc_final

        lgb_1x2.fit(X, y_1x2_arr)
        for name, y_arr, _dc_arr in binary_specs:
            lgb_binaries[name].fit(X, y_arr)

        bundle = {
            "version": MODEL_VERSION,
            "trained_at": datetime.now(timezone.utc).isoformat(),
            "calibration_method": self.calibration_method,
            "dc_by_league": final_dc_by_league,
            "lgb_1x2": lgb_1x2,
            "lgb_binaries": lgb_binaries,
            "calibrators": calibrators,
            "elo_ratings": builder.elo.ratings,
        }
        artifact_file = self.artifacts_dir / "ensemble_model.joblib"
        joblib.dump(bundle, artifact_file)

        return {
            "version": MODEL_VERSION,
            "model_type": "Dixon-Coles + Elo + LightGBM Ensemble",
            "calibration_method": self.calibration_method,
            "train_matches_count": int(split),
            "test_matches_count": int(len(X_test)),
            "brier_score_1x2": brier_1x2_val,
            "log_loss_1x2": ll_1x2_val,
            "brier_score_over25": metrics_by_market["O2.5"]["brier_calibrated"],
            "log_loss_over25": metrics_by_market["O2.5"]["log_loss"],
            "brier_score_btts": metrics_by_market["BTTS"]["brier_calibrated"],
            "calibration_buckets": calibration_buckets,
            "metrics_by_market": metrics_by_market,
            "artifact_path": str(artifact_file),
            "elo_ratings": builder.elo.ratings,
        }
