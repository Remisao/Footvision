"""Logique du 'Pari du jour' : paliers de cote 5–15, 15–25, 25–35 et 100+, archivage permanent et notation ✓ / ✗."""

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from math import log, prod
from typing import Dict, List, Optional, Tuple

from sqlalchemy import desc, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.config import get_settings
from app.models.db_models import DailyPickSnapshot, Match
from app.services.modeling.predictor import prediction_service
from app.services.prediction_tracker import evaluate_selection

_COMBO_FIELD_MAP: Dict[str, str] = {
    "main": "main_combo",
    "range_15_25": "combo_15_25",
    "range_25_35": "combo_25_35",
    "high_100_plus": "combo_100_plus",
    "safe": "safe_combo",
}


def _all_markets(analysis: dict) -> List[dict]:
    """Retourne tous les marchés disponibles pour ce match (sans filtre rigide à 80 %)."""
    m = analysis["markets"]
    return (
        m["one_x_two"]
        + m["double_chance"]
        + m["over_under"]
        + m["btts"]
        + m["handicap"]
        + m["corners"]
        + m["cards"]
    )


def _pick_best_informative_market(options: List[dict]) -> Optional[dict]:
    """Choisit le pari le plus probable, en préférant une cote >= 1.08 si disponible."""
    if not options:
        return None
    non_trivial = [o for o in options if (o["odds"] or 1.0) >= 1.08]
    pool = list(non_trivial if non_trivial else options)
    pool.sort(key=lambda o: o["calibrated_probability"], reverse=True)
    return pool[0]


def _align_explanation(base_fr: str, base_en: str, chosen: dict) -> Tuple[str, str]:
    """Garantit que la dernière phrase de l'explication correspond toujours au pari retenu."""
    pct = round(chosen["calibrated_probability"] * 100)
    prefix_fr = base_fr.split("Option la plus probable :")[0].split("Meilleure option estimée :")[0].split("Marché retenu :")[0].strip()
    prefix_en = base_en.split("Highest-probability option:")[0].split("Best estimated option:")[0].split("Top selection:")[0].strip()
    expl_fr = f"{prefix_fr} Option retenue : {chosen['label_fr']} (probabilité calibrée : {pct} %)."
    expl_en = f"{prefix_en} Selected option: {chosen['label_en']} (calibrated probability: {pct}%)."
    return expl_fr, expl_en


def _grade_pick(match: Optional[Match], market: str, selection: str) -> Tuple[str, Optional[str], Optional[str]]:
    """Évalue un pronostic figé par rapport au résultat réel du match.

    Retourne `(outcome_status, actual_score, actual_result_label)` :
    - Ne note jamais `won`/`lost` avant le coup de sifflet final (`status == "FINISHED"`).
    - Garde `corners`/`cards` en `pending` tant que les statistiques CSV post-match ne sont pas encore arrivées.
    """
    if match is None:
        return "pending", None, None

    if match.status == "CANCELLED":
        return "void", None, "Annulé"

    has_score = match.home_goals is not None and match.away_goals is not None
    score_str = f"{match.home_goals}-{match.away_goals}" if has_score else None

    if match.status != "FINISHED" or not has_score:
        return "pending", score_str, None

    if market == "corners" and (match.home_corners is None or match.away_corners is None):
        return "pending", score_str, None
    if market == "cards" and (match.home_yellow_cards is None or match.away_yellow_cards is None):
        return "pending", score_str, None

    status, label = evaluate_selection(match, market, selection)
    return status, score_str, label


def _compute_combo_tally(picks: List[dict]) -> Dict[str, object]:
    """Calcule le bilan exact d'un combiné : gagnés, perdus, en attente, annulés et verdict global."""
    won = sum(1 for p in picks if p.get("outcome_status") == "won")
    lost = sum(1 for p in picks if p.get("outcome_status") == "lost")
    void = sum(1 for p in picks if p.get("outcome_status") == "void")
    pending = sum(1 for p in picks if p.get("outcome_status", "pending") == "pending")

    if lost > 0:
        outcome = "lost"
    elif pending > 0:
        outcome = "pending"
    elif won > 0:
        outcome = "won"
    elif void > 0:
        outcome = "void"
    else:
        outcome = "pending"

    return {
        "won_count": won,
        "lost_count": lost,
        "pending_count": pending,
        "void_count": void,
        "combo_outcome": outcome,
    }


