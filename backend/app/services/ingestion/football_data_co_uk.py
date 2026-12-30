"""Importateur CSV optimisé pour football-data.co.uk (historique, tirs, corners, cartons, cotes).

Précharge les équipes, alias et matchs existants en mémoire afin d'importer
~10 000 matchs en quelques secondes même vers une base distante (Neon).
"""

import io
from datetime import datetime, timezone
from typing import Dict, List, Optional, Set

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


def fetch_csv_season(co_uk_code: str, season_code: str) -> pd.DataFrame:
    """Télécharge un CSV historique légal et ouvert depuis football-data.co.uk."""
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
    """Insère les matchs, stats et cotes historiques par lots (très rapide sur Neon)."""
    comp = db.scalar(select(Competition).where(Competition.code == competition_code))
    if comp is None:
        raise ValueError(f"Compétition inconnue en base : {competition_code}")

    required = {"Date", "HomeTeam", "AwayTeam", "FTHG", "FTAG"}
    if not required.issubset(set(df.columns)):
        raise ValueError("Format CSV football-data.co.uk inattendu (colonnes manquantes).")

    comp.has_corners = comp.has_corners or ("HC" in df.columns and df["HC"].notna().any())
    comp.has_cards = comp.has_cards or ("HY" in df.columns and df["HY"].notna().any())
    comp.has_shots = comp.has_shots or ("HS" in df.columns and df["HS"].notna().any())
    comp.has_referee = comp.has_referee or ("Referee" in df.columns and df["Referee"].notna().any())
    comp.has_odds = comp.has_odds or ("B365H" in df.columns or "AvgH" in df.columns)

    # 1. Précharge les équipes, alias et matchs existants de cette ligue/saison (3 requêtes seulement)
    teams_by_name: Dict[str, Team] = {t.name: t for t in db.scalars(select(Team)).all()}
    teams_by_id: Dict[int, Team] = {t.id: t for t in teams_by_name.values()}
    alias_to_team_id: Dict[str, int] = {
        a.alias: a.team_id for a in db.scalars(select(TeamAlias)).all()
    }
    existing_ext_ids: Set[str] = set(
        db.scalars(
            select(Match.external_id).where(
                Match.competition_id == comp.id,
                Match.season == season_label,
                Match.external_id.is_not(None),
            )
        ).all()
    )

    # 2. Crée en lot toutes les équipes manquantes avant d'insérer les matchs
    unique_names: Set[str] = set()
    for col in ("HomeTeam", "AwayTeam"):
        for raw_val in df[col].dropna().unique():
            name = str(raw_val).strip()
            if name:
                unique_names.add(name)

    new_teams: List[Team] = []
    names_needing_alias: List[str] = []
    for name in sorted(unique_names):
        if name in alias_to_team_id:
            continue
        if name in teams_by_name:
            alias_to_team_id[name] = teams_by_name[name].id
            names_needing_alias.append(name)
            continue
        team = Team(
            external_id=None,
            name=name,
            short_name=name[:30],
            country=comp.country,
            is_demo=False,
        )
        new_teams.append(team)
        teams_by_name[name] = team
        names_needing_alias.append(name)

    if new_teams:
        db.add_all(new_teams)
        db.flush()  # Un seul aller-retour pour obtenir tous les IDs
        for t in new_teams:
            teams_by_id[t.id] = t
            alias_to_team_id[t.name] = t.id

    new_aliases: List[TeamAlias] = []
    seen_alias: Set[str] = set()
    for name in names_needing_alias:
        tid = alias_to_team_id.get(name)
        if tid and name not in seen_alias:
            seen_alias.add(name)
            new_aliases.append(TeamAlias(team_id=tid, alias=name, source="football_data_co_uk"))
    if new_aliases:
        db.add_all(new_aliases)
        db.flush()

    # 3. Prépare les objets Match en mémoire et insère en un seul lot
    new_matches: List[Match] = []
    pending_odds_specs: List[tuple] = []

    for row in df.to_dict(orient="records"):
        kickoff = _parse_date(str(row.get("Date", "")), str(row.get("Time", "")))
        if kickoff is None or pd.isna(row.get("HomeTeam")) or pd.isna(row.get("AwayTeam")):
            continue
        fthg = _safe_int(row.get("FTHG"))
        ftag = _safe_int(row.get("FTAG"))
        if fthg is None or ftag is None:
            continue

        h_name = str(row["HomeTeam"]).strip()
        a_name = str(row["AwayTeam"]).strip()
        hid = alias_to_team_id.get(h_name)
        aid = alias_to_team_id.get(a_name)
        if not hid or not aid:
            continue

        ext_id = f"couk:{competition_code}:{season_label}:{kickoff.strftime('%Y%m%d')}:{hid}:{aid}"
        if ext_id in existing_ext_ids:
            continue
        existing_ext_ids.add(ext_id)

        match = Match(
            external_id=ext_id,
            competition_id=comp.id,
            season=season_label,
            kickoff_at=kickoff,
            status="FINISHED",
            home_team_id=hid,
            away_team_id=aid,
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
        new_matches.append(match)

        avg_h = _safe_float(row.get("AvgH") or row.get("B365H"))
        avg_d = _safe_float(row.get("AvgD") or row.get("B365D"))
        avg_a = _safe_float(row.get("AvgA") or row.get("B365A"))
        avg_ch = _safe_float(row.get("AvgCH"))
        avg_ca = _safe_float(row.get("AvgCA"))
        pending_odds_specs.append((match, kickoff, avg_h, avg_d, avg_a, avg_ch, avg_ca))

    imported = len(new_matches)
    if new_matches:
        db.add_all(new_matches)
        db.flush()  # Un seul aller-retour pour récupérer tous les match.id

        odds_rows: List[OddsSnapshot] = []
        for match, kickoff, avg_h, avg_d, avg_a, avg_ch, avg_ca in pending_odds_specs:
            for sel, odd in (("H", avg_h), ("D", avg_d), ("A", avg_a)):
                if odd is not None:
                    odds_rows.append(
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
            if avg_ch is not None:
                odds_rows.append(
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
                odds_rows.append(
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
        if odds_rows:
            db.add_all(odds_rows)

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
                print(f"[co.uk] Téléchargement {code} ({co_uk_code}) saison {season}...", flush=True)
                df = fetch_csv_season(co_uk_code, season)
                n_imp = import_co_uk_dataframe(db, df, code, season)
                print(f"[co.uk] {code} {season} -> {n_imp} nouveaux matchs importés", flush=True)
                total_for_league += n_imp
            except Exception as exc:
                db.rollback()
                print(f"[co.uk] {code} {season} ignoré : {exc}", flush=True)
                log_sync(db, "football_data_co_uk", "error", message=f"{code} {season}: {exc}")
        summary[code] = total_for_league
    return summary
