"""Endpoints de recherche d'équipes, profil historique et 5 prochains matchs."""

from datetime import datetime, timezone
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import asc, desc, func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.models.db_models import Match, Team, TeamAlias
from app.schemas.api_schemas import (
    MatchAnalysisResponse,
    RecentMatchSummary,
    TeamProfileSummary,
    TeamSummary,
    UpcomingMatchesResponse,
)
from app.services.modeling.predictor import prediction_service

router = APIRouter(prefix="/teams", tags=["Équipes"])


def _count_matches_by_team(
    db: Session,
    team_ids: List[int],
    statuses: List[str],
    min_kickoff: Optional[datetime] = None,
) -> Dict[int, int]:
    """Compte les matchs (domicile + extérieur) pour une liste d'équipes en 2 requêtes."""
    if not team_ids:
        return {}
    counts: Dict[int, int] = {}
    for col in (Match.home_team_id, Match.away_team_id):
        stmt = select(col, func.count()).where(col.in_(team_ids), Match.status.in_(statuses))
        if min_kickoff is not None:
            stmt = stmt.where(Match.kickoff_at >= min_kickoff)
        stmt = stmt.group_by(col)
        for tid, cnt in db.execute(stmt).all():
            counts[int(tid)] = counts.get(int(tid), 0) + int(cnt)
    return counts


def _to_team_summary(t: Team, upcoming_count: int = 0, finished_count: int = 0) -> TeamSummary:
    return TeamSummary(
        id=t.id,
        name=t.name,
        short_name=t.short_name,
        country=t.country,
        logo_url=t.logo_url,
        elo_rating=round(float(t.elo_rating), 1),
        stadium_name=t.stadium_name,
        is_demo=t.is_demo,
        upcoming_count=upcoming_count,
        finished_count=finished_count,
    )


@router.get("/search", response_model=List[TeamSummary], summary="Autocomplétion des équipes (tous pays)")
def search_teams(
    q: str = Query(default="", max_length=80, description="Nom ou abréviation d'équipe"),
    limit: int = Query(default=12, ge=1, le=30),
    db: Session = Depends(get_db),
) -> List[TeamSummary]:
    query_str = q.strip()
    now = datetime.now(timezone.utc)

    if not query_str:
        # Pour l'écran d'accueil / raccourcis rapides, privilégie les clubs ayant de vrais matchs à venir
        upcoming_h = select(Match.home_team_id).where(
            Match.status.in_(["SCHEDULED", "TIMED"]), Match.kickoff_at >= now
        )
        upcoming_a = select(Match.away_team_id).where(
            Match.status.in_(["SCHEDULED", "TIMED"]), Match.kickoff_at >= now
        )
        teams = db.scalars(
            select(Team)
            .where(or_(Team.id.in_(upcoming_h), Team.id.in_(upcoming_a)))
            .order_by(Team.elo_rating.desc())
            .limit(limit)
        ).all()
        if not teams:
            teams = db.scalars(select(Team).order_by(Team.elo_rating.desc()).limit(limit)).all()
    else:
        pattern = f"%{query_str}%"
        alias_sub = select(TeamAlias.team_id).where(TeamAlias.alias.ilike(pattern))
        teams = db.scalars(
            select(Team)
            .where(
                or_(
                    Team.name.ilike(pattern),
                    Team.short_name.ilike(pattern),
                    Team.country.ilike(pattern),
                    Team.id.in_(alias_sub),
                )
            )
            .order_by(Team.elo_rating.desc())
            .limit(limit * 3)
        ).all()

    team_ids = [t.id for t in teams]
    up_counts = _count_matches_by_team(db, team_ids, ["SCHEDULED", "TIMED"], min_kickoff=now)
    fin_counts = _count_matches_by_team(db, team_ids, ["FINISHED"])

    if query_str:
        # Fait remonter en premier les clubs ayant des matchs à venir
        teams.sort(key=lambda t: (1 if up_counts.get(t.id, 0) > 0 else 0, float(t.elo_rating)), reverse=True)
        teams = teams[:limit]

    return [
        _to_team_summary(t, upcoming_count=up_counts.get(t.id, 0), finished_count=fin_counts.get(t.id, 0))
        for t in teams
    ]


def _record_str(results: List[str]) -> str:
    w = sum(1 for r in results if r == "W")
    d = sum(1 for r in results if r == "D")
    l_cnt = sum(1 for r in results if r == "L")
    return f"{w}V - {d}N - {l_cnt}D"