def _log_efficiency(opt: dict) -> float:
    """Efficacité mathématique ln(cote) / -ln(p) : maximise la proba réelle pour une cote cible."""
    odd = float(opt.get("odds") or 1.0)
    prob = min(0.999, max(0.001, float(opt.get("calibrated_probability") or 0.001)))
    if odd <= 1.01:
        return 0.0
    return log(odd) / max(0.001, -log(prob))


def _assemble_combo_dict(
    selected: List[dict],
    current_odds: float,
    target_min: Optional[float],
    max_odds: Optional[float],
    label: str,
) -> dict:
    """Met en forme un combiné sélectionné avec explications alignées et notation ✓/✗."""
    selected_sorted = sorted(
        selected, key=lambda s: float(s["pick"]["calibrated_probability"]), reverse=True
    )
    picks_out = []
    for slot in selected_sorted:
        item = slot["match"]
        chosen = slot["pick"]
        expl_fr, expl_en = _align_explanation(item["base_expl_fr"], item["base_expl_en"], chosen)
        status, actual_score, actual_label = _grade_pick(
            item.get("match_obj"), chosen["market"], chosen["selection"]
        )
        picks_out.append({
            "match_id": item["match_id"],
            "kickoff_at": item["kickoff_at"],
            "competition_code": item["competition_code"],
            "competition_name": item["competition_name"],
            "competition_logo_url": item["competition_logo_url"],
            "home_team": item["home_team"],
            "home_team_logo_url": item["home_team_logo_url"],
            "away_team": item["away_team"],
            "away_team_logo_url": item["away_team_logo_url"],
            "pick": chosen,
            "expected_home_goals": item["expected_home_goals"],
            "expected_away_goals": item["expected_away_goals"],
            "explanation_fr": expl_fr,
            "explanation_en": expl_en,
            "is_demo": item["is_demo"],
            "outcome_status": status,
            "actual_score": actual_score,
            "actual_result_label": actual_label,
        })

    real_prob = float(prod(p["pick"]["calibrated_probability"] for p in picks_out))
    includes_est = any(bool(p["pick"]["odds_is_estimated"]) for p in picks_out)
    tally = _compute_combo_tally(picks_out)
    min_met = True if target_min is None else round(current_odds, 2) >= target_min
    return {
        "label": label,
        "picks_count": len(picks_out),
        "combined_odds": round(current_odds, 2),
        "odds_includes_estimates": includes_est,
        "real_combined_probability": round(real_prob, 6),
        "min_odds": target_min,
        "max_odds": max_odds,
        "min_odds_met": min_met,
        **tally,
        "picks": picks_out,
    }


def _pick_greedy_portfolio(
    pairs: List[Tuple[dict, dict]],
    target_min: float,
    max_odds: Optional[float],
) -> Tuple[List[dict], float]:
    """Ajoute des matchs un par un sans limite fixe de nombre, s'arrête dès l'entrée dans l'intervalle."""
    effective_max = max_odds if max_odds is not None else 100000.0
    selected: List[dict] = []
    current_odds = 1.0
    overshoot_limit = target_min * 2.0 if max_odds is None else effective_max

    for item, opt in pairs:
        if current_odds >= target_min:
            break
        odd = float(opt["odds"] or 1.05)
        new_total = current_odds * odd
        if new_total > overshoot_limit and selected:
            continue
        if max_odds is not None and new_total > effective_max:
            continue
        selected.append({"match": item, "pick": opt})
        current_odds = new_total

    # Si 100+ n'est pas encore atteint à cause de la limite anti-overshoot, complète sans saut excessif
    if max_odds is None and current_odds < target_min:
        used_ids = {s["match"]["match_id"] for s in selected}
        for item, opt in pairs:
            if item["match_id"] in used_ids or current_odds >= target_min:
                continue
            odd = float(opt["odds"] or 1.05)
            selected.append({"match": item, "pick": opt})
            used_ids.add(item["match_id"])
            current_odds *= odd

    return selected, current_odds


