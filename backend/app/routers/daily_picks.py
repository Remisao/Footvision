"""Endpoint du Pari du jour (optimiseur libre sur les intervalles 5–15, 15–25, 25–35 et 100+)."""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.api_schemas import DailyHistoryResponse, DailyPicksResponse
from app.services.daily_picks import generate_daily_picks, list_daily_picks_history

router = APIRouter(prefix="/daily-picks", tags=["Pari du jour"])


@router.get("/history", response_model=DailyHistoryResponse, summary="Historique archivé des paris du jour et résultats")
def get_daily_picks_history(
    limit: int = Query(default=365, ge=1, le=1000, description="Nombre maximal de journées archivées"),
    db: Session = Depends(get_db),
) -> DailyHistoryResponse:
    return DailyHistoryResponse(**list_daily_picks_history(db, limit=limit))


@router.get("", response_model=DailyPicksResponse, summary="Sélection libre du jour (archivée, notée ✓/✗ après match)")
def get_daily_picks(
    date: Optional[str] = Query(
        default=None,
        pattern=r"^\d{4}-\d{2}-\d{2}$",
        description="Date UTC au format YYYY-MM-DD (défaut : aujourd'hui)",
    ),
    db: Session = Depends(get_db),
) -> DailyPicksResponse:
    try:
        result = generate_daily_picks(db, target_date_str=date)
        return DailyPicksResponse(**result)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