@router.get(
    "/{team_id}/upcoming",
    response_model=UpcomingMatchesResponse,
    summary="Les 5 prochains matchs et le profil historique réel d'une équipe",
)
def get_team_upcoming_matches(
    team_id: int,
    limit: int = Query(default=5, ge=1, le=10),
    db: Session = Depends(get_db),
) -> UpcomingMatchesResponse:
    team = db.get(Team, team_id)
    if team is None:
        raise HTTPException(status_code=404, detail="Équipe introuvable.")

    now = datetime.now(timezone.utc)
    matches = db.scalars(
        select(Match)
        .options(
            joinedload(Match.competition),
            joinedload(Match.home_team),
            joinedload(Match.away_team),
            joinedload(Match.odds_snapshots),
        )
        .where(
            or_(Match.home_team_id == team_id, Match.away_team_id == team_id),
            Match.status.in_(["SCHEDULED", "TIMED"]),
            Match.kickoff_at >= now,
        )
        .order_by(asc(Match.kickoff_at))
        .limit(limit)
    ).unique().all()

    analyses = [
        MatchAnalysisResponse(**prediction_service.analyze_match(db, m, is_home_for_search=(m.home_team_id == team_id)))
        for m in matches
    ]

    # Historique réel des 10 derniers matchs terminés (affiché même quand upcoming == 0)
    total_finished = int(
        db.scalar(
            select(func.count(Match.id)).where(
                or_(Match.home_team_id == team_id, Match.away_team_id == team_id),
                Match.status == "FINISHED",
                Match.home_goals.is_not(None),
                Match.away_goals.is_not(None),
            )
        )
        or 0
    )

    recent_rows = db.scalars(
        select(Match)
        .options(
            joinedload(Match.competition),
            joinedload(Match.home_team),
            joinedload(Match.away_team),
        )
        .where(
            or_(Match.home_team_id == team_id, Match.away_team_id == team_id),
            Match.status == "FINISHED",
            Match.home_goals.is_not(None),
            Match.away_goals.is_not(None),
        )
        .order_by(desc(Match.kickoff_at))
        .limit(10)
    ).unique().all()

    recent_matches: List[RecentMatchSummary] = []
    results_10: List[str] = []
    gf_list: List[int] = []
    ga_list: List[int] = []
    h_gf: List[int] = []
    h_ga: List[int] = []
    a_gf: List[int] = []
    a_ga: List[int] = []

    for m in recent_rows:
        is_home = m.home_team_id == team_id
        tg = int(m.home_goals if is_home else m.away_goals)
        og = int(m.away_goals if is_home else m.home_goals)
        opp = m.away_team if is_home else m.home_team
        res = "W" if tg > og else ("D" if tg == og else "L")
        results_10.append(res)
        gf_list.append(tg)
        ga_list.append(og)
        if is_home:
            h_gf.append(tg)
            h_ga.append(og)
        else:
            a_gf.append(tg)
            a_ga.append(og)

        if len(recent_matches) < 5:
            recent_matches.append(
                RecentMatchSummary(
                    match_id=m.id,
                    kickoff_at=m.kickoff_at,
                    competition_code=m.competition.code,
                    competition_name=m.competition.name,
                    competition_logo_url=m.competition.logo_url,
                    is_home=is_home,
                    opponent_name=opp.short_name,
                    opponent_logo_url=opp.logo_url,
                    team_goals=tg,
                    opponent_goals=og,
                    result=res,
                )
            )

    profile: Optional[TeamProfileSummary] = None
    if total_finished > 0 and recent_rows:
        profile = TeamProfileSummary(
            total_finished=total_finished,
            last_match_date=recent_rows[0].kickoff_at,
            last5_record=_record_str(results_10[:5]),
            last10_record=_record_str(results_10),
            last5_results=results_10[:5],
            avg_goals_for=round(sum(gf_list) / len(gf_list), 2),
            avg_goals_against=round(sum(ga_list) / len(ga_list), 2),
            home_avg_for=round(sum(h_gf) / len(h_gf), 2) if h_gf else None,
            home_avg_against=round(sum(h_ga) / len(h_ga), 2) if h_ga else None,
            away_avg_for=round(sum(a_gf) / len(a_gf), 2) if a_gf else None,
            away_avg_against=round(sum(a_ga) / len(a_ga), 2) if a_ga else None,
        )

    return UpcomingMatchesResponse(
        team=_to_team_summary(team, upcoming_count=len(analyses), finished_count=total_finished),
        count=len(analyses),
        matches=analyses,
        recent_matches=recent_matches,
        team_profile=profile,
    )
