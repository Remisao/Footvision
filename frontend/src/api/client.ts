import type {
  AgentStatusResponse,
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

export interface AgentStreamCallbacks {
  onEvent: (event: string, data: Record<string, unknown>) => void
  onSlowServer?: () => void
  signal?: AbortSignal
}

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

export async function streamAgentChat(
  body: {
    message: string
    lang: 'fr' | 'en'
    history: Array<{ role: 'user' | 'assistant'; content: string }>
    favorite_team?: string | null
  },
  callbacks: AgentStreamCallbacks,
): Promise<void> {
  const timer = callbacks.onSlowServer ? window.setTimeout(callbacks.onSlowServer, 3500) : undefined
  try {
    const res = await fetch(`${API_BASE}/agent/chat`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Accept: 'text/event-stream',
      },
      body: JSON.stringify(body),
      signal: callbacks.signal,
    })

    if (!res.ok) {
      let detail = `HTTP ${res.status}`
      try {
        const errJson = (await res.json()) as { detail?: string }
        if (errJson.detail) detail = errJson.detail
      } catch {
        // Ignore si corps non JSON
      }
      throw new Error(detail)
    }

    if (!res.body) {
      throw new Error('SSE stream unavailable')
    }

    const reader = res.body.getReader()
    const decoder = new TextDecoder('utf-8')
    let buffer = ''

    const flushBlock = (rawBlock: string) => {
      const lines = rawBlock.split(/\r?\n/)
      let eventName = 'message'
      const dataLines: string[] = []
      for (const line of lines) {
        if (line.startsWith('event:')) {
          eventName = line.slice(6).trim()
        } else if (line.startsWith('data:')) {
          dataLines.push(line.slice(5).trim())
        }
      }
      if (!dataLines.length) return
      try {
        const parsed = JSON.parse(dataLines.join('\n')) as Record<string, unknown>
        callbacks.onEvent(eventName, parsed)
      } catch {
        // Ignore les trames malformées
      }
    }

    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const parts = buffer.split(/\r?\n\r?\n/)
      buffer = parts.pop() || ''
      for (const block of parts) {
        if (block.trim()) flushBlock(block)
      }
    }
    if (buffer.trim()) {
      flushBlock(buffer)
    }
  } finally {
    if (timer !== undefined) {
      window.clearTimeout(timer)
    }
  }
}

export const apiClient = {
  getHealth: (onSlow?: () => void) => fetchJson<HealthResponse>('/health', onSlow),
  getAgentStatus: (onSlow?: () => void) => fetchJson<AgentStatusResponse>('/agent/status', onSlow),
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
