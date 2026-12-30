import { ShieldAlert, ChevronRight, Home, Plane } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type { MatchAnalysis } from '../api/types'
import { formatPct, roundTo100, colonSep, getOddsSourceKey } from '../utils/format'
import { ConfidenceBadge } from './ConfidenceBadge'
import { LogoBadge } from './LogoBadge'

interface MatchCardProps {
  match: MatchAnalysis
  onSelect: (matchId: number) => void
}

export function MatchCard({ match, onSelect }: MatchCardProps) {
  const { t, i18n } = useTranslation()
  const isEn = i18n.language === 'en'
  const lang = i18n.language
  const dateFmt = new Intl.DateTimeFormat(isEn ? 'en-GB' : 'fr-FR', {
    weekday: 'short',
    day: '2-digit',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
  })

  const [pH, pD, pA] = match.markets.one_x_two
  const [pctH, pctD, pctA] = roundTo100([
    pH.calibrated_probability,
    pD.calibrated_probability,
    pA.calibrated_probability,
  ])
  const best = match.best_bet
  const topScenarios = match.top_scenarios.slice(0, 3)

  return (
    <article className="rounded-lg border border-borderc bg-surface p-4 transition-colors hover:border-accent/50 sm:p-5">
      {/* En-tête : Date, compétition, dom/ext, badge de confiance */}
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
          <span className="inline-flex items-center gap-1.5 font-medium text-ink">
            <LogoBadge src={match.competition_logo_url} name={match.competition_name} size="xs" />
            {match.competition_name}
          </span>
          <span aria-hidden="true">/</span>
          <span className="tabular-nums">{dateFmt.format(new Date(match.kickoff_at))}</span>
          {match.is_home_for_search !== null && (
            <span className="inline-flex items-center gap-1 rounded bg-surface2 px-2 py-0.5 text-ink">
              {match.is_home_for_search ? (
                <>
                  <Home className="h-3 w-3 text-accent" aria-hidden="true" />
                  {t('search.homeTag')}
                </>
              ) : (
                <>
                  <Plane className="h-3 w-3 text-muted" aria-hidden="true" />
                  {t('search.awayTag')}
                </>
              )}
            </span>
          )}
        </div>
        {best ? (
          <ConfidenceBadge tier={best.confidence_tier} probability={best.calibrated_probability} />
        ) : (
          <span className="inline-flex items-center gap-1.5 rounded-md border border-borderc bg-surface2 px-2.5 py-1 text-xs font-medium text-muted">
            <ShieldAlert className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            {t('confidence.noReliableBet')}
          </span>
        )}
      </div>

      {/* Confrontation et xG */}
      <div className="mb-4 flex items-center justify-between gap-3">
        <div className="min-w-0">
          <h3 className="flex flex-wrap items-center gap-2 text-base font-semibold text-ink sm:text-lg">
            <span className="inline-flex items-center gap-1.5">
              <LogoBadge src={match.home_team.logo_url} name={match.home_team.name} size="md" />
              <span>{match.home_team.name}</span>
            </span>
            <span className="text-sm font-normal text-muted">vs</span>
            <span className="inline-flex items-center gap-1.5">
              <LogoBadge src={match.away_team.logo_url} name={match.away_team.name} size="md" />
              <span>{match.away_team.name}</span>
            </span>
          </h3>
          <p className="mt-1 text-xs text-muted tabular-nums">
            {t('match.expectedGoals')}{colonSep(lang)} {match.context.expected_home_goals.toFixed(2)} –{' '}
            {match.context.expected_away_goals.toFixed(2)}
          </p>
        </div>
      </div>

      {/* Barre compacte 1 / N / 2 */}
      <div className="mb-4 space-y-1.5">
        <div className="flex h-2.5 w-full overflow-hidden rounded-sm bg-surface2">
          <div
            className="bg-emerald-700 dark:bg-emerald-500"
            style={{ width: `${pH.calibrated_probability * 100}%` }}
            title={`1: ${pctH}%`}
          />
          <div
            className="bg-slate-400 dark:bg-slate-500"
            style={{ width: `${pD.calibrated_probability * 100}%` }}
            title={`N: ${pctD}%`}
          />
          <div
            className="bg-amber-600 dark:bg-amber-500"
            style={{ width: `${pA.calibrated_probability * 100}%` }}
            title={`2: ${pctA}%`}
          />
        </div>
        <div className="grid grid-cols-3 gap-2 text-xs tabular-nums">
          <div className="text-ink">
            <span className="text-muted">1 </span>
            <strong className="font-semibold">{isEn ? `${pctH}%` : `${pctH} %`}</strong>
          </div>
          <div className="text-center text-ink">
            <span className="text-muted">{isEn ? 'X ' : 'N '}</span>
            <strong className="font-semibold">{isEn ? `${pctD}%` : `${pctD} %`}</strong>
          </div>
          <div className="text-right text-ink">
            <span className="text-muted">2 </span>
            <strong className="font-semibold">{isEn ? `${pctA}%` : `${pctA} %`}</strong>
          </div>
        </div>
      </div>

      {/* Meilleur pari + Top 3 scores */}
      <div className="flex flex-col gap-3 border-t border-borderc pt-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="min-w-0 space-y-1">
          {best && (
            <p className="text-sm text-ink">
              <span className="text-muted">{t('confidence.bestBet')}{colonSep(lang)} </span>
              <span className="font-semibold">{isEn ? best.label_en : best.label_fr}</span>
              <span className="ml-1.5 whitespace-nowrap tabular-nums text-xs text-muted">
                ({formatPct(best.calibrated_probability, lang)}
                {best.odds ? ` | ${best.odds.toFixed(2)} ${t(getOddsSourceKey(best.odds_bookmaker, best.odds_is_estimated))}` : ''})
              </span>
            </p>
          )}
          <div className="flex flex-wrap gap-1.5 text-xs text-muted tabular-nums">
            {topScenarios.map((sc) => (
              <span key={sc.score} className="rounded bg-surface2 px-2 py-0.5 text-ink">
                {sc.score} ({formatPct(sc.probability, lang)})
              </span>
            ))}
          </div>
        </div>

        <button
          type="button"
          onClick={() => onSelect(match.match_id)}
          className="inline-flex shrink-0 items-center justify-center gap-1 rounded-md border border-borderc bg-surface2 px-3 py-2 text-xs font-medium text-ink transition-colors hover:border-accent hover:bg-accentSoft hover:text-accent"
        >
          {t('search.viewAnalysis')}
          <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      </div>
    </article>
  )
}
