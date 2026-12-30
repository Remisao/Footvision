"""Moteur de prédiction unifié combinant Dixon-Coles, Elo, LightGBM et calibration."""

import io
import time
import zlib
from collections import defaultdict
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

import joblib
import numpy as np
from sqlalchemy import asc, desc, select
from sqlalchemy.orm import Session, joinedload

from app.config import get_settings
from app.models.db_models import Match, ModelArtifact, ModelRun, OddsSnapshot, Team
from app.services.explanations import build_deterministic_explanations
from app.services.modeling.dixon_coles import DixonColesModel, derive_count_markets
from app.services.modeling.features import HistoricalFeatureBuilder, serialize_match_for_model
from app.services.modeling.ml_ensemble import (
    MODEL_VERSION,
    EnsembleTrainer,
    _build_feature_row,
)

# Libellés bilingues propres pour chaque marché/sélection
def _market_labels(market: str, sel: str, home_short: str, away_short: str) -> Tuple[str, str]:
    if market == "1x2":
        mapping = {
            "H": (f"Victoire {home_short}", f"{home_short} win"),
            "D": ("Match nul", "Draw"),
            "A": (f"Victoire {away_short}", f"{away_short} win"),
        }
        return mapping.get(sel, (sel, sel))
    if market == "double_chance":
        mapping = {
            "1X": (f"Double chance {home_short} ou Nul (1X)", f"Double chance {home_short} or Draw (1X)"),
            "X2": (f"Double chance Nul ou {away_short} (X2)", f"Double chance Draw or {away_short} (X2)"),
            "12": (f"{home_short} ou {away_short} (12)", f"{home_short} or {away_short} (12)"),
        }
        return mapping.get(sel, (sel, sel))
    if market == "over_under":
        is_over = sel.startswith("O")
        line = sel[1:]
        line_fr = line.replace(".", ",")
        return (
            f"{'Plus' if is_over else 'Moins'} de {line_fr} buts",
            f"{'Over' if is_over else 'Under'} {line} goals",
        )
    if market == "btts":
        return (
            ("Les deux équipes marquent : Oui", "Both teams to score: Yes")
            if sel == "YES"
            else ("Les deux équipes marquent : Non", "Both teams to score: No")
        )
    if market == "handicap":
        side = home_short if sel.startswith("H") else away_short
        line = sel[1:]
        line_fr = line.replace(".", ",")
        return (f"Handicap {side} ({line_fr})", f"Handicap {side} ({line})")
    if market == "total_goals_band":
        return (f"Nombre de buts : {sel}", f"Total goals: {sel}")
    if market == "ht_ft":
        map_code_fr = {"H": home_short, "D": "Nul", "A": away_short}
        map_code_en = {"H": home_short, "D": "Draw", "A": away_short}
        a, b = sel.split("/")
        return (f"MT/FM : {map_code_fr[a]} / {map_code_fr[b]}", f"HT/FT: {map_code_en[a]} / {map_code_en[b]}")
    if market == "corners":
        is_over = "_O" in sel
        line = sel.split("_O" if is_over else "_U")[1]
        line_fr = line.replace(".", ",")
        return (
            f"{'Plus' if is_over else 'Moins'} de {line_fr} corners",
            f"{'Over' if is_over else 'Under'} {line} corners",
        )
    if market == "cards":
        is_over = "_O" in sel
        line = sel.split("_O" if is_over else "_U")[1]
        line_fr = line.replace(".", ",")
        return (
            f"{'Plus' if is_over else 'Moins'} de {line_fr} cartons",
            f"{'Over' if is_over else 'Under'} {line} cards",
        )
    return (sel, sel)


def _confidence_tier(prob: float, threshold: float = 0.0) -> str:
    """Indicateur visuel honnête du niveau de probabilité (sans blocage rigide)."""
    if prob >= 0.80:
        return "high"
    if prob >= 0.65:
        return "moderate"
    return "low"


def _fair_estimated_odd(prob: float) -> float:
    """Estime une cote indicative avec marge bookmaker typique de 6 %."""
    implied = min(0.96, max(0.03, prob * 1.06))
    return round(max(1.04, 1.0 / implied), 2)


