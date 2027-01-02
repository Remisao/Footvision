export interface HealthResponse {
  status: string
  app_name: string
  version: string
  data_mode: 'live' | 'demo'
  last_updated_at: string | null
  active_model_version: string | null
  confidence_threshold: number
  total_teams: number
  total_matches: number
  upcoming_matches: number
  odds_api_configured?: boolean
  odds_preferred_bookmaker?: string
  disclaimer_fr: string
  disclaimer_en: string
}

export interface TeamSummary {
  id: number
  name: string
  short_name: string
  country: string
  logo_url: string | null
  elo_rating: number
  stadium_name: string | null
  is_demo: boolean
  upcoming_count?: number
  finished_count?: number
}

export interface MarketOption {
  market: string
  selection: string
  label_fr: string
  label_en: string
  raw_probability: number
  calibrated_probability: number
  odds: number | null
  odds_is_estimated: boolean
  odds_bookmaker?: string | null
  confidence_tier: 'high' | 'moderate' | 'low'
  is_recommended: boolean
}

export interface ScoreScenario {
  score: string
  probability: number
  label_fr: string
  label_en: string
}

export interface DataAvailability {
  halftime_ft: boolean
  corners: boolean
  cards: boolean
  shots_xg_proxy: boolean
  odds_live: boolean
  odds_movement: boolean
  referee: boolean
  weather: boolean
  injuries_lineups: boolean
  coach_changes: boolean
}

export interface TeamContextStats {
  form_5_points: number
  form_5_string: string
  form_10_points: number
  goals_scored_avg: number
  goals_conceded_avg: number
  venue_goals_scored_avg: number
  venue_goals_conceded_avg: number
  xg_proxy_for: number | null
  xg_proxy_against: number | null
  rest_days: number | null
  matches_last_14d: number
  league_position: number | null
  motivation_tag: string
  elo_rating: number
}

export interface MatchContext {
  home: TeamContextStats
  away: TeamContextStats
  h2h_matches: number
  h2h_home_wins: number
  h2h_draws: number
  h2h_away_wins: number
  referee_name: string | null
  referee_avg_cards: number | null
  weather_summary: string | null
  weather_temp_c: number | null
  weather_precip_mm: number | null
  weather_wind_kmh: number | null
  odds_movement_home: number | null
  odds_movement_away: number | null
  expected_home_goals: number
  expected_away_goals: number
}

export interface MarketGroups {
  one_x_two: MarketOption[]
  double_chance: MarketOption[]
  over_under: MarketOption[]
  btts: MarketOption[]
  handicap: MarketOption[]
  total_goals_band: MarketOption[]
  ht_ft: MarketOption[]
  corners: MarketOption[]
  cards: MarketOption[]
}

export interface MatchAnalysis {
  match_id: number
  kickoff_at: string
  status: string
  competition_code: string
  competition_name: string
  competition_country: string
  competition_logo_url?: string | null
  season: string
  matchday: number | null
  venue: string | null
  home_team: TeamSummary
  away_team: TeamSummary
  is_home_for_search: boolean | null
  is_demo: boolean
  model_version: string
  markets: MarketGroups
  top_scenarios: ScoreScenario[]
  best_bet: MarketOption | null
  has_reliable_bet: boolean
  recommendation_status: 'recommended' | 'no_reliable_bet'
  explanation_fr: string
  explanation_en: string
  explanation_source: string
  data_availability: DataAvailability
  context: MatchContext
}

export interface RecentMatchSummary {
  match_id: number
  kickoff_at: string
  competition_code: string
  competition_name: string
  competition_logo_url?: string | null
  is_home: boolean
  opponent_name: string
  opponent_logo_url?: string | null
  team_goals: number
  opponent_goals: number
  result: 'W' | 'D' | 'L'
}

export interface TeamProfileSummary {
  total_finished: number
  last_match_date: string | null
  last5_record: string
  last10_record: string
  last5_results: Array<'W' | 'D' | 'L'>
  avg_goals_for: number
  avg_goals_against: number
  home_avg_for: number | null
  home_avg_against: number | null
  away_avg_for: number | null
  away_avg_against: number | null
}

