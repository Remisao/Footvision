"""Endpoint des statistiques réelles et de calibration de l'application."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.api_schemas import AppStatsResponse
from app.services.prediction_tracker import compute_app_stats

router = APIRouter(prefix="/stats", tags=["Statistiques"])


@router.get("", response_model=AppStatsResponse, summary="Historique réel, taux de réussite et calibration")
def get_app_stats(db: Session = Depends(get_db)) -> AppStatsResponse:
    return AppStatsResponse(**compute_app_stats(db))
