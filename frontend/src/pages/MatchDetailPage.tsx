import { useEffect, useState } from 'react'
import { ArrowLeft, Info, AlertCircle, ShieldAlert, CloudRain, UserCheck } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { apiClient } from '../api/client'
import type { MarketOption, MatchAnalysis } from '../api/types'
import { ConfidenceBadge } from '../components/ConfidenceBadge'
import { ProbBar } from '../components/ProbBar'
import { LogoBadge } from '../components/LogoBadge'

interface MatchDetailPageProps {
  matchId: number
  onBack: () => void
  refreshNonce: number
  onSlowServer: () => void
  onLoaded: () => void
}

type MarketTab = 'main' | 'goals' | 'handicap' | 'cornersCards'

const WEATHER_FR: Record<string, string> = {
  'Clear sky': 'Ciel dégagé',
  'Mainly clear': 'Peu nuageux',
  'Partly cloudy': 'Partiellement nuageux',
  Overcast: 'Couvert',
  Fog: 'Brouillard',
  'Light drizzle': 'Bruine légère',
  'Light rain': 'Pluie légère',
  'Moderate rain': 'Pluie modérée',
  'Heavy rain': 'Forte pluie',
  'Light snow': 'Neige légère',
  'Rain showers': 'Averses',
  Thunderstorm: 'Orage',
  Variable: 'Variable',
}

function translateWeather(summary: string | null, isEn: boolean): string {
  if (!summary) return '—'
  return isEn ? summary : WEATHER_FR[summary] || summary
}

