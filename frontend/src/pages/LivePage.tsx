import { useCallback, useEffect, useState } from 'react'
import {
  Radio,
  Calendar,
  ChevronDown,
  ChevronUp,
  ChevronRight,
  Flame,
  Info,
  BarChart2,
  Clock,
} from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { apiClient } from '../api/client'
import type { LiveBoardResponse, LiveMatchItem } from '../api/types'
import { LogoBadge } from '../components/LogoBadge'

interface LivePageProps {
  onSelectMatch: (matchId: number) => void
  refreshNonce: number
  onSlowServer: () => void
  onLoaded: () => void
}

type StatusFilter = 'all' | 'live' | 'upcoming' | 'finished'

function isLiveStatus(status: string): boolean {
  const s = status.toUpperCase()
  return s === 'IN_PLAY' || s === 'PAUSED' || s === 'LIVE'
}

function isUpcomingStatus(status: string): boolean {
  const s = status.toUpperCase()
  return s === 'TIMED' || s === 'SCHEDULED'
}

function formatStatVal(val: number | null, unit: string): string {
  if (val === null) return '—'
  if (Number.isInteger(val)) return `${val}${unit}`
  return `${val.toFixed(2)}${unit}`
}

export function LivePage({ onSelectMatch, refreshNonce, onSlowServer, onLoaded }: LivePageProps) {
  const { t, i18n } = useTranslation()
  const isEn = i18n.language === 'en'
  const todayUtc = new Date().toISOString().slice(0, 10)
  const [date, setDate] = useState(todayUtc)
  const [filter, setFilter] = useState<StatusFilter>('all')
  const [autoPoll, setAutoPoll] = useState(true)
  const [expanded, setExpanded] = useState<Record<string, boolean>>({})
  const [data, setData] = useState<LiveBoardResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(false)

  const loadBoard = useCallback(
    (showSpinner: boolean) => {
      if (showSpinner) setLoading(true)
      setError(false)
      return apiClient
        .getLiveMatches(date, showSpinner ? onSlowServer : undefined)
        .then((res) => {
          setData(res)
          onLoaded()
        })
        .catch(() => {
          setError(true)
        })
        .finally(() => {
          if (showSpinner) setLoading(false)
        })
    },
    [date, onSlowServer, onLoaded],
  )

  useEffect(() => {
    loadBoard(true)
  }, [loadBoard, refreshNonce])

  // Rafraîchissement automatique léger toutes les 60 s (protège les quotas API)
  useEffect(() => {
    if (!autoPoll || date !== todayUtc) return
    const id = window.setInterval(() => {
      loadBoard(false)
    }, 60_000)
    return () => window.clearInterval(id)
  }, [autoPoll, date, todayUtc, loadBoard])

  const filteredMatches: LiveMatchItem[] = (data?.matches ?? []).filter((m) => {
    if (filter === 'live') return isLiveStatus(m.status)
    if (filter === 'upcoming') return isUpcomingStatus(m.status)
    if (filter === 'finished') return m.status.toUpperCase() === 'FINISHED'
    return true
  })

  const statusBadge = (m: LiveMatchItem) => {
    const s = m.status.toUpperCase()
    if (s === 'IN_PLAY' || s === 'LIVE') {
      return (
        <span className="inline-flex items-center gap-1 rounded bg-red-600 px-2 py-0.5 text-[11px] font-semibold text-white">
          <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-white" aria-hidden="true" />
          {m.minute !== null ? `${m.minute}'` : t('live.statusLive')}
        </span>
      )
    }
    if (s === 'PAUSED') {
      return (
        <span className="rounded bg-amber-600 px-2 py-0.5 text-[11px] font-semibold text-white">
          {t('live.statusPaused')}
        </span>
      )
    }
    if (s === 'FINISHED') {
      return (
        <span className="rounded bg-surface2 px-2 py-0.5 text-[11px] font-medium text-muted">
          {t('live.statusFinished')}
        </span>
      )
    }
    if (s === 'POSTPONED' || s === 'CANCELLED') {
      return (
        <span className="rounded bg-surface2 px-2 py-0.5 text-[11px] font-medium text-amber-700 dark:text-amber-300">
          {t('live.statusPostponed')}
        </span>
      )
    }
    return (
      <span className="inline-flex items-center gap-1 rounded bg-surface2 px-2 py-0.5 text-[11px] font-medium text-ink tabular-nums">
        <Clock className="h-3 w-3 text-muted" aria-hidden="true" />
        {new Date(m.kickoff_at).toLocaleTimeString(isEn ? 'en-GB' : 'fr-FR', {
          hour: '2-digit',
          minute: '2-digit',
        })}
      </span>
    )
  }

  return (
    <div className="space-y-6">
      {/* En-tête */}
      <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h1 className="flex items-center gap-2 text-2xl font-semibold tracking-tight text-ink sm:text-3xl">
            <Radio className="h-6 w-6 text-accent" aria-hidden="true" />
            {t('live.title')}
          </h1>
          <p className="mt-1 max-w-2xl text-sm text-muted">{t('live.subtitle')}</p>
        </div>

        <div className="flex flex-wrap items-end gap-2">
          <button
            type="button"
            onClick={() => setAutoPoll((v) => !v)}
            className={`rounded-md border px-3 py-2 text-xs font-medium transition-colors ${
              autoPoll
                ? 'border-accent bg-accentSoft text-accent'
                : 'border-borderc bg-surface text-muted'
            }`}
          >
            {autoPoll ? t('live.autoPollOn') : t('live.autoPollOff')}
          </button>

          <label className="flex flex-col gap-1 text-xs text-muted">
            <span className="flex items-center gap-1">
              <Calendar className="h-3.5 w-3.5" aria-hidden="true" />
              {t('daily.dateLabel')}
            </span>
            <input
              type="date"
              value={date}
              onChange={(e) => setDate(e.target.value)}
              className="rounded-md border border-borderc bg-surface px-3 py-1.5 text-sm text-ink tabular-nums"
            />
          </label>
        </div>
      </div>

      {/* Transparence sur la source des scores et des statistiques */}
      {data && (
        <div className="flex flex-wrap items-start justify-between gap-2 rounded-lg border border-borderc bg-surface px-4 py-3 text-xs">
          <p className="flex max-w-3xl items-start gap-2 text-muted">
            <Info className="mt-0.5 h-4 w-4 shrink-0 text-accent" aria-hidden="true" />
            <span>{isEn ? data.message_en : data.message_fr}</span>
          </p>
          {data.scores_may_be_delayed && (
            <span className="rounded bg-amber-50 px-2 py-0.5 font-medium text-amber-800 dark:bg-amber-950/50 dark:text-amber-200">
              {t('live.delayedBadge')}
            </span>
          )}
        </div>
      )}

      {/* Filtres rapides */}
      <div className="flex flex-wrap gap-1.5">
        {(
          [
            ['all', `${t('live.filterAll')} (${data?.matches.length ?? 0})`],
            ['live', `${t('live.filterLive')} (${data?.live_count ?? 0})`],
            ['upcoming', `${t('live.filterUpcoming')} (${data?.upcoming_count ?? 0})`],
            ['finished', `${t('live.filterFinished')} (${data?.finished_count ?? 0})`],
          ] as [StatusFilter, string][]
        ).map(([id, label]) => (
          <button
            key={id}
            type="button"
            onClick={() => setFilter(id)}
            className={`rounded-md border px-3 py-1.5 text-xs font-medium transition-colors tabular-nums ${
              filter === id
                ? 'border-accent bg-accentSoft text-accent'
                : 'border-borderc bg-surface text-muted hover:text-ink'
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      {loading && (
        <div className="space-y-3" role="status" aria-busy="true">
          <div className="h-24 animate-pulse rounded-lg border border-borderc bg-surface" />
          <div className="h-24 animate-pulse rounded-lg border border-borderc bg-surface" />
        </div>
      )}

      {!loading && error && (
        <div role="alert" className="rounded-lg border border-red-300 bg-red-50 p-4 text-sm text-red-900 dark:border-red-900/60 dark:bg-red-950/40 dark:text-red-200">
          {t('errors.loadFailed')}
        </div>
      )}

      {!loading && !error && filteredMatches.length === 0 && (
        <div className="rounded-lg border border-borderc bg-surface p-8 text-center text-sm text-muted">
          {t('live.noMatches')}
        </div>
      )}

      {!loading && !error && filteredMatches.length > 0 && (
        <div className="space-y-3">
          {filteredMatches.map((m) => {
            const isOpen = !!expanded[m.external_key]
            const hasScore = m.home_goals !== null && m.away_goals !== null
            return (
              <article
                key={m.external_key}
                className="overflow-hidden rounded-lg border border-borderc bg-surface"
              >
                {/* Alerte réelle « Grosse occasion pour NOM DE L'ÉQUIPE » */}
                {m.big_chance_alerts.length > 0 && (
                  <div className="divide-y divide-amber-700/20 border-b border-amber-700/20 bg-amber-50 dark:bg-amber-950/50">
                    {m.big_chance_alerts.map((al, idx) => (
                      <div
                        key={`${al.team_side}-${al.minute ?? idx}-${al.source}`}
                        role="status"
                        className="flex items-center gap-2 px-4 py-2 text-xs font-semibold text-amber-900 dark:text-amber-200"
                      >
                        <Flame className="h-4 w-4 shrink-0 text-amber-600 dark:text-amber-400" aria-hidden="true" />
                        <span>{isEn ? al.label_en : al.label_fr}</span>
                        {al.minute !== null && (
                          <span className="ml-auto rounded bg-amber-200/70 px-1.5 py-0.5 text-[11px] tabular-nums dark:bg-amber-800/60">
                            {al.minute}'
                          </span>
                        )}
                      </div>
                    ))}
                  </div>
                )}

                <div className="p-4">
                  {/* En-tête : compétition + statut */}
                  <div className="mb-3 flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
                    <span className="inline-flex items-center gap-1.5 font-medium text-ink">
                      <LogoBadge src={m.competition_logo_url} name={m.competition_name} size="xs" />
                      {m.competition_name}
                    </span>
                    {statusBadge(m)}
                  </div>

                  {/* Tableau de score */}
                  <div className="grid grid-cols-[1fr_auto_1fr] items-center gap-3">
                    <div className="flex min-w-0 items-center gap-2">
                      <LogoBadge src={m.home_team_logo_url} name={m.home_team} size="md" />
                      <span className="truncate text-sm font-semibold text-ink sm:text-base">
                        {m.home_team}
                      </span>
                    </div>

                    <div className="rounded-md bg-surface2 px-3 py-1.5 text-center tabular-nums">
                      <p className="text-lg font-bold leading-none text-ink sm:text-xl">
                        {hasScore ? `${m.home_goals} – ${m.away_goals}` : 'vs'}
                      </p>
                      {m.home_ht_goals !== null && m.away_ht_goals !== null && (
                        <p className="mt-0.5 text-[10px] text-muted">
                          {t('live.htLabel')} {m.home_ht_goals}–{m.away_ht_goals}
                        </p>
                      )}
                    </div>

                    <div className="flex min-w-0 items-center justify-end gap-2 text-right">
                      <span className="truncate text-sm font-semibold text-ink sm:text-base">
                        {m.away_team}
                      </span>
                      <LogoBadge src={m.away_team_logo_url} name={m.away_team} size="md" />
                    </div>
                  </div>

                  {/* Actions */}
                  <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-borderc pt-3">
                    <button
                      type="button"
                      onClick={() =>
                        setExpanded((prev) => ({ ...prev, [m.external_key]: !prev[m.external_key] }))
                      }
                      className="inline-flex items-center gap-1 text-xs font-medium text-muted hover:text-ink"
                    >
                      <BarChart2 className="h-3.5 w-3.5" aria-hidden="true" />
                      {isOpen ? t('live.hideStats') : t('live.showStats')}
                      {m.stats_available && (
                        <span className="rounded bg-accentSoft px-1.5 py-0.5 text-[10px] text-accent">
                          {m.stats.length}
                        </span>
                      )}
                      {isOpen ? (
                        <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
                      ) : (
                        <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                      )}
                    </button>

                    {m.local_match_id !== null && (
                      <button
                        type="button"
                        onClick={() => onSelectMatch(m.local_match_id!)}
                        className="inline-flex items-center gap-1 text-xs font-medium text-accent hover:underline"
                      >
                        {t('live.viewPrediction')}
                        <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                      </button>
                    )}
                  </div>

                  {/* Panneau Statistiques & Événements */}
                  {isOpen && (
                    <div className="mt-3 space-y-4 rounded-md border border-borderc bg-surface2 p-3.5">
                      {m.stats_available && m.stats.length > 0 ? (
                        <div className="space-y-2.5">
                          <h3 className="text-xs font-semibold text-ink">{t('live.statsTitle')}</h3>
                          {m.stats.map((st) => {
                            const hv = st.home_value ?? 0
                            const av = st.away_value ?? 0
                            const sum = hv + av
                            const hPct = sum > 0 ? (hv / sum) * 100 : 50
                            return (
                              <div key={st.key} className="space-y-1 text-xs tabular-nums">
                                <div className="flex items-center justify-between gap-2">
                                  <span className="font-semibold text-ink">
                                    {formatStatVal(st.home_value, st.unit)}
                                  </span>
                                  <span className="text-muted">
                                    {isEn ? st.label_en : st.label_fr}
                                  </span>
                                  <span className="font-semibold text-ink">
                                    {formatStatVal(st.away_value, st.unit)}
                                  </span>
                                </div>
                                <div className="flex h-1.5 w-full overflow-hidden rounded-sm bg-surface">
                                  <div
                                    className="bg-emerald-700 dark:bg-emerald-400"
                                    style={{ width: `${hPct}%` }}
                                  />
                                  <div
                                    className="bg-amber-600 dark:bg-amber-400"
                                    style={{ width: `${100 - hPct}%` }}
                                  />
                                </div>
                              </div>
                            )
                          })}
                        </div>
                      ) : (
                        <p className="text-xs text-muted">{t('live.noStatsYet')}</p>
                      )}

                      {m.events.length > 0 && (
                        <div className="space-y-1.5 border-t border-borderc pt-3">
                          <h3 className="text-xs font-semibold text-ink">{t('live.eventsTitle')}</h3>
                          <ul className="space-y-1 text-xs">
                            {m.events.slice(0, 12).map((ev, i) => (
                              <li key={`${ev.minute}-${i}`} className="flex items-center gap-2 text-ink">
                                <span className="w-8 shrink-0 font-semibold tabular-nums text-muted">
                                  {ev.minute !== null ? `${ev.minute}'` : '—'}
                                </span>
                                <span className="truncate font-medium">{ev.team_name ?? ''}</span>
                                <span className="truncate text-muted">{ev.detail}</span>
                              </li>
                            ))}
                          </ul>
                        </div>
                      )}
                    </div>
                  )}
                </div>
              </article>
            )
          })}
        </div>
      )}
    </div>
  )
}
