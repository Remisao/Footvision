"""Importateur CSV pour football-data.co.uk (historique multi-saisons, tirs, corners, cartons, cotes)."""

import io
from datetime import datetime, timezone
from typing import Dict, List, Optional

import httpx
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.db_models import Competition, Match, OddsSnapshot, Team, TeamAlias
from app.services.ingestion.cache import log_sync

# Correspondance code football-data.org -> code CSV football-data.co.uk
CO_UK_LEAGUE_CODES: Dict[str, str] = {
    "PL": "E0",   # Premier League
    "ELC": "E1",  # Championship
    "FL1": "F1",  # Ligue 1
    "PD": "SP1",  # La Liga
    "BL1": "D1",  # Bundesliga
    "SA": "I1",   # Serie A
    "DED": "N1",  # Eredivisie
    "PPL": "P1",  # Primeira Liga
}


def _safe_int(val) -> Optional[int]:
    if pd.isna(val):
        return None
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return None


def _safe_float(val) -> Optional[float]:
    if pd.isna(val):
        return None
    try:
        f = float(val)
        return f if f > 1.0 else None
    except (TypeError, ValueError):
        return None


def _parse_date(date_str: str, time_str: Optional[str] = None) -> Optional[datetime]:
    """Convertit les dates DD/MM/YYYY ou DD/MM/YY de football-data.co.uk en UTC."""
    if not isinstance(date_str, str) or not date_str.strip():
        return None
    raw = date_str.strip()
    t_raw = time_str.strip() if isinstance(time_str, str) and time_str.strip() else "15:00"
    for fmt in ("%d/%m/%Y %H:%M", "%d/%m/%y %H:%M"):
        try:
            return datetime.strptime(f"{raw} {t_raw}", fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _find_or_create_team(db: Session, team_name: str, country: str) -> Team:
    clean_name = team_name.strip()
    alias = db.scalar(select(TeamAlias).where(TeamAlias.alias == clean_name))
    if alias is not None:
        return db.get(Team, alias.team_id)

    team = db.scalar(select(Team).where(Team.name == clean_name))
    if team is None:
        # Tentative de correspondance partielle simple (ex: "Man City" vs "Manchester City FC")
        team = Team(
            external_id=None,
            name=clean_name,
            short_name=clean_name[:30],
            country=country,
            is_demo=False,
        )
        db.add(team)
        db.flush()

    db.add(TeamAlias(team_id=team.id, alias=clean_name, source="football_data_co_uk"))
    return team


def fetch_csv_season(co_uk_code: str, season_code: str) -> pd.DataFrame:
    """Télécharge un CSV historique légal et ouvert depuis football-data.co.uk.

    Exemple : co_uk_code='E0', season_code='2526' -> saison 2025/2026.
    """
    url = f"https://www.football-data.co.uk/mmz4281/{season_code}/{co_uk_code}.csv"
    with httpx.Client(timeout=25.0, follow_redirects=True) as client:
        resp = client.get(url)
        resp.raise_for_status()
    return pd.read_csv(io.BytesIO(resp.content), encoding="latin1")


def import_co_uk_dataframe(
    db: Session,
    df: pd.DataFrame,
    competition_code: str,
    season_label: str,
) -> int:
    """Insère les matchs, stats (tirs/corners/cartons/arbitre) et cotes historiques."""
    comp = db.scalar(select(Competition).where(Competition.code == competition_code))
    if comp is None:
        raise ValueError(f"Compétition inconnue en base : {competition_code}")

    required = {"Date", "HomeTeam", "AwayTeam", "FTHG", "FTAG"}
    if not required.issubset(set(df.columns)):
        raise ValueError("Format CSV football-data.co.uk inattendu (colonnes manquantes).")

    # Met à jour les drapeaux réels de disponibilité des données
    comp.has_corners = comp.has_corners or ("HC" in df.columns and df["HC"].notna().any())
    comp.has_cards = comp.has_cards or ("HY" in df.columns and df["HY"].notna().any())
    comp.has_shots = comp.has_shots or ("HS" in df.columns and df["HS"].notna().any())
    comp.has_referee = comp.has_referee or ("Referee" in df.columns and df["Referee"].notna().any())
    comp.has_odds = comp.has_odds or ("B365H" in df.columns or "AvgH" in df.columns)

    imported = 0
    for _, row in df.iterrows():
        kickoff = _parse_date(str(row.get("Date", "")), str(row.get("Time", "")))
        if kickoff is None or pd.isna(row.get("HomeTeam")) or pd.isna(row.get("AwayTeam")):
            continue
        fthg = _safe_int(row.get("FTHG"))
        ftag = _safe_int(row.get("FTAG"))
        if fthg is None or ftag is None:
            continue

        home_team = _find_or_create_team(db, str(row["HomeTeam"]), comp.country)
        away_team = _find_or_create_team(db, str(row["AwayTeam"]), comp.country)
        ext_id = f"couk:{competition_code}:{season_label}:{kickoff.strftime('%Y%m%d')}:{home_team.id}:{away_team.id}"

        match = db.scalar(select(Match).where(Match.external_id == ext_id))
        if match is None:
            match = Match(
                external_id=ext_id,
                competition_id=comp.id,
                season=season_label,
                kickoff_at=kickoff,
                status="FINISHED",
                home_team_id=home_team.id,
                away_team_id=away_team.id,
                home_goals=fthg,
                away_goals=ftag,
                home_ht_goals=_safe_int(row.get("HTHG")),
                away_ht_goals=_safe_int(row.get("HTAG")),
                home_shots=_safe_int(row.get("HS")),
                away_shots=_safe_int(row.get("AS")),
                home_shots_on_target=_safe_int(row.get("HST")),
                away_shots_on_target=_safe_int(row.get("AST")),
                home_corners=_safe_int(row.get("HC")),
                away_corners=_safe_int(row.get("AC")),
                home_yellow_cards=_safe_int(row.get("HY")),
                away_yellow_cards=_safe_int(row.get("AY")),
                home_red_cards=_safe_int(row.get("HR")),
                away_red_cards=_safe_int(row.get("AR")),
                referee_name=str(row["Referee"]).strip() if pd.notna(row.get("Referee")) else None,
                source="football_data_co_uk",
                is_demo=False,
            )
            db.add(match)
            db.flush()
            imported += 1

            # Cotes d'ouverture / moyenne si présentes
            avg_h = _safe_float(row.get("AvgH") or row.get("B365H"))
            avg_d = _safe_float(row.get("AvgD") or row.get("B365D"))
            avg_a = _safe_float(row.get("AvgA") or row.get("B365A"))
            for sel, odd in (("H", avg_h), ("D", avg_d), ("A", avg_a)):
                if odd is not None:
                    db.add(
                        OddsSnapshot(
                            match_id=match.id,
                            bookmaker="market_avg",
                            market="1x2",
                            selection=sel,
                            odds_value=odd,
                            captured_at=kickoff,
                            source="football_data_co_uk",
                        )
                    )
            # Cotes de clôture (mesure du mouvement de marché)
            avg_ch = _safe_float(row.get("AvgCH"))
            avg_ca = _safe_float(row.get("AvgCA"))
            if avg_ch is not None:
                db.add(
                    OddsSnapshot(
                        match_id=match.id,
                        bookmaker="market_closing",
                        market="1x2",
                        selection="H",
                        odds_value=avg_ch,
                        captured_at=kickoff,
                        source="football_data_co_uk",
                    )
                )
            if avg_ca is not None:
                db.add(
                    OddsSnapshot(
                        match_id=match.id,
                        bookmaker="market_closing",
                        market="1x2",
                        selection="A",
                        odds_value=avg_ca,
                        captured_at=kickoff,
                        source="football_data_co_uk",
                    )
                )

    db.commit()
    log_sync(
        db,
        provider="football_data_co_uk",
        status="ok",
        requests_used=1,
        message=f"{competition_code} ({season_label}): {imported} matchs importés",
    )
    return imported


def sync_recent_co_uk_seasons(db: Session, competition_codes: List[str], seasons: List[str]) -> Dict[str, int]:
    """Télécharge et importe plusieurs saisons CSV pour entraîner le modèle ML."""
    summary: Dict[str, int] = {}
    for code in competition_codes:
        co_uk_code = CO_UK_LEAGUE_CODES.get(code)
        if not co_uk_code:
            continue
        total_for_league = 0
        for season in seasons:
            try:
                df = fetch_csv_season(co_uk_code, season)
                total_for_league += import_co_uk_dataframe(db, df, code, season)
            except Exception as exc:
                log_sync(db, "football_data_co_uk", "error", message=f"{code} {season}: {exc}")
        summary[code] = total_for_league
    return summary