export interface UpcomingMatchesResponse {
  team: TeamSummary
  count: number
  matches: MatchAnalysis[]
  recent_matches?: RecentMatchSummary[]
  team_profile?: TeamProfileSummary | null
}

export interface DailyPickItem {
  match_id: number
  kickoff_at: string
  competition_code: string
  competition_name: string
  competition_logo_url?: string | null
  home_team: string
  home_team_logo_url?: string | null
  away_team: string
  away_team_logo_url?: string | null
  pick: MarketOption
  expected_home_goals: number
  expected_away_goals: number
  explanation_fr: string
  explanation_en: string
  is_demo: boolean
  outcome_status?: 'won' | 'lost' | 'void' | 'pending'
  actual_score?: string | null
  actual_result_label?: string | null
}

export interface ComboSummary {
  label: string
  picks_count: number
  combined_odds: number
  odds_includes_estimates: boolean
  real_combined_probability: number
  min_odds?: number | null
  max_odds?: number | null
  min_odds_met?: boolean
  won_count?: number
  lost_count?: number
  pending_count?: number
  void_count?: number
  combo_outcome?: 'won' | 'lost' | 'void' | 'pending'
  picks: DailyPickItem[]
}

export interface DailyPicksResponse {
  date: string
  analyzed_matches_count: number
  reliable_matches_count: number
  confidence_threshold: number
  min_combined_odds?: number | null
  max_combined_odds: number
  max_daily_picks?: number | null
  selection_strategy?: string
  status: 'picks_found' | 'no_reliable_picks'
  message_fr: string
  message_en: string
  is_snapshot?: boolean
  frozen_at?: string | null
  main_combo: ComboSummary | null
  combo_15_25?: ComboSummary | null
  combo_25_35?: ComboSummary | null
  combo_100_plus?: ComboSummary | null
  safe_combo: ComboSummary | null
  data_mode: string
}

export interface DailyHistoryComboStats {
  picks_count: number
  combined_odds: number
  won_count: number
  lost_count: number
  pending_count: number
  void_count: number
  combo_outcome: 'won' | 'lost' | 'void' | 'pending'
}

export interface DailyHistoryItem {
  date: string
  analyzed_matches_count: number
  frozen_at: string
  main: DailyHistoryComboStats | null
  safe: DailyHistoryComboStats | null
}

export interface DailyHistoryResponse {
  total_days: number
  days: DailyHistoryItem[]
}

export interface CalibrationBucket {
  bucket: string
  count: number
  predicted_avg: number
  actual_hit_rate: number
}

export interface BreakdownStat {
  key: string
  label_fr: string
  label_en: string
  logo_url?: string | null
  total: number
  won: number
  lost: number
  hit_rate: number
  avg_predicted_probability: number
}

export interface ModelMetrics {
  version: string
  model_type: string
  calibration_method: string
  trained_at: string
  train_matches_count: number
  test_matches_count: number
  brier_score_1x2: number | null
  log_loss_1x2: number | null
  brier_score_over25: number | null
  log_loss_over25: number | null
  brier_score_btts: number | null
  calibration_buckets: CalibrationBucket[]
}

export interface PredictionHistoryRow {
  prediction_id: number
  match_id: number
  kickoff_at: string
  competition_code: string
  competition_logo_url?: string | null
  home_team: string
  home_team_logo_url?: string | null
  away_team: string
  away_team_logo_url?: string | null
  market: string
  selection: string
  label_fr: string
  label_en: string
  calibrated_probability: number
  odds_at_prediction: number | null
  odds_is_estimated: boolean
  is_recommended: boolean
  outcome_status: 'won' | 'lost' | 'void' | 'pending'
  actual_result_label: string | null
  is_demo: boolean
}

export interface AppStatsResponse {
  total_tracked_predictions: number
  settled_predictions: number
  recommended_total: number
  recommended_won: number
  recommended_lost: number
  recommended_hit_rate: number
  threshold_target: number
  threshold_held: boolean | null
  calibration_buckets: CalibrationBucket[]
  by_competition: BreakdownStat[]
  by_market: BreakdownStat[]
  active_model: ModelMetrics | null
  recent_history: PredictionHistoryRow[]
  data_mode: string
  note_fr: string
  note_en: string
}

