"""Endpoint de santé et métadonnées de l'API."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.models.db_models import Match, ModelRun, Team
from app.schemas.api_schemas import HealthResponse

router = APIRouter(tags=["Santé"])


@router.get("/health", response_model=HealthResponse, summary="État de l'API et de la base")
def health_check(db: Session = Depends(get_db)) -> HealthResponse:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    total_teams = db.scalar(select(func.count(Team.id))) or 0
    total_matches = db.scalar(select(func.count(Match.id))) or 0
    upcoming_matches = (
        db.scalar(
            select(func.count(Match.id)).where(
                Match.status.in_(["SCHEDULED", "TIMED"]),
                Match.kickoff_at >= now,
            )
        )
        or 0
    )
    live_count = db.scalar(select(func.count(Match.id)).where(Match.is_demo.is_(False))) or 0
    last_updated = db.scalar(select(func.max(Match.updated_at)))
    active_run = db.scalar(select(ModelRun).where(ModelRun.is_active.is_(True)).order_by(desc(ModelRun.trained_at)))

    return HealthResponse(
        status="ok",
        app_name=settings.app_name,
        version=settings.app_version,
        data_mode="live" if live_count > 0 else "demo",
        last_updated_at=last_updated,
        active_model_version=active_run.version if active_run else None,
        confidence_threshold=settings.confidence_threshold if settings.enforce_confidence_threshold else 0.0,
        total_teams=int(total_teams),
        total_matches=int(total_matches),
        upcoming_matches=int(upcoming_matches),
        odds_api_configured=bool(settings.odds_api_key.strip()),
        odds_preferred_bookmaker=settings.odds_preferred_bookmaker.strip().lower() or "betclic_fr",
        disclaimer_fr=(
            "Les pronostics sont des estimations statistiques, pas des garanties. "
            "Ne misez que ce que vous pouvez perdre."
        ),
        disclaimer_en=(
            "Predictions are statistical estimates, not guarantees. "
            "Only stake what you can afford to lose."
        ),
    )
