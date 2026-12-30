"""Endpoint du Pari du jour (probabilités maximales, cote cible 5–15, max 20 matchs)."""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.api_schemas import DailyPicksResponse
from app.services.daily_picks import generate_daily_picks

router = APIRouter(prefix="/daily-picks", tags=["Pari du jour"])


@router.get("", response_model=DailyPicksResponse, summary="Sélection du jour (max 20 matchs, fiabilité maximale, cote 5–15)")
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
