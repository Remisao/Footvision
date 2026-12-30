"""Endpoints de recherche d'équipes et des 5 prochains matchs."""

from datetime import datetime, timezone
from typing import List

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import asc, or_, select
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.models.db_models import Match, Team, TeamAlias
from app.schemas.api_schemas import MatchAnalysisResponse, TeamSummary, UpcomingMatchesResponse
from app.services.modeling.predictor import prediction_service

router = APIRouter(prefix="/teams", tags=["Équipes"])


@router.get("/search", response_model=List[TeamSummary], summary="Autocomplétion des équipes (tous pays)")
def search_teams(
    q: str = Query(default="", max_length=80, description="Nom ou abréviation d'équipe"),
    limit: int = Query(default=12, ge=1, le=30),
    db: Session = Depends(get_db),
) -> List[TeamSummary]:
    query_str = q.strip()
    if not query_str:
        # Retourne les équipes les mieux classées Elo si la recherche est vide
        teams = db.scalars(select(Team).order_by(Team.elo_rating.desc()).limit(limit)).all()
    else:
        pattern = f"%{query_str}%"
        alias_sub = select(TeamAlias.team_id).where(TeamAlias.alias.ilike(pattern))
        teams = db.scalars(
            select(Team)
            .where(
                or_(
                    Team.name.ilike(pattern),
                    Team.short_name.ilike(pattern),
                    Team.country.ilike(pattern),
                    Team.id.in_(alias_sub),
                )
            )
            .order_by(Team.elo_rating.desc())
            .limit(limit)
        ).all()

    return [
        TeamSummary(
            id=t.id,
            name=t.name,
            short_name=t.short_name,
            country=t.country,
            logo_url=t.logo_url,
            elo_rating=round(float(t.elo_rating), 1),
            stadium_name=t.stadium_name,
            is_demo=t.is_demo,
        )
        for t in teams
    ]


@router.get(
    "/{team_id}/upcoming",
    response_model=UpcomingMatchesResponse,
    summary="Les 5 prochains matchs d'une équipe avec pronostics complets",
)
def get_team_upcoming_matches(
    team_id: int,
    limit: int = Query(default=5, ge=1, le=10),
    db: Session = Depends(get_db),
) -> UpcomingMatchesResponse:
    team = db.get(Team, team_id)
    if team is None:
        raise HTTPException(status_code=404, detail="Équipe introuvable.")

    now = datetime.now(timezone.utc)
    matches = db.scalars(
        select(Match)
        .options(
            joinedload(Match.competition),
            joinedload(Match.home_team),
            joinedload(Match.away_team),
            joinedload(Match.odds_snapshots),
        )
        .where(
            or_(Match.home_team_id == team_id, Match.away_team_id == team_id),
            Match.status.in_(["SCHEDULED", "TIMED"]),
            Match.kickoff_at >= now,
        )
        .order_by(asc(Match.kickoff_at))
        .limit(limit)
    ).unique().all()

    analyses = [
        MatchAnalysisResponse(**prediction_service.analyze_match(db, m, is_home_for_search=(m.home_team_id == team_id)))
        for m in matches
    ]

    return UpcomingMatchesResponse(
        team=TeamSummary(
            id=team.id,
            name=team.name,
            short_name=team.short_name,
            country=team.country,
            logo_url=team.logo_url,
            elo_rating=round(float(team.elo_rating), 1),
            stadium_name=team.stadium_name,
            is_demo=team.is_demo,
        ),
        count=len(analyses),
        matches=analyses,
    )
