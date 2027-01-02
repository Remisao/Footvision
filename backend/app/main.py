"""Point d'entrée de l'API REST FastAPI (avec documentation OpenAPI sur /docs)."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import func, select

from app.config import get_settings
from app.database import SessionLocal, init_db
from app.models.db_models import Match, ModelRun
from app.routers import agent, daily_picks, health, matches, stats, teams
from app.services.ingestion.football_data_org import backfill_competition_logos
from app.services.ingestion.seed_data import seed_demo_database
from app.services.modeling.predictor import prediction_service
from app.services.prediction_tracker import (
    seed_backtest_history_for_demo,
    snapshot_upcoming_predictions,
)

settings = get_settings()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialise la base et charge/entraîne le modèle de démarrage si nécessaire."""
    init_db()
    db = SessionLocal()
    try:
        backfill_competition_logos(db)
        has_matches = (db.scalar(select(func.count(Match.id))) or 0) > 0
        if not has_matches and settings.auto_seed_demo:
            seed_demo_database(db)

        has_model = (db.scalar(select(func.count(ModelRun.id))) or 0) > 0
        total_matches = db.scalar(select(func.count(Match.id))) or 0
        if total_matches >= 80 and not has_model:
            run = prediction_service.retrain_from_db(db)
            if settings.auto_seed_demo:
                seed_backtest_history_for_demo(db, run)
            snapshot_upcoming_predictions(db, limit=60)
        elif total_matches > 0:
            prediction_service.ensure_model_and_state(db)
    finally:
        db.close()
    yield


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description=(
        "API REST de prédiction football combinant Dixon-Coles (Poisson corrigé), "
        "ratings Elo et LightGBM calibré. Les pronostics sont des estimations statistiques, "
        "pas des garanties. Chaque match affiche l'option à la plus haute probabilité calibrée."
    ),
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)

# Montage des routes REST v1
app.include_router(health.router, prefix=settings.api_prefix)
app.include_router(teams.router, prefix=settings.api_prefix)
app.include_router(matches.router, prefix=settings.api_prefix)
app.include_router(daily_picks.router, prefix=settings.api_prefix)
app.include_router(stats.router, prefix=settings.api_prefix)
app.include_router(agent.router, prefix=settings.api_prefix)


@app.get("/", include_in_schema=False)
def root():
    return {
        "app": settings.app_name,
        "docs": "/docs",
        "health": f"{settings.api_prefix}/health",
    }
