"""Logique du 'Pari du jour' avec seuil >= 80 % et cote combinée maximale <= 5."""

from datetime import datetime, timedelta, timezone
from math import prod
from typing import List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.config import get_settings
from app.models.db_models import Match
from app.services.modeling.predictor import prediction_service


def _pick_best_informative_market(analysis: dict, threshold: float) -> Optional[dict]:
    """Sélectionne le pari le plus probable tous marchés confondus (>= threshold).

    Pour éviter les paris triviaux sans intérêt pratique (ex: Plus de 0,5 but à 96% cote 1.04)
    uniquement s'il existe une autre option >= threshold plus informative, on préfère
    un marché avec cote >= 1.08 quand disponible, tout en gardant le meilleur sinon.
    """
    m = analysis["markets"]
    all_opts = (
        m["one_x_two"]
        + m["double_chance"]
        + m["over_under"]
        + m["btts"]
        + m["handicap"]
        + m["corners"]
        + m["cards"]
    )
    eligible = [o for o in all_opts if o["calibrated_probability"] >= threshold]
    if not eligible:
        return None
    non_trivial = [o for o in eligible if (o["odds"] or 1.0) >= 1.08]
    pool = non_trivial if non_trivial else eligible
    pool.sort(key=lambda o: o["calibrated_probability"], reverse=True)
    return pool[0]


def _build_combo(picks: List[dict], max_odds: float, label: str) -> Optional[dict]:
    if not picks:
        return None
    selected: List[dict] = []
    current_odds = 1.0
    for item in picks:
        odd = float(item["pick"]["odds"] or 1.10)
        if current_odds * odd <= max_odds:
            selected.append(item)
            current_odds *= odd
        if len(selected) >= 10:
            break

    if not selected:
        # Si même le 1er pari dépasse max_odds (improbable à >=80%), on ne force pas la contrainte
        return None

    real_prob = float(prod(p["pick"]["calibrated_probability"] for p in selected))
    includes_est = any(bool(p["pick"]["odds_is_estimated"]) for p in selected)
    return {
        "label": label,
        "picks_count": len(selected),
        "combined_odds": round(current_odds, 2),
        "odds_includes_estimates": includes_est,
        "real_combined_probability": round(real_prob, 4),
        "picks": selected,
    }


def generate_daily_picks(db: Session, target_date_str: Optional[str] = None) -> dict:
    """Analyse tous les matchs du jour et construit le combiné principal + sécurisé."""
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
    threshold = settings.confidence_threshold
    max_odds = settings.max_combined_odds

    candidates: List[dict] = []
    for match in matches:
        analysis = prediction_service.analyze_match(db, match)
        best_opt = _pick_best_informative_market(analysis, threshold)
        if best_opt is None:
            continue
        pct = round(best_opt["calibrated_probability"] * 100)
        expl_fr = analysis["explanation_fr"]
        expl_en = analysis["explanation_en"]
        orig_best = analysis.get("best_bet")
        if orig_best and (orig_best["market"] != best_opt["market"] or orig_best["selection"] != best_opt["selection"]):
            expl_fr = expl_fr.split("Marché retenu :")[0].strip() + f" Marché retenu : {best_opt['label_fr']} (probabilité calibrée : {pct} %)."
            expl_en = expl_en.split("Top selection:")[0].strip() + f" Top selection: {best_opt['label_en']} (calibrated probability: {pct}%)."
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
            "expected_home_goals": analysis["context"]["expected_home_goals"],
            "expected_away_goals": analysis["context"]["expected_away_goals"],
            "explanation_fr": expl_fr,
            "explanation_en": expl_en,
            "is_demo": match.is_demo,
        })

    # Trie par probabilité calibrée décroissante pour privilégier les plus fiables
    candidates.sort(key=lambda x: x["pick"]["calibrated_probability"], reverse=True)
    top_candidates = candidates[: settings.max_daily_picks]

    if not top_candidates:
        return {
            "date": target_date_str,
            "analyzed_matches_count": len(matches),
            "reliable_matches_count": 0,
            "confidence_threshold": threshold,
            "max_combined_odds": max_odds,
            "status": "no_reliable_picks",
            "message_fr": (
                f"Aucun match du {target_date_str} n'atteint le seuil de confiance de "
                f"{int(threshold * 100)} % ({len(matches)} match(s) analysé(s)). Mieux vaut s'abstenir."
            ),
            "message_en": (
                f"No match on {target_date_str} reaches the {int(threshold * 100)}% confidence "
                f"threshold ({len(matches)} match(es) analyzed). Skipping today is recommended."
            ),
            "main_combo": None,
            "safe_combo": None,
            "data_mode": data_mode,
        }

    main_combo = _build_combo(top_candidates, max_odds=max_odds, label="main")
    safe_slice = top_candidates[: settings.safe_combo_max]
    safe_combo = (
        _build_combo(safe_slice, max_odds=max_odds, label="safe")
        if len(safe_slice) >= settings.safe_combo_min
        else _build_combo(top_candidates[: len(safe_slice)], max_odds=max_odds, label="safe")
    )

    msg_fr = (
        f"{len(candidates)} match(s) dépassent {int(threshold * 100)} % de probabilité calibrée "
        f"sur {len(matches)} analysé(s). Attention : la probabilité réelle d'un combiné baisse "
        f"vite avec le nombre de sélections."
    )
    msg_en = (
        f"{len(candidates)} match(es) exceed {int(threshold * 100)}% calibrated probability "
        f"out of {len(matches)} analyzed. Reminder: combined probability drops quickly as you add legs."
    )

    return {
        "date": target_date_str,
        "analyzed_matches_count": len(matches),
        "reliable_matches_count": len(candidates),
        "confidence_threshold": threshold,
        "max_combined_odds": max_odds,
        "status": "picks_found",
        "message_fr": msg_fr,
        "message_en": msg_en,
        "main_combo": main_combo,
        "safe_combo": safe_combo,
        "data_mode": data_mode,
    }
