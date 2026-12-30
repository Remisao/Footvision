"""Enregistrement immuable des pronostics avant match, règlement et statistiques réelles."""

from collections import defaultdict
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

import numpy as np
from sqlalchemy import asc, desc, select
from sqlalchemy.orm import Session, joinedload

from app.config import get_settings
from app.models.db_models import Match, ModelRun, Prediction, PredictionOutcome
from app.services.modeling.dixon_coles import DixonColesModel
from app.services.modeling.features import HistoricalFeatureBuilder, serialize_match_for_model
from app.services.modeling.ml_ensemble import MODEL_VERSION, compute_calibration_buckets
from app.services.modeling.predictor import _market_labels, prediction_service

MARKET_LABELS_FR = {
    "1x2": "1 / N / 2",
    "double_chance": "Double chance",
    "over_under": "Plus / Moins de buts",
    "btts": "Les deux marquent",
    "handicap": "Handicap",
    "corners": "Corners",
    "cards": "Cartons",
}
MARKET_LABELS_EN = {
    "1x2": "1 / X / 2",
    "double_chance": "Double chance",
    "over_under": "Over / Under goals",
    "btts": "Both teams to score",
    "handicap": "Handicap",
    "corners": "Corners",
    "cards": "Cards",
}


def evaluate_selection(match: Match, market: str, selection: str) -> Tuple[str, str]:
    """Vérifie si une sélection est gagnante, perdante ou annulée après le match."""
    hg = match.home_goals
    ag = match.away_goals
    if hg is None or ag is None:
        return "pending", "pending"
    total = hg + ag
    diff = hg - ag
    score_label = f"{hg}-{ag}"

    if market == "1x2":
        actual = "H" if hg > ag else ("D" if hg == ag else "A")
        return ("won" if selection == actual else "lost"), score_label
    if market == "double_chance":
        won = (
            (selection == "1X" and hg >= ag)
            or (selection == "X2" and ag >= hg)
            or (selection == "12" and hg != ag)
        )
        return ("won" if won else "lost"), score_label
    if market == "over_under":
        line = float(selection[1:])
        won = (total > line) if selection.startswith("O") else (total < line)
        return ("won" if won else "lost"), f"{score_label} ({total} buts)"
    if market == "btts":
        both = hg >= 1 and ag >= 1
        won = both if selection == "YES" else not both
        return ("won" if won else "lost"), score_label
    if market == "handicap":
        is_home = selection.startswith("H")
        line = float(selection[1:])
        adj = (diff + line) if is_home else (-diff + line)
        return ("won" if adj > 0 else "lost"), score_label
    if market == "corners" and match.home_corners is not None and match.away_corners is not None:
        c_tot = match.home_corners + match.away_corners
        is_over = "_O" in selection
        line = float(selection.split("_O" if is_over else "_U")[1])
        return ("won" if ((c_tot > line) if is_over else (c_tot < line)) else "lost"), f"{c_tot} corners"
    if market == "cards" and match.home_yellow_cards is not None and match.away_yellow_cards is not None:
        cd_tot = (
            match.home_yellow_cards
            + match.away_yellow_cards
            + (match.home_red_cards or 0) * 2
            + (match.away_red_cards or 0) * 2
        )
        is_over = "_O" in selection
        line = float(selection.split("_O" if is_over else "_U")[1])
        return ("won" if ((cd_tot > line) if is_over else (cd_tot < line)) else "lost"), f"{cd_tot} cards"
    return "void", score_label