def _build_smart_combo_for_range(
    candidates: List[dict],
    target_min: float,
    max_odds: Optional[float],
    label: str,
    floor_tiers: Tuple[float, ...],
) -> Optional[dict]:
    """Optimiseur libre : choisit les matchs et le nombre de sélections maximisant la proba réelle.

    Aucun plafond de 20 matchs ni obligation de cote minimale : si la journée manque de matchs
    solides pour atteindre l'intervalle cible, retourne la meilleure sélection naturelle sans forcer
    de paris trop risqués.
    """
    if not candidates:
        return None

    best_overall: Optional[Tuple[bool, float, float, List[dict], float]] = None

    for floor in floor_tiers:
        # 1) Portefeuille efficacité logarithmique ln(cote)/-ln(p)
        eff_pairs: List[Tuple[dict, dict]] = []
        prob_pairs: List[Tuple[dict, dict]] = []
        for item in candidates:
            valid = [
                o for o in item["eligible_options"]
                if float(o.get("odds") or 0.0) >= 1.05 and float(o.get("calibrated_probability") or 0.0) >= floor
            ]
            if not valid:
                continue
            best_eff_opt = max(
                valid,
                key=lambda o: (_log_efficiency(o), float(o["calibrated_probability"])),
            )
            eff_pairs.append((item, best_eff_opt))

            non_triv = [o for o in valid if float(o.get("odds") or 0.0) >= 1.08]
            pool_p = non_triv if non_triv else valid
            best_prob_opt = max(
                pool_p,
                key=lambda o: (float(o["calibrated_probability"]), _log_efficiency(o)),
            )
            prob_pairs.append((item, best_prob_opt))

        if not eff_pairs and not prob_pairs:
            continue

        eff_pairs.sort(key=lambda pair: (_log_efficiency(pair[1]), float(pair[1]["calibrated_probability"])), reverse=True)
        prob_pairs.sort(key=lambda pair: (float(pair[1]["calibrated_probability"]), _log_efficiency(pair[1])), reverse=True)

        tier_candidates = [
            _pick_greedy_portfolio(eff_pairs, target_min, max_odds),
            _pick_greedy_portfolio(prob_pairs, target_min, max_odds),
        ]

        tier_best: Optional[Tuple[bool, float, float, List[dict], float]] = None
        for sel, c_odds in tier_candidates:
            if not sel:
                continue
            real_p = float(prod(float(s["pick"]["calibrated_probability"]) for s in sel))
            in_range = (c_odds >= target_min) and (max_odds is None or c_odds <= max_odds)
            score_key = (in_range, real_p, c_odds)
            if tier_best is None or score_key > tier_best[:3]:
                tier_best = (in_range, real_p, c_odds, sel, c_odds)

        if tier_best is None:
            continue

        # Dès qu'un palier de qualité propre atteint l'intervalle, on s'arrête pour ne pas dégrader la fiabilité
        if tier_best[0]:
            return _assemble_combo_dict(tier_best[3], tier_best[4], target_min, max_odds, label)

        if best_overall is None or (tier_best[2], tier_best[1]) > (best_overall[2], best_overall[1]):
            best_overall = tier_best

    if best_overall is not None:
        return _assemble_combo_dict(best_overall[3], best_overall[4], target_min, max_odds, label)

    # Repli ultime : si aucun match ne franchit même le plus bas palier, garde les meilleures options naturelles
    fallback_pairs = [
        (item, item["pick"]) for item in candidates if float(item["pick"].get("odds") or 0.0) >= 1.05
    ]
    if not fallback_pairs:
        return None
    sel, c_odds = _pick_greedy_portfolio(fallback_pairs, target_min, max_odds)
    if not sel:
        return None
    return _assemble_combo_dict(sel, c_odds, target_min, max_odds, label)


