"""Configuration centralisée du backend via variables d'environnement."""

from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Paramètres de l'application chargés depuis .env ou l'environnement."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Footvision — Football Prediction API"
    app_version: str = "1.0.0"
    api_prefix: str = "/api/v1"

    # Base de données : SQLite en local, PostgreSQL (Neon) en production
    database_url: str = "sqlite:///./data/foot_predictor.db"
    auto_seed_demo: bool = True

    # Clés API strictement côté serveur (jamais exposées au navigateur)
    football_data_api_token: str = ""
    odds_api_key: str = ""
    odds_api_monthly_budget: int = 450
    odds_preferred_bookmaker: str = "betclic_fr"
    odds_api_regions: str = "eu"  # eu inclut betclic_fr + repli moyenne EU pour 1 seul crédit/marché
    odds_api_markets: str = "h2h,totals"  # 1/N/2 + Plus/Moins de buts (2 crédits/appel si matchs présents)
    odds_api_leagues: str = "PL,FL1,PD,BL1,SA,CL,PPL,DED,SC0,B1,T1,G1"
    odds_api_days_ahead: int = 3
    pitchapi_api_key: str = ""
    cache_ttl_live_sec: int = 60
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-haiku-5-5"
    # Configuration de l'agent IA conversationnel (routage modèle léger / avancé + garde-fous)
    anthropic_agent_light_model: str = "claude-haiku-5-5"
    anthropic_agent_strong_model: str = "claude-sonnet-5-6"
    agent_max_tool_calls: int = 5
    agent_rate_limit_per_min: int = 12
    agent_max_message_chars: int = 1000
    agent_tool_cache_ttl_sec: int = 60

    # Contraintes de sélection (pas de blocage à 80 %, ni de plafond fixe de matchs, ni de cote min imposée)
    enforce_confidence_threshold: bool = False
    confidence_threshold: float = 0.0
    combo_swap_min_prob: float = 0.58
    max_daily_picks: int | None = None
    min_combined_odds: float | None = None
    max_combined_odds: float = 15.0
    safe_combo_min: int = 2
    safe_combo_max: int = 4

    # Cache HTTP interne (en secondes) pour protéger les quotas gratuits
    cache_ttl_fixtures_sec: int = 3600 * 6
    cache_ttl_odds_sec: int = 3600 * 20
    cache_ttl_weather_sec: int = 3600 * 6

    # Chemin des modèles ML entraînés
    model_artifacts_dir: str = "./artifacts"

    # Sécurité CORS
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    app_timezone: str = "UTC"

    @property
    def cors_origin_list(self) -> List[str]:
        """Convertit la liste CORS séparée par des virgules en liste Python."""
        items = [origin.strip().rstrip("/") for origin in self.cors_origins.split(",") if origin.strip()]
        return items or ["http://localhost:5173"]

    @property
    def normalized_database_url(self) -> str:
        """Adapte les URLs postgres:// vers le dialecte SQLAlchemy psycopg3."""
        url = self.database_url.strip()
        if url.startswith("postgres://"):
            return url.replace("postgres://", "postgresql+psycopg://", 1)
        if url.startswith("postgresql://") and "+psycopg" not in url:
            return url.replace("postgresql://", "postgresql+psycopg://", 1)
        return url

    @property
    def artifacts_path(self) -> Path:
        """Retourne et crée le dossier de stockage des modèles entraînés."""
        path = Path(self.model_artifacts_dir)
        path.mkdir(parents=True, exist_ok=True)
        return path


@lru_cache
def get_settings() -> Settings:
    """Instance singleton mise en cache de la configuration."""
    return Settings()