def _compute_odds_map_and_move(
    snapshots: List[OddsSnapshot],
    preferred_bookmaker: str = "betclic_fr",
) -> Tuple[Dict[Tuple[str, str], float], Dict[Tuple[str, str], str], Optional[float], Optional[float]]:
    """Extrait les dernières cotes (priorité Betclic FR) et la variation depuis l'ouverture."""
    pref = preferred_bookmaker.strip().lower()
    grouped: Dict[Tuple[str, str], List[OddsSnapshot]] = defaultdict(list)
    for snap in snapshots:
        grouped[(snap.market, snap.selection)].append(snap)

    def _pick_priority(snaps: List[OddsSnapshot]) -> List[OddsSnapshot]:
        pref_snaps = [s for s in snaps if (s.bookmaker or "").lower() == pref]
        if pref_snaps:
            return sorted(pref_snaps, key=lambda s: s.captured_at)
        eu_snaps = [s for s in snaps if (s.bookmaker or "").lower() == "odds_api_eu_avg"]
        if eu_snaps:
            return sorted(eu_snaps, key=lambda s: s.captured_at)
        return sorted(snaps, key=lambda s: s.captured_at)

    latest: Dict[Tuple[str, str], float] = {}
    sources: Dict[Tuple[str, str], str] = {}
    for key, snaps in grouped.items():
        chosen = _pick_priority(snaps)
        latest[key] = float(chosen[-1].odds_value)
        sources[key] = (chosen[-1].bookmaker or "market_avg").lower()

    # Double chance dérivée des cotes 1/N/2 réelles (formule bookmaker prudente) si non fournie directement
    for dc_sel, (s1, s2) in (("1X", ("H", "D")), ("X2", ("D", "A")), ("12", ("H", "A"))):
        dc_key = ("double_chance", dc_sel)
        if dc_key in latest:
            continue
        k1, k2 = ("1x2", s1), ("1x2", s2)
        if k1 in latest and k2 in latest and sources.get(k1) == sources.get(k2):
            o1, o2 = latest[k1], latest[k2]
            if o1 > 1.0 and o2 > 1.0:
                latest[dc_key] = round(max(1.01, 1.0 / (1.0 / o1 + 1.0 / o2)), 2)
                sources[dc_key] = f"{sources[k1]}_derived"

    def _calc_move(key: Tuple[str, str]) -> Optional[float]:
        snaps = grouped.get(key, [])
        if len(snaps) < 2:
            return None
        pref_snaps = [s for s in snaps if (s.bookmaker or "").lower() == pref]
        if len(pref_snaps) >= 2:
            ordered = sorted(pref_snaps, key=lambda s: s.captured_at)
            return round(ordered[-1].odds_value - ordered[0].odds_value, 3)
        # Ne compare que deux instantanés provenant du même bookmaker
        last_bm = (sorted(snaps, key=lambda s: s.captured_at)[-1].bookmaker or "").lower()
        same_bm = sorted([s for s in snaps if (s.bookmaker or "").lower() == last_bm], key=lambda s: s.captured_at)
        if len(same_bm) >= 2:
            return round(same_bm[-1].odds_value - same_bm[0].odds_value, 3)
        return None

    return latest, sources, _calc_move(("1x2", "H")), _calc_move(("1x2", "A"))


def _build_option(
    market: str,
    sel: str,
    raw_p: float,
    cal_p: float,
    home_short: str,
    away_short: str,
    odds_map: Dict[Tuple[str, str], float],
    threshold: float,
    odds_source_map: Optional[Dict[Tuple[str, str], str]] = None,
) -> dict:
    label_fr, label_en = _market_labels(market, sel, home_short, away_short)
    raw_p = round(float(np.clip(raw_p, 0.01, 0.99)), 4)
    cal_p = round(float(np.clip(cal_p, 0.01, 0.99)), 4)

    live_odd = odds_map.get((market, sel))
    odd_source = odds_source_map.get((market, sel)) if odds_source_map else None
    if live_odd is not None:
        odd_val = round(live_odd, 2)
        is_est = bool(odd_source and odd_source.endswith("_derived"))
        bookmaker = odd_source or "market_avg"
    else:
        odd_val = _fair_estimated_odd(cal_p)
        is_est = True
        bookmaker = "estimated"

    return {
        "market": market,
        "selection": sel,
        "label_fr": label_fr,
        "label_en": label_en,
        "raw_probability": raw_p,
        "calibrated_probability": cal_p,
        "odds": odd_val,
        "odds_is_estimated": is_est,
        "odds_bookmaker": bookmaker,
        "confidence_tier": _confidence_tier(cal_p, threshold),
        "is_recommended": cal_p >= threshold if threshold > 0 else cal_p >= 0.65,
    }