def _build_safe_combo(candidates: List[dict], max_odds: float, max_legs: int) -> Optional[dict]:
    """Version sécurisée (2 à 4 matchs) : sélectionne les probabilités maximales absolues."""
    if not candidates:
        return None
    selected: List[dict] = []
    current_odds = 1.0
    for item in candidates[:max_legs]:
        odd = float(item["pick"]["odds"] or 1.05)
        if current_odds * odd <= max_odds:
            expl_fr, expl_en = _align_explanation(item["base_expl_fr"], item["base_expl_en"], item["pick"])
            status, actual_score, actual_label = _grade_pick(
                item.get("match_obj"), item["pick"]["market"], item["pick"]["selection"]
            )
            selected.append({
                "match_id": item["match_id"],
                "kickoff_at": item["kickoff_at"],
                "competition_code": item["competition_code"],
                "competition_name": item["competition_name"],
                "competition_logo_url": item["competition_logo_url"],
                "home_team": item["home_team"],
                "home_team_logo_url": item["home_team_logo_url"],
                "away_team": item["away_team"],
                "away_team_logo_url": item["away_team_logo_url"],
                "pick": item["pick"],
                "expected_home_goals": item["expected_home_goals"],
                "expected_away_goals": item["expected_away_goals"],
                "explanation_fr": expl_fr,
                "explanation_en": expl_en,
                "is_demo": item["is_demo"],
                "outcome_status": status,
                "actual_score": actual_score,
                "actual_result_label": actual_label,
            })
            current_odds *= odd

    if not selected:
        return None
    real_prob = float(prod(p["pick"]["calibrated_probability"] for p in selected))
    includes_est = any(bool(p["pick"]["odds_is_estimated"]) for p in selected)
    tally = _compute_combo_tally(selected)
    return {
        "label": "safe",
        "picks_count": len(selected),
        "combined_odds": round(current_odds, 2),
        "odds_includes_estimates": includes_est,
        "real_combined_probability": round(real_prob, 6),
        "min_odds": None,
        "max_odds": max_odds,
        "min_odds_met": True,
        **tally,
        "picks": selected,
    }


def _save_daily_snapshot(db: Session, result: dict) -> Optional[datetime]:
    """Archive définitivement tous les combinés d'une journée (si non encore figée)."""
    if result.get("status") != "picks_found":
        return None
    target_date = result["date"]
    existing = db.scalar(
        select(DailyPickSnapshot.id).where(DailyPickSnapshot.target_date == target_date).limit(1)
    )
    if existing is not None:
        return None

    now = datetime.now(timezone.utc)
    rows: List[DailyPickSnapshot] = []
    for combo_key, field_name in _COMBO_FIELD_MAP.items():
        combo = result.get(field_name)
        if not combo:
            continue
        for pos, item in enumerate(combo["picks"]):
            pk = item["pick"]
            rows.append(
                DailyPickSnapshot(
                    target_date=target_date,
                    combo_key=combo_key,
                    sort_order=pos,
                    match_id=item["match_id"],
                    kickoff_at=item["kickoff_at"],
                    competition_code=item["competition_code"],
                    competition_name=item["competition_name"],
                    competition_logo_url=item.get("competition_logo_url"),
                    home_team=item["home_team"],
                    home_team_logo_url=item.get("home_team_logo_url"),
                    away_team=item["away_team"],
                    away_team_logo_url=item.get("away_team_logo_url"),
                    market=pk["market"],
                    selection=pk["selection"],
                    label_fr=pk["label_fr"],
                    label_en=pk["label_en"],
                    raw_probability=float(pk["raw_probability"]),
                    calibrated_probability=float(pk["calibrated_probability"]),
                    odds=float(pk["odds"]) if pk.get("odds") is not None else None,
                    odds_is_estimated=bool(pk.get("odds_is_estimated", True)),
                    odds_bookmaker=pk.get("odds_bookmaker"),
                    confidence_tier=pk["confidence_tier"],
                    is_recommended=bool(pk.get("is_recommended", False)),
                    expected_home_goals=float(item.get("expected_home_goals", 0.0)),
                    expected_away_goals=float(item.get("expected_away_goals", 0.0)),
                    explanation_fr=item.get("explanation_fr", ""),
                    explanation_en=item.get("explanation_en", ""),
                    is_demo=bool(item.get("is_demo", False)),
                    combo_combined_odds=float(combo["combined_odds"]),
                    combo_real_probability=float(combo["real_combined_probability"]),
                    combo_min_odds=float(combo["min_odds"]) if combo.get("min_odds") is not None else None,
                    combo_max_odds=float(combo["max_odds"]) if combo.get("max_odds") is not None else None,
                    combo_min_odds_met=bool(combo.get("min_odds_met", True)),
                    analyzed_matches_count=int(result["analyzed_matches_count"]),
                    reliable_matches_count=int(result["reliable_matches_count"]),
                    data_mode=result["data_mode"],
                    frozen_at=now,
                )
            )
    if not rows:
        return None
    try:
        db.add_all(rows)
        db.commit()
        return now
    except IntegrityError:
        db.rollback()
        return None


