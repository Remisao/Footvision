import { CalendarDays, ChevronRight, TrendingUp } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type {
  AgentCard,
  AgentFixturesCardData,
  AgentMatchPredictionCardData,
  AgentTeamFormCardData,
} from '../api/types'
import { formatPct, getOddsSourceKey, roundTo100 } from '../utils/format'
import { ConfidenceBadge } from './ConfidenceBadge'
import { LogoBadge } from './LogoBadge'

interface AgentCardViewProps {
  card: AgentCard
  onSelectMatch: (matchId: number) => void
}

function FixturesCard({
  data,
  onSelectMatch,
}: {
  data: AgentFixturesCardData
  onSelectMatch: (matchId: number) => void
}) {
  const { t, i18n } = useTranslation()
  const isEn = i18n.language === 'en'
  const dtFmt = new Intl.DateTimeFormat(isEn ? 'en-GB' : 'fr-FR', {
    day: '2-digit',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
  })

  return (
    <div className="rounded-lg border border-borderc bg-surface2/60 p-3">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-xs">
        <span className="inline-flex items-center gap-1.5 font-semibold text-ink">
          <CalendarDays className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
          {t('assistant.fixturesTitle')}
        </span>
        <span className="tabular-nums text-muted">
          {t('assistant.fixturesShowing', { shown: data.matches.length, total: data.total_count })}
        </span>
      </div>
      <div className="divide-y divide-borderc/70">
        {data.matches.map((m) => (
          <button
            key={m.match_id}
            type="button"
            onClick={() => onSelectMatch(m.match_id)}
            className="flex w-full items-center justify-between gap-2 py-2 text-left text-xs transition-colors hover:text-accent"
          >
            <div className="min-w-0 flex-1 space-y-0.5">
              <div className="flex items-center gap-1.5 text-[11px] text-muted">
                <LogoBadge src={m.competition_logo_url} name={m.competition_name} size="xs" />
                <span className="truncate">{m.competition_name}</span>
                <span aria-hidden="true">·</span>
                <span className="shrink-0 tabular-nums">{dtFmt.format(new Date(m.kickoff_at))}</span>
              </div>
              <div className="flex flex-wrap items-center gap-1.5 font-medium text-ink">
                <span className="inline-flex items-center gap-1">
                  <LogoBadge src={m.home_team_logo_url} name={m.home_team} size="xs" />
                  <span>{m.home_team}</span>
                </span>
                <span className="text-muted">vs</span>
                <span className="inline-flex items-center gap-1">
                  <LogoBadge src={m.away_team_logo_url} name={m.away_team} size="xs" />
                  <span>{m.away_team}</span>
                </span>
              </div>
            </div>
            <ChevronRight className="h-4 w-4 shrink-0 text-muted" aria-hidden="true" />
          </button>
        ))}
      </div>
      <p className="mt-2 border-t border-borderc/60 pt-1.5 text-[10px] text-muted">
        {data.source} · {data.as_of.slice(0, 16).replace('T', ' ')} UTC
      </p>
    </div>
  )
}

