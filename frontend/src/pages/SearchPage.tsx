import { useEffect, useState } from 'react'
import { Search, Loader2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { apiClient } from '../api/client'
import type { TeamSummary, UpcomingMatchesResponse } from '../api/types'
import { MatchCard } from '../components/MatchCard'
import { LogoBadge } from '../components/LogoBadge'

interface SearchPageProps {
  onSelectMatch: (matchId: number) => void
  refreshNonce: number
  onSlowServer: () => void
  onLoaded: () => void
}

export function SearchPage({ onSelectMatch, refreshNonce, onSlowServer, onLoaded }: SearchPageProps) {
  const { t, i18n } = useTranslation()
  const [query, setQuery] = useState('')
  const [suggestions, setSuggestions] = useState<TeamSummary[]>([])
  const [quickTeams, setQuickTeams] = useState<TeamSummary[]>([])
  const [selectedTeam, setSelectedTeam] = useState<TeamSummary | null>(null)
  const [upcoming, setUpcoming] = useState<UpcomingMatchesResponse | null>(null)
  const [dropdownOpen, setDropdownOpen] = useState(false)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(false)

  // Charge quelques équipes populaires pour démarrage rapide
  useEffect(() => {
    let active = true
    apiClient
      .searchTeams('')
      .then((teams) => {
        if (!active) return
        setQuickTeams(teams.slice(0, 6))
        if (!selectedTeam && teams.length > 0) {
          setSelectedTeam(teams[0])
        }
      })
      .catch(() => {})
    return () => {
      active = false
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // Autocomplétion temps réel (débouncée 180 ms)
  useEffect(() => {
    if (!query.trim()) {
      setSuggestions([])
      return
    }
    let active = true
    const timer = window.setTimeout(() => {
      apiClient
        .searchTeams(query.trim())
        .then((res) => {
          if (active) setSuggestions(res)
        })
        .catch(() => {
          if (active) setSuggestions([])
        })
    }, 180)
    return () => {
      active = false
      window.clearTimeout(timer)
    }
  }, [query])

  // Charge les 5 prochains matchs dès qu'une équipe est choisie
  useEffect(() => {
    if (!selectedTeam) return
    let active = true
    setLoading(true)
    setError(false)
    apiClient
      .getUpcomingMatches(selectedTeam.id, onSlowServer)
      .then((res) => {
        if (!active) return
        setUpcoming(res)
        onLoaded()
      })
      .catch(() => {
        if (active) setError(true)
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [selectedTeam, refreshNonce, onSlowServer, onLoaded])

  const handleChooseTeam = (team: TeamSummary) => {
    setSelectedTeam(team)
    setQuery(team.name)
    setDropdownOpen(false)
  }

  return (
    <div className="space-y-6">
      <section className="space-y-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-ink sm:text-3xl">
            {t('search.title')}
          </h1>
          <p className="mt-1 max-w-2xl text-sm text-muted">{t('search.subtitle')}</p>
        </div>

        {/* Barre de recherche avec autocomplétion */}
        <div className="relative max-w-xl">
          <label htmlFor="team-search" className="sr-only">
            {t('search.placeholder')}
          </label>
          <Search
            className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-muted"
            aria-hidden="true"
          />
          <input
            id="team-search"
            type="search"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value)
              setDropdownOpen(true)
            }}
            onFocus={() => setDropdownOpen(true)}
            onBlur={() => window.setTimeout(() => setDropdownOpen(false), 160)}
            placeholder={t('search.placeholder')}
            autoComplete="off"
            className="w-full rounded-lg border border-borderc bg-surface py-3 pl-10 pr-4 text-sm text-ink placeholder:text-muted focus:border-accent"
          />

          {dropdownOpen && query.trim().length > 0 && (
            <ul
              role="listbox"
              aria-label={t('search.title')}
              className="absolute z-20 mt-1.5 max-h-72 w-full overflow-auto rounded-lg border border-borderc bg-surface py-1 shadow-lg"
            >
              {suggestions.length === 0 ? (
                <li className="px-4 py-3 text-sm text-muted">{t('search.noResults')}</li>
              ) : (
                suggestions.map((team) => (
                  <li key={team.id} role="option" aria-selected={selectedTeam?.id === team.id}>
                    <button
                      type="button"
                      onMouseDown={(e) => e.preventDefault()}
                      onClick={() => handleChooseTeam(team)}
                      className="flex w-full items-center justify-between px-4 py-2.5 text-left text-sm transition-colors hover:bg-surface2"
                    >
                      <div className="flex items-center gap-2.5">
                        <LogoBadge src={team.logo_url} name={team.name} size="sm" />
                        <div>
                          <p className="font-medium text-ink">{team.name}</p>
                          <p className="text-xs text-muted">{team.country}</p>
                        </div>
                      </div>
                      <span className="tabular-nums text-xs text-muted">
                        Elo {Math.round(team.elo_rating)}
                      </span>
                    </button>
                  </li>
                ))
              )}
            </ul>
          )}
        </div>

        {/* Raccourcis d'équipes */}
        {quickTeams.length > 0 && (
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs text-muted">
              {t('search.popular')}{i18n.language === 'en' ? ':' : ' :'}
            </span>
            {quickTeams.map((team) => {
              const active = selectedTeam?.id === team.id
              return (
                <button
                  key={team.id}
                  type="button"
                  onClick={() => handleChooseTeam(team)}
                  className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs font-medium transition-colors ${
                    active
                      ? 'border-accent bg-accentSoft text-accent'
                      : 'border-borderc bg-surface text-ink hover:border-accent/50'
                  }`}
                >
                  <LogoBadge src={team.logo_url} name={team.name} size="xs" />
                  {team.short_name}
                </button>
              )
            })}
          </div>
        )}
      </section>

      {/* Résultats : 5 prochains matchs */}
      <section className="space-y-3" aria-live="polite">
        {selectedTeam && (
          <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-borderc pb-2">
            <h2 className="flex items-center gap-2 text-lg font-semibold text-ink">
              <LogoBadge src={selectedTeam.logo_url} name={selectedTeam.name} size="md" />
              {selectedTeam.name} — {t('search.upcomingTitle')}
            </h2>
            <span className="tabular-nums text-xs text-muted">
              {selectedTeam.country} | Elo {Math.round(selectedTeam.elo_rating)}
            </span>
          </div>
        )}

        {loading && (
          <div className="space-y-3" role="status" aria-busy="true">
            <div className="flex items-center gap-2 text-sm text-muted">
              <Loader2 className="h-4 w-4 animate-spin text-accent" aria-hidden="true" />
              <span>...</span>
            </div>
            {[1, 2, 3].map((k) => (
              <div key={k} className="h-36 animate-pulse rounded-lg border border-borderc bg-surface" />
            ))}
          </div>
        )}

        {!loading && error && (
          <div role="alert" className="rounded-lg border border-red-300 bg-red-50 p-4 text-sm text-red-900 dark:border-red-900/60 dark:bg-red-950/40 dark:text-red-200">
            <p>{t('errors.loadFailed')}</p>
            <button
              type="button"
              onClick={() => selectedTeam && setSelectedTeam({ ...selectedTeam })}
              className="mt-2 rounded bg-red-800 px-3 py-1 text-xs font-medium text-white hover:bg-red-700"
            >
              {t('errors.retry')}
            </button>
          </div>
        )}

        {!loading && !error && upcoming && upcoming.matches.length === 0 && (
          <div className="rounded-lg border border-borderc bg-surface p-8 text-center text-sm text-muted">
            {t('search.noUpcoming')}
          </div>
        )}

        {!loading && !error && upcoming && upcoming.matches.length > 0 && (
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            {upcoming.matches.map((m) => (
              <MatchCard key={m.match_id} match={m} onSelect={onSelectMatch} />
            ))}
          </div>
        )}
      </section>
    </div>
  )
}
