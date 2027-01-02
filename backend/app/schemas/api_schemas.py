"""Contrats Pydantic (OpenAPI) pour les réponses et requêtes REST."""

from datetime import datetime
from typing import Dict, List, Optional

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    status: str
    app_name: str
    version: str
    data_mode: str = Field(description="live ou demo")
    last_updated_at: Optional[datetime] = None
    active_model_version: Optional[str] = None
    confidence_threshold: float
    total_teams: int
    total_matches: int
    upcoming_matches: int
    odds_api_configured: bool = False
    odds_preferred_bookmaker: str = "betclic_fr"
    disclaimer_fr: str
    disclaimer_en: str


class TeamSummary(BaseModel):
    id: int
    name: str
    short_name: str
    country: str
    logo_url: Optional[str] = None
    elo_rating: float
    stadium_name: Optional[str] = None
    is_demo: bool = False
    upcoming_count: int = 0
    finished_count: int = 0


class MarketOption(BaseModel):
    market: str
    selection: str
    label_fr: str
    label_en: str
    raw_probability: float
    calibrated_probability: float
    odds: Optional[float] = None
    odds_is_estimated: bool = True
    odds_bookmaker: Optional[str] = None
    confidence_tier: str  # high (>=0.80), moderate (0.65-0.79), low (<0.65)
    is_recommended: bool


class ScoreScenario(BaseModel):
    score: str
    probability: float
    label_fr: str
    label_en: str


class DataAvailability(BaseModel):
    halftime_ft: bool
    corners: bool
    cards: bool
    shots_xg_proxy: bool
    odds_live: bool
    odds_movement: bool
    referee: bool
    weather: bool
    injuries_lineups: bool = False
    coach_changes: bool = False


class TeamContextStats(BaseModel):
    form_5_points: float
    form_5_string: str
    form_10_points: float
    goals_scored_avg: float
    goals_conceded_avg: float
    venue_goals_scored_avg: float
    venue_goals_conceded_avg: float
    xg_proxy_for: Optional[float] = None
    xg_proxy_against: Optional[float] = None
    rest_days: Optional[int] = None
    matches_last_14d: int = 0
    league_position: Optional[int] = None
    motivation_tag: str = "mid_table"
    elo_rating: float


class MatchContext(BaseModel):
    home: TeamContextStats
    away: TeamContextStats
    h2h_matches: int
    h2h_home_wins: int
    h2h_draws: int
    h2h_away_wins: int
    referee_name: Optional[str] = None
    referee_avg_cards: Optional[float] = None
    weather_summary: Optional[str] = None
    weather_temp_c: Optional[float] = None
    weather_precip_mm: Optional[float] = None
    weather_wind_kmh: Optional[float] = None
    odds_movement_home: Optional[float] = None
    odds_movement_away: Optional[float] = None
    expected_home_goals: float
    expected_away_goals: float


class MarketGroups(BaseModel):
    one_x_two: List[MarketOption]
    double_chance: List[MarketOption]
    over_under: List[MarketOption]
    btts: List[MarketOption]
    handicap: List[MarketOption]
    total_goals_band: List[MarketOption]
    ht_ft: List[MarketOption] = []
    corners: List[MarketOption] = []
    cards: List[MarketOption] = []


class MatchAnalysisResponse(BaseModel):
    match_id: int
    kickoff_at: datetime
    status: str
    competition_code: str
    competition_name: str
    competition_country: str
    competition_logo_url: Optional[str] = None
    season: str
    matchday: Optional[int] = None
    venue: Optional[str] = None
    home_team: TeamSummary
    away_team: TeamSummary
    is_home_for_search: Optional[bool] = None
    is_demo: bool = False
    model_version: str
    markets: MarketGroups
    top_scenarios: List[ScoreScenario]
    best_bet: Optional[MarketOption] = None
    has_reliable_bet: bool
    recommendation_status: str  # "recommended" ou "no_reliable_bet"
    explanation_fr: str
    explanation_en: str
    explanation_source: str = "deterministic"
    data_availability: DataAvailability
    context: MatchContext