function TeamFormCard({
  data,
  onSelectMatch,
}: {
  data: AgentTeamFormCardData
  onSelectMatch: (matchId: number) => void
}) {
  const { t, i18n } = useTranslation()
  const isEn = i18n.language === 'en'
  const profile = data.team_profile

  const badgeColor = (res: 'W' | 'D' | 'L') => {
    if (res === 'W') return 'bg-emerald-600 text-white dark:bg-emerald-500 dark:text-slate-950'
    if (res === 'D') return 'bg-slate-400 text-white dark:bg-slate-500'
    return 'bg-rose-600 text-white dark:bg-rose-500'
  }
  const resLabel = (res: 'W' | 'D' | 'L') => {
    if (res === 'W') return t('search.winShort')
    if (res === 'D') return t('search.drawShort')
    return t('search.lossShort')
  }

  return (
    <div className="space-y-3 rounded-lg border border-borderc bg-surface2/60 p-3">
      <div className="flex items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <LogoBadge src={data.team.logo_url} name={data.team.name} size="md" />
          <div className="min-w-0">
            <p className="truncate text-sm font-semibold text-ink">{data.team.name}</p>
            <p className="text-[11px] text-muted">
              {data.team.country} · Elo <strong className="tabular-nums text-ink">{data.team.elo_rating}</strong>
            </p>
          </div>
        </div>
        <TrendingUp className="h-4 w-4 shrink-0 text-accent" aria-hidden="true" />
      </div>

      {profile && (
        <div className="grid grid-cols-2 gap-2 text-xs">
          <div className="rounded-md border border-borderc/70 bg-surface px-2.5 py-2">
            <p className="text-[10px] uppercase tracking-wide text-muted">{t('search.form5Label')}</p>
            <p className="mt-0.5 font-semibold tabular-nums text-ink">{profile.last5_record}</p>
            <div className="mt-1 flex gap-1">
              {profile.last5_results.map((r, i) => (
                <span
                  key={`${r}-${i}`}
                  className={`inline-flex h-5 w-5 items-center justify-center rounded text-[10px] font-bold ${badgeColor(r)}`}
                >
                  {resLabel(r)}
                </span>
              ))}
            </div>
          </div>
          <div className="rounded-md border border-borderc/70 bg-surface px-2.5 py-2">
            <p className="text-[10px] uppercase tracking-wide text-muted">{t('search.avgGoalsLabel')}</p>
            <p className="mt-0.5 font-semibold tabular-nums text-ink">
              {profile.avg_goals_for} / {profile.avg_goals_against}
            </p>
            <p className="mt-1 text-[10px] tabular-nums text-muted">
              {t('search.homeAwaySplit', {
                h: profile.home_avg_for ?? '—',
                a: profile.away_avg_for ?? '—',
              })}
            </p>
          </div>
        </div>
      )}

      {data.upcoming_matches.length > 0 && (
        <div className="space-y-1">
          <p className="text-[11px] font-semibold uppercase tracking-wide text-muted">
            {t('assistant.teamUpcoming')}
          </p>
          <div className="divide-y divide-borderc/70 rounded-md border border-borderc/70 bg-surface">
            {data.upcoming_matches.slice(0, 5).map((u) => (
              <button
                key={u.match_id}
                type="button"
                onClick={() => onSelectMatch(u.match_id)}
                className="flex w-full items-center justify-between gap-2 px-2.5 py-2 text-left text-xs hover:text-accent"
              >
                <div className="min-w-0">
                  <p className="truncate font-medium text-ink">
                    {u.home_team} vs {u.away_team}
                  </p>
                  <p className="truncate text-[10px] tabular-nums text-muted">
                    {u.kickoff_at.slice(0, 10)} · {u.competition_name}
                    {u.best_bet_prob != null
                      ? ` · ${isEn ? u.best_bet_label_en : u.best_bet_label_fr} (${formatPct(u.best_bet_prob, i18n.language)})`
                      : ''}
                  </p>
                </div>
                <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted" aria-hidden="true" />
              </button>
            ))}
          </div>
        </div>
      )}

      <p className="border-t border-borderc/60 pt-1.5 text-[10px] text-muted">
        {data.source} · {data.as_of.slice(0, 16).replace('T', ' ')} UTC
      </p>
    </div>
  )
}