def _load_snapshot_response(db: Session, target_date_str: str) -> Optional[dict]:
    """Recharge une journée archivée intacte et évalue chaque pronostic sur les scores réels actuels."""
    rows = db.scalars(
        select(DailyPickSnapshot)
        .where(DailyPickSnapshot.target_date == target_date_str)
        .order_by(DailyPickSnapshot.combo_key.asc(), DailyPickSnapshot.sort_order.asc())
    ).all()
    if not rows:
        return None

    match_ids = list({r.match_id for r in rows if r.match_id is not None})
    matches_by_id: Dict[int, Match] = {}
    if match_ids:
        for m in db.scalars(select(Match).where(Match.id.in_(match_ids))).all():
            matches_by_id[m.id] = m

    by_combo: Dict[str, List[DailyPickSnapshot]] = defaultdict(list)
    for r in rows:
        by_combo[r.combo_key].append(r)

    settings = get_settings()
    first = rows[0]
    combos_out: Dict[str, Optional[dict]] = {field: None for field in _COMBO_FIELD_MAP.values()}

    for combo_key, field_name in _COMBO_FIELD_MAP.items():
        c_rows = by_combo.get(combo_key)
        if not c_rows:
            continue
        head = c_rows[0]
        picks_out: List[dict] = []
        for r in c_rows:
            match_obj = matches_by_id.get(r.match_id) if r.match_id is not None else None
            status, actual_score, actual_label = _grade_pick(match_obj, r.market, r.selection)
            picks_out.append({
                "match_id": r.match_id or 0,
                "kickoff_at": r.kickoff_at,
                "competition_code": r.competition_code,
                "competition_name": r.competition_name,
                "competition_logo_url": r.competition_logo_url,
                "home_team": r.home_team,
                "home_team_logo_url": r.home_team_logo_url,
                "away_team": r.away_team,
                "away_team_logo_url": r.away_team_logo_url,
                "pick": {
                    "market": r.market,
                    "selection": r.selection,
                    "label_fr": r.label_fr,
                    "label_en": r.label_en,
                    "raw_probability": r.raw_probability,
                    "calibrated_probability": r.calibrated_probability,
                    "odds": r.odds,
                    "odds_is_estimated": r.odds_is_estimated,
                    "odds_bookmaker": r.odds_bookmaker,
                    "confidence_tier": r.confidence_tier,
                    "is_recommended": r.is_recommended,
                },
                "expected_home_goals": r.expected_home_goals,
                "expected_away_goals": r.expected_away_goals,
                "explanation_fr": r.explanation_fr,
                "explanation_en": r.explanation_en,
                "is_demo": r.is_demo,
                "outcome_status": status,
                "actual_score": actual_score,
                "actual_result_label": actual_label,
            })

        tally = _compute_combo_tally(picks_out)
        combos_out[field_name] = {
            "label": combo_key,
            "picks_count": len(picks_out),
            "combined_odds": round(float(head.combo_combined_odds), 2),
            "odds_includes_estimates": any(bool(p["pick"]["odds_is_estimated"]) for p in picks_out),
            "real_combined_probability": round(float(head.combo_real_probability), 6),
            "min_odds": head.combo_min_odds,
            "max_odds": head.combo_max_odds,
            "min_odds_met": bool(head.combo_min_odds_met),
            **tally,
            "picks": picks_out,
        }

    return {
        "date": target_date_str,
        "analyzed_matches_count": first.analyzed_matches_count,
        "reliable_matches_count": first.reliable_matches_count,
        "confidence_threshold": settings.confidence_threshold if settings.enforce_confidence_threshold else 0.0,
        "min_combined_odds": settings.min_combined_odds,
        "max_combined_odds": settings.max_combined_odds,
        "max_daily_picks": settings.max_daily_picks,
        "selection_strategy": "smart_ai_log_optimizer",
        "status": "picks_found",
        "message_fr": f"Archive figée avant match pour le {target_date_str} ({first.analyzed_matches_count} matchs analysés).",
        "message_en": f"Pre-match frozen archive for {target_date_str} ({first.analyzed_matches_count} matches analyzed).",
        "is_snapshot": True,
        "frozen_at": first.frozen_at,
        "data_mode": first.data_mode,
        **combos_out,
    }