export function MatchDetailPage({
  matchId,
  onBack,
  refreshNonce,
  onSlowServer,
  onLoaded,
}: MatchDetailPageProps) {
  const { t, i18n } = useTranslation()
  const isEn = i18n.language === 'en'
  const [match, setMatch] = useState<MatchAnalysis | null>(null)
  const [tab, setTab] = useState<MarketTab>('main')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(false)

  useEffect(() => {
    let active = true
    setLoading(true)
    setError(false)
    apiClient
      .getMatchAnalysis(matchId, onSlowServer)
      .then((res) => {
        if (!active) return
        setMatch(res)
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
  }, [matchId, refreshNonce, onSlowServer, onLoaded])

  const renderGroup = (title: string, opts: MarketOption[], showThreshold = true) => (
    <div className="space-y-3 rounded-lg border border-borderc bg-surface p-4">
      <h3 className="text-sm font-semibold text-ink">{title}</h3>
      <div className="space-y-3">
        {opts.map((opt) => (
          <ProbBar
            key={`${opt.market}-${opt.selection}`}
            label={isEn ? opt.label_en : opt.label_fr}
            probability={opt.calibrated_probability}
            sublabel={`${t('match.rawProb')} ${Math.round(opt.raw_probability * 100)} %`}
            odds={opt.odds}
            oddsIsEstimated={opt.odds_is_estimated}
            estimatedText={t('confidence.estimatedOdd')}
            highlightThreshold={showThreshold}
          />
        ))}
      </div>
    </div>
  )

  if (loading) {
    return (
      <div className="space-y-4" role="status" aria-busy="true">
        <div className="h-8 w-40 animate-pulse rounded bg-surface2" />
        <div className="h-44 animate-pulse rounded-lg border border-borderc bg-surface" />
        <div className="h-64 animate-pulse rounded-lg border border-borderc bg-surface" />
      </div>
    )
  }

  if (error || !match) {
    return (
      <div className="space-y-3 rounded-lg border border-borderc bg-surface p-6 text-sm">
        <p className="text-ink">{t('errors.loadFailed')}</p>
        <button
          type="button"
          onClick={onBack}
          className="inline-flex items-center gap-1.5 rounded-md border border-borderc bg-surface2 px-3 py-1.5 text-xs font-medium text-ink"
        >
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          {t('match.back')}
        </button>
      </div>
    )
  }

  const dateFmt = new Intl.DateTimeFormat(isEn ? 'en-GB' : 'fr-FR', {
    weekday: 'long',
    day: '2-digit',
    month: 'long',
    hour: '2-digit',
    minute: '2-digit',
  })

  const best = match.best_bet
  const tabs: { id: MarketTab; label: string }[] = [
    { id: 'main', label: t('match.tabs.main') },
    { id: 'goals', label: t('match.tabs.goals') },
    { id: 'handicap', label: t('match.tabs.handicap') },
    { id: 'cornersCards', label: t('match.tabs.cornersCards') },
  ]

  return (
    <div className="space-y-6">
      <button
        type="button"
        onClick={onBack}
        className="inline-flex items-center gap-1.5 text-sm font-medium text-muted transition-colors hover:text-ink"
      >
        <ArrowLeft className="h-4 w-4" aria-hidden="true" />
        {t('match.back')}
      </button>

      {/* En-tête du match */}
      <section className="rounded-lg border border-borderc bg-surface p-5">
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
          <span className="inline-flex flex-wrap items-center gap-1.5">
            <LogoBadge src={match.competition_logo_url} name={match.competition_name} size="sm" />
            <strong className="font-medium text-ink">{match.competition_name}</strong>
            <span>({match.competition_country}) | {dateFmt.format(new Date(match.kickoff_at))}</span>
          </span>
          <span className="tabular-nums">Model: {match.model_version}</span>
        </div>

        <div className="mt-4 grid grid-cols-1 items-center gap-4 sm:grid-cols-3">
          <div className="flex items-center gap-3">
            <LogoBadge src={match.home_team.logo_url} name={match.home_team.name} size="lg" />
            <div>
              <h1 className="text-xl font-semibold text-ink sm:text-2xl">{match.home_team.name}</h1>
              <p className="text-xs text-muted tabular-nums">
                Elo {Math.round(match.context.home.elo_rating)}
                {match.context.home.league_position ? ` | #${match.context.home.league_position}` : ''}
              </p>
            </div>
          </div>
          <div className="rounded-md bg-surface2 px-4 py-2 text-center tabular-nums">
            <p className="text-xs text-muted">{t('match.expectedGoals')}</p>
            <p className="text-xl font-semibold text-ink">
              {match.context.expected_home_goals.toFixed(2)} – {match.context.expected_away_goals.toFixed(2)}
            </p>
          </div>
          <div className="flex items-center gap-3 sm:flex-row-reverse sm:text-right">
            <LogoBadge src={match.away_team.logo_url} name={match.away_team.name} size="lg" />
            <div>
              <p className="text-xl font-semibold text-ink sm:text-2xl">{match.away_team.name}</p>
              <p className="text-xs text-muted tabular-nums">
                Elo {Math.round(match.context.away.elo_rating)}
                {match.context.away.league_position ? ` | #${match.context.away.league_position}` : ''}
              </p>
            </div>
          </div>
        </div>

        {/* Verdict honnête + meilleur pari */}
        <div className="mt-5 flex flex-col gap-3 rounded-md border border-borderc bg-surface2 p-4 sm:flex-row sm:items-center sm:justify-between">
          <div className="space-y-1">
            <p className="text-xs text-muted">{t('confidence.bestBet')}</p>
            {match.has_reliable_bet && best ? (
              <p className="text-base font-semibold text-ink">
                {isEn ? best.label_en : best.label_fr}{' '}
                <span className="tabular-nums text-accent">
                  ({Math.round(best.calibrated_probability * 100)} % · {best.odds?.toFixed(2)}{' '}
                  {best.odds_is_estimated ? t('confidence.estimatedOdd') : t('confidence.liveOdd')})
                </span>
              </p>
            ) : (
              <p className="flex items-center gap-1.5 text-base font-semibold text-ink">
                <ShieldAlert className="h-4 w-4 text-muted" aria-hidden="true" />
                {t('confidence.noReliableBet')}
                {best && (
                  <span className="text-xs font-normal text-muted">
                    ({isEn ? best.label_en : best.label_fr}: {Math.round(best.calibrated_probability * 100)} %)
                  </span>
                )}
              </p>
            )}
          </div>
          <ConfidenceBadge
            tier={best?.confidence_tier ?? 'low'}
            probability={best?.calibrated_probability}
          />
        </div>

        {/* Explication courte */}
        <div className="mt-4 flex gap-2.5 text-sm text-ink">
          <Info className="mt-0.5 h-4 w-4 shrink-0 text-accent" aria-hidden="true" />
          <div>
            <p className="text-xs font-semibold text-muted">{t('match.explanation')}</p>
            <p className="mt-0.5 leading-relaxed">{isEn ? match.explanation_en : match.explanation_fr}</p>
          </div>
        </div>
      </section>

      {/* Top 5 scénarios de score */}
      <section className="space-y-3">
        <h2 className="text-lg font-semibold text-ink">{t('match.scenarios')}</h2>
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-5">
          {match.top_scenarios.map((sc, idx) => (
            <div key={sc.score} className="rounded-lg border border-borderc bg-surface p-3.5 tabular-nums">
              <div className="flex items-baseline justify-between">
                <span className="text-xl font-bold text-ink">{sc.score}</span>
                <span className={`text-sm font-semibold ${idx === 0 ? 'text-accent' : 'text-muted'}`}>
                  {(sc.probability * 100).toFixed(1)} %
                </span>
              </div>
              <p className="mt-1 text-xs text-muted">{isEn ? sc.label_en : sc.label_fr}</p>
            </div>
          ))}
        </div>
      </section>

      {/* Tous les marchés (onglets) */}
      <section className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-lg font-semibold text-ink">{t('match.markets')}</h2>
          <div className="flex flex-wrap gap-1.5" role="tablist">
            {tabs.map((item) => (
              <button
                key={item.id}
                role="tab"
                type="button"
                aria-selected={tab === item.id}
                onClick={() => setTab(item.id)}
                className={`rounded-md border px-3 py-1.5 text-xs font-medium transition-colors ${
                  tab === item.id
                    ? 'border-accent bg-accentSoft text-accent'
                    : 'border-borderc bg-surface text-muted hover:text-ink'
                }`}
              >
                {item.label}
              </button>
            ))}
          </div>
        </div>

        {tab === 'main' && (
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            {renderGroup(t('match.group1x2'), match.markets.one_x_two)}
            {renderGroup(t('match.groupDC'), match.markets.double_chance)}
            {renderGroup(t('match.groupBTTS'), match.markets.btts)}
          </div>
        )}

        {tab === 'goals' && (
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            {renderGroup(t('match.groupOU'), match.markets.over_under)}
            <div className="space-y-4">
              {renderGroup(t('match.groupBands'), match.markets.total_goals_band, false)}
              {match.markets.ht_ft.length > 0 && renderGroup(t('match.groupHTFT'), match.markets.ht_ft, false)}
            </div>
          </div>
        )}

        {tab === 'handicap' && (
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            {renderGroup(t('match.groupHandicap'), match.markets.handicap)}
          </div>
        )}

        {tab === 'cornersCards' && (
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            {match.data_availability.corners && match.markets.corners.length > 0 ? (
              renderGroup(t('match.groupCorners'), match.markets.corners)
            ) : (
              <div className="rounded-lg border border-borderc bg-surface p-5 text-sm text-muted">
                <p className="flex items-center gap-2 font-semibold text-ink">
                  <AlertCircle className="h-4 w-4 text-amber-600" aria-hidden="true" />
                  {t('match.unavailableTitle')} — {t('match.groupCorners')}
                </p>
                <p className="mt-2">{t('match.unavailableCorners')}</p>
              </div>
            )}

            {match.data_availability.cards && match.markets.cards.length > 0 ? (
              renderGroup(t('match.groupCards'), match.markets.cards)
            ) : (
              <div className="rounded-lg border border-borderc bg-surface p-5 text-sm text-muted">
                <p className="flex items-center gap-2 font-semibold text-ink">
                  <AlertCircle className="h-4 w-4 text-amber-600" aria-hidden="true" />
                  {t('match.unavailableTitle')} — {t('match.groupCards')}
                </p>
                <p className="mt-2">{t('match.unavailableCards')}</p>
              </div>
            )}
          </div>
        )}
      </section>

      {/* Tableau de contexte & transparence sur les données */}
      <section className="space-y-4 rounded-lg border border-borderc bg-surface p-5">
        <h2 className="text-lg font-semibold text-ink">{t('match.contextTitle')}</h2>

        <div className="overflow-x-auto">
          <table className="w-full min-w-[460px] text-left text-sm">
            <thead>
              <tr className="border-b border-borderc text-xs text-muted">
                <th className="py-2 pr-4 font-medium" />
                <th className="py-2 px-3 font-semibold text-ink">{match.home_team.short_name}</th>
                <th className="py-2 pl-3 font-semibold text-ink">{match.away_team.short_name}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-borderc tabular-nums">
              <tr>
                <td className="py-2.5 pr-4 text-muted">{t('match.form5')}</td>
                <td className="py-2.5 px-3">{match.context.home.form_5_points.toFixed(2)} pts/m ({match.context.home.form_5_string})</td>
                <td className="py-2.5 pl-3">{match.context.away.form_5_points.toFixed(2)} pts/m ({match.context.away.form_5_string})</td>
              </tr>
              <tr>
                <td className="py-2.5 pr-4 text-muted">{t('match.form10')}</td>
                <td className="py-2.5 px-3">{match.context.home.form_10_points.toFixed(2)} pts/m</td>
                <td className="py-2.5 pl-3">{match.context.away.form_10_points.toFixed(2)} pts/m</td>
              </tr>
              <tr>
                <td className="py-2.5 pr-4 text-muted">{t('match.venueAvg')}</td>
                <td className="py-2.5 px-3">{match.context.home.venue_goals_scored_avg.toFixed(2)} / {match.context.home.venue_goals_conceded_avg.toFixed(2)}</td>
                <td className="py-2.5 pl-3">{match.context.away.venue_goals_scored_avg.toFixed(2)} / {match.context.away.venue_goals_conceded_avg.toFixed(2)}</td>
              </tr>
              <tr>
                <td className="py-2.5 pr-4 text-muted">{t('match.restDays')} / {t('match.congestion')}</td>
                <td className="py-2.5 px-3">{match.context.home.rest_days ?? '—'} j | {match.context.home.matches_last_14d}</td>
                <td className="py-2.5 pl-3">{match.context.away.rest_days ?? '—'} j | {match.context.away.matches_last_14d}</td>
              </tr>
              <tr>
                <td className="py-2.5 pr-4 text-muted">{t('match.motivation')}</td>
                <td className="py-2.5 px-3">{t(`motivation.${match.context.home.motivation_tag}`)}</td>
                <td className="py-2.5 pl-3">{t(`motivation.${match.context.away.motivation_tag}`)}</td>
              </tr>
            </tbody>
          </table>
        </div>

        <div className="grid grid-cols-1 gap-3 border-t border-borderc pt-4 text-xs text-muted sm:grid-cols-3">
          <div className="flex items-center gap-2">
            <UserCheck className="h-4 w-4 text-accent" aria-hidden="true" />
            <span>
              {t('match.referee')} :{' '}
              <strong className="text-ink">
                {match.context.referee_name ?? '—'}
                {match.context.referee_avg_cards ? ` (${match.context.referee_avg_cards} cart./m)` : ''}
              </strong>
            </span>
          </div>
          <div className="flex items-center gap-2">
            <CloudRain className="h-4 w-4 text-accent" aria-hidden="true" />
            <span>
              {t('match.weather')}{isEn ? ':' : ' :'}{' '}
              <strong className="text-ink">
                {match.context.weather_temp_c !== null
                  ? `${translateWeather(match.context.weather_summary, isEn)}, ${match.context.weather_temp_c}°C`
                  : '—'}
              </strong>
            </span>
          </div>
          <div className="tabular-nums">
            {t('match.h2h')} :{' '}
            <strong className="text-ink">
              {match.context.h2h_home_wins}V - {match.context.h2h_draws}N - {match.context.h2h_away_wins}D ({match.context.h2h_matches})
            </strong>
          </div>
        </div>

        {/* Transparence sur les données non disponibles gratuitement */}
        <div className="rounded-md bg-surface2 p-3 text-xs text-muted">
          <p className="font-semibold text-ink">{t('match.missingHonest')} :</p>
          <ul className="mt-1 list-disc space-y-0.5 pl-4">
            <li>{t('match.injuriesMissing')}</li>
            <li>{t('match.coachMissing')}</li>
          </ul>
        </div>
      </section>
    </div>
  )
}
