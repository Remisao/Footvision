import { useEffect, useRef, useState } from 'react'
import { ShieldAlert, ShieldCheck, AlertTriangle, Calendar, ChevronRight, Clock } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { apiClient } from '../api/client'
import type { DailyPicksResponse } from '../api/types'
import { ConfidenceBadge } from '../components/ConfidenceBadge'
import { LogoBadge } from '../components/LogoBadge'
import { getOddsSourceKey } from '../utils/format'

interface DailyPicksPageProps {
  onSelectMatch: (matchId: number) => void
  refreshNonce: number
  onSlowServer: () => void
  onLoaded: () => void
}

type ComboMode = 'main' | '15_25' | '25_35' | '100_plus' | 'safe'

function getTodayUtc(): string {
  return new Date().toISOString().slice(0, 10)
}

function formatCombinedProb(prob: number, isEn: boolean): string {
  const pct = prob * 100
  const digits = pct < 0.1 ? 3 : pct < 1 ? 2 : 1
  return isEn ? `${pct.toFixed(digits)}%` : `${pct.toFixed(digits)} %`
}

export function DailyPicksPage({
  onSelectMatch,
  refreshNonce,
  onSlowServer,
  onLoaded,
}: DailyPicksPageProps) {
  const { t, i18n } = useTranslation()
  const isEn = i18n.language === 'en'
  const [date, setDate] = useState(getTodayUtc)
  const [followToday, setFollowToday] = useState(true)
  const [mode, setMode] = useState<ComboMode>('main')
  const [data, setData] = useState<DailyPicksResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(false)
  const lastTodayRef = useRef(getTodayUtc())

  // Bascule automatiquement sur le nouveau « Pari du jour » à 00h00 UTC (= 00h00 Abidjan)
  useEffect(() => {
    if (!followToday) return

    const syncToToday = () => {
      const nowToday = getTodayUtc()
      if (nowToday !== lastTodayRef.current) {
        lastTodayRef.current = nowToday
        setDate(nowToday)
      }
    }

    const now = new Date()
    const nextMidnight = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() + 1, 0, 0, 5)
    const delayMs = Math.max(1000, nextMidnight - now.getTime())
    const timer = window.setTimeout(syncToToday, delayMs)

    const onVisible = () => {
      if (document.visibilityState === 'visible') syncToToday()
    }
    document.addEventListener('visibilitychange', onVisible)
    return () => {
      window.clearTimeout(timer)
      document.removeEventListener('visibilitychange', onVisible)
    }
  }, [followToday, date])

  useEffect(() => {
    let active = true
    setLoading(true)
    setError(false)
    apiClient
      .getDailyPicks(date, onSlowServer)
      .then((res) => {
        if (!active) return
        setData(res)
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
  }, [date, refreshNonce, onSlowServer, onLoaded])

  const comboMap = data
    ? {
        main: data.main_combo,
        '15_25': data.combo_15_25 ?? null,
        '25_35': data.combo_25_35 ?? null,
        '100_plus': data.combo_100_plus ?? null,
        safe: data.safe_combo,
      }
    : null

  const activeCombo = comboMap ? (comboMap[mode] ?? comboMap.main) : null

  const oddsRangeLabel = (() => {
    if (!activeCombo || !data) return ''
    if (mode === 'safe') return `max ${(activeCombo.max_odds ?? data.max_combined_odds).toFixed(2)}`
    const minV = activeCombo.min_odds ?? (mode === '15_25' ? 15 : mode === '25_35' ? 25 : mode === '100_plus' ? 100 : data.min_combined_odds ?? 5)
    if (mode === '100_plus' || activeCombo.max_odds === null) {
      return `min ${minV.toFixed(2)}+`
    }
    const maxV = activeCombo.max_odds ?? (mode === '15_25' ? 25 : mode === '25_35' ? 35 : data.max_combined_odds)
    return `min ${minV.toFixed(2)} – max ${maxV.toFixed(2)}`
  })()

  const modeTabs: Array<{ id: ComboMode; label: string; count: number; safe?: boolean }> = [
    { id: 'main', label: t('daily.mainCombo'), count: data?.main_combo?.picks_count ?? 0 },
    { id: '15_25', label: t('daily.combo1525'), count: data?.combo_15_25?.picks_count ?? 0 },
    { id: '25_35', label: t('daily.combo2535'), count: data?.combo_25_35?.picks_count ?? 0 },
    { id: '100_plus', label: t('daily.combo100Plus'), count: data?.combo_100_plus?.picks_count ?? 0 },
    { id: 'safe', label: t('daily.safeCombo'), count: data?.safe_combo?.picks_count ?? 0, safe: true },
  ]

  const warningText =
    mode === '100_plus'
      ? t('daily.warningUltraHighOdds')
      : mode === '15_25' || mode === '25_35'
        ? t('daily.warningHighOdds')
        : t('daily.warningIndependent')

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-ink sm:text-3xl">
            {t('daily.title')}
          </h1>
          <p className="mt-1 max-w-2xl text-sm text-muted">{t('daily.subtitle')}</p>
          <p className="mt-1.5 inline-flex items-center gap-1.5 text-xs font-medium text-accent">
            <Clock className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>{t('daily.autoMidnightNote')}</span>
          </p>
        </div>

        <label className="flex flex-col gap-1 text-xs text-muted">
          <span className="flex items-center gap-1">
            <Calendar className="h-3.5 w-3.5" aria-hidden="true" />
            {t('daily.dateLabel')}
          </span>
          <input
            type="date"
            value={date}
            onChange={(e) => {
              const nextDate = e.target.value
              setDate(nextDate)
              setFollowToday(nextDate === getTodayUtc())
            }}
            className="rounded-md border border-borderc bg-surface px-3 py-2 text-sm text-ink tabular-nums"
          />
        </label>
      </div>

      {loading && (
        <div className="space-y-3" role="status" aria-busy="true">
          <div className="h-24 animate-pulse rounded-lg border border-borderc bg-surface" />
          <div className="h-44 animate-pulse rounded-lg border border-borderc bg-surface" />
        </div>
      )}

      {!loading && error && (
        <div role="alert" className="rounded-lg border border-red-300 bg-red-50 p-4 text-sm text-red-900 dark:border-red-900/60 dark:bg-red-950/40 dark:text-red-200">
          {t('errors.loadFailed')}
        </div>
      )}

      {!loading && !error && data && (
        <>
          {/* KPIs du jour */}
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <div className="rounded-lg border border-borderc bg-surface p-4 tabular-nums">
              <p className="text-xs text-muted">{t('daily.analyzed')}</p>
              <p className="mt-1 text-2xl font-semibold text-ink">{data.analyzed_matches_count}</p>
            </div>
            <div className="rounded-lg border border-borderc bg-surface p-4 tabular-nums">
              <p className="text-xs text-muted">{t('daily.reliable')}</p>
              <p className="mt-1 text-2xl font-semibold text-accent">{activeCombo?.picks_count ?? data.reliable_matches_count}</p>
            </div>
            <div className="rounded-lg border border-borderc bg-surface p-4 tabular-nums">
              <p className="text-xs text-muted">{t('daily.combinedOdds')}</p>
              <p className="mt-1 text-2xl font-semibold text-ink">
                {activeCombo ? activeCombo.combined_odds.toFixed(2) : '—'}
              </p>
              <p className="text-[11px] text-muted">{oddsRangeLabel}</p>
            </div>
            <div className="rounded-lg border border-borderc bg-surface p-4 tabular-nums">
              <p className="text-xs text-muted">{t('daily.realProb')}</p>
              <p className="mt-1 text-2xl font-semibold text-ink">
                {activeCombo ? formatCombinedProb(activeCombo.real_combined_probability, isEn) : '—'}
              </p>
            </div>
          </div>

          {data.status === 'no_reliable_picks' || !activeCombo ? (
            <div className="rounded-lg border border-borderc bg-surface p-8 text-center">
              <ShieldAlert className="mx-auto h-9 w-9 text-muted" aria-hidden="true" />
              <h2 className="mt-3 text-lg font-semibold text-ink">{t('daily.noPicksTitle')}</h2>
              <p className="mx-auto mt-1 max-w-lg text-sm text-muted">
                {isEn ? data.message_en : data.message_fr}
              </p>
            </div>
          ) : (
            <div className="space-y-4">
              {/* Sélecteur de palier de cote : 5–15, 15–25, 25–35, 100+, Sécurisé */}
              <div className="flex flex-wrap items-center gap-2">
                <div className="flex flex-wrap gap-1 rounded-lg border border-borderc bg-surface p-1">
                  {modeTabs.map((tab) => {
                    const isAvailable = comboMap ? Boolean(comboMap[tab.id]) : false
                    return (
                      <button
                        key={tab.id}
                        type="button"
                        disabled={!isAvailable}
                        onClick={() => setMode(tab.id)}
                        className={`inline-flex items-center gap-1 rounded-md px-3 py-1.5 text-xs font-semibold transition-colors disabled:opacity-40 ${
                          mode === tab.id
                            ? tab.id === '100_plus'
                              ? 'bg-amber-600 text-white dark:bg-amber-500 dark:text-[#0b0e11]'
                              : 'bg-accent text-accentInk'
                            : 'text-muted hover:bg-surface2 hover:text-ink'
                        }`}
                      >
                        {tab.safe && <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />}
                        <span>{tab.label}</span>
                        <span className="tabular-nums opacity-80">({tab.count})</span>
                      </button>
                    )
                  })}
                </div>
              </div>

              {/* Avertissement mathématique honnête adapté au palier choisi */}
              <div className={`flex items-start gap-2.5 rounded-lg border p-3.5 text-xs ${
                mode === '100_plus'
                  ? 'border-red-700/25 bg-red-50 text-red-900 dark:border-red-400/25 dark:bg-red-950/40 dark:text-red-200'
                  : 'border-amber-700/20 bg-amber-50 text-amber-900 dark:border-amber-400/20 dark:bg-amber-950/40 dark:text-amber-200'
              }`}>
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                <div className="space-y-1">
                  <p className={mode === '100_plus' ? 'font-medium' : ''}>{warningText}</p>
                  {mode !== 'safe' && activeCombo.min_odds_met === false && (
                    <p className="font-medium">
                      {t('daily.minOddsNotMet', {
                        min: (activeCombo.min_odds ?? (mode === '15_25' ? 15 : mode === '25_35' ? 25 : mode === '100_plus' ? 100 : data.min_combined_odds ?? 5)).toFixed(2),
                        odds: activeCombo.combined_odds.toFixed(2),
                      })}
                    </p>
                  )}
                  {activeCombo.picks.some((p) => p.pick.odds_bookmaker === 'betclic_fr' || p.pick.odds_bookmaker === 'betclic_fr_derived') && (
                    <p>{t('daily.betclicSourceNote')}</p>
                  )}
                  {activeCombo.odds_includes_estimates && <p>{t('daily.estimatedNote')}</p>}
                </div>
              </div>

              {/* Liste des sélections */}
              <div className="divide-y divide-borderc rounded-lg border border-borderc bg-surface">
                {activeCombo.picks.map((item) => (
                  <div key={item.match_id} className="flex flex-col gap-3 p-4 sm:flex-row sm:items-center sm:justify-between">
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
                        <span className="inline-flex items-center gap-1.5 font-medium text-ink">
                          <LogoBadge src={item.competition_logo_url} name={item.competition_name} size="xs" />
                          {item.competition_name}
                        </span>
                        <span>|</span>
                        <span className="tabular-nums">
                          {new Date(item.kickoff_at).toLocaleTimeString(isEn ? 'en-GB' : 'fr-FR', {
                            hour: '2-digit',
                            minute: '2-digit',
                          })}
                        </span>
                      </div>
                      <p className="flex flex-wrap items-center gap-1.5 text-base font-semibold text-ink">
                        <span className="inline-flex items-center gap-1.5">
                          <LogoBadge src={item.home_team_logo_url} name={item.home_team} size="sm" />
                          {item.home_team}
                        </span>
                        <span className="text-sm font-normal text-muted">vs</span>
                        <span className="inline-flex items-center gap-1.5">
                          <LogoBadge src={item.away_team_logo_url} name={item.away_team} size="sm" />
                          {item.away_team}
                        </span>
                      </p>
                      <p className="text-sm text-accent font-medium">
                        {isEn ? item.pick.label_en : item.pick.label_fr}
                      </p>
                      <p className="max-w-2xl text-xs text-muted">
                        {isEn ? item.explanation_en : item.explanation_fr}
                      </p>
                    </div>

                    <div className="flex shrink-0 flex-row items-center gap-3 sm:flex-col sm:items-end">
                      <ConfidenceBadge
                        tier={item.pick.confidence_tier}
                        probability={item.pick.calibrated_probability}
                        compact
                      />
                      <span className="tabular-nums text-sm font-semibold text-ink">
                        {item.pick.odds?.toFixed(2)}{' '}
                        <span className="text-[11px] font-normal text-muted">
                          {t(getOddsSourceKey(item.pick.odds_bookmaker, item.pick.odds_is_estimated))}
                        </span>
                      </span>
                      <button
                        type="button"
                        onClick={() => onSelectMatch(item.match_id)}
                        className="inline-flex items-center gap-1 text-xs font-medium text-accent hover:underline"
                      >
                        {t('search.viewAnalysis')}
                        <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </>
      )}
    </div>
  )
}
