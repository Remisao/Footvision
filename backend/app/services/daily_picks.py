"""Logique du 'Pari du jour' : fiabilité maximale, cote cible [5 ; 15], max 20 matchs (sans blocage à 80 %)."""

from datetime import datetime, timedelta, timezone
from math import log, prod
from typing import List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.config import get_settings
from app.models.db_models import Match
from app.services.modeling.predictor import prediction_service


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


def _build_main_combo_with_range(
    candidates: List[dict],
    min_odds: float,
    max_odds: Optional[float],
    max_picks: int,
    swap_min_prob: float = 0.65,
    label: str = "main",
    floor_tiers: Optional[Tuple[float, ...]] = None,
) -> Optional[dict]:
    """Construit un combiné de max 20 matchs en maximisant les probabilités calibrées.

    1. Sélectionne d'abord les paris les plus probables (triés par fiabilité décroissante),
       sans dépasser max_odds (si défini).
    2. Si la cote totale est < min_odds, remplace progressivement certains paris par
       d'autres marchés DU MÊME MATCH selon les paliers de probabilité décroissants,
       en minimisant la perte de probabilité par gain de cote.
    """
    if not candidates:
        return None

    effective_max = max_odds if max_odds is not None else 100000.0
    selected: List[dict] = []
    current_odds = 1.0
    for item in candidates:
        odd = float(item["pick"]["odds"] or 1.05)
        if len(selected) < max_picks and current_odds * odd <= effective_max:
            selected.append({
                "match": item,
                "pick": item["pick"],
            })
            current_odds *= odd

    if not selected:
        return None

    # Phase 2 : ajustement progressif vers min_odds en privilégiant toujours la fiabilité maximale.
    if floor_tiers is not None:
        tiers = list(floor_tiers)
    else:
        tiers = []
        for t_floor in (0.80, 0.72, swap_min_prob):
            if t_floor >= swap_min_prob and t_floor not in tiers:
                tiers.append(t_floor)
        if swap_min_prob not in tiers:
            tiers.append(swap_min_prob)

    for floor in tiers:
        guard = 0
        while current_odds < min_odds and guard < 120:
            guard += 1
            best_swap = None
            best_cost = float("inf")

            for idx, slot in enumerate(selected):
                cur_pick = slot["pick"]
                cur_odd = float(cur_pick["odds"] or 1.05)
                cur_prob = float(cur_pick["calibrated_probability"])

                for alt in slot["match"]["eligible_options"]:
                    alt_odd = float(alt["odds"] or 1.05)
                    alt_prob = float(alt["calibrated_probability"])
                    if alt_prob < floor:
                        continue
                    if alt_odd <= cur_odd + 0.009:
                        continue
                    new_total = (current_odds / cur_odd) * alt_odd
                    if new_total > effective_max:
                        continue
                    # Sur les combinés ouverts (ex. 100+), évite un saut inutilement énorme au-delà de min_odds
                    eff_gain_ratio = (min(new_total, min_odds * 1.35) / current_odds) if max_odds is None and new_total > min_odds else (alt_odd / cur_odd)
                    if eff_gain_ratio <= 1.0:
                        continue
                    gain = log(eff_gain_ratio)
                    prob_drop = max(0.0, cur_prob - alt_prob)
                    cost = prob_drop / gain
                    if cost < best_cost:
                        best_cost = cost
                        best_swap = (idx, alt, new_total)

            if best_swap is None:
                break
            swap_idx, swap_alt, new_total = best_swap
            selected[swap_idx]["pick"] = swap_alt
            current_odds = new_total
        if current_odds >= min_odds:
            break

    # Trie l'affichage final du plus probable au moins probable
    selected.sort(key=lambda s: float(s["pick"]["calibrated_probability"]), reverse=True)

    picks_out = []
    for slot in selected:
        item = slot["match"]
        chosen = slot["pick"]
        expl_fr, expl_en = _align_explanation(item["base_expl_fr"], item["base_expl_en"], chosen)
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
        })

    real_prob = float(prod(p["pick"]["calibrated_probability"] for p in picks_out))
    includes_est = any(bool(p["pick"]["odds_is_estimated"]) for p in picks_out)
    return {
        "label": label,
        "picks_count": len(picks_out),
        "combined_odds": round(current_odds, 2),
        "odds_includes_estimates": includes_est,
        "real_combined_probability": round(real_prob, 6),
        "min_odds": min_odds,
        "max_odds": max_odds,
        "min_odds_met": round(current_odds, 2) >= min_odds,
        "picks": picks_out,
    }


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
            })
            current_odds *= odd

    if not selected:
        return None
    real_prob = float(prod(p["pick"]["calibrated_probability"] for p in selected))
    includes_est = any(bool(p["pick"]["odds_is_estimated"]) for p in selected)
    return {
        "label": "safe",
        "picks_count": len(selected),
        "combined_odds": round(current_odds, 2),
        "odds_includes_estimates": includes_est,
        "real_combined_probability": round(real_prob, 6),
        "min_odds": None,
        "max_odds": max_odds,
        "min_odds_met": True,
        "picks": selected,
    }


