"""Schéma de base de données relationnelle pour les matchs, modèles et pronostics."""

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utcnow() -> datetime:
    """Retourne la date/heure UTC actuelle sans ambiguïté de fuseau."""
    return datetime.now(timezone.utc)


class Competition(Base):
    """Championnat ou coupe suivi par l'application."""

    __tablename__ = "competitions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(16), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    country: Mapped[str] = mapped_column(String(80), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    region: Mapped[str] = mapped_column(String(40), default="Europe", nullable=False)
    logo_url: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)

    # Indicateurs honnêtes sur la couverture réelle des données
    has_halftime: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    has_corners: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    has_cards: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    has_shots: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    has_odds: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    has_referee: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    football_data_co_uk_code: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)

    matches: Mapped[list["Match"]] = relationship("Match", back_populates="competition")


class Team(Base):
    """Équipe de football normalisée entre plusieurs sources."""

    __tablename__ = "teams"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    external_id: Mapped[Optional[str]] = mapped_column(String(64), unique=True, nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    short_name: Mapped[str] = mapped_column(String(60), nullable=False)
    country: Mapped[str] = mapped_column(String(80), nullable=False, default="Unknown")
    stadium_name: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    stadium_lat: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    stadium_lon: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    logo_url: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    elo_rating: Mapped[float] = mapped_column(Float, default=1500.0, nullable=False)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    aliases: Mapped[list["TeamAlias"]] = relationship(
        "TeamAlias", back_populates="team", cascade="all, delete-orphan"
    )


class TeamAlias(Base):
    """Noms alternatifs d'une équipe (pour relier football-data.org et CSV)."""

    __tablename__ = "team_aliases"
    __table_args__ = (UniqueConstraint("alias", "source", name="uq_team_alias_source"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), nullable=False, index=True)
    alias: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(40), nullable=False, default="generic")

    team: Mapped["Team"] = relationship("Team", back_populates="aliases")


class Match(Base):
    """Match passé ou à venir avec scores et métadonnées contextuelles."""

    __tablename__ = "matches"
    __table_args__ = (
        Index("ix_matches_kickoff_status", "kickoff_at", "status"),
        Index("ix_matches_comp_season", "competition_id", "season"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    external_id: Mapped[Optional[str]] = mapped_column(String(80), unique=True, nullable=True, index=True)
    competition_id: Mapped[int] = mapped_column(ForeignKey("competitions.id"), nullable=False, index=True)
    season: Mapped[str] = mapped_column(String(16), nullable=False)
    matchday: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    kickoff_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(24), default="SCHEDULED", nullable=False, index=True)
    # Statuts : SCHEDULED, TIMED, IN_PLAY, FINISHED, POSTPONED, CANCELLED

    home_team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False, index=True)
    away_team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False, index=True)

    # Scores (null si le match n'est pas encore terminé)
    home_goals: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    away_goals: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    home_ht_goals: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    away_ht_goals: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    # Statistiques détaillées (remplies uniquement si la source les fournit)
    home_shots: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    away_shots: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    home_shots_on_target: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    away_shots_on_target: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    home_corners: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    away_corners: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    home_yellow_cards: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    away_yellow_cards: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    home_red_cards: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    away_red_cards: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    # Contexte additionnel
    referee_name: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    venue: Mapped[Optional[str]] = mapped_column(String(140), nullable=True)
    weather_summary: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    weather_temp_c: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    weather_precip_mm: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    weather_wind_kmh: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    source: Mapped[str] = mapped_column(String(40), default="seed_demo", nullable=False)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # Notes optionnelles (blessés / suspendus / coach) saisies manuellement ou via futur flux
    context_notes: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)

    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    competition: Mapped["Competition"] = relationship("Competition", back_populates="matches")
    home_team: Mapped["Team"] = relationship("Team", foreign_keys=[home_team_id])
    away_team: Mapped["Team"] = relationship("Team", foreign_keys=[away_team_id])
    odds_snapshots: Mapped[list["OddsSnapshot"]] = relationship(
        "OddsSnapshot", back_populates="match", cascade="all, delete-orphan"
    )
    predictions: Mapped[list["Prediction"]] = relationship(
        "Prediction", back_populates="match", cascade="all, delete-orphan"
    )


class OddsSnapshot(Base):
    """Instantané des cotes à un instant T pour suivre le mouvement du marché."""

    __tablename__ = "odds_snapshots"
    __table_args__ = (Index("ix_odds_match_market_time", "match_id", "market", "captured_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"), nullable=False, index=True)
    bookmaker: Mapped[str] = mapped_column(String(60), default="market_avg", nullable=False)
    market: Mapped[str] = mapped_column(String(40), nullable=False)
    selection: Mapped[str] = mapped_column(String(40), nullable=False)
    odds_value: Mapped[float] = mapped_column(Float, nullable=False)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    source: Mapped[str] = mapped_column(String(40), default="seed_demo", nullable=False)

    match: Mapped["Match"] = relationship("Match", back_populates="odds_snapshots")