export interface LiveStatRow {
  key: string
  label_fr: string
  label_en: string
  home_value: number | null
  away_value: number | null
  unit: string
}

export interface LiveEventItem {
  minute: number | null
  team_side: 'home' | 'away' | null
  team_name: string | null
  event_type: 'goal' | 'yellow_card' | 'red_card' | 'substitution' | 'big_chance' | 'other'
  detail: string
}

export interface BigChanceAlert {
  team_side: 'home' | 'away'
  team_name: string
  minute: number | null
  label_fr: string
  label_en: string
  source: string
}

export interface LiveMatchItem {
  external_key: string
  local_match_id: number | null
  kickoff_at: string
  status: string
  minute: number | null
  competition_code: string
  competition_name: string
  competition_logo_url: string | null
  home_team: string
  home_team_logo_url: string | null
  away_team: string
  away_team_logo_url: string | null
  home_goals: number | null
  away_goals: number | null
  home_ht_goals: number | null
  away_ht_goals: number | null
  stats_available: boolean
  stats: LiveStatRow[]
  events: LiveEventItem[]
  big_chance_alerts: BigChanceAlert[]
  source: string
}

export interface LiveBoardResponse {
  date: string
  fetched_at: string
  live_feed_mode: 'pitchapi_live' | 'pitchapi_post_match' | 'football_data_delayed' | 'db_fallback'
  scores_may_be_delayed: boolean
  live_stats_configured: boolean
  big_chance_alerts_supported: boolean
  live_count: number
  finished_count: number
  upcoming_count: number
  message_fr: string
  message_en: string
  matches: LiveMatchItem[]
}

export interface BrowseMatchItem {
  match_id: number
  kickoff_at: string
  is_today: boolean
  status: string
  home_team: string
  home_team_logo_url: string | null
  away_team: string
  away_team_logo_url: string | null
  home_goals: number | null
  away_goals: number | null
}

export interface BrowseCompetitionGroup {
  code: string
  name: string
  country: string
  priority: number
  logo_url: string | null
  today_count: number
  total_count: number
  matches: BrowseMatchItem[]
}

export interface BrowseCountryGroup {
  country: string
  region: string
  today_count: number
  total_count: number
  competitions: BrowseCompetitionGroup[]
}

export interface FixturesBrowseResponse {
  start_date: string
  days: number
  total_matches: number
  today_matches: number
  countries: BrowseCountryGroup[]
}

export interface AgentStatusResponse {
  enabled: boolean
  mode: 'claude' | 'deterministic'
  light_model: string
  strong_model: string
  tools: string[]
  max_tool_calls: number
  rate_limit_per_min: number
  odds_api_configured: boolean
  disclaimer_fr: string
  disclaimer_en: string
}

export interface AgentFixtureRow {
  match_id: number
  kickoff_at: string
  is_today: boolean
  status: string
  country: string
  competition_code: string
  competition_name: string
  competition_logo_url?: string | null
  home_team: string
  home_team_logo_url?: string | null
  away_team: string
  away_team_logo_url?: string | null
  home_goals: number | null
  away_goals: number | null
}

export interface AgentFixturesCardData {
  start_date: string
  days: number
  filter: string | null
  total_count: number
  source: string
  as_of: string
  matches: AgentFixtureRow[]
}

export interface AgentUpcomingCompact {
  match_id: number
  kickoff_at: string
  competition_name: string
  competition_logo_url?: string | null
  home_team: string
  home_team_logo_url?: string | null
  away_team: string
  away_team_logo_url?: string | null
  is_home_for_search: boolean | null
  best_bet_label_fr: string | null
  best_bet_label_en: string | null
  best_bet_prob: number | null
}

export interface AgentTeamFormCardData {
  team: TeamSummary
  team_profile: TeamProfileSummary | null
  recent_matches: RecentMatchSummary[]
  upcoming_matches: AgentUpcomingCompact[]
  source: string
  as_of: string
}

