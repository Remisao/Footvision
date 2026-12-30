"""Tâche planifiée quotidienne (exécutée par GitHub Actions).

Usage :
    python -m app.jobs.sync_daily
"""

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.database import SessionLocal, init_db
from app.models.db_models import Match
from app.services.ingestion.cache import purge_expired_cache
from app.services.ingestion.football_data_co_uk import CO_UK_LEAGUE_CODES, sync_recent_co_uk_seasons
from app.services.ingestion.football_data_org import FootballDataOrgClient, deduplicate_teams
from app.services.ingestion.logos import (
    backfill_logos_from_thesportsdb,
    sync_logos_from_football_crests,
    sync_logos_from_josearroyave,
    sync_logos_from_sitemap,
)
from app.services.ingestion.odds_api import OddsApiClient
from app.services.ingestion.openfootball import sync_openfootball_upcoming
from app.services.ingestion.weather_open_meteo import fetch_match_weather
from app.services.modeling.predictor import prediction_service
from app.services.prediction_tracker import settle_finished_predictions, snapshot_upcoming_predictions

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def main() -> None:
    init_db()
    db = SessionLocal()
    try:
        purged = purge_expired_cache(db)
        logger.info("Cache expiré nettoyé : %d entrées", purged)

        fd_client = FootballDataOrgClient()
        fd_client.upsert_competitions(db)
        merged_before = deduplicate_teams(db)
        if merged_before:
            logger.info("Doublons d'équipes fusionnés (avant synchro) : %d", merged_before)
        if fd_client.is_configured:
            logger.info("Synchronisation football-data.org en cours...")
            stats = fd_client.sync_all_free_competitions(db)
            logger.info("Résultat synchro football-data.org : %s", stats)
        else:
            logger.warning("FOOTBALL_DATA_API_TOKEN absent : synchro live ignorée.")

        # Rafraîchit les résultats 2026-27 de football-data.co.uk (Écosse, Belgique, Turquie, Grèce, 2es div.)
        couk_stats = sync_recent_co_uk_seasons(db, list(CO_UK_LEAGUE_CODES.keys()), ["2627"])
        logger.info("Résultat synchro résultats CSV 2627 : %s", couk_stats)

        # Calendriers publics CC0 (openfootball) pour les prochains matchs Écosse / Turquie / Grèce / Suisse / Tchéquie
        of_stats = sync_openfootball_upcoming(db, days_ahead=35)
        logger.info("Résultat synchro openfootball : %s", of_stats)

        # Enrichissement légal des logos manquants (3 dépôts ouverts + repli prudent TheSportsDB)
        try:
            logo_stats = sync_logos_from_sitemap(db)
            logger.info("Logos football-logos.cc : %s", logo_stats)
        except Exception as exc:
            logger.warning("Erreur logos football-logos.cc : %s", exc)
        try:
            crests_stats = sync_logos_from_football_crests(db)
            logger.info("Logos football-crests : %s", crests_stats)
        except Exception as exc:
            logger.warning("Erreur logos football-crests : %s", exc)
        try:
            jose_stats = sync_logos_from_josearroyave(db)
            logger.info("Logos JoseArroyave (MIT SVG) : %s", jose_stats)
        except Exception as exc:
            logger.warning("Erreur logos JoseArroyave : %s", exc)
        try:
            tsdb_logos = backfill_logos_from_thesportsdb(db, max_teams=20, delay_sec=3.5)
            logger.info("Logos TheSportsDB : %d ajoutés", tsdb_logos)
        except Exception as exc:
            logger.warning("Erreur logos TheSportsDB : %s", exc)

        odds_client = OddsApiClient()
        if odds_client.is_configured:
            from app.config import get_settings
            odds_leagues = [c.strip().upper() for c in get_settings().odds_api_leagues.split(",") if c.strip()]
            for code in odds_leagues:
                try:
                    n_odds = odds_client.fetch_league_odds(db, code)
                    if n_odds:
                        logger.info("Cotes %s (%s) : %d snapshots enregistrés", code, odds_client.preferred_bookmaker, n_odds)
                except Exception as exc:
                    logger.warning("Erreur cotes %s : %s", code, exc)

        # Météo Open-Meteo pour les matchs des 3 prochains jours (gratuit, sans clé)
        now = datetime.now(timezone.utc)
        soon = now + timedelta(days=3)
        upcoming_soon = db.scalars(
            select(Match)
            .options(joinedload(Match.home_team))
            .where(Match.status.in_(["SCHEDULED", "TIMED"]), Match.kickoff_at >= now, Match.kickoff_at <= soon)
            .limit(35)
        ).unique().all()
        weather_count = 0
        for m in upcoming_soon:
            if fetch_match_weather(db, m):
                weather_count += 1
        logger.info("Météo mise à jour pour %d matchs", weather_count)

        # Règlement des pronostics passés + figeage des prochains matchs
        settled = settle_finished_predictions(db)
        prediction_service.invalidate_state()
        prediction_service.ensure_model_and_state(db)
        created = snapshot_upcoming_predictions(db, limit=200)
        logger.info("Pronostics réglés : %d | Nouveaux pronostics figés : %d", settled, created)

        # Fige définitivement les combinés « Pari du jour » du jour (consultables des mois plus tard avec ✓ / ✗)
        from app.services.daily_picks import generate_daily_picks
        dp_res = generate_daily_picks(db)
        logger.info(
            "Archive Pari du jour (%s) : status=%s, is_snapshot=%s, matchs=%d",
            dp_res.get("date"),
            dp_res.get("status"),
            dp_res.get("is_snapshot"),
            dp_res.get("analyzed_matches_count", 0),
        )
    finally:
        db.close()


if __name__ == "__main__":
    main()
