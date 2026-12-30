"""Cache persistant en base et limiteur de débit pour respecter les quotas gratuits."""

import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models.db_models import ApiCache, SyncLog

# Mémoire légère des derniers appels par fournisseur (pour la fenêtre par minute)
_LAST_CALL_TS: dict[str, list[float]] = {}


def respect_rate_limit(provider: str, max_per_minute: int = 10) -> None:
    """Attend brièvement si la limite par minute risque d'être dépassée."""
    now = time.monotonic()
    window = [t for t in _LAST_CALL_TS.get(provider, []) if now - t < 60.0]
    if len(window) >= max_per_minute:
        wait_seconds = 60.0 - (now - window[0]) + 0.25
        if wait_seconds > 0:
            time.sleep(wait_seconds)
        now = time.monotonic()
        window = [t for t in window if now - t < 60.0]
    window.append(now)
    _LAST_CALL_TS[provider] = window


def get_cached_payload(db: Session, key: str) -> Optional[Any]:
    """Récupère une réponse JSON mise en cache si elle n'est pas expirée."""
    now = datetime.now(timezone.utc)
    entry = db.get(ApiCache, key)
    if entry is None:
        return None
    expires_at = entry.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at < now:
        db.delete(entry)
        db.commit()
        return None
    return entry.payload


def set_cached_payload(db: Session, key: str, provider: str, payload: Any, ttl_seconds: int) -> None:
    """Enregistre ou remplace une entrée dans le cache persistant."""
    expires_at = datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)
    entry = db.get(ApiCache, key)
    if entry is None:
        entry = ApiCache(key=key, provider=provider, payload=payload, expires_at=expires_at)
        db.add(entry)
    else:
        entry.payload = payload
        entry.expires_at = expires_at
    db.commit()


def purge_expired_cache(db: Session) -> int:
    """Supprime les entrées expirées pour garder la base légère (quota 1 Go)."""
    now = datetime.now(timezone.utc)
    result = db.execute(delete(ApiCache).where(ApiCache.expires_at < now))
    db.commit()
    return int(result.rowcount or 0)


def monthly_requests_used(db: Session, provider: str) -> int:
    """Calcule le nombre de requêtes/crédits consommés sur le mois UTC courant."""
    now = datetime.now(timezone.utc)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    total = db.scalar(
        select(func.coalesce(func.sum(SyncLog.requests_used), 0)).where(
            SyncLog.provider == provider,
            SyncLog.created_at >= month_start,
        )
    )
    return int(total or 0)


def log_sync(
    db: Session,
    provider: str,
    status: str,
    requests_used: int = 0,
    quota_remaining: Optional[int] = None,
    message: str = "",
) -> None:
    """Trace chaque synchronisation pour diagnostiquer les quotas."""
    db.add(
        SyncLog(
            provider=provider,
            status=status,
            requests_used=requests_used,
            quota_remaining=quota_remaining,
            message=message,
        )
    )
    db.commit()
