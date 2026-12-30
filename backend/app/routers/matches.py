"""Endpoint d'analyse détaillée d'un match."""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.models.db_models import Match
from app.schemas.api_schemas import LiveBoardResponse, MatchAnalysisResponse
from app.services.live_scores import get_live_board
from app.services.modeling.predictor import prediction_service

router = APIRouter(prefix="/matches", tags=["Matchs"])


@router.get("/live", response_model=LiveBoardResponse, summary="Scores en direct, stats et alertes du jour")
def get_live_matches(
    date: Optional[str] = Query(default=None, description="Date UTC YYYY-MM-DD"),
    db: Session = Depends(get_db),
) -> LiveBoardResponse:
    if date is not None:
        from datetime import datetime
        try:
            datetime.strptime(date, "%Y-%m-%d")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Format de date invalide (attendu YYYY-MM-DD).") from exc
    result = get_live_board(db, target_date_str=date)
    return LiveBoardResponse(**result)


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
