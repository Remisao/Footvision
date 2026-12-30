"""Client météo gratuit Open-Meteo (sans clé API, usage non-commercial)."""

from datetime import datetime, timezone
from typing import Optional

import httpx
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.db_models import Match
from app.services.ingestion.cache import get_cached_payload, set_cached_payload

WMO_LABELS = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    51: "Light drizzle",
    61: "Light rain",
    63: "Moderate rain",
    65: "Heavy rain",
    71: "Light snow",
    80: "Rain showers",
    95: "Thunderstorm",
}


def fetch_match_weather(db: Session, match: Match) -> Optional[dict]:
    """Récupère les prévisions météo horaires du stade au coup d'envoi."""
    lat = match.home_team.stadium_lat
    lon = match.home_team.stadium_lon
    if lat is None or lon is None:
        return None

    kickoff = match.kickoff_at
    if kickoff.tzinfo is None:
        kickoff = kickoff.replace(tzinfo=timezone.utc)

    date_str = kickoff.strftime("%Y-%m-%d")
    hour = kickoff.hour
    cache_key = f"weather:{round(lat, 2)}:{round(lon, 2)}:{date_str}:{hour}"
    cached = get_cached_payload(db, cache_key)
    if cached is not None:
        return cached

    settings = get_settings()
    params = {
        "latitude": lat,
        "longitude": lon,
        "hourly": "temperature_2m,precipitation,windspeed_10m,weathercode",
        "start_date": date_str,
        "end_date": date_str,
        "timezone": "UTC",
    }
    try:
        with httpx.Client(timeout=12.0) as client:
            resp = client.get("https://api.open-meteo.com/v1/forecast", params=params)
            resp.raise_for_status()
            data = resp.json()
        hourly = data.get("hourly") or {}
        times = hourly.get("time") or []
        idx = hour if hour < len(times) else 0
        if not times:
            return None
        code = int((hourly.get("weathercode") or [0])[idx] or 0)
        summary = {
            "weather_summary": WMO_LABELS.get(code, "Variable"),
            "weather_temp_c": float((hourly.get("temperature_2m") or [15.0])[idx]),
            "weather_precip_mm": float((hourly.get("precipitation") or [0.0])[idx]),
            "weather_wind_kmh": float((hourly.get("windspeed_10m") or [10.0])[idx]),
        }
        set_cached_payload(db, cache_key, "open_meteo", summary, settings.cache_ttl_weather_sec)

        match.weather_summary = summary["weather_summary"]
        match.weather_temp_c = summary["weather_temp_c"]
        match.weather_precip_mm = summary["weather_precip_mm"]
        match.weather_wind_kmh = summary["weather_wind_kmh"]
        db.commit()
        return summary
    except Exception:
        return None
