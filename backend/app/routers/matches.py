"""Endpoint d'analyse détaillée d'un match."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.models.db_models import Match
from app.schemas.api_schemas import MatchAnalysisResponse
from app.services.modeling.predictor import prediction_service

router = APIRouter(prefix="/matches", tags=["Matchs"])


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