def list_daily_picks_history(db: Session, limit: int = 365) -> dict:
    """Liste toutes les journées archivées (plus récentes en tête) avec bilan ✓ / ✗."""
    dates = db.scalars(
        select(DailyPickSnapshot.target_date)
        .distinct()
        .order_by(desc(DailyPickSnapshot.target_date))
        .limit(limit)
    ).all()
    if not dates:
        return {"total_days": 0, "days": []}

    rows = db.scalars(
        select(DailyPickSnapshot)
        .where(
            DailyPickSnapshot.target_date.in_(dates),
            DailyPickSnapshot.combo_key.in_(["main", "safe"]),
        )
        .order_by(desc(DailyPickSnapshot.target_date), DailyPickSnapshot.combo_key.asc(), DailyPickSnapshot.sort_order.asc())
    ).all()

    match_ids = list({r.match_id for r in rows if r.match_id is not None})
    matches_by_id: Dict[int, Match] = {}
    if match_ids:
        for m in db.scalars(select(Match).where(Match.id.in_(match_ids))).all():
            matches_by_id[m.id] = m

    grouped: Dict[str, Dict[str, List[DailyPickSnapshot]]] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        grouped[r.target_date][r.combo_key].append(r)

    days_out: List[dict] = []
    for ds in dates:
        combos = grouped.get(ds, {})
        sample_rows = combos.get("main") or combos.get("safe")
        if not sample_rows:
            continue
        head = sample_rows[0]

        def _summarize(combo_rows: Optional[List[DailyPickSnapshot]]) -> Optional[dict]:
            if not combo_rows:
                return None
            graded = []
            for r in combo_rows:
                m_obj = matches_by_id.get(r.match_id) if r.match_id is not None else None
                status, _, _ = _grade_pick(m_obj, r.market, r.selection)
                graded.append({"outcome_status": status})
            tally = _compute_combo_tally(graded)
            return {
                "picks_count": len(combo_rows),
                "combined_odds": round(float(combo_rows[0].combo_combined_odds), 2),
                **tally,
            }

        days_out.append({
            "date": ds,
            "analyzed_matches_count": head.analyzed_matches_count,
            "frozen_at": head.frozen_at,
            "main": _summarize(combos.get("main")),
            "safe": _summarize(combos.get("safe")),
        })

    return {"total_days": len(days_out), "days": days_out}