def snapshot_upcoming_predictions(db: Session, limit: int = 120) -> int:
    """Enregistre les pronostics des prochains matchs (figés avant le coup d'envoi)."""
    now = datetime.now(timezone.utc)
    active_run = db.scalar(select(ModelRun).where(ModelRun.is_active.is_(True)))
    model_version = active_run.version if active_run else MODEL_VERSION

    upcoming = db.scalars(
        select(Match)
        .options(
            joinedload(Match.competition),
            joinedload(Match.home_team),
            joinedload(Match.away_team),
            joinedload(Match.odds_snapshots),
        )
        .where(Match.status.in_(["SCHEDULED", "TIMED"]), Match.kickoff_at >= now)
        .order_by(asc(Match.kickoff_at))
        .limit(limit)
    ).unique().all()

    existing_keys = {
        (row[0], row[1], row[2], row[3])
        for row in db.execute(
            select(Prediction.match_id, Prediction.market, Prediction.selection, Prediction.model_version).where(
                Prediction.model_version == model_version
            )
        ).all()
    }

    created = 0
    for match in upcoming:
        analysis = prediction_service.analyze_match(db, match)
        best = analysis["best_bet"]
        to_log = list(analysis["markets"]["one_x_two"])
        if best and not any(o["market"] == best["market"] and o["selection"] == best["selection"] for o in to_log):
            to_log.append(best)

        for opt in to_log:
            key = (match.id, opt["market"], opt["selection"], model_version)
            if key in existing_keys:
                continue
            existing_keys.add(key)
            is_best = bool(best and opt["market"] == best["market"] and opt["selection"] == best["selection"])
            db.add(
                Prediction(
                    match_id=match.id,
                    model_run_id=active_run.id if active_run else None,
                    model_version=model_version,
                    market=opt["market"],
                    selection=opt["selection"],
                    raw_probability=opt["raw_probability"],
                    calibrated_probability=opt["calibrated_probability"],
                    odds_at_prediction=opt["odds"],
                    odds_is_estimated=opt["odds_is_estimated"],
                    is_recommended=opt["is_recommended"],
                    is_best_for_match=is_best,
                    confidence_tier=opt["confidence_tier"],
                    is_demo=match.is_demo,
                )
            )
            created += 1

    db.commit()
    return created


def settle_finished_predictions(db: Session) -> int:
    """Règle tous les pronostics enregistrés dont le match est désormais terminé."""
    pending = db.scalars(
        select(Prediction)
        .options(joinedload(Prediction.match), joinedload(Prediction.outcome))
        .join(Match, Match.id == Prediction.match_id)
        .where(Match.status == "FINISHED", Match.home_goals.is_not(None))
    ).unique().all()

    settled = 0
    for pred in pending:
        if pred.outcome is not None:
            continue
        status, label = evaluate_selection(pred.match, pred.market, pred.selection)
        if status == "pending":
            continue
        db.add(PredictionOutcome(prediction_id=pred.id, status=status, actual_result_label=label))
        settled += 1
    db.commit()
    return settled


def seed_backtest_history_for_demo(db: Session, active_run: Optional[ModelRun]) -> int:
    """Remplit l'historique immuable de démo à partir des derniers matchs terminés (backtest honnête)."""
    existing_settled = db.scalar(select(PredictionOutcome.id).limit(1))
    if existing_settled is not None:
        return 0

    finished = db.scalars(
        select(Match)
        .options(
            joinedload(Match.competition),
            joinedload(Match.home_team),
            joinedload(Match.away_team),
            joinedload(Match.odds_snapshots),
        )
        .where(Match.status == "FINISHED", Match.home_goals.is_not(None), Match.away_goals.is_not(None))
        .order_by(asc(Match.kickoff_at))
    ).unique().all()

    if len(finished) < 60:
        return 0

    settings = get_settings()
    builder = HistoricalFeatureBuilder()
    league_buffers: Dict[int, List[dict]] = {}
    league_dc: Dict[int, DixonColesModel] = {}

    start_audit = max(40, int(len(finished) * 0.72))
    created = 0

    for idx, match in enumerate(finished):
        cid = match.competition_id
        buf = league_buffers.setdefault(cid, [])
        m_ser = serialize_match_for_model(match)

        if idx >= start_audit and cid in league_dc:
            # Analyse strictement faite avec l'état AVANT ce match (pas de fuite du score réel)
            dc_m = league_dc[cid]
            lam, mu = dc_m.expected_goals(match.home_team_id, match.away_team_id)
            derived = dc_m.derive_markets(lam, mu)["markets"]

            candidates = [
                ("1x2", "H", derived["1x2"]["H"]),
                ("1x2", "D", derived["1x2"]["D"]),
                ("1x2", "A", derived["1x2"]["A"]),
                ("double_chance", "1X", derived["double_chance"]["1X"]),
                ("double_chance", "X2", derived["double_chance"]["X2"]),
                ("over_under", "O1.5", derived["over_under"]["O1.5"]),
                ("over_under", "O2.5", derived["over_under"]["O2.5"]),
                ("over_under", "U3.5", derived["over_under"]["U3.5"]),
                ("btts", "YES", derived["btts"]["YES"]),
                ("handicap", "H+1.5", derived["handicap"]["H+1.5"]),
            ]
            # Garde le meilleur pari global + 1 marché principal (1/N/2 ou O2.5)
            candidates.sort(key=lambda x: x[2], reverse=True)
            chosen = [candidates[0]]
            main_1x2 = max(candidates, key=lambda x: x[2] if x[0] == "1x2" else -1.0)
            if main_1x2 != chosen[0]:
                chosen.append(main_1x2)

            for market, sel, prob in chosen:
                prob_c = round(float(np.clip(prob, 0.02, 0.98)), 4)
                is_rec = prob_c >= settings.confidence_threshold if settings.confidence_threshold > 0 else prob_c >= 0.65
                pred = Prediction(
                    match_id=match.id,
                    model_run_id=active_run.id if active_run else None,
                    model_version=active_run.version if active_run else MODEL_VERSION,
                    market=market,
                    selection=sel,
                    raw_probability=prob_c,
                    calibrated_probability=prob_c,
                    odds_at_prediction=round(max(1.05, 1.0 / min(0.95, prob_c * 1.06)), 2),
                    odds_is_estimated=True,
                    is_recommended=is_rec,
                    is_best_for_match=(market == chosen[0][0] and sel == chosen[0][1]),
                    confidence_tier="high" if prob_c >= 0.80 else ("moderate" if prob_c >= 0.65 else "low"),
                    created_at=match.kickoff_at,
                    is_demo=match.is_demo,
                )
                db.add(pred)
                db.flush()
                status, label = evaluate_selection(match, market, sel)
                db.add(
                    PredictionOutcome(
                        prediction_id=pred.id,
                        status=status,
                        settled_at=match.kickoff_at,
                        actual_result_label=label,
                    )
                )
                created += 1

        builder.update_with_result(m_ser)
        buf.append(m_ser)
        if len(buf) >= 30 and (cid not in league_dc or len(buf) % 45 == 0):
            model = DixonColesModel()
            model.fit(buf[-350:], reference_timestamp=m_ser["timestamp"])
            league_dc[cid] = model

    db.commit()
    return created


