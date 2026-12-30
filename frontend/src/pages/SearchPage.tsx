import { useEffect, useState } from 'react'
import { Search, Loader2, Info, CalendarClock } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { apiClient } from '../api/client'
import type { RecentMatchSummary, TeamProfileSummary, TeamSummary, UpcomingMatchesResponse } from '../api/types'
import { MatchCard } from '../components/MatchCard'
import { LogoBadge } from '../components/LogoBadge'

interface SearchPageProps {
  onSelectMatch: (matchId: number) => void
  refreshNonce: number
  onSlowServer: () => void
  onLoaded: () => void
}

function ResultBadge({ res, isEn }: { res: 'W' | 'D' | 'L'; isEn: boolean }) {
  if (res === 'W') {
    return (
      <span className="inline-flex h-6 w-6 items-center justify-center rounded bg-emerald-100 text-[11px] font-bold text-emerald-800 dark:bg-emerald-950/70 dark:text-emerald-300">
        {isEn ? 'W' : 'V'}
      </span>
    )
  }
  if (res === 'D') {
    return (
      <span className="inline-flex h-6 w-6 items-center justify-center rounded bg-amber-100 text-[11px] font-bold text-amber-800 dark:bg-amber-950/60 dark:text-amber-300">
        {isEn ? 'D' : 'N'}
      </span>
    )
  }
  return (
    <span className="inline-flex h-6 w-6 items-center justify-center rounded bg-red-100 text-[11px] font-bold text-red-800 dark:bg-red-950/60 dark:text-red-300">
      {isEn ? 'L' : 'D'}
    </span>
  )
}

