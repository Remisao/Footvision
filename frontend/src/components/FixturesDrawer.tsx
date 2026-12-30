import { useEffect, useMemo, useRef, useState } from 'react'
import {
  ChevronDown,
  ChevronRight,
  PanelRightClose,
  PanelRightOpen,
  Search,
  X,
  RotateCcw,
} from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { apiClient } from '../api/client'
import type { BrowseCompetitionGroup, BrowseCountryGroup, BrowseMatchItem, FixturesBrowseResponse } from '../api/types'
import { LogoBadge } from './LogoBadge'
import { formatCountryLabel, getCountryFlag } from '../utils/countries'

interface FixturesDrawerProps {
  open: boolean
  onToggle: () => void
  onClose: () => void
  onSelectMatch: (matchId: number) => void
  selectedMatchId: number | null
  refreshNonce: number
}

type RangeMode = 'today' | '4w'

function formatDayHeading(iso: string, lang: string): string {
  const d = new Date(iso)
  return d.toLocaleDateString(lang === 'en' ? 'en-GB' : 'fr-FR', {
    weekday: 'short',
    day: 'numeric',
    month: 'short',
  })
}

function formatTime(iso: string, lang: string): string {
  const d = new Date(iso)
  return d.toLocaleTimeString(lang === 'en' ? 'en-GB' : 'fr-FR', {
    hour: '2-digit',
    minute: '2-digit',
  })
}

function isLiveStatus(status: string): boolean {
  return status === 'IN_PLAY' || status === 'LIVE' || status === 'PAUSED'
}

function groupMatchesByDay(matches: BrowseMatchItem[], lang: string): Array<{ label: string; items: BrowseMatchItem[] }> {
  const out: Array<{ label: string; items: BrowseMatchItem[] }> = []
  for (const m of matches) {
    const label = formatDayHeading(m.kickoff_at, lang)
    const last = out[out.length - 1]
    if (last && last.label === label) {
      last.items.push(m)
    } else {
      out.push({ label, items: [m] })
    }
  }
  return out
}