function MatchPredictionCard({
  data,
  onSelectMatch,
}: {
  data: AgentMatchPredictionCardData
  onSelectMatch: (matchId: number) => void
}) {
  const { t, i18n } = useTranslation()
  const isEn = i18n.language === 'en'
  const lang = i18n.language
  const m = data.match
  const [pH, pD, pA] = m.markets.one_x_two
  const [pctH, pctD, pctA] = roundTo100([
    pH.calibrated_probability,
    pD.calibrated_probability,
    pA.calibrated_probability,
  ])
  const best = m.best_bet

  return (
    <div className="space-y-3 rounded-lg border border-accent/35 bg-surface2/60 p-3.5">
      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-muted">
        <span className="inline-flex items-center gap-1.5 font-medium text-ink">
          <LogoBadge src={m.competition_logo_url} name={m.competition_name} size="xs" />
          {m.competition_name}
        </span>
        <span className="tabular-nums">{m.kickoff_at.slice(0, 16).replace('T', ' ')} UTC</span>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2 text-sm font-semibold text-ink">
          <span className="inline-flex items-center gap-1.5">
            <LogoBadge src={m.home_team.logo_url} name={m.home_team.name} size="sm" />
            {m.home_team.name}
          </span>
          <span className="text-xs font-normal text-muted">vs</span>
          <span className="inline-flex items-center gap-1.5">
            <LogoBadge src={m.away_team.logo_url} name={m.away_team.name} size="sm" />
            {m.away_team.name}
          </span>
        </div>
        {best && (
          <ConfidenceBadge tier={best.confidence_tier} probability={best.calibrated_probability} />
        )}
      </div>

      {/* Barre 1 / N / 2 */}
      <div className="space-y-1">
        <div className="flex h-2.5 w-full overflow-hidden rounded-sm bg-surface">
          <div className="bg-accent" style={{ width: `${pH.calibrated_probability * 100}%` }} />
          <div className="bg-slate-400 dark:bg-slate-500" style={{ width: `${pD.calibrated_probability * 100}%` }} />
          <div className="bg-amber-600 dark:bg-amber-500" style={{ width: `${pA.calibrated_probability * 100}%` }} />
        </div>
        <div className="grid grid-cols-3 text-xs tabular-nums">
          <span>
            <span className="text-muted">1 </span>
            <strong>{isEn ? `${pctH}%` : `${pctH} %`}</strong>
          </span>
          <span className="text-center">
            <span className="text-muted">{isEn ? 'X ' : 'N '}</span>
            <strong>{isEn ? `${pctD}%` : `${pctD} %`}</strong>
          </span>
          <span className="text-right">
            <span className="text-muted">2 </span>
            <strong>{isEn ? `${pctA}%` : `${pctA} %`}</strong>
          </span>
        </div>
      </div>

      {best && (
        <p className="rounded-md border border-borderc/70 bg-surface px-2.5 py-2 text-xs text-ink">
          <span className="text-muted">{t('confidence.bestBet')} : </span>
          <strong>{isEn ? best.label_en : best.label_fr}</strong>
          <span className="ml-1.5 tabular-nums text-muted">
            ({formatPct(best.calibrated_probability, lang)}
            {best.odds ? ` | ${best.odds.toFixed(2)} ${t(getOddsSourceKey(best.odds_bookmaker, best.odds_is_estimated))}` : ''})
          </span>
        </p>
      )}

      <div className="flex flex-wrap gap-1.5 text-[11px] tabular-nums">
        {m.top_scenarios.slice(0, 3).map((sc) => (
          <span key={sc.score} className="rounded bg-surface px-2 py-0.5 text-ink">
            {sc.score} ({formatPct(sc.probability, lang)})
          </span>
        ))}
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-borderc/60 pt-2">
        <p className="text-[10px] text-muted">
          {data.source} · {data.as_of.slice(0, 16).replace('T', ' ')} UTC
        </p>
        <button
          type="button"
          onClick={() => onSelectMatch(m.match_id)}
          className="inline-flex items-center gap-1 rounded-md border border-accent/40 bg-accentSoft px-2.5 py-1 text-xs font-medium text-accent hover:border-accent"
        >
          {t('assistant.openMatch')}
          <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      </div>
    </div>
  )
}

export function AgentCardView({ card, onSelectMatch }: AgentCardViewProps) {
  if (card.card_type === 'fixtures_list') {
    return <FixturesCard data={card.data} onSelectMatch={onSelectMatch} />
  }
  if (card.card_type === 'team_form') {
    return <TeamFormCard data={card.data} onSelectMatch={onSelectMatch} />
  }
  return <MatchPredictionCard data={card.data} onSelectMatch={onSelectMatch} />
}