def generate_daily_picks(db: Session, target_date_str: Optional[str] = None) -> dict:
    """Charge l'archive figée si elle existe, sinon optimise librement les 4 intervalles (sans plafond de matchs)."""
    settings = get_settings()
    now_utc = datetime.now(timezone.utc)
    today_str = now_utc.strftime("%Y-%m-%d")

    if target_date_str:
        day_start = datetime.strptime(target_date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    else:
        day_start = now_utc.replace(hour=0, minute=0, second=0, microsecond=0)
        target_date_str = today_str

    # 1. Priorité absolue à l'archive immuable (consultable des mois plus tard à l'identique)
    archived = _load_snapshot_response(db, target_date_str)
    if archived is not None:
        return archived

    day_end = day_start + timedelta(days=1)

    matches = db.scalars(
        select(Match)
        .options(
            joinedload(Match.competition),
            joinedload(Match.home_team),
            joinedload(Match.away_team),
            joinedload(Match.odds_snapshots),
        )
        .where(Match.kickoff_at >= day_start, Match.kickoff_at < day_end)
        .order_by(Match.kickoff_at.asc())
    ).unique().all()

    data_mode = "demo" if (matches and all(m.is_demo for m in matches)) else ("live" if matches else "empty")
    threshold = settings.confidence_threshold if settings.enforce_confidence_threshold else 0.0
    max_odds = settings.max_combined_odds
    max_picks = settings.max_daily_picks

    candidates: List[dict] = []
    for match in matches:
        analysis = prediction_service.analyze_match(db, match)
        all_opts = _all_markets(analysis)
        best_opt = _pick_best_informative_market(all_opts)
        if best_opt is None:
            continue
        candidates.append({
            "match_id": match.id,
            "match_obj": match,
            "kickoff_at": match.kickoff_at,
            "competition_code": match.competition.code,
            "competition_name": match.competition.name,
            "competition_logo_url": match.competition.logo_url,
            "home_team": match.home_team.short_name,
            "home_team_logo_url": match.home_team.logo_url,
            "away_team": match.away_team.short_name,
            "away_team_logo_url": match.away_team.logo_url,
            "pick": best_opt,
            "eligible_options": all_opts,
            "expected_home_goals": analysis["context"]["expected_home_goals"],
            "expected_away_goals": analysis["context"]["expected_away_goals"],
            "base_expl_fr": analysis["explanation_fr"],
            "base_expl_en": analysis["explanation_en"],
            "is_demo": match.is_demo,
        })

    candidates.sort(key=lambda x: x["pick"]["calibrated_probability"], reverse=True)
    # Plus de plafond rigide à 20 matchs : l'optimiseur analyse tous les matchs du jour
    pool = candidates[:max_picks] if max_picks is not None else candidates

    if not pool:
        return {
            "date": target_date_str,
            "analyzed_matches_count": len(matches),
            "reliable_matches_count": 0,
            "confidence_threshold": threshold,
            "min_combined_odds": None,
            "max_combined_odds": max_odds,
            "max_daily_picks": max_picks,
            "selection_strategy": "smart_ai_log_optimizer",
            "status": "no_reliable_picks",
            "message_fr": f"Aucun match programmé pour le {target_date_str} dans les championnats suivis.",
            "message_en": f"No matches scheduled on {target_date_str} across tracked leagues.",
            "is_snapshot": False,
            "frozen_at": None,
            "main_combo": None,
            "combo_15_25": None,
            "combo_25_35": None,
            "combo_100_plus": None,
            "safe_combo": None,
            "data_mode": data_mode,
        }

    main_combo = _build_smart_combo_for_range(
        pool,
        target_min=5.0,
        max_odds=max_odds,
        label="main",
        floor_tiers=(0.72, 0.65, 0.58, 0.50),
    )
    combo_15_25 = _build_smart_combo_for_range(
        pool,
        target_min=15.0,
        max_odds=25.0,
        label="range_15_25",
        floor_tiers=(0.65, 0.58, 0.50, 0.42),
    )
    combo_25_35 = _build_smart_combo_for_range(
        pool,
        target_min=25.0,
        max_odds=35.0,
        label="range_25_35",
        floor_tiers=(0.58, 0.50, 0.45, 0.38),
    )
    combo_100_plus = _build_smart_combo_for_range(
        pool,
        target_min=100.0,
        max_odds=None,
        label="high_100_plus",
        floor_tiers=(0.50, 0.42, 0.35, 0.28),
    )
    safe_combo = _build_safe_combo(pool, max_odds=max_odds, max_legs=settings.safe_combo_max)

    msg_fr = (
        f"Sélection libre sur {len(matches)} match(s) analysé(s) : l'algorithme choisit lui-même "
        f"le nombre de matchs et les marchés offrant la meilleure probabilité réelle dans chaque intervalle "
        f"(5–15, 15–25, 25–35 et 100+), sans plafond fixe ni cote minimale forcée."
    )
    msg_en = (
        f"Free selection across {len(matches)} analyzed match(es): the optimizer chooses the legs "
        f"and markets with the highest real combined probability for each odds interval "
        f"(5–15, 15–25, 25–35, and 100+), with no fixed match cap or forced minimum odds."
    )

    result = {
        "date": target_date_str,
        "analyzed_matches_count": len(matches),
        "reliable_matches_count": main_combo["picks_count"] if main_combo else len(pool),
        "confidence_threshold": threshold,
        "min_combined_odds": None,
        "max_combined_odds": max_odds,
        "max_daily_picks": max_picks,
        "selection_strategy": "smart_ai_log_optimizer",
        "status": "picks_found",
        "message_fr": msg_fr,
        "message_en": msg_en,
        "is_snapshot": False,
        "frozen_at": None,
        "main_combo": main_combo,
        "combo_15_25": combo_15_25,
        "combo_25_35": combo_25_35,
        "combo_100_plus": combo_100_plus,
        "safe_combo": safe_combo,
        "data_mode": data_mode,
    }

    # Fige définitivement la journée dès qu'on est le jour J (ou passé si jamais absent)
    if target_date_str <= today_str:
        frozen_at = _save_daily_snapshot(db, result)
        if frozen_at is not None:
            result["is_snapshot"] = True
            result["frozen_at"] = frozen_at

    return result