export function FixturesDrawer({
  open,
  onToggle,
  onClose,
  onSelectMatch,
  selectedMatchId,
  refreshNonce,
}: FixturesDrawerProps) {
  const { t, i18n } = useTranslation()
  const lang = i18n.language === 'en' ? 'en' : 'fr'

  const [data, setData] = useState<FixturesBrowseResponse | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [range, setRange] = useState<RangeMode>('today')
  const [filter, setFilter] = useState('')
  const [expandedCountries, setExpandedCountries] = useState<Record<string, boolean>>({})
  const [expandedComps, setExpandedComps] = useState<Record<string, boolean>>({})
  const [retryKey, setRetryKey] = useState(0)
  const didAutoSwitchRef = useRef(false)

  // Charge les 4 semaines une seule fois : le filtre Jour J est instantané côté client
  useEffect(() => {
    let active = true
    setLoading(true)
    setError(null)
    apiClient
      .getBrowseFixtures(28)
      .then((res) => {
        if (!active) return
        setData(res)
        setLoading(false)
      })
      .catch(() => {
        if (!active) return
        setError(t('drawer.error'))
        setLoading(false)
      })
    return () => {
      active = false
    }
  }, [refreshNonce, retryKey, t])

  // Si aucun match aujourd'hui au premier chargement mais des matchs sur 4 semaines, affiche directement les 4 semaines
  useEffect(() => {
    if (didAutoSwitchRef.current || !data) return
    didAutoSwitchRef.current = true
    if (data.today_matches === 0 && data.total_matches > 0) {
      setRange('4w')
    }
  }, [data])

  // Ferme le volet mobile avec la touche Échap
  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && window.innerWidth < 1024) {
        onClose()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, onClose])

  // Filtre par période (Jour J / 4 semaines) et par texte libre (pays, ligue ou équipe)
  const filteredCountries = useMemo<BrowseCountryGroup[]>(() => {
    if (!data) return []
    const q = filter.trim().toLowerCase()
    const out: BrowseCountryGroup[] = []

    for (const c of data.countries) {
      const countryFr = formatCountryLabel(c.country, 'fr').toLowerCase()
      const countryEn = formatCountryLabel(c.country, 'en').toLowerCase()
      const countryMatches = Boolean(q) && (countryFr.includes(q) || countryEn.includes(q))

      const comps: BrowseCompetitionGroup[] = []
      for (const comp of c.competitions) {
        const compMatches = Boolean(q) && (comp.name.toLowerCase().includes(q) || comp.code.toLowerCase().includes(q))
        const matches = comp.matches.filter((m) => {
          if (range === 'today' && !m.is_today) return false
          if (!q || countryMatches || compMatches) return true
          return (
            m.home_team.toLowerCase().includes(q) ||
            m.away_team.toLowerCase().includes(q)
          )
        })
        if (matches.length === 0) continue
        comps.push({
          ...comp,
          today_count: matches.filter((m) => m.is_today).length,
          total_count: matches.length,
          matches,
        })
      }

      if (comps.length === 0) continue
      out.push({
        ...c,
        today_count: comps.reduce((sum, x) => sum + x.today_count, 0),
        total_count: comps.reduce((sum, x) => sum + x.total_count, 0),
        competitions: comps,
      })
    }

    return out
  }, [data, range, filter])

  // Ouverture par défaut intelligente : tout ouvert sur Jour J, 1er pays ouvert sur 4 semaines
  useEffect(() => {
    if (!data || filter.trim()) return
    const nextCountries: Record<string, boolean> = {}
    const nextComps: Record<string, boolean> = {}

    if (range === 'today') {
      for (const c of filteredCountries) {
        nextCountries[c.country] = true
        for (const comp of c.competitions) {
          nextComps[comp.code] = true
        }
      }
    } else if (filteredCountries.length > 0) {
      const first = filteredCountries[0]
      nextCountries[first.country] = true
      if (first.competitions.length > 0) {
        nextComps[first.competitions[0].code] = true
      }
    }
    setExpandedCountries(nextCountries)
    setExpandedComps(nextComps)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [range, data])

  const isSearching = filter.trim().length > 0
  const displayedTotal = useMemo(
    () => filteredCountries.reduce((sum, c) => sum + c.total_count, 0),
    [filteredCountries]
  )

  const toggleCountry = (country: string) => {
    setExpandedCountries((prev) => ({ ...prev, [country]: !prev[country] }))
  }

  const toggleComp = (code: string) => {
    setExpandedComps((prev) => ({ ...prev, [code]: !prev[code] }))
  }

  const handleMatchClick = (matchId: number) => {
    onSelectMatch(matchId)
    if (window.innerWidth < 1024) {
      onClose()
    }
  }

  const handleExpandAll = () => {
    const allOpen = filteredCountries.every((c) => expandedCountries[c.country])
    if (allOpen) {
      setExpandedCountries({})
      setExpandedComps({})
    } else {
      const nc: Record<string, boolean> = {}
      const nl: Record<string, boolean> = {}
      for (const c of filteredCountries) {
        nc[c.country] = true
        for (const comp of c.competitions) {
          nl[comp.code] = true
        }
      }
      setExpandedCountries(nc)
      setExpandedComps(nl)
    }
  }

  const panelBody = (
    <div className="flex h-full flex-col bg-surface">
      {/* En-tête du volet */}
      <div className="flex items-center justify-between gap-2 border-b border-borderc px-3.5 py-3">
        <div className="min-w-0">
          <h2 className="truncate text-sm font-bold text-ink">{t('drawer.title')}</h2>
          {data && (
            <p className="text-[11px] text-muted tabular-nums">
              {t('drawer.matchesCount', { count: displayedTotal })}
            </p>
          )}
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label={t('drawer.closeAria')}
          title={t('drawer.closeAria')}
          className="rounded-md border border-borderc bg-surface2 p-1.5 text-muted transition-colors hover:border-accent hover:text-ink"
        >
          <PanelRightClose className="hidden h-4 w-4 lg:block" aria-hidden="true" />
          <X className="h-4 w-4 lg:hidden" aria-hidden="true" />
        </button>
      </div>

      {/* Sélecteur Jour J / 4 semaines */}
      <div className="space-y-2.5 border-b border-borderc px-3.5 py-3">
        <div className="grid grid-cols-2 gap-1 rounded-md border border-borderc bg-surface2 p-1">
          <button
            type="button"
            onClick={() => setRange('today')}
            className={`flex items-center justify-center gap-1.5 rounded px-2 py-1.5 text-xs font-semibold transition-colors ${
              range === 'today'
                ? 'bg-surface text-accent shadow-sm'
                : 'text-muted hover:text-ink'
            }`}
          >
            <span>{t('drawer.today')}</span>
            {data && (
              <span className="rounded bg-accentSoft px-1.5 py-0.5 text-[10px] font-bold text-accent tabular-nums">
                {data.today_matches}
              </span>
            )}
          </button>
          <button
            type="button"
            onClick={() => setRange('4w')}
            className={`flex items-center justify-center gap-1.5 rounded px-2 py-1.5 text-xs font-semibold transition-colors ${
              range === '4w'
                ? 'bg-surface text-accent shadow-sm'
                : 'text-muted hover:text-ink'
            }`}
          >
            <span>{t('drawer.fourWeeks')}</span>
            {data && (
              <span className="rounded bg-surface2 px-1.5 py-0.5 text-[10px] font-bold text-muted tabular-nums">
                {data.total_matches}
              </span>
            )}
          </button>
        </div>

        {/* Recherche rapide pays / ligue / club */}
        <div className="relative">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted" aria-hidden="true" />
          <input
            type="search"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            placeholder={t('drawer.searchPlaceholder')}
            className="w-full rounded-md border border-borderc bg-bg py-1.5 pl-8 pr-7 text-xs text-ink placeholder:text-muted focus:border-accent focus:outline-none"
          />
          {filter && (
            <button
              type="button"
              onClick={() => setFilter('')}
              aria-label="Effacer"
              className="absolute right-2 top-1/2 -translate-y-1/2 text-muted hover:text-ink"
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          )}
        </div>

        {filteredCountries.length > 1 && (
          <div className="flex justify-end">
            <button
              type="button"
              onClick={handleExpandAll}
              className="text-[11px] font-medium text-accent hover:underline"
            >
              {filteredCountries.every((c) => expandedCountries[c.country])
                ? t('drawer.collapseAll')
                : t('drawer.expandAll')}
            </button>
          </div>
        )}
      </div>

      {/* Liste accordéon Pays -> Championnat -> Matchs */}
      <div className="flex-1 overflow-y-auto px-2.5 py-2.5">
        {loading && !data && (
          <div className="space-y-2 px-1 py-4">
            {[1, 2, 3, 4].map((i) => (
              <div key={i} className="h-10 animate-pulse rounded-md bg-surface2" />
            ))}
            <p className="pt-1 text-center text-xs text-muted">{t('drawer.loading')}</p>
          </div>
        )}

        {error && !data && (
          <div className="rounded-md border border-borderc bg-surface2 p-3 text-center text-xs text-muted">
            <p>{error}</p>
            <button
              type="button"
              onClick={() => setRetryKey((k) => k + 1)}
              className="mt-2 inline-flex items-center gap-1 rounded border border-borderc bg-surface px-2.5 py-1 text-xs font-medium text-ink hover:border-accent"
            >
              <RotateCcw className="h-3 w-3" aria-hidden="true" />
              {t('errors.retry')}
            </button>
          </div>
        )}

        {data && filteredCountries.length === 0 && (
          <div className="rounded-md border border-borderc bg-surface2/60 p-4 text-center text-xs text-muted">
            {range === 'today' && !filter ? t('drawer.emptyToday') : t('drawer.emptyRange')}
          </div>
        )}

        <div className="space-y-1.5">
          {filteredCountries.map((country) => {
            const cOpen = isSearching || Boolean(expandedCountries[country.country])
            const cLabel = formatCountryLabel(country.country, lang)
            const flag = getCountryFlag(country.country)

            return (
              <div key={country.country} className="overflow-hidden rounded-md border border-borderc bg-surface">
                <button
                  type="button"
                  onClick={() => toggleCountry(country.country)}
                  aria-expanded={cOpen}
                  className="flex w-full items-center justify-between gap-2 bg-surface2/70 px-2.5 py-2 text-left transition-colors hover:bg-surface2"
                >
                  <span className="flex min-w-0 items-center gap-2">
                    <span className="text-sm leading-none" aria-hidden="true">{flag}</span>
                    <span className="truncate text-xs font-bold text-ink">{cLabel}</span>
                  </span>
                  <span className="flex shrink-0 items-center gap-1.5">
                    <span className="rounded bg-surface px-1.5 py-0.5 text-[10px] font-semibold text-muted tabular-nums">
                      {country.total_count}
                    </span>
                    {cOpen ? (
                      <ChevronDown className="h-3.5 w-3.5 text-muted" aria-hidden="true" />
                    ) : (
                      <ChevronRight className="h-3.5 w-3.5 text-muted" aria-hidden="true" />
                    )}
                  </span>
                </button>

                {cOpen && (
                  <div className="divide-y divide-borderc/70">
                    {country.competitions.map((comp) => {
                      const lOpen = isSearching || Boolean(expandedComps[comp.code])
                      const groupedDays = range === '4w' ? groupMatchesByDay(comp.matches, lang) : [{ label: '', items: comp.matches }]

                      return (
                        <div key={comp.code}>
                          <button
                            type="button"
                            onClick={() => toggleComp(comp.code)}
                            aria-expanded={lOpen}
                            className="flex w-full items-center justify-between gap-2 px-2.5 py-1.5 text-left transition-colors hover:bg-surface2/40"
                          >
                            <span className="flex min-w-0 items-center gap-1.5">
                              <LogoBadge src={comp.logo_url} name={comp.name} size="xs" />
                              <span className="truncate text-[11px] font-semibold text-ink">{comp.name}</span>
                            </span>
                            <span className="flex shrink-0 items-center gap-1">
                              <span className="text-[10px] text-muted tabular-nums">{comp.total_count}</span>
                              {lOpen ? (
                                <ChevronDown className="h-3 w-3 text-muted" aria-hidden="true" />
                              ) : (
                                <ChevronRight className="h-3 w-3 text-muted" aria-hidden="true" />
                              )}
                            </span>
                          </button>

                          {lOpen && (
                            <div className="space-y-1 px-1.5 pb-2">
                              {groupedDays.map((group) => (
                                <div key={group.label || 'today'} className="space-y-1">
                                  {group.label && (
                                    <p className="px-1.5 pt-1 text-[10px] font-semibold uppercase tracking-wide text-muted">
                                      {group.label}
                                    </p>
                                  )}
                                  {group.items.map((m) => {
                                    const active = selectedMatchId === m.match_id
                                    const live = isLiveStatus(m.status)
                                    const finished = m.status === 'FINISHED'
                                    const hasScore = (live || finished) && m.home_goals !== null && m.away_goals !== null

                                    return (
                                      <button
                                        key={m.match_id}
                                        type="button"
                                        onClick={() => handleMatchClick(m.match_id)}
                                        className={`flex w-full items-center gap-2 rounded border px-2 py-1.5 text-left transition-colors ${
                                          active
                                            ? 'border-accent bg-accentSoft'
                                            : 'border-transparent bg-bg/60 hover:border-borderc hover:bg-surface2/70'
                                        }`}
                                      >
                                        <span className="w-10 shrink-0 text-[10px] font-semibold tabular-nums text-muted">
                                          {live ? (
                                            <span className="inline-flex items-center gap-1 text-red-600 dark:text-red-400">
                                              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-red-500" />
                                              LIVE
                                            </span>
                                          ) : finished ? (
                                            'FT'
                                          ) : (
                                            formatTime(m.kickoff_at, lang)
                                          )}
                                        </span>

                                        <span className="min-w-0 flex-1 space-y-1">
                                          <span className="flex items-center justify-between gap-1.5">
                                            <span className="flex min-w-0 items-center gap-1.5">
                                              <LogoBadge src={m.home_team_logo_url} name={m.home_team} size="xs" />
                                              <span className="truncate text-[11px] font-medium text-ink">{m.home_team}</span>
                                            </span>
                                            {hasScore && (
                                              <span className="shrink-0 text-[11px] font-bold tabular-nums text-ink">
                                                {m.home_goals}
                                              </span>
                                            )}
                                          </span>
                                          <span className="flex items-center justify-between gap-1.5">
                                            <span className="flex min-w-0 items-center gap-1.5">
                                              <LogoBadge src={m.away_team_logo_url} name={m.away_team} size="xs" />
                                              <span className="truncate text-[11px] font-medium text-ink">{m.away_team}</span>
                                            </span>
                                            {hasScore && (
                                              <span className="shrink-0 text-[11px] font-bold tabular-nums text-ink">
                                                {m.away_goals}
                                              </span>
                                            )}
                                          </span>
                                        </span>
                                      </button>
                                    )
                                  })}
                                </div>
                              ))}
                            </div>
                          )}
                        </div>
                      )
                    })}
                  </div>
                )}
              </div>
            )
          })}
        </div>

        <p className="mt-3 px-1 text-[10px] leading-relaxed text-muted">{t('drawer.emptyNote')}</p>
      </div>
    </div>
  )

  return (
    <>
      {/* Bureau (lg+) : volet latéral droit sticky, rabattable */}
      <aside
        aria-label={t('drawer.title')}
        className={`hidden shrink-0 border-l border-borderc bg-surface lg:sticky lg:top-[61px] lg:block lg:h-[calc(100vh-61px)] ${
          open ? 'lg:w-[320px] xl:w-[356px]' : 'lg:w-10'
        } transition-all duration-200`}
      >
        {open ? (
          panelBody
        ) : (
          <div className="flex h-full flex-col items-center py-3">
            <button
              type="button"
              onClick={onToggle}
              aria-label={t('drawer.openAria')}
              title={t('drawer.openAria')}
              className="flex flex-col items-center gap-2 rounded-md border border-borderc bg-surface2 px-1.5 py-2.5 text-muted transition-colors hover:border-accent hover:text-accent"
            >
              <PanelRightOpen className="h-4 w-4" aria-hidden="true" />
              <span
                className="text-[10px] font-bold uppercase tracking-wider [writing-mode:vertical-rl]"
              >
                {t('drawer.toggleLabel')}
              </span>
            </button>
          </div>
        )}
      </aside>

      {/* Mobile / tablette (< lg) : volet coulissant depuis la droite */}
      {open && (
        <div className="fixed inset-0 z-50 lg:hidden" role="dialog" aria-modal="true" aria-label={t('drawer.title')}>
          <button
            type="button"
            aria-label={t('drawer.closeAria')}
            onClick={onClose}
            className="absolute inset-0 bg-black/45 backdrop-blur-[1px]"
          />
          <aside className="absolute bottom-0 right-0 top-0 w-[90vw] max-w-[360px] border-l border-borderc bg-surface shadow-2xl">
            {panelBody}
          </aside>
        </div>
      )}
    </>
  )
}