class ModelRun(Base):
    """Historique des entraînements et métriques de backtest chronologique."""

    __tablename__ = "model_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    version: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    model_type: Mapped[str] = mapped_column(String(80), nullable=False)
    calibration_method: Mapped[str] = mapped_column(String(40), default="isotonic", nullable=False)
    trained_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    train_matches_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    test_matches_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # Qualité sur le backtest hors échantillon (walk-forward)
    brier_score_1x2: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    log_loss_1x2: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    brier_score_over25: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    log_loss_over25: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    brier_score_btts: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    calibration_buckets: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)
    metrics_by_market: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class ModelArtifact(Base):
    """Binaire compressé (zlib) du bundle ML stocké en DB pour les hébergeurs éphémères (Render Free)."""

    __tablename__ = "model_artifacts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    model_run_id: Mapped[int] = mapped_column(
        ForeignKey("model_runs.id", ondelete="CASCADE"), unique=True, nullable=False, index=True
    )
    version: Mapped[str] = mapped_column(String(64), nullable=False)
    compressed_joblib: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Prediction(Base):
    """Pronostic figé AVANT le coup d'envoi pour un audit honnête."""

    __tablename__ = "predictions"
    __table_args__ = (
        UniqueConstraint("match_id", "market", "selection", "model_version", name="uq_pred_match_market_sel_ver"),
        Index("ix_pred_recommended", "is_recommended", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"), nullable=False, index=True)
    model_run_id: Mapped[Optional[int]] = mapped_column(ForeignKey("model_runs.id"), nullable=True)
    model_version: Mapped[str] = mapped_column(String(64), default="dc-elo-lgbm-v1", nullable=False)
    market: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    selection: Mapped[str] = mapped_column(String(48), nullable=False)

    raw_probability: Mapped[float] = mapped_column(Float, nullable=False)
    calibrated_probability: Mapped[float] = mapped_column(Float, nullable=False)
    odds_at_prediction: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    odds_is_estimated: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_recommended: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_best_for_match: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    confidence_tier: Mapped[str] = mapped_column(String(24), default="moderate", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    match: Mapped["Match"] = relationship("Match", back_populates="predictions")
    outcome: Mapped[Optional["PredictionOutcome"]] = relationship(
        "PredictionOutcome", back_populates="prediction", uselist=False, cascade="all, delete-orphan"
    )


class PredictionOutcome(Base):
    """Résultat réel vérifié après la fin du match."""

    __tablename__ = "prediction_outcomes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    prediction_id: Mapped[int] = mapped_column(
        ForeignKey("predictions.id", ondelete="CASCADE"), unique=True, nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)  # won, lost, void
    settled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    actual_result_label: Mapped[str] = mapped_column(String(60), nullable=False)

    prediction: Mapped["Prediction"] = relationship("Prediction", back_populates="outcome")


class ApiCache(Base):
    """Cache persistant en base pour limiter les appels aux API gratuites."""

    __tablename__ = "api_cache"

    key: Mapped[str] = mapped_column(String(255), primary_key=True)
    provider: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class SyncLog(Base):
    """Journal des synchronisations et de la consommation des quotas API."""

    __tablename__ = "sync_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    requests_used: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    quota_remaining: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class DailyPickSnapshot(Base):
    """Archive immuable des combinés « Pari du jour » figés avant match pour suivi historique."""

    __tablename__ = "daily_pick_snapshots"
    __table_args__ = (
        UniqueConstraint("target_date", "combo_key", "sort_order", name="uq_daily_pick_snap_date_combo_pos"),
        Index("ix_daily_pick_snap_date_combo", "target_date", "combo_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    target_date: Mapped[str] = mapped_column(String(10), nullable=False, index=True)  # YYYY-MM-DD (UTC)
    combo_key: Mapped[str] = mapped_column(String(24), nullable=False)  # main, range_15_25, range_25_35, high_100_plus, safe
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # SET NULL afin que l'historique reste consultable des mois plus tard même si un match change
    match_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("matches.id", ondelete="SET NULL"), nullable=True, index=True
    )
    kickoff_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    competition_code: Mapped[str] = mapped_column(String(16), nullable=False)
    competition_name: Mapped[str] = mapped_column(String(120), nullable=False)
    competition_logo_url: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    home_team: Mapped[str] = mapped_column(String(120), nullable=False)
    home_team_logo_url: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    away_team: Mapped[str] = mapped_column(String(120), nullable=False)
    away_team_logo_url: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)

    # Détails exacts du pronostic figé
    market: Mapped[str] = mapped_column(String(48), nullable=False)
    selection: Mapped[str] = mapped_column(String(48), nullable=False)
    label_fr: Mapped[str] = mapped_column(String(140), nullable=False)
    label_en: Mapped[str] = mapped_column(String(140), nullable=False)
    raw_probability: Mapped[float] = mapped_column(Float, nullable=False)
    calibrated_probability: Mapped[float] = mapped_column(Float, nullable=False)
    odds: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    odds_is_estimated: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    odds_bookmaker: Mapped[Optional[str]] = mapped_column(String(48), nullable=True)
    confidence_tier: Mapped[str] = mapped_column(String(24), default="moderate", nullable=False)
    is_recommended: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    expected_home_goals: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    expected_away_goals: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    explanation_fr: Mapped[str] = mapped_column(Text, default="", nullable=False)
    explanation_en: Mapped[str] = mapped_column(Text, default="", nullable=False)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # Métadonnées du combiné et de la journée au moment du figeage
    combo_combined_odds: Mapped[float] = mapped_column(Float, nullable=False)
    combo_real_probability: Mapped[float] = mapped_column(Float, nullable=False)
    combo_min_odds: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    combo_max_odds: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    combo_min_odds_met: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    analyzed_matches_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    reliable_matches_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    data_mode: Mapped[str] = mapped_column(String(16), default="live", nullable=False)
    frozen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