function TeamHistoryPanel({
  profile,
  recentMatches,
  elo,
  isEn,
  t,
}: {
  profile: TeamProfileSummary
  recentMatches: RecentMatchSummary[]
  elo: number
  isEn: boolean
  t: (k: string, opts?: Record<string, string | number>) => string
}) {
  const dateFmt = new Intl.DateTimeFormat(isEn ? 'en-GB' : 'fr-FR', {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
  })

  const homeSplit =
    profile.home_avg_for !== null && profile.home_avg_against !== null
      ? `${profile.home_avg_for.toFixed(1)}/${profile.home_avg_against.toFixed(1)}`
      : '—'
  const awaySplit =
    profile.away_avg_for !== null && profile.away_avg_against !== null
      ? `${profile.away_avg_for.toFixed(1)}/${profile.away_avg_against.toFixed(1)}`
      : '—'

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <div className="rounded-lg border border-borderc bg-surface p-4 tabular-nums">
          <p className="text-xs text-muted">{t('match.elo')}</p>
          <p className="mt-1 text-2xl font-semibold text-ink">{Math.round(elo)}</p>
        </div>
        <div className="rounded-lg border border-borderc bg-surface p-4 tabular-nums">
          <p className="text-xs text-muted">{t('search.matchesAnalyzed')}</p>
          <p className="mt-1 text-2xl font-semibold text-ink">{profile.total_finished}</p>
          {profile.last_match_date && (
            <p className="text-[11px] text-muted">
              {t('search.lastMatch')}: {dateFmt.format(new Date(profile.last_match_date))}
            </p>
          )}
        </div>
        <div className="rounded-lg border border-borderc bg-surface p-4">
          <p className="text-xs text-muted">{t('search.form5Label')}</p>
          <div className="mt-2 flex items-center gap-1.5">
            {profile.last5_results.map((r, i) => (
              <ResultBadge key={i} res={r} isEn={isEn} />
            ))}
          </div>
          <p className="mt-1 text-[11px] text-muted tabular-nums">
            {isEn
              ? `${profile.last5_results.filter((r) => r === 'W').length}W - ${profile.last5_results.filter((r) => r === 'D').length}D - ${profile.last5_results.filter((r) => r === 'L').length}L`
              : profile.last5_record}
          </p>
        </div>
        <div className="rounded-lg border border-borderc bg-surface p-4 tabular-nums">
          <p className="text-xs text-muted">{t('search.avgGoalsLabel')}</p>
          <p className="mt-1 text-2xl font-semibold text-ink">
            {profile.avg_goals_for.toFixed(2)} / {profile.avg_goals_against.toFixed(2)}
          </p>
          <p className="text-[11px] text-muted">
            {t('search.homeAwaySplit', { h: homeSplit, a: awaySplit })}
          </p>
        </div>
      </div>

      {recentMatches.length > 0 && (
        <div className="rounded-lg border border-borderc bg-surface p-4 sm:p-5">
          <h3 className="mb-3 text-sm font-semibold text-ink">{t('search.recentMatchesTitle')}</h3>
          <ul className="divide-y divide-borderc">
            {recentMatches.map((rm) => (
              <li
                key={rm.match_id}
                className="flex flex-wrap items-center justify-between gap-2 py-2.5 text-sm"
              >
                <div className="flex min-w-0 items-center gap-2.5">
                  <ResultBadge res={rm.result} isEn={isEn} />
                  <LogoBadge src={rm.competition_logo_url} name={rm.competition_name} size="xs" />
                  <div className="min-w-0">
                    <p className="flex items-center gap-1.5 truncate font-medium text-ink">
                      <span className="text-xs text-muted">{rm.is_home ? (isEn ? 'H' : 'Dom') : (isEn ? 'A' : 'Ext')}</span>
                      <LogoBadge src={rm.opponent_logo_url} name={rm.opponent_name} size="xs" />
                      <span className="truncate">{rm.opponent_name}</span>
                    </p>
                    <p className="text-xs text-muted tabular-nums">
                      {rm.competition_name} · {dateFmt.format(new Date(rm.kickoff_at))}
                    </p>
                  </div>
                </div>
                <span className="rounded bg-surface2 px-2.5 py-1 font-semibold text-ink tabular-nums">
                  {rm.team_goals} – {rm.opponent_goals}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}

export function SearchPage({ onSelectMatch, refreshNonce, onSlowServer, onLoaded }: SearchPageProps) {
  const { t, i18n } = useTranslation()
  const isEn = i18n.language === 'en'
  const [query, setQuery] = useState('')
  const [suggestions, setSuggestions] = useState<TeamSummary[]>([])
  const [quickTeams, setQuickTeams] = useState<TeamSummary[]>([])
  const [selectedTeam, setSelectedTeam] = useState<TeamSummary | null>(null)
  const [upcoming, setUpcoming] = useState<UpcomingMatchesResponse | null>(null)
  const [dropdownOpen, setDropdownOpen] = useState(false)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(false)

  // Charge quelques équipes populaires ayant de vrais matchs à venir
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

  // Charge les 5 prochains matchs + le profil historique dès qu'une équipe est choisie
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

  const hasUpcoming = Boolean(upcoming && upcoming.matches.length > 0)
  const recentMatches = upcoming?.recent_matches ?? []
  const profile = upcoming?.team_profile ?? null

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
                suggestions.map((team) => {
                  const upCnt = team.upcoming_count ?? 0
                  return (
                    <li key={team.id} role="option" aria-selected={selectedTeam?.id === team.id}>
                      <button
                        type="button"
                        onMouseDown={(e) => e.preventDefault()}
                        onClick={() => handleChooseTeam(team)}
                        className="flex w-full items-center justify-between gap-2 px-4 py-2.5 text-left text-sm transition-colors hover:bg-surface2"
                      >
                        <div className="flex min-w-0 items-center gap-2.5">
                          <LogoBadge src={team.logo_url} name={team.name} size="sm" />
                          <div className="min-w-0">
                            <p className="truncate font-medium text-ink">{team.name}</p>
                            <p className="text-xs text-muted">{team.country}</p>
                          </div>
                        </div>
                        <div className="flex shrink-0 items-center gap-2">
                          {upCnt > 0 ? (
                            <span className="inline-flex items-center gap-1 rounded bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-300">
                              <CalendarClock className="h-3 w-3" aria-hidden="true" />
                              {t('search.upcomingBadge', { count: upCnt })}
                            </span>
                          ) : (team.finished_count ?? 0) > 0 ? (
                            <span className="rounded bg-surface2 px-2 py-0.5 text-[11px] text-muted">
                              {t('search.historyBadge')}
                            </span>
                          ) : null}
                          <span className="tabular-nums text-xs text-muted">
                            Elo {Math.round(team.elo_rating)}
                          </span>
                        </div>
                      </button>
                    </li>
                  )
                })
              )}
            </ul>
          )}
        </div>

        {/* Raccourcis d'équipes */}
        {quickTeams.length > 0 && (
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs text-muted">
              {t('search.popular')}{isEn ? ':' : ' :'}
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

      {/* Résultats : 5 prochains matchs ou profil historique réel */}
      <section className="space-y-4" aria-live="polite">
        {selectedTeam && (
          <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-borderc pb-2">
            <h2 className="flex items-center gap-2 text-lg font-semibold text-ink">
              <LogoBadge src={selectedTeam.logo_url} name={selectedTeam.name} size="md" />
              {selectedTeam.name} — {hasUpcoming || loading ? t('search.upcomingTitle') : t('search.historyTitle')}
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
          <div className="space-y-4">
            <div className="flex items-start gap-2.5 rounded-lg border border-amber-700/20 bg-amber-50 p-3.5 text-xs text-amber-900 dark:border-amber-400/20 dark:bg-amber-950/40 dark:text-amber-200">
              <Info className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <p>{profile ? t('search.noUpcomingExplained') : t('search.noUpcoming')}</p>
            </div>
            {profile && (
              <TeamHistoryPanel
                profile={profile}
                recentMatches={recentMatches}
                elo={upcoming.team.elo_rating}
                isEn={isEn}
                t={t}
              />
            )}
          </div>
        )}

        {!loading && !error && upcoming && upcoming.matches.length > 0 && (
          <div className="space-y-6">
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              {upcoming.matches.map((m) => (
                <MatchCard key={m.match_id} match={m} onSelect={onSelectMatch} />
              ))}
            </div>
            {profile && recentMatches.length > 0 && (
              <div className="space-y-3 pt-2">
                <h3 className="text-base font-semibold text-ink">{t('search.historyTitle')}</h3>
                <TeamHistoryPanel
                  profile={profile}
                  recentMatches={recentMatches}
                  elo={upcoming.team.elo_rating}
                  isEn={isEn}
                  t={t}
                />
              </div>
            )}
          </div>
        )}
      </section>
    </div>
  )
}
