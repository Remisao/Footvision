import { useEffect, useState } from 'react'
import {
  ResponsiveContainer,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Legend,
} from 'recharts'
import { CheckCircle2, AlertTriangle, HelpCircle } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { apiClient } from '../api/client'
import type { AppStatsResponse } from '../api/types'
import { LogoBadge } from '../components/LogoBadge'

interface AppStatsPageProps {
  refreshNonce: number
  onSlowServer: () => void
  onLoaded: () => void
}

export function AppStatsPage({ refreshNonce, onSlowServer, onLoaded }: AppStatsPageProps) {
  const { t, i18n } = useTranslation()
  const isEn = i18n.language === 'en'
  const [data, setData] = useState<AppStatsResponse | null>(null)
  const [onlyRecommended, setOnlyRecommended] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(false)

  useEffect(() => {
    let active = true
    setLoading(true)
    setError(false)
    apiClient
      .getAppStats(onSlowServer)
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
  }, [refreshNonce, onSlowServer, onLoaded])

  if (loading) {
    return (
      <div className="space-y-4" role="status" aria-busy="true">
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          {[1, 2, 3, 4].map((k) => (
            <div key={k} className="h-24 animate-pulse rounded-lg border border-borderc bg-surface" />
          ))}
        </div>
        <div className="h-72 animate-pulse rounded-lg border border-borderc bg-surface" />
      </div>
    )
  }

  if (error || !data) {
    return (
      <div role="alert" className="rounded-lg border border-red-300 bg-red-50 p-4 text-sm text-red-900 dark:border-red-900/60 dark:bg-red-950/40 dark:text-red-200">
        {t('errors.loadFailed')}
      </div>
    )
  }

  const chartData = data.calibration_buckets.map((b) => ({
    bucket: b.bucket,
    predicted: Math.round(b.predicted_avg * 1000) / 10,
    actual: Math.round(b.actual_hit_rate * 1000) / 10,
    count: b.count,
  }))

  const rows = onlyRecommended
    ? data.recent_history.filter((r) => r.is_recommended)
    : data.recent_history

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-ink sm:text-3xl">
          {t('stats.title')}
        </h1>
        <p className="mt-1 max-w-2xl text-sm text-muted">{t('stats.subtitle')}</p>
        <p className="mt-2 text-xs text-muted">{isEn ? data.note_en : data.note_fr}</p>
      </div>

      {/* KPIs principaux */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <div className="rounded-lg border border-borderc bg-surface p-4 tabular-nums">
          <p className="text-xs text-muted">{t('stats.tracked')}</p>
          <p className="mt-1 text-2xl font-semibold text-ink">{data.total_tracked_predictions}</p>
        </div>
        <div className="rounded-lg border border-borderc bg-surface p-4 tabular-nums">
          <p className="text-xs text-muted">{t('stats.settled')}</p>
          <p className="mt-1 text-2xl font-semibold text-ink">{data.settled_predictions}</p>
        </div>
        <div className="rounded-lg border border-borderc bg-surface p-4 tabular-nums">
          <p className="text-xs text-muted">{t('stats.recHitRate')}</p>
          <p className="mt-1 text-2xl font-semibold text-accent">
            {(data.recommended_hit_rate * 100).toFixed(1)} %
          </p>
          <p className="text-[11px] text-muted">
            {data.recommended_won} / {data.recommended_total}
          </p>
        </div>
        <div className="rounded-lg border border-borderc bg-surface p-4">
          <p className="text-xs text-muted">{t('stats.targetLabel')}</p>
          <div className="mt-2 flex items-center gap-1.5 text-sm font-semibold">
            {data.threshold_held === true && (
              <>
                <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-600 dark:text-emerald-400" aria-hidden="true" />
                <span className="text-emerald-800 dark:text-emerald-300">{t('stats.heldYes')}</span>
              </>
            )}
            {data.threshold_held === false && (
              <>
                <AlertTriangle className="h-4 w-4 shrink-0 text-amber-600 dark:text-amber-400" aria-hidden="true" />
                <span className="text-amber-800 dark:text-amber-300">{t('stats.heldNo')}</span>
              </>
            )}
            {data.threshold_held === null && (
              <>
                <HelpCircle className="h-4 w-4 shrink-0 text-muted" aria-hidden="true" />
                <span className="text-muted">{t('stats.heldInsufficient')}</span>
              </>
            )}
          </div>
        </div>
      </div>

      {/* Graphique de calibration */}
      <section className="rounded-lg border border-borderc bg-surface p-5">
        <h2 className="text-base font-semibold text-ink">{t('stats.calibrationTitle')}</h2>
        <p className="mt-0.5 text-xs text-muted">{t('stats.calibrationDesc')}</p>
        <div className="mt-4 h-72 w-full">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={chartData} margin={{ top: 10, right: 16, left: -12, bottom: 5 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
              <XAxis dataKey="bucket" tick={{ fontSize: 12, fill: 'var(--ink-muted)' }} />
              <YAxis domain={[0, 100]} unit="%" tick={{ fontSize: 12, fill: 'var(--ink-muted)' }} />
              <Tooltip
                contentStyle={{
                  backgroundColor: 'var(--surface)',
                  borderColor: 'var(--border)',
                  color: 'var(--ink)',
                  borderRadius: '0.5rem',
                  fontSize: '12px',
                }}
              />
              <Legend wrapperStyle={{ fontSize: '12px' }} />
              <Bar dataKey="predicted" name={t('stats.predicted')} fill="#64748B" radius={[4, 4, 0, 0]} />
              <Bar dataKey="actual" name={t('stats.actual')} fill="var(--accent)" radius={[4, 4, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </section>

      {/* Santé du modèle (backtest chronologique) */}
      {data.active_model && (
        <section className="rounded-lg border border-borderc bg-surface p-5">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="text-base font-semibold text-ink">{t('stats.modelHealth')}</h2>
            <span className="text-xs text-muted">
              {data.active_model.model_type} | {data.active_model.calibration_method}
            </span>
          </div>
          <div className="mt-4 grid grid-cols-2 gap-3 tabular-nums lg:grid-cols-4">
            <div className="rounded-md bg-surface2 p-3">
              <p className="text-xs text-muted">{t('stats.brier')}</p>
              <p className="mt-1 text-lg font-semibold text-ink">
                {data.active_model.brier_score_1x2?.toFixed(4) ?? '—'}
              </p>
            </div>
            <div className="rounded-md bg-surface2 p-3">
              <p className="text-xs text-muted">{t('stats.logLoss')}</p>
              <p className="mt-1 text-lg font-semibold text-ink">
                {data.active_model.log_loss_1x2?.toFixed(4) ?? '—'}
              </p>
            </div>
            <div className="rounded-md bg-surface2 p-3">
              <p className="text-xs text-muted">{t('stats.brierO25')}</p>
              <p className="mt-1 text-lg font-semibold text-ink">
                {data.active_model.brier_score_over25?.toFixed(4) ?? '—'}
              </p>
            </div>
            <div className="rounded-md bg-surface2 p-3">
              <p className="text-xs text-muted">{t('stats.trainTest')}</p>
              <p className="mt-1 text-lg font-semibold text-ink">
                {data.active_model.train_matches_count} / {data.active_model.test_matches_count}
              </p>
            </div>
          </div>
        </section>
      )}

      {/* Réussite par championnat & par marché */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <section className="rounded-lg border border-borderc bg-surface p-5">
          <h2 className="mb-3 text-base font-semibold text-ink">{t('stats.byLeague')}</h2>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm tabular-nums">
              <thead className="border-b border-borderc text-xs text-muted">
                <tr>
                  <th className="py-2 pr-3 font-medium">Championnat</th>
                  <th className="py-2 px-2 font-medium text-right">W/L</th>
                  <th className="py-2 px-2 font-medium text-right">{t('stats.predicted')}</th>
                  <th className="py-2 pl-2 font-medium text-right">{t('stats.actual')}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-borderc">
                {data.by_competition.map((row) => (
                  <tr key={row.key}>
                    <td className="py-2 pr-3 text-ink">
                      <span className="inline-flex items-center gap-2">
                        <LogoBadge src={row.logo_url} name={isEn ? row.label_en : row.label_fr} size="sm" />
                        <span>{isEn ? row.label_en : row.label_fr}</span>
                      </span>
                    </td>
                    <td className="py-2 px-2 text-right text-muted">{row.won}/{row.lost}</td>
                    <td className="py-2 px-2 text-right text-muted">{(row.avg_predicted_probability * 100).toFixed(1)} %</td>
                    <td className="py-2 pl-2 text-right font-semibold text-ink">{(row.hit_rate * 100).toFixed(1)} %</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <section className="rounded-lg border border-borderc bg-surface p-5">
          <h2 className="mb-3 text-base font-semibold text-ink">{t('stats.byMarket')}</h2>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm tabular-nums">
              <thead className="border-b border-borderc text-xs text-muted">
                <tr>
                  <th className="py-2 pr-3 font-medium">{t('stats.colPick')}</th>
                  <th className="py-2 px-2 font-medium text-right">W/L</th>
                  <th className="py-2 px-2 font-medium text-right">{t('stats.predicted')}</th>
                  <th className="py-2 pl-2 font-medium text-right">{t('stats.actual')}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-borderc">
                {data.by_market.map((row) => (
                  <tr key={row.key}>
                    <td className="py-2 pr-3 text-ink">{isEn ? row.label_en : row.label_fr}</td>
                    <td className="py-2 px-2 text-right text-muted">{row.won}/{row.lost}</td>
                    <td className="py-2 px-2 text-right text-muted">{(row.avg_predicted_probability * 100).toFixed(1)} %</td>
                    <td className="py-2 pl-2 text-right font-semibold text-ink">{(row.hit_rate * 100).toFixed(1)} %</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      </div>

      {/* Historique récent des pronostics */}
      <section className="rounded-lg border border-borderc bg-surface p-5">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-semibold text-ink">{t('stats.historyTitle')}</h2>
          <div className="inline-flex rounded-md border border-borderc bg-surface2 p-0.5 text-xs">
            <button
              type="button"
              onClick={() => setOnlyRecommended(false)}
              className={`rounded px-2.5 py-1 font-medium ${!onlyRecommended ? 'bg-surface text-ink' : 'text-muted'}`}
            >
              {t('stats.filterAll')}
            </button>
            <button
              type="button"
              onClick={() => setOnlyRecommended(true)}
              className={`rounded px-2.5 py-1 font-medium ${onlyRecommended ? 'bg-surface text-ink' : 'text-muted'}`}
            >
              {t('stats.filterRec')}
            </button>
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full min-w-[580px] text-left text-sm">
            <thead className="border-b border-borderc text-xs text-muted">
              <tr>
                <th className="py-2 pr-3 font-medium">{t('stats.colMatch')}</th>
                <th className="py-2 px-3 font-medium">{t('stats.colPick')}</th>
                <th className="py-2 px-3 font-medium text-right">{t('stats.colProb')}</th>
                <th className="py-2 pl-3 font-medium text-right">{t('stats.colStatus')}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-borderc">
              {rows.slice(0, 30).map((row) => {
                const badgeClass =
                  row.outcome_status === 'won'
                    ? 'bg-emerald-50 text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-300'
                    : row.outcome_status === 'lost'
                      ? 'bg-red-50 text-red-800 dark:bg-red-950/50 dark:text-red-300'
                      : 'bg-surface2 text-muted'
                return (
                  <tr key={row.prediction_id}>
                    <td className="py-2.5 pr-3">
                      <span className="inline-flex flex-wrap items-center gap-1.5 font-medium text-ink">
                        <LogoBadge src={row.competition_logo_url} name={row.competition_code} size="xs" />
                        <LogoBadge src={row.home_team_logo_url} name={row.home_team} size="xs" />
                        <span>{row.home_team}</span>
                        <span className="text-xs font-normal text-muted">vs</span>
                        <LogoBadge src={row.away_team_logo_url} name={row.away_team} size="xs" />
                        <span>{row.away_team}</span>
                      </span>
                    </td>
                    <td className="py-2.5 px-3 text-ink">{isEn ? row.label_en : row.label_fr}</td>
                    <td className="py-2.5 px-3 text-right tabular-nums text-ink">
                      {(row.calibrated_probability * 100).toFixed(1)} %
                    </td>
                    <td className="py-2.5 pl-3 text-right">
                      <span className={`inline-block rounded px-2 py-0.5 text-xs font-medium ${badgeClass}`}>
                        {t(`stats.${row.outcome_status}`)}
                        {row.actual_result_label && row.outcome_status !== 'pending'
                          ? ` (${row.actual_result_label})`
                          : ''}
                      </span>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  )
}
