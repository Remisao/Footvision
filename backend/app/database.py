"""Connexion SQLAlchemy compatible PostgreSQL (Neon) et SQLite (local)."""

from pathlib import Path
from typing import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings


class Base(DeclarativeBase):
    """Classe de base pour tous les modèles ORM SQLAlchemy."""


def _build_engine():
    settings = get_settings()
    db_url = settings.normalized_database_url

    if db_url.startswith("sqlite:///"):
        # Crée le dossier parent (ex: ./data) pour éviter l'erreur à l'ouverture
        sqlite_path = db_url.replace("sqlite:///", "", 1)
        if sqlite_path and sqlite_path != ":memory:":
            Path(sqlite_path).parent.mkdir(parents=True, exist_ok=True)
        engine = create_engine(
            db_url,
            connect_args={"check_same_thread": False},
            future=True,
        )

        @event.listens_for(engine, "connect")
        def _set_sqlite_pragma(dbapi_connection, _connection_record):
            # Active les clés étrangères et un mode WAL plus fluide sur SQLite
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON;")
            cursor.close()

        return engine

    # Configuration recommandée pour PostgreSQL serverless (Neon)
    return create_engine(
        db_url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        pool_recycle=300,
        future=True,
    )


engine = _build_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def init_db() -> None:
    """Crée les tables si elles n'existent pas encore et applique les migrations légères."""
    from sqlalchemy import text
    from app.models import db_models  # noqa: F401 — enregistre les modèles ORM

    Base.metadata.create_all(bind=engine)

    # Migration idempotente pour ajouter competitions.logo_url sur les bases déjà existantes
    with engine.begin() as conn:
        dialect = engine.dialect.name
        if dialect == "postgresql":
            conn.execute(text("ALTER TABLE competitions ADD COLUMN IF NOT EXISTS logo_url VARCHAR(300)"))
        elif dialect == "sqlite":
            cols = [row[1] for row in conn.execute(text("PRAGMA table_info(competitions)")).fetchall()]
            if "logo_url" not in cols:
                conn.execute(text("ALTER TABLE competitions ADD COLUMN logo_url VARCHAR(300)"))


def get_db() -> Generator[Session, None, None]:
    """Dépendance FastAPI fournissant une session DB fermée automatiquement."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