def generate_daily_picks(db: Session, target_date_str: Optional[str] = None) -> dict:
    """Analyse tous les matchs du jour et sélectionne les probabilités les plus élevées possibles."""
    settings = get_settings()
    if target_date_str:
        day_start = datetime.strptime(target_date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    else:
        now = datetime.now(timezone.utc)
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        target_date_str = day_start.strftime("%Y-%m-%d")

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
    swap_min_prob = settings.combo_swap_min_prob
    min_odds = settings.min_combined_odds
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

    # Trie strictement par probabilité calibrée décroissante (les plus fiables en premier)
    candidates.sort(key=lambda x: x["pick"]["calibrated_probability"], reverse=True)
    top_candidates = candidates[:max_picks]

    if not top_candidates:
        return {
            "date": target_date_str,
            "analyzed_matches_count": len(matches),
            "reliable_matches_count": 0,
            "confidence_threshold": threshold,
            "min_combined_odds": min_odds,
            "max_combined_odds": max_odds,
            "max_daily_picks": max_picks,
            "status": "no_reliable_picks",
            "message_fr": f"Aucun match programmé pour le {target_date_str} dans les championnats suivis.",
            "message_en": f"No matches scheduled on {target_date_str} across tracked leagues.",
            "main_combo": None,
            "combo_15_25": None,
            "combo_25_35": None,
            "combo_100_plus": None,
            "safe_combo": None,
            "data_mode": data_mode,
        }

    main_combo = _build_main_combo_with_range(
        top_candidates,
        min_odds=min_odds,
        max_odds=max_odds,
        max_picks=max_picks,
        swap_min_prob=swap_min_prob,
        label="main",
    )
    combo_15_25 = _build_main_combo_with_range(
        top_candidates,
        min_odds=15.0,
        max_odds=25.0,
        max_picks=max_picks,
        label="range_15_25",
        floor_tiers=(0.80, 0.72, 0.65, 0.55),
    )
    combo_25_35 = _build_main_combo_with_range(
        top_candidates,
        min_odds=25.0,
        max_odds=35.0,
        max_picks=max_picks,
        label="range_25_35",
        floor_tiers=(0.80, 0.72, 0.65, 0.55, 0.45),
    )
    combo_100_plus = _build_main_combo_with_range(
        top_candidates,
        min_odds=100.0,
        max_odds=None,
        max_picks=max_picks,
        label="high_100_plus",
        floor_tiers=(0.80, 0.72, 0.65, 0.55, 0.45, 0.35),
    )
    safe_combo = _build_safe_combo(top_candidates, max_odds=max_odds, max_legs=settings.safe_combo_max)

    if main_combo and not main_combo["min_odds_met"]:
        msg_fr = (
            f"{len(top_candidates)} match(s) sélectionné(s) par ordre de probabilité décroissante sur {len(matches)} analysé(s). "
            f"La cote minimale de {min_odds:.2f} n'est pas atteignable tout en gardant des options à haute fiabilité "
            f"(maximum obtenu : {main_combo['combined_odds']:.2f})."
        )
        msg_en = (
            f"{len(top_candidates)} match(es) ranked by highest probability out of {len(matches)} analyzed. "
            f"Minimum odds of {min_odds:.2f} cannot be reached while keeping high-probability options "
            f"(max achieved: {main_combo['combined_odds']:.2f})."
        )
    else:
        msg_fr = (
            f"{len(top_candidates)} match(s) classé(s) du plus probable au moins probable sur {len(matches)} analysé(s). "
            f"Quatre paliers de cote proposés : 5–15, 15–25, 25–35 et 100+ (max {max_picks} matchs). "
            f"Rappel : la probabilité réelle d'un combiné chute fortement dès que la cote augmente."
        )
        msg_en = (
            f"{len(top_candidates)} match(es) ranked from highest to lowest probability out of {len(matches)} analyzed. "
            f"Four odds tiers provided: 5–15, 15–25, 25–35, and 100+ (max {max_picks} legs). "
            f"Reminder: combined probability drops sharply as target odds increase."
        )

    return {
        "date": target_date_str,
        "analyzed_matches_count": len(matches),
        "reliable_matches_count": len(top_candidates),
        "confidence_threshold": threshold,
        "min_combined_odds": min_odds,
        "max_combined_odds": max_odds,
        "max_daily_picks": max_picks,
        "status": "picks_found",
        "message_fr": msg_fr,
        "message_en": msg_en,
        "main_combo": main_combo,
        "combo_15_25": combo_15_25,
        "combo_25_35": combo_25_35,
        "combo_100_plus": combo_100_plus,
        "safe_combo": safe_combo,
        "data_mode": data_mode,
    }
