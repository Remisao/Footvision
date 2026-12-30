import type {
  AppStatsResponse,
  DailyHistoryResponse,
  DailyPicksResponse,
  FixturesBrowseResponse,
  HealthResponse,
  LiveBoardResponse,
  MatchAnalysis,
  TeamSummary,
  UpcomingMatchesResponse,
} from './types'

// Aucune clé API côté client : uniquement l'URL publique du backend FastAPI
const RAW_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined) || ''
const API_BASE = RAW_BASE.replace(/\/$/, '') + '/api/v1'

async function fetchJson<T>(path: string, onSlowServer?: () => void): Promise<T> {
  const timer = onSlowServer ? window.setTimeout(onSlowServer, 3500) : undefined
  try {
    const res = await fetch(`${API_BASE}${path}`, {
      headers: { Accept: 'application/json' },
    })
    if (!res.ok) {
      throw new Error(`HTTP ${res.status}`)
    }
    const data = (await res.json()) as T
    // Sauvegarde de secours locale pour le mode hors-ligne
    try {
      window.localStorage.setItem(`calibre_cache:${path}`, JSON.stringify(data))
    } catch {
      // Ignore si le stockage local est plein
    }
    return data
  } catch (err) {
    // Repli gracieux sur le cache local si l'utilisateur est hors-ligne
    try {
      const cached = window.localStorage.getItem(`calibre_cache:${path}`)
      if (cached) {
        return JSON.parse(cached) as T
      }
    } catch {
      // Rien en cache
    }
    throw err
  } finally {
    if (timer !== undefined) {
      window.clearTimeout(timer)
    }
  }
}

export const apiClient = {
  getHealth: (onSlow?: () => void) => fetchJson<HealthResponse>('/health', onSlow),
  searchTeams: (q: string) =>
    fetchJson<TeamSummary[]>(`/teams/search?q=${encodeURIComponent(q)}&limit=10`),
  getUpcomingMatches: (teamId: number, onSlow?: () => void) =>
    fetchJson<UpcomingMatchesResponse>(`/teams/${teamId}/upcoming?limit=5`, onSlow),
  getMatchAnalysis: (matchId: number, onSlow?: () => void) =>
    fetchJson<MatchAnalysis>(`/matches/${matchId}/analysis`, onSlow),
  getBrowseFixtures: (days = 28, onSlow?: () => void) =>
    fetchJson<FixturesBrowseResponse>(`/matches/browse?days=${days}`, onSlow),
  getLiveMatches: (date?: string, onSlow?: () => void) => {
    const query = date ? `?date=${encodeURIComponent(date)}` : ''
    return fetchJson<LiveBoardResponse>(`/matches/live${query}`, onSlow)
  },
  getDailyPicks: (date?: string, onSlow?: () => void) => {
    const query = date ? `?date=${encodeURIComponent(date)}` : ''
    return fetchJson<DailyPicksResponse>(`/daily-picks${query}`, onSlow)
  },
  getDailyPicksHistory: (limit = 365) =>
    fetchJson<DailyHistoryResponse>(`/daily-picks/history?limit=${limit}`),
  getAppStats: (onSlow?: () => void) => fetchJson<AppStatsResponse>('/stats', onSlow),
}