class RecentMatchSummary(BaseModel):
    match_id: int
    kickoff_at: datetime
    competition_code: str
    competition_name: str
    competition_logo_url: Optional[str] = None
    is_home: bool
    opponent_name: str
    opponent_logo_url: Optional[str] = None
    team_goals: int
    opponent_goals: int
    result: str  # "W", "D", "L"


class TeamProfileSummary(BaseModel):
    total_finished: int
    last_match_date: Optional[datetime] = None
    last5_record: str
    last10_record: str
    last5_results: List[str]
    avg_goals_for: float
    avg_goals_against: float
    home_avg_for: Optional[float] = None
    home_avg_against: Optional[float] = None
    away_avg_for: Optional[float] = None
    away_avg_against: Optional[float] = None


class UpcomingMatchesResponse(BaseModel):
    team: TeamSummary
    count: int
    matches: List[MatchAnalysisResponse]
    recent_matches: List[RecentMatchSummary] = []
    team_profile: Optional[TeamProfileSummary] = None


class DailyPickItem(BaseModel):
    match_id: int
    kickoff_at: datetime
    competition_code: str
    competition_name: str
    competition_logo_url: Optional[str] = None
    home_team: str
    home_team_logo_url: Optional[str] = None
    away_team: str
    away_team_logo_url: Optional[str] = None
    pick: MarketOption
    expected_home_goals: float
    expected_away_goals: float
    explanation_fr: str
    explanation_en: str
    is_demo: bool = False
    outcome_status: str = "pending"  # won, lost, void, pending
    actual_score: Optional[str] = None
    actual_result_label: Optional[str] = None


class ComboSummary(BaseModel):
    label: str
    picks_count: int
    combined_odds: float
    odds_includes_estimates: bool
    real_combined_probability: float
    min_odds: Optional[float] = None
    max_odds: Optional[float] = None
    min_odds_met: bool = True
    won_count: int = 0
    lost_count: int = 0
    pending_count: int = 0
    void_count: int = 0
    combo_outcome: str = "pending"  # won, lost, void, pending
    picks: List[DailyPickItem]


class DailyPicksResponse(BaseModel):
    date: str
    analyzed_matches_count: int
    reliable_matches_count: int
    confidence_threshold: float
    min_combined_odds: Optional[float] = None
    max_combined_odds: float = 15.0
    max_daily_picks: Optional[int] = None
    selection_strategy: str = "smart_ai_log_optimizer"
    status: str  # "picks_found" ou "no_reliable_picks"
    message_fr: str
    message_en: str
    is_snapshot: bool = False
    frozen_at: Optional[datetime] = None
    main_combo: Optional[ComboSummary] = None
    combo_15_25: Optional[ComboSummary] = None
    combo_25_35: Optional[ComboSummary] = None
    combo_100_plus: Optional[ComboSummary] = None
    safe_combo: Optional[ComboSummary] = None
    data_mode: str


class DailyHistoryComboStats(BaseModel):
    picks_count: int
    combined_odds: float
    won_count: int
    lost_count: int
    pending_count: int
    void_count: int
    combo_outcome: str  # won, lost, void, pending


class DailyHistoryItem(BaseModel):
    date: str
    analyzed_matches_count: int
    frozen_at: datetime
    main: Optional[DailyHistoryComboStats] = None
    safe: Optional[DailyHistoryComboStats] = None


class DailyHistoryResponse(BaseModel):
    total_days: int
    days: List[DailyHistoryItem]


class CalibrationBucket(BaseModel):
    bucket: str
    count: int
    predicted_avg: float
    actual_hit_rate: float


class BreakdownStat(BaseModel):
    key: str
    label_fr: str
    label_en: str
    logo_url: Optional[str] = None
    total: int
    won: int
    lost: int
    hit_rate: float
    avg_predicted_probability: float


class ModelMetrics(BaseModel):
    version: str
    model_type: str
    calibration_method: str
    trained_at: datetime
    train_matches_count: int
    test_matches_count: int
    brier_score_1x2: Optional[float] = None
    log_loss_1x2: Optional[float] = None
    brier_score_over25: Optional[float] = None
    log_loss_over25: Optional[float] = None
    brier_score_btts: Optional[float] = None
    calibration_buckets: List[CalibrationBucket] = []


