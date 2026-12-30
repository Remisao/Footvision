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
from app.services.ingestion.football_data_org import _norm_name

# Correspondance code interne -> code CSV principal football-data.co.uk (avec tirs, corners, cartons, cotes)
CO_UK_LEAGUE_CODES: Dict[str, str] = {
    "PL": "E0",    # Premier League
    "ELC": "E1",   # Championship
    "E2": "E2",    # EFL League One
    "E3": "E3",    # EFL League Two
    "FL1": "F1",   # Ligue 1
    "F2": "F2",    # Ligue 2
    "PD": "SP1",   # La Liga
    "SP2": "SP2",  # La Liga 2
    "BL1": "D1",   # Bundesliga
    "D2": "D2",    # 2. Bundesliga
    "SA": "I1",    # Serie A
    "I2": "I2",    # Serie B
    "DED": "N1",   # Eredivisie
    "PPL": "P1",   # Primeira Liga
    "SC0": "SC0",  # Scottish Premiership
    "SC1": "SC1",  # Scottish Championship
    "B1": "B1",    # Jupiler Pro League (Belgique)
    "T1": "T1",    # Süper Lig (Turquie)
    "G1": "G1",    # Super League (Grèce)
}

# Correspondance code interne -> CSV extra football-data.co.uk/new (résultats + cotes, sans corners/cartons)
EXTRA_LEAGUE_CODES: Dict[str, str] = {
    "BSA": "BRA",  # Brésil Série A
    "ARG": "ARG",  # Argentine Liga Profesional
    "NOR": "NOR",  # Norvège Eliteserien
    "RUS": "RUS",  # Russie Premier League
    "AUT": "AUT",  # Autriche Bundesliga
    "DNK": "DNK",  # Danemark Superliga
    "SWE": "SWE",  # Suède Allsvenskan
    "SWZ": "SWZ",  # Suisse Super League
    "POL": "POL",  # Pologne Ekstraklasa
    "ROU": "ROU",  # Roumanie SuperLiga
    "FIN": "FIN",  # Finlande Veikkausliiga
    "IRL": "IRL",  # Irlande Premier Division
    "USA": "USA",  # États-Unis MLS
    "MEX": "MEX",  # Mexique Liga MX
    "JPN": "JPN",  # Japon J1 League
    "CHN": "CHN",  # Chine Super League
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


def _clean_columns(df: pd.DataFrame) -> pd.DataFrame:
    df.columns = [str(c).lstrip("ï»¿\ufeff").strip() for c in df.columns]
    return df


def fetch_csv_season(co_uk_code: str, season_code: str) -> pd.DataFrame:
    """Télécharge un CSV historique légal et ouvert depuis football-data.co.uk."""
    url = f"https://www.football-data.co.uk/mmz4281/{season_code}/{co_uk_code}.csv"
    with httpx.Client(timeout=25.0, follow_redirects=True) as client:
        resp = client.get(url)
        resp.raise_for_status()
    return _clean_columns(pd.read_csv(io.BytesIO(resp.content), encoding="latin1"))


def fetch_extra_csv(extra_code: str) -> pd.DataFrame:
    """Télécharge un CSV mondial ouvert depuis football-data.co.uk/new/."""
    url = f"https://www.football-data.co.uk/new/{extra_code}.csv"
    with httpx.Client(timeout=30.0, follow_redirects=True) as client:
        resp = client.get(url)
        resp.raise_for_status()
    return _clean_columns(pd.read_csv(io.BytesIO(resp.content), encoding="latin1"))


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

    df = _clean_columns(df)
    required = {"Date", "HomeTeam", "AwayTeam", "FTHG", "FTAG"}
    if not required.issubset(set(df.columns)):
        raise ValueError("Format CSV football-data.co.uk inattendu (colonnes manquantes).")

    comp.has_corners = comp.has_corners or ("HC" in df.columns and df["HC"].notna().any())
    comp.has_cards = comp.has_cards or ("HY" in df.columns and df["HY"].notna().any())
    comp.has_shots = comp.has_shots or ("HS" in df.columns and df["HS"].notna().any())
    comp.has_referee = comp.has_referee or ("Referee" in df.columns and df["Referee"].notna().any())
    comp.has_odds = comp.has_odds or ("B365H" in df.columns or "AvgH" in df.columns)

    # 1. Précharge les équipes, alias et matchs existants de cette ligue/saison (3 requêtes seulement)
    all_teams = db.scalars(select(Team)).all()
    teams_by_name: Dict[str, Team] = {t.name: t for t in all_teams}
    teams_by_norm: Dict[str, Team] = {}
    for t in all_teams:
        teams_by_norm.setdefault(_norm_name(t.name), t)
        teams_by_norm.setdefault(_norm_name(t.short_name), t)

    existing_alias_rows = db.scalars(select(TeamAlias)).all()
    alias_to_team_id: Dict[str, int] = {a.alias: a.team_id for a in existing_alias_rows}
    existing_alias_keys: Set[tuple] = {(a.alias, a.source) for a in existing_alias_rows}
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
        hit = teams_by_norm.get(_norm_name(name))
        if hit is not None:
            alias_to_team_id[name] = hit.id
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
        teams_by_norm.setdefault(_norm_name(name), team)
        names_needing_alias.append(name)

    if new_teams:
        db.add_all(new_teams)
        db.flush()  # Un seul aller-retour pour obtenir tous les IDs
        for t in new_teams:
            alias_to_team_id[t.name] = t.id

    new_aliases: List[TeamAlias] = []
    for name in names_needing_alias:
        tid = alias_to_team_id.get(name)
        key = (name, "football_data_co_uk")
        if tid and key not in existing_alias_keys:
            existing_alias_keys.add(key)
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


def import_extra_co_uk_dataframe(
    db: Session,
    df: pd.DataFrame,
    competition_code: str,
    min_year: int = 2023,
) -> int:
    """Insère les matchs récents (>= min_year) depuis les CSV mondiaux football-data.co.uk/new/."""
    comp = db.scalar(select(Competition).where(Competition.code == competition_code))
    if comp is None:
        raise ValueError(f"Compétition inconnue en base : {competition_code}")

    df = _clean_columns(df)
    required = {"Date", "Home", "Away", "HG", "AG"}
    if not required.issubset(set(df.columns)):
        raise ValueError(f"Format CSV extra inattendu pour {competition_code}.")

    comp.has_odds = comp.has_odds or ("AvgCH" in df.columns or "B365CH" in df.columns)

    # Préfiltre les lignes >= min_year avant la résolution d'équipes pour limiter le volume en base
    parsed_rows: List[tuple] = []
    unique_names: Set[str] = set()
    for row in df.to_dict(orient="records"):
        kickoff = _parse_date(str(row.get("Date", "")), str(row.get("Time", "")))
        if kickoff is None or kickoff.year < min_year:
            continue
        hg = _safe_int(row.get("HG"))
        ag = _safe_int(row.get("AG"))
        if hg is None or ag is None or pd.isna(row.get("Home")) or pd.isna(row.get("Away")):
            continue
        h_name = str(row["Home"]).strip()
        a_name = str(row["Away"]).strip()
        if not h_name or not a_name:
            continue
        raw_season = str(row.get("Season") or kickoff.year).strip()
        season_label = raw_season[:16]
        unique_names.add(h_name)
        unique_names.add(a_name)
        parsed_rows.append((row, kickoff, season_label, h_name, a_name, hg, ag))

    if not parsed_rows:
        return 0

    all_teams = db.scalars(select(Team)).all()
    teams_by_name: Dict[str, Team] = {t.name: t for t in all_teams}
    teams_by_norm: Dict[str, Team] = {}
    for t in all_teams:
        teams_by_norm.setdefault(_norm_name(t.name), t)
        teams_by_norm.setdefault(_norm_name(t.short_name), t)

    existing_alias_rows = db.scalars(select(TeamAlias)).all()
    alias_to_team_id: Dict[str, int] = {a.alias: a.team_id for a in existing_alias_rows}
    existing_alias_keys: Set[tuple] = {(a.alias, a.source) for a in existing_alias_rows}
    existing_ext_ids: Set[str] = set(
        db.scalars(
            select(Match.external_id).where(
                Match.competition_id == comp.id,
                Match.external_id.is_not(None),
            )
        ).all()
    )

    new_teams: List[Team] = []
    names_needing_alias: List[str] = []
    for name in sorted(unique_names):
        if name in alias_to_team_id:
            continue
        if name in teams_by_name:
            alias_to_team_id[name] = teams_by_name[name].id
            names_needing_alias.append(name)
            continue
        hit = teams_by_norm.get(_norm_name(name))
        if hit is not None:
            alias_to_team_id[name] = hit.id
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
        teams_by_norm.setdefault(_norm_name(name), team)
        names_needing_alias.append(name)

    if new_teams:
        db.add_all(new_teams)
        db.flush()
        for t in new_teams:
            alias_to_team_id[t.name] = t.id

    new_aliases: List[TeamAlias] = []
    for name in names_needing_alias:
        tid = alias_to_team_id.get(name)
        key = (name, "football_data_co_uk_extra")
        if tid and key not in existing_alias_keys:
            existing_alias_keys.add(key)
            new_aliases.append(TeamAlias(team_id=tid, alias=name, source="football_data_co_uk_extra"))
    if new_aliases:
        db.add_all(new_aliases)
        db.flush()

    new_matches: List[Match] = []
    pending_odds_specs: List[tuple] = []
    for row, kickoff, season_label, h_name, a_name, hg, ag in parsed_rows:
        hid = alias_to_team_id.get(h_name)
        aid = alias_to_team_id.get(a_name)
        if not hid or not aid:
            continue
        ext_id = f"couk_ext:{competition_code}:{kickoff.strftime('%Y%m%d')}:{hid}:{aid}"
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
            home_goals=hg,
            away_goals=ag,
            source="football_data_co_uk_extra",
            is_demo=False,
        )
        new_matches.append(match)
        avg_h = _safe_float(row.get("AvgCH")) or _safe_float(row.get("B365CH")) or _safe_float(row.get("PSCH"))
        avg_d = _safe_float(row.get("AvgCD")) or _safe_float(row.get("B365CD")) or _safe_float(row.get("PSCD"))
        avg_a = _safe_float(row.get("AvgCA")) or _safe_float(row.get("B365CA")) or _safe_float(row.get("PSCA"))
        pending_odds_specs.append((match, kickoff, avg_h, avg_d, avg_a))

    imported = len(new_matches)
    if new_matches:
        db.add_all(new_matches)
        db.flush()

        odds_rows: List[OddsSnapshot] = []
        for match, kickoff, avg_h, avg_d, avg_a in pending_odds_specs:
            for sel, odd in (("H", avg_h), ("D", avg_d), ("A", avg_a)):
                if odd is not None:
                    odds_rows.append(
                        OddsSnapshot(
                            match_id=match.id,
                            bookmaker="market_closing",
                            market="1x2",
                            selection=sel,
                            odds_value=odd,
                            captured_at=kickoff,
                            source="football_data_co_uk_extra",
                        )
                    )
        if odds_rows:
            db.add_all(odds_rows)

    db.commit()
    log_sync(
        db,
        provider="football_data_co_uk_extra",
        status="ok",
        requests_used=1,
        message=f"{competition_code} (>={min_year}): {imported} matchs importés",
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


def sync_extra_co_uk_leagues(db: Session, competition_codes: List[str], min_year: int = 2023) -> Dict[str, int]:
    """Télécharge et importe les CSV mondiaux extra (>= min_year) sans saturer Neon."""
    summary: Dict[str, int] = {}
    for code in competition_codes:
        extra_code = EXTRA_LEAGUE_CODES.get(code)
        if not extra_code:
            continue
        try:
            print(f"[co.uk extra] Téléchargement {code} ({extra_code})...", flush=True)
            df = fetch_extra_csv(extra_code)
            n_imp = import_extra_co_uk_dataframe(db, df, code, min_year=min_year)
            print(f"[co.uk extra] {code} (>={min_year}) -> {n_imp} nouveaux matchs importés", flush=True)
            summary[code] = n_imp
        except Exception as exc:
            db.rollback()
            print(f"[co.uk extra] {code} ignoré : {exc}", flush=True)
            log_sync(db, "football_data_co_uk_extra", "error", message=f"{code}: {exc}")
            summary[code] = -1
    return summary