export interface AgentMatchPredictionCardData {
  source: string
  as_of: string
  match: MatchAnalysis
}

export interface AgentLiveScoresCardData {
  date: string
  feed_mode: string
  scores_may_be_delayed: boolean
  live_count: number
  finished_count: number
  upcoming_count: number
  source: string
  as_of: string
  matches: Array<{
    local_match_id: number | null
    kickoff_at: string
    status: string
    minute: number | null
    competition_name: string
    competition_logo_url?: string | null
    home_team: string
    home_team_logo_url?: string | null
    away_team: string
    away_team_logo_url?: string | null
    home_goals: number | null
    away_goals: number | null
    big_chance_alerts?: Array<{ team_name: string; label_fr: string; label_en: string; minute: number | null }>
  }>
}

export interface AgentDailyPicksCardData {
  date: string
  tier: string
  is_snapshot: boolean
  odds_api_configured: boolean
  picks_count: number
  removed_unavailable_count: number
  combined_odds: number
  real_combined_probability: number
  source: string
  as_of: string
  picks: Array<{
    match_id: number
    kickoff_at: string
    competition_name: string
    competition_logo_url?: string | null
    home_team: string
    home_team_logo_url?: string | null
    away_team: string
    away_team_logo_url?: string | null
    label_fr: string
    label_en: string
    calibrated_probability: number
    odds: number | null
    odds_bookmaker?: string | null
    odds_is_estimated: boolean
    outcome_status?: string
    actual_score?: string | null
  }>
}

export interface AgentStandingsCardData {
  competition_code: string
  competition_name: string
  competition_logo_url?: string | null
  season: string
  source: string
  as_of: string
  table: Array<{
    position: number
    team_name: string
    logo_url?: string | null
    played: number
    won: number
    draw: number
    lost: number
    gd: number
    points: number
  }>
}

export interface AgentSimulationCardData {
  competition_name: string
  competition_logo_url?: string | null
  season: string
  simulations: number
  remaining_matches_simulated: number
  source: string
  as_of: string
  results: Array<{
    team_name: string
    logo_url?: string | null
    current_points: number
    avg_final_points: number
    title_prob: number
    top4_prob: number
    relegation_prob: number
  }>
}

export interface AgentPlayerStatsCardData {
  competition_code: string
  competition_name: string
  source: string
  as_of: string
  limitation: string
  players: Array<{
    player_name: string
    team_name: string
    team_logo_url?: string | null
    competition_name: string
    played_matches: number
    goals: number
    assists: number | null
    penalties: number | null
    goals_per_match: number
  }>
}

export interface AgentNewsListCardData {
  source: string
  as_of: string
  query: string | null
  items: Array<{
    source: string
    title: string
    summary: string
    link: string
    published_at: string
    tag: 'Officiel' | 'Rumeur' | string
  }>
}

export type AgentCard =
  | { card_type: 'fixtures_list'; data: AgentFixturesCardData }
  | { card_type: 'team_form'; data: AgentTeamFormCardData }
  | { card_type: 'match_prediction'; data: AgentMatchPredictionCardData }
  | { card_type: 'live_scores'; data: AgentLiveScoresCardData }
  | { card_type: 'daily_picks'; data: AgentDailyPicksCardData }
  | { card_type: 'standings'; data: AgentStandingsCardData }
  | { card_type: 'simulation'; data: AgentSimulationCardData }
  | { card_type: 'player_stats'; data: AgentPlayerStatsCardData }
  | { card_type: 'news_list'; data: AgentNewsListCardData }

export interface AgentToolTrace {
  tool: string
  ok?: boolean
  source?: string
  as_of?: string
}

export interface AgentChatMessage {
  id: string
  role: 'user' | 'assistant'
  content: string
  createdAt: string
  mode?: 'claude' | 'deterministic'
  model?: string
  tools?: AgentToolTrace[]
  cards?: AgentCard[]
  notice?: string
  isStreaming?: boolean
}