class PredictionHistoryRow(BaseModel):
    prediction_id: int
    match_id: int
    kickoff_at: datetime
    competition_code: str
    competition_logo_url: Optional[str] = None
    home_team: str
    home_team_logo_url: Optional[str] = None
    away_team: str
    away_team_logo_url: Optional[str] = None
    market: str
    selection: str
    label_fr: str
    label_en: str
    calibrated_probability: float
    odds_at_prediction: Optional[float] = None
    odds_is_estimated: bool
    is_recommended: bool
    outcome_status: str  # won, lost, void, pending
    actual_result_label: Optional[str] = None
    is_demo: bool = False


class AppStatsResponse(BaseModel):
    total_tracked_predictions: int
    settled_predictions: int
    recommended_total: int
    recommended_won: int
    recommended_lost: int
    recommended_hit_rate: float
    threshold_target: float
    threshold_held: Optional[bool] = None
    calibration_buckets: List[CalibrationBucket]
    by_competition: List[BreakdownStat]
    by_market: List[BreakdownStat]
    active_model: Optional[ModelMetrics] = None
    recent_history: List[PredictionHistoryRow]
    data_mode: str
    note_fr: str
    note_en: str


class SyncTriggerResponse(BaseModel):
    status: str
    provider: str
    message: str
    details: Dict[str, object] = {}


class LiveStatRow(BaseModel):
    key: str
    label_fr: str
    label_en: str
    home_value: Optional[float] = None
    away_value: Optional[float] = None
    unit: str = ""


class LiveEventItem(BaseModel):
    minute: Optional[int] = None
    team_side: Optional[str] = None
    team_name: Optional[str] = None
    event_type: str  # goal, yellow_card, red_card, substitution, big_chance, other
    detail: str


class BigChanceAlert(BaseModel):
    team_side: str  # home, away
    team_name: str
    minute: Optional[int] = None
    label_fr: str
    label_en: str
    source: str


class LiveMatchItem(BaseModel):
    external_key: str
    local_match_id: Optional[int] = None
    kickoff_at: datetime
    status: str
    minute: Optional[int] = None
    competition_code: str
    competition_name: str
    competition_logo_url: Optional[str] = None
    home_team: str
    home_team_logo_url: Optional[str] = None
    away_team: str
    away_team_logo_url: Optional[str] = None
    home_goals: Optional[int] = None
    away_goals: Optional[int] = None
    home_ht_goals: Optional[int] = None
    away_ht_goals: Optional[int] = None
    stats_available: bool = False
    stats: List[LiveStatRow] = []
    events: List[LiveEventItem] = []
    big_chance_alerts: List[BigChanceAlert] = []
    source: str = "database"


class LiveBoardResponse(BaseModel):
    date: str
    fetched_at: datetime
    live_feed_mode: str  # pitchapi_live, pitchapi_post_match, football_data_delayed, db_fallback
    scores_may_be_delayed: bool = True
    live_stats_configured: bool = False
    big_chance_alerts_supported: bool = False
    live_count: int = 0
    finished_count: int = 0
    upcoming_count: int = 0
    message_fr: str
    message_en: str
    matches: List[LiveMatchItem]


class BrowseMatchItem(BaseModel):
    match_id: int
    kickoff_at: datetime
    is_today: bool
    status: str
    home_team: str
    home_team_logo_url: Optional[str] = None
    away_team: str
    away_team_logo_url: Optional[str] = None
    home_goals: Optional[int] = None
    away_goals: Optional[int] = None


class BrowseCompetitionGroup(BaseModel):
    code: str
    name: str
    country: str
    priority: int
    logo_url: Optional[str] = None
    today_count: int = 0
    total_count: int = 0
    matches: List[BrowseMatchItem]


class BrowseCountryGroup(BaseModel):
    country: str
    region: str
    today_count: int = 0
    total_count: int = 0
    competitions: List[BrowseCompetitionGroup]


class FixturesBrowseResponse(BaseModel):
    start_date: str
    days: int
    total_matches: int
    today_matches: int
    countries: List[BrowseCountryGroup]