def compute_app_stats(db: Session) -> dict:
    """Agrège toutes les statistiques réelles de l'application pour l'audit."""
    settings = get_settings()
    preds = db.scalars(
        select(Prediction)
        .options(
            joinedload(Prediction.outcome),
            joinedload(Prediction.match).joinedload(Match.competition),
            joinedload(Prediction.match).joinedload(Match.home_team),
            joinedload(Prediction.match).joinedload(Match.away_team),
        )
        .order_by(desc(Prediction.created_at))
    ).unique().all()

    settled_preds = [p for p in preds if p.outcome is not None and p.outcome.status in ("won", "lost")]
    rec_settled = [p for p in settled_preds if p.is_best_for_match] or settled_preds
    rec_won = sum(1 for p in rec_settled if p.outcome.status == "won")
    rec_lost = len(rec_settled) - rec_won
    rec_rate = round(rec_won / len(rec_settled), 4) if rec_settled else 0.0
    avg_rec_pred = (
        round(sum(p.calibrated_probability for p in rec_settled) / len(rec_settled), 4)
        if rec_settled
        else 0.0
    )

    # Calibration réelle observée sur les pronostics enregistrés
    if settled_preds:
        probs = np.array([p.calibrated_probability for p in settled_preds], dtype=float)
        ys = np.array([1.0 if p.outcome.status == "won" else 0.0 for p in settled_preds], dtype=float)
        cal_buckets = compute_calibration_buckets(probs, ys)
    else:
        cal_buckets = []

    by_comp_map: Dict[str, dict] = defaultdict(lambda: {"won": 0, "lost": 0, "probs": [], "name": "", "logo_url": None})
    by_market_map: Dict[str, dict] = defaultdict(lambda: {"won": 0, "lost": 0, "probs": []})

    for p in settled_preds:
        comp = p.match.competition
        c_entry = by_comp_map[comp.code]
        c_entry["name"] = comp.name
        c_entry["logo_url"] = comp.logo_url
        c_entry["probs"].append(p.calibrated_probability)
        if p.outcome.status == "won":
            c_entry["won"] += 1
        else:
            c_entry["lost"] += 1

        m_entry = by_market_map[p.market]
        m_entry["probs"].append(p.calibrated_probability)
        if p.outcome.status == "won":
            m_entry["won"] += 1
        else:
            m_entry["lost"] += 1

    by_competition = []
    for code, v in sorted(by_comp_map.items(), key=lambda x: (x[1]["won"] + x[1]["lost"]), reverse=True):
        tot = v["won"] + v["lost"]
        by_competition.append({
            "key": code,
            "label_fr": v["name"],
            "label_en": v["name"],
            "logo_url": v["logo_url"],
            "total": tot,
            "won": v["won"],
            "lost": v["lost"],
            "hit_rate": round(v["won"] / tot, 4) if tot else 0.0,
            "avg_predicted_probability": round(float(np.mean(v["probs"])), 4) if v["probs"] else 0.0,
        })

    by_market = []
    for m_key, v in sorted(by_market_map.items(), key=lambda x: (x[1]["won"] + x[1]["lost"]), reverse=True):
        tot = v["won"] + v["lost"]
        by_market.append({
            "key": m_key,
            "label_fr": MARKET_LABELS_FR.get(m_key, m_key),
            "label_en": MARKET_LABELS_EN.get(m_key, m_key),
            "total": tot,
            "won": v["won"],
            "lost": v["lost"],
            "hit_rate": round(v["won"] / tot, 4) if tot else 0.0,
            "avg_predicted_probability": round(float(np.mean(v["probs"])), 4) if v["probs"] else 0.0,
        })

    active_run = db.scalar(select(ModelRun).where(ModelRun.is_active.is_(True)).order_by(desc(ModelRun.trained_at)))
    active_model_dict = None
    if active_run is not None:
        active_model_dict = {
            "version": active_run.version,
            "model_type": active_run.model_type,
            "calibration_method": active_run.calibration_method,
            "trained_at": active_run.trained_at,
            "train_matches_count": active_run.train_matches_count,
            "test_matches_count": active_run.test_matches_count,
            "brier_score_1x2": active_run.brier_score_1x2,
            "log_loss_1x2": active_run.log_loss_1x2,
            "brier_score_over25": active_run.brier_score_over25,
            "log_loss_over25": active_run.log_loss_over25,
            "brier_score_btts": active_run.brier_score_btts,
            "calibration_buckets": active_run.calibration_buckets or [],
        }

    recent_history = []
    for p in preds[:60]:
        home_s = p.match.home_team.short_name
        away_s = p.match.away_team.short_name
        lfr, len_ = _market_labels(p.market, p.selection, home_s, away_s)
        recent_history.append({
            "prediction_id": p.id,
            "match_id": p.match_id,
            "kickoff_at": p.match.kickoff_at,
            "competition_code": p.match.competition.code,
            "competition_logo_url": p.match.competition.logo_url,
            "home_team": home_s,
            "home_team_logo_url": p.match.home_team.logo_url,
            "away_team": away_s,
            "away_team_logo_url": p.match.away_team.logo_url,
            "market": p.market,
            "selection": p.selection,
            "label_fr": lfr,
            "label_en": len_,
            "calibrated_probability": p.calibrated_probability,
            "odds_at_prediction": p.odds_at_prediction,
            "odds_is_estimated": p.odds_is_estimated,
            "is_recommended": p.is_recommended,
            "outcome_status": p.outcome.status if p.outcome else "pending",
            "actual_result_label": p.outcome.actual_result_label if p.outcome else None,
            "is_demo": p.is_demo,
        })

    data_mode = "demo" if (preds and all(p.is_demo for p in preds)) else "live"
    threshold = avg_rec_pred
    # Cohérent si le taux réel n'est pas inférieur de plus de 5 pts à la probabilité moyenne annoncée
    held = (rec_rate >= (avg_rec_pred - 0.05)) if len(rec_settled) >= 15 else None

    return {
        "total_tracked_predictions": len(preds),
        "settled_predictions": len(settled_preds),
        "recommended_total": len(rec_settled),
        "recommended_won": rec_won,
        "recommended_lost": rec_lost,
        "recommended_hit_rate": rec_rate,
        "threshold_target": threshold,
        "threshold_held": held,
        "calibration_buckets": cal_buckets,
        "by_competition": by_competition,
        "by_market": by_market,
        "active_model": active_model_dict,
        "recent_history": recent_history,
        "data_mode": data_mode,
        "note_fr": (
            "Données de démonstration (backtest chronologique simulé) — connectez FOOTBALL_DATA_API_TOKEN "
            "pour suivre de vrais résultats en continu."
            if data_mode == "demo"
            else "Chaque pronostic est figé avant le coup d'envoi afin de garantir une évaluation honnête."
        ),
        "note_en": (
            "Demo dataset (chronological simulated backtest) — configure FOOTBALL_DATA_API_TOKEN "
            "to track live match outcomes continuously."
            if data_mode == "demo"
            else "Every prediction is frozen before kickoff to guarantee an honest audit."
        ),
    }
