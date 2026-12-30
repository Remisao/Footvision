"""Tâche planifiée hebdomadaire d'import historique CSV et de ré-entraînement ML.

Usage :
    python -m app.jobs.train_models
    python -m app.jobs.train_models --fetch-csv --seasons 2324 2425 2526
"""

import argparse
import logging

from app.database import SessionLocal, init_db
from app.services.ingestion.football_data_co_uk import (
    CO_UK_LEAGUE_CODES,
    EXTRA_LEAGUE_CODES,
    sync_extra_co_uk_leagues,
    sync_recent_co_uk_seasons,
)
from app.services.ingestion.football_data_org import FootballDataOrgClient
from app.services.ingestion.openfootball import sync_openfootball_world_results
from app.services.modeling.predictor import prediction_service

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def main() -> None:
    parser = argparse.ArgumentParser(description="Entraîne et backteste l'ensemble Dixon-Coles + Elo + LightGBM")
    parser.add_argument("--fetch-csv", action="store_true", help="Télécharger les CSV principaux football-data.co.uk")
    parser.add_argument("--fetch-extra", action="store_true", help="Télécharger les CSV mondiaux extra (ARG, BRA, NOR, RUS, etc.)")
    parser.add_argument("--fetch-world", action="store_true", help="Importer les ligues africaines et mondiales openfootball CC0")
    parser.add_argument("--min-year", type=int, default=2023, help="Année minimale pour les CSV extra (évite de saturer Neon)")
    parser.add_argument("--seasons", nargs="+", default=["2324", "2425", "2526"], help="Codes saisons (ex: 2425)")
    parser.add_argument("--calibration", choices=["platt", "isotonic"], default="platt")
    args = parser.parse_args()

    init_db()
    db = SessionLocal()
    try:
        if args.fetch_csv or args.fetch_extra or args.fetch_world:
            FootballDataOrgClient().upsert_competitions(db)
        if args.fetch_csv:
            summary = sync_recent_co_uk_seasons(db, list(CO_UK_LEAGUE_CODES.keys()), args.seasons)
            logger.info("Import football-data.co.uk principal terminé : %s", summary)
        if args.fetch_extra:
            extra_summary = sync_extra_co_uk_leagues(db, list(EXTRA_LEAGUE_CODES.keys()), min_year=args.min_year)
            logger.info("Import football-data.co.uk extra terminé : %s", extra_summary)
        if args.fetch_world:
            world_summary = sync_openfootball_world_results(db)
            logger.info("Import openfootball world terminé : %s", world_summary)

        run = prediction_service.retrain_from_db(db, calibration_method=args.calibration)
        logger.info(
            "Modèle %s entraîné | Train=%d Test=%d | Brier 1X2=%.4f LogLoss=%.4f | Brier O2.5=%.4f",
            run.version,
            run.train_matches_count,
            run.test_matches_count,
            run.brier_score_1x2 or -1,
            run.log_loss_1x2 or -1,
            run.brier_score_over25 or -1,
        )
    finally:
        db.close()


if __name__ == "__main__":
    main()
