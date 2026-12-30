"""Endpoint d'analyse détaillée d'un match."""

from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.models.db_models import Match
from app.schemas.api_schemas import (
    BrowseCompetitionGroup,
    BrowseCountryGroup,
    BrowseMatchItem,
    FixturesBrowseResponse,
    LiveBoardResponse,
    MatchAnalysisResponse,
)
from app.services.live_scores import get_live_board
from app.services.modeling.predictor import prediction_service

router = APIRouter(prefix="/matches", tags=["Matchs"])


@router.get("/live", response_model=LiveBoardResponse, summary="Scores en direct, stats et alertes du jour")
def get_live_matches(
    date: Optional[str] = Query(default=None, description="Date UTC YYYY-MM-DD"),
    db: Session = Depends(get_db),
) -> LiveBoardResponse:
    if date is not None:
        try:
            datetime.strptime(date, "%Y-%m-%d")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Format de date invalide (attendu YYYY-MM-DD).") from exc
    result = get_live_board(db, target_date_str=date)
    return LiveBoardResponse(**result)


@router.get("/browse", response_model=FixturesBrowseResponse, summary="Matchs groupés par pays et championnat (jour J à 4 semaines)")
def browse_fixtures(
    days: int = Query(default=28, ge=1, le=35, description="Fenêtre en jours à partir de la date de départ UTC"),
    date: Optional[str] = Query(default=None, description="Date de départ UTC YYYY-MM-DD"),
    db: Session = Depends(get_db),
) -> FixturesBrowseResponse:
    if date is not None:
        try:
            start_day = datetime.strptime(date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Format de date invalide (attendu YYYY-MM-DD).") from exc
    else:
        now = datetime.now(timezone.utc)
        start_day = datetime(now.year, now.month, now.day, tzinfo=timezone.utc)

    end_dt = start_day + timedelta(days=days)
    today_end = start_day + timedelta(days=1)

    rows = db.scalars(
        select(Match)
        .options(
            joinedload(Match.competition),
            joinedload(Match.home_team),
            joinedload(Match.away_team),
        )
        .where(
            Match.kickoff_at >= start_day,
            Match.kickoff_at < end_dt,
            Match.status != "CANCELLED",
        )
        .order_by(Match.kickoff_at.asc())
    ).all()

    # Agrège Pays -> Compétition -> Matchs en un seul passage
    country_buckets: Dict[str, Tuple[str, Dict[str, BrowseCompetitionGroup]]] = {}
    today_total = 0

    for m in rows:
        comp = m.competition
        ko = m.kickoff_at if m.kickoff_at.tzinfo else m.kickoff_at.replace(tzinfo=timezone.utc)
        is_today = start_day <= ko < today_end
        if is_today:
            today_total += 1

        c_name = comp.country or "Other"
        if c_name not in country_buckets:
            country_buckets[c_name] = (comp.region or "Other", {})
        comp_map = country_buckets[c_name][1]

        if comp.code not in comp_map:
            comp_map[comp.code] = BrowseCompetitionGroup(
                code=comp.code,
                name=comp.name,
                country=c_name,
                priority=int(comp.priority),
                logo_url=comp.logo_url,
                today_count=0,
                total_count=0,
                matches=[],
            )
        cg = comp_map[comp.code]
        cg.total_count += 1
        if is_today:
            cg.today_count += 1
        cg.matches.append(
            BrowseMatchItem(
                match_id=m.id,
                kickoff_at=ko,
                is_today=is_today,
                status=m.status,
                home_team=m.home_team.short_name or m.home_team.name,
                home_team_logo_url=m.home_team.logo_url,
                away_team=m.away_team.short_name or m.away_team.name,
                away_team_logo_url=m.away_team.logo_url,
                home_goals=m.home_goals,
                away_goals=m.away_goals,
            )
        )

    countries: List[BrowseCountryGroup] = []
    for c_name, (region, comp_map) in country_buckets.items():
        comps_sorted = sorted(comp_map.values(), key=lambda c: (c.priority, c.name.lower()))
        c_today = sum(c.today_count for c in comps_sorted)
        c_total = sum(c.total_count for c in comps_sorted)
        countries.append(
            BrowseCountryGroup(
                country=c_name,
                region=region,
                today_count=c_today,
                total_count=c_total,
                competitions=comps_sorted,
            )
        )

    # Pays actifs le jour J en tête, puis priorité compétition, puis volume de matchs
    countries.sort(
        key=lambda c: (
            0 if c.today_count > 0 else 1,
            min(comp.priority for comp in c.competitions),
            -c.total_count,
            c.country.lower(),
        )
    )

    return FixturesBrowseResponse(
        start_date=start_day.strftime("%Y-%m-%d"),
        days=days,
        total_matches=len(rows),
        today_matches=today_total,
        countries=countries,
    )


@router.get("/{match_id}/analysis", response_model=MatchAnalysisResponse, summary="Analyse complète d'un match")
def get_match_analysis(match_id: int, db: Session = Depends(get_db)) -> MatchAnalysisResponse:
    match = db.scalar(
        select(Match)
        .options(
            joinedload(Match.competition),
            joinedload(Match.home_team),
            joinedload(Match.away_team),
            joinedload(Match.odds_snapshots),
        )
        .where(Match.id == match_id)
    )
    if match is None:
        raise HTTPException(status_code=404, detail="Match introuvable.")

    result = prediction_service.analyze_match(db, match)
    return MatchAnalysisResponse(**result)