class PredictionService:
    """Charge le modèle entraîné (disque ou base Neon) sans ré-entraîner sur Render Free."""

    BUILDER_CACHE_TTL_SEC = 300.0

    def __init__(self):
        self.settings = get_settings()
        self.bundle: Optional[dict] = None
        self.bundle_run_id: Optional[int] = None
        self.builder: Optional[HistoricalFeatureBuilder] = None
        self._builder_loaded_at: float = 0.0
        self._load_bundle_if_present()

    def _load_bundle_if_present(self) -> None:
        artifact = self.settings.artifacts_path / "ensemble_model.joblib"
        if artifact.exists():
            self.bundle = joblib.load(artifact)

    def _try_load_bundle_from_db(self, db: Session) -> bool:
        """Charge le dernier binaire compressé sauvegardé par GitHub Actions dans Neon."""
        row = db.scalar(select(ModelArtifact).order_by(desc(ModelArtifact.created_at)).limit(1))
        if row is None:
            return False
        if self.bundle is not None and self.bundle_run_id == row.model_run_id:
            return True
        raw_bytes = zlib.decompress(row.compressed_joblib)
        self.bundle = joblib.load(io.BytesIO(raw_bytes))
        self.bundle_run_id = row.model_run_id
        # Met aussi une copie locale en cache pour accélérer les démarrages suivants
        try:
            artifact_path = self.settings.artifacts_path / "ensemble_model.joblib"
            artifact_path.write_bytes(raw_bytes)
        except OSError:
            pass
        return True

    def ensure_model_and_state(self, db: Session) -> dict:
        """Charge le bundle (Neon > disque > entraînement) et met en cache l'état Elo/forme."""
        # Vérifie périodiquement si un modèle plus récent a été poussé par GitHub Actions
        now_mono = time.monotonic()
        if self.bundle is None or (now_mono - self._builder_loaded_at) > self.BUILDER_CACHE_TTL_SEC:
            loaded_from_db = self._try_load_bundle_from_db(db)
            if not loaded_from_db and self.bundle is None:
                self._load_bundle_if_present()
            if self.bundle is None:
                self.retrain_from_db(db)

        if self.builder is None or (now_mono - self._builder_loaded_at) > self.BUILDER_CACHE_TTL_SEC:
            finished = db.scalars(
                select(Match)
                .where(Match.status == "FINISHED", Match.home_goals.is_not(None), Match.away_goals.is_not(None))
                .order_by(asc(Match.kickoff_at))
            ).all()
            builder = HistoricalFeatureBuilder()
            for m in finished:
                builder.update_with_result(serialize_match_for_model(m))
            self.builder = builder
            self._builder_loaded_at = now_mono

        return self.bundle

    def invalidate_state(self) -> None:
        """Force le rechargement après un nouvel entraînement ou une synchro."""
        self.bundle = None
        self.bundle_run_id = None
        self.builder = None
        self._builder_loaded_at = 0.0
        self._load_bundle_if_present()

    def retrain_from_db(self, db: Session, calibration_method: str = "platt") -> ModelRun:
        """Entraîne et backteste l'ensemble sur l'historique présent en base."""
        finished_rows = db.scalars(
            select(Match)
            .options(joinedload(Match.odds_snapshots))
            .where(Match.status == "FINISHED", Match.home_goals.is_not(None), Match.away_goals.is_not(None))
            .order_by(asc(Match.kickoff_at))
        ).unique().all()

        serialized = []
        for m in finished_rows:
            _omap, _smap, mh, ma = _compute_odds_map_and_move(m.odds_snapshots)
            serialized.append(serialize_match_for_model(m, odds_move=(mh, ma)))

        trainer = EnsembleTrainer(
            artifacts_dir=self.settings.artifacts_path,
            calibration_method=calibration_method,
        )
        report = trainer.train_and_backtest(serialized)

        # Met à jour le rating Elo stocké sur chaque équipe en un seul chargement
        teams_map = {t.id: t for t in db.scalars(select(Team)).all()}
        for team_id, rating in report["elo_ratings"].items():
            team = teams_map.get(team_id)
            if team is not None:
                team.elo_rating = round(float(rating), 1)

        # Désactive les anciens runs et enregistre le nouveau
        old_runs = db.scalars(select(ModelRun).where(ModelRun.is_active.is_(True))).all()
        for old in old_runs:
            old.is_active = False

        run = ModelRun(
            version=report["version"],
            model_type=report["model_type"],
            calibration_method=report["calibration_method"],
            train_matches_count=report["train_matches_count"],
            test_matches_count=report["test_matches_count"],
            brier_score_1x2=report["brier_score_1x2"],
            log_loss_1x2=report["log_loss_1x2"],
            brier_score_over25=report["brier_score_over25"],
            log_loss_over25=report["log_loss_over25"],
            brier_score_btts=report["brier_score_btts"],
            calibration_buckets=report["calibration_buckets"],
            metrics_by_market=report["metrics_by_market"],
            is_active=True,
            notes="Backtest chronologique strict (70% entraînement / 30% validation hors échantillon).",
        )
        db.add(run)
        db.flush()

        # Stocke le bundle compressé dans PostgreSQL/Neon pour éviter tout ré-entraînement sur Render Free
        artifact_file = self.settings.artifacts_path / "ensemble_model.joblib"
        if artifact_file.exists():
            compressed = zlib.compress(artifact_file.read_bytes(), level=6)
            db.add(ModelArtifact(model_run_id=run.id, version=run.version, compressed_joblib=compressed))

        db.commit()
        db.refresh(run)

        self.invalidate_state()
        return run

    def analyze_match(
        self,
        db: Session,
        match: Match,
        is_home_for_search: Optional[bool] = None,
        builder_override: Optional[HistoricalFeatureBuilder] = None,
    ) -> dict:
        """Produit l'analyse complète d'un match à partir des modèles calibrés."""
        bundle = self.ensure_model_and_state(db)
        builder = builder_override or self.builder
        comp = match.competition
        home = match.home_team
        away = match.away_team
        threshold = self.settings.confidence_threshold

        odds_map, odds_source_map, move_h, move_a = _compute_odds_map_and_move(
            match.odds_snapshots,
            preferred_bookmaker=self.settings.odds_preferred_bookmaker,
        )
        serialized = serialize_match_for_model(match, odds_move=(move_h, move_a))
        feat = builder.extract_match_features(serialized)

        # Modèle Dixon-Coles spécifique au championnat (ou modèle par défaut prudent)
        dc_model: DixonColesModel = bundle["dc_by_league"].get(comp.id) or DixonColesModel()
        lam, mu = dc_model.expected_goals(home.id, away.id)
        dc_out = dc_model.derive_markets(lam, mu)
        dc_m = dc_out["markets"]

        # Prédictions LightGBM mélangées prudemment avec Dixon-Coles (65 % / 35 %)
        X_row = np.array([_build_feature_row(feat["numeric"], dc_out, lam, mu)], dtype=np.float32)
        ml_1x2 = bundle["lgb_1x2"].predict_proba(X_row)[0]
        p_h_raw = 0.65 * dc_m["1x2"]["H"] + 0.35 * float(ml_1x2[0])
        p_d_raw = 0.65 * dc_m["1x2"]["D"] + 0.35 * float(ml_1x2[1])
        p_a_raw = 0.65 * dc_m["1x2"]["A"] + 0.35 * float(ml_1x2[2])
        s1x2 = p_h_raw + p_d_raw + p_a_raw
        p_h_raw, p_d_raw, p_a_raw = p_h_raw / s1x2, p_d_raw / s1x2, p_a_raw / s1x2

        cals = bundle["calibrators"]
        lgb_bins = bundle["lgb_binaries"]

        # Calibre les marchés binaires majeurs
        def _blend_bin(name: str, dc_val: float) -> Tuple[float, float]:
            clf = lgb_bins.get(name)
            if clf is None:
                return dc_val, cals["global"].transform(dc_val)
            p_ml = float(clf.predict_proba(X_row)[0, 1])
            raw_b = 0.65 * dc_val + 0.35 * p_ml
            cal_b = cals[name].transform(raw_b) if name in cals else cals["global"].transform(raw_b)
            return raw_b, cal_b

        o25_raw, o25_cal = _blend_bin("O2.5", dc_m["over_under"]["O2.5"])
        o15_raw, o15_cal = _blend_bin("O1.5", dc_m["over_under"]["O1.5"])
        u35_raw, u35_cal = _blend_bin("U3.5", dc_m["over_under"]["U3.5"])
        btts_raw, btts_cal = _blend_bin("BTTS", dc_m["btts"]["YES"])

        g_cal = cals["global"]

        def _opt(market: str, sel: str, raw_p: float, cal_p: float) -> dict:
            return _build_option(
                market, sel, raw_p, cal_p, home.short_name, away.short_name, odds_map, threshold, odds_source_map
            )

        # Construction des groupes de marchés
        one_x_two = [
            _opt("1x2", "H", p_h_raw, g_cal.transform(p_h_raw)),
            _opt("1x2", "D", p_d_raw, g_cal.transform(p_d_raw)),
            _opt("1x2", "A", p_a_raw, g_cal.transform(p_a_raw)),
        ]
        # Renormalise légèrement les 3 probas calibrées 1/N/2 pour garder une somme = 100 %
        sum_1x2_cal = sum(o["calibrated_probability"] for o in one_x_two)
        if sum_1x2_cal > 0:
            for o in one_x_two:
                o["calibrated_probability"] = round(o["calibrated_probability"] / sum_1x2_cal, 4)
                o["confidence_tier"] = _confidence_tier(o["calibrated_probability"], threshold)
                o["is_recommended"] = o["calibrated_probability"] >= threshold if threshold > 0 else o["calibrated_probability"] >= 0.65

        p_hc, p_dc, p_ac = [o["calibrated_probability"] for o in one_x_two]
        double_chance = [
            _opt("double_chance", "1X", p_h_raw + p_d_raw, p_hc + p_dc),
            _opt("double_chance", "X2", p_d_raw + p_a_raw, p_dc + p_ac),
            _opt("double_chance", "12", p_h_raw + p_a_raw, p_hc + p_ac),
        ]

        over_under = [
            _opt("over_under", "O0.5", dc_m["over_under"]["O0.5"], g_cal.transform(dc_m["over_under"]["O0.5"])),
            _opt("over_under", "U0.5", dc_m["over_under"]["U0.5"], g_cal.transform(dc_m["over_under"]["U0.5"])),
            _opt("over_under", "O1.5", o15_raw, o15_cal),
            _opt("over_under", "U1.5", 1.0 - o15_raw, 1.0 - o15_cal),
            _opt("over_under", "O2.5", o25_raw, o25_cal),
            _opt("over_under", "U2.5", 1.0 - o25_raw, 1.0 - o25_cal),
            _opt("over_under", "O3.5", 1.0 - u35_raw, 1.0 - u35_cal),
            _opt("over_under", "U3.5", u35_raw, u35_cal),
            _opt("over_under", "O4.5", dc_m["over_under"]["O4.5"], g_cal.transform(dc_m["over_under"]["O4.5"])),
            _opt("over_under", "U4.5", dc_m["over_under"]["U4.5"], g_cal.transform(dc_m["over_under"]["U4.5"])),
        ]

        btts = [
            _opt("btts", "YES", btts_raw, btts_cal),
            _opt("btts", "NO", 1.0 - btts_raw, 1.0 - btts_cal),
        ]

        handicap = [
            _opt("handicap", sel, prob, g_cal.transform(prob))
            for sel, prob in dc_m["handicap"].items()
        ]

        total_goals_band = [
            _opt("total_goals_band", sel, prob, g_cal.transform(prob))
            for sel, prob in dc_m["total_goals_band"].items()
        ]

        # HT/FT : top 6 des combinaisons les plus probables
        ht_ft_sorted = sorted(dc_out["ht_ft"].items(), key=lambda x: x[1], reverse=True)[:6]
        ht_ft = [
            _opt("ht_ft", sel, prob, g_cal.transform(prob))
            for sel, prob in ht_ft_sorted
        ] if comp.has_halftime else []

        # Corners & Cartons : calculés UNIQUEMENT si les données historiques existent
        h_ctx = feat["home_context"]
        a_ctx = feat["away_context"]
        corners_opts: List[dict] = []
        has_corners_data = bool(
            comp.has_corners and h_ctx.get("corners_for_avg") is not None and a_ctx.get("corners_for_avg") is not None
        )
        if has_corners_data:
            exp_corners = float(h_ctx["corners_for_avg"] + a_ctx["corners_for_avg"])
            if feat.get("league_corners_avg"):
                exp_corners = 0.65 * exp_corners + 0.35 * float(feat["league_corners_avg"])
            c_probs = derive_count_markets(exp_corners, [7.5, 8.5, 9.5, 10.5], "C")
            corners_opts = [
                _opt("corners", k, v, g_cal.transform(v))
                for k, v in c_probs.items()
            ]

        cards_opts: List[dict] = []
        has_cards_data = bool(comp.has_cards and h_ctx.get("cards_avg") is not None and a_ctx.get("cards_avg") is not None)
        if has_cards_data:
            exp_cards = float(h_ctx["cards_avg"] + a_ctx["cards_avg"])
            if feat.get("referee_avg_cards"):
                exp_cards = 0.60 * exp_cards + 0.40 * float(feat["referee_avg_cards"])
            elif feat.get("league_cards_avg"):
                exp_cards = 0.70 * exp_cards + 0.30 * float(feat["league_cards_avg"])
            cd_probs = derive_count_markets(exp_cards, [2.5, 3.5, 4.5, 5.5], "CD")
            cards_opts = [
                _opt("cards", k, v, g_cal.transform(v))
                for k, v in cd_probs.items()
            ]

        # Scénarios de score exact (top 5)
        scenarios = []
        for s in dc_out["scenarios"]:
            h_g, a_g, sp = s["home"], s["away"], s["prob"]
            if h_g > a_g:
                lfr = f"Victoire {home.short_name} {h_g}-{a_g}"
                len_ = f"{home.short_name} win {h_g}-{a_g}"
            elif h_g == a_g:
                lfr = f"Match nul {h_g}-{a_g}"
                len_ = f"Draw {h_g}-{a_g}"
            else:
                lfr = f"Victoire {away.short_name} {h_g}-{a_g}"
                len_ = f"{away.short_name} win {h_g}-{a_g}"
            scenarios.append({
                "score": f"{h_g}-{a_g}",
                "probability": round(sp, 4),
                "label_fr": lfr,
                "label_en": len_,
            })

        # Meilleur pari du match : priorité absolue à la probabilité calibrée la plus élevée
        # (incluant corners et cartons lorsqu'un historique réel existe pour ce championnat).
        all_candidates = one_x_two + double_chance + over_under + btts + handicap + corners_opts + cards_opts
        all_candidates.sort(key=lambda o: o["calibrated_probability"], reverse=True)
        best_bet = all_candidates[0] if all_candidates else None
        has_reliable = (
            bool(best_bet and best_bet["calibrated_probability"] >= threshold)
            if self.settings.enforce_confidence_threshold
            else bool(best_bet)
        )

        expl_fr, expl_en = build_deterministic_explanations(
            home_name=home.short_name,
            away_name=away.short_name,
            lam=lam,
            mu=mu,
            home_ctx=h_ctx,
            away_ctx=a_ctx,
            h2h_count=feat["h2h_matches"],
            h2h_hw=feat["h2h_home_wins"],
            h2h_d=feat["h2h_draws"],
            h2h_aw=feat["h2h_away_wins"],
            best_bet_label_fr=best_bet["label_fr"] if best_bet else "-",
            best_bet_label_en=best_bet["label_en"] if best_bet else "-",
            best_prob=best_bet["calibrated_probability"] if best_bet else 0.0,
            has_reliable_bet=has_reliable,
            odds_move_h=move_h,
        )

        # Nettoie les clés internes de contexte pour Pydantic
        clean_home_ctx = {k: v for k, v in h_ctx.items() if k not in ("corners_for_avg", "corners_against_avg", "cards_avg")}
        clean_away_ctx = {k: v for k, v in a_ctx.items() if k not in ("corners_for_avg", "corners_against_avg", "cards_avg")}

        return {
            "match_id": match.id,
            "kickoff_at": match.kickoff_at,
            "status": match.status,
            "competition_code": comp.code,
            "competition_name": comp.name,
            "competition_country": comp.country,
            "competition_logo_url": comp.logo_url,
            "season": match.season,
            "matchday": match.matchday,
            "venue": match.venue or home.stadium_name,
            "home_team": {
                "id": home.id,
                "name": home.name,
                "short_name": home.short_name,
                "country": home.country,
                "logo_url": home.logo_url,
                "elo_rating": round(float(h_ctx["elo_rating"]), 1),
                "stadium_name": home.stadium_name,
                "is_demo": home.is_demo,
            },
            "away_team": {
                "id": away.id,
                "name": away.name,
                "short_name": away.short_name,
                "country": away.country,
                "logo_url": away.logo_url,
                "elo_rating": round(float(a_ctx["elo_rating"]), 1),
                "stadium_name": away.stadium_name,
                "is_demo": away.is_demo,
            },
            "is_home_for_search": is_home_for_search,
            "is_demo": match.is_demo,
            "model_version": bundle.get("version", MODEL_VERSION),
            "markets": {
                "one_x_two": one_x_two,
                "double_chance": double_chance,
                "over_under": over_under,
                "btts": btts,
                "handicap": handicap,
                "total_goals_band": total_goals_band,
                "ht_ft": ht_ft,
                "corners": corners_opts,
                "cards": cards_opts,
            },
            "top_scenarios": scenarios,
            "best_bet": best_bet,
            "has_reliable_bet": has_reliable,
            "recommendation_status": "recommended" if has_reliable else "no_reliable_bet",
            "explanation_fr": expl_fr,
            "explanation_en": expl_en,
            "explanation_source": "deterministic",
            "data_availability": {
                "halftime_ft": bool(comp.has_halftime),
                "corners": has_corners_data,
                "cards": has_cards_data,
                "shots_xg_proxy": h_ctx.get("xg_proxy_for") is not None,
                "odds_live": any(not src.endswith("_derived") for src in odds_source_map.values()),
                "odds_movement": move_h is not None,
                "referee": bool(feat.get("referee_name")),
                "weather": match.weather_temp_c is not None,
                "injuries_lineups": False,  # Non disponible gratuitement de façon fiable
                "coach_changes": False,     # Non disponible gratuitement de façon fiable
            },
            "context": {
                "home": clean_home_ctx,
                "away": clean_away_ctx,
                "h2h_matches": feat["h2h_matches"],
                "h2h_home_wins": feat["h2h_home_wins"],
                "h2h_draws": feat["h2h_draws"],
                "h2h_away_wins": feat["h2h_away_wins"],
                "referee_name": feat.get("referee_name"),
                "referee_avg_cards": feat.get("referee_avg_cards"),
                "weather_summary": match.weather_summary,
                "weather_temp_c": match.weather_temp_c,
                "weather_precip_mm": match.weather_precip_mm,
                "weather_wind_kmh": match.weather_wind_kmh,
                "odds_movement_home": move_h,
                "odds_movement_away": move_a,
                "expected_home_goals": lam,
                "expected_away_goals": mu,
            },
        }


# Singleton réutilisé par les endpoints FastAPI
prediction_service = PredictionService()
