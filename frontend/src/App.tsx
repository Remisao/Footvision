import { useCallback, useEffect, useState } from 'react'
import {
  Search,
  Radio,
  CalendarCheck2,
  BarChart3,
  Sparkles,
  Sun,
  Moon,
  RefreshCw,
  WifiOff,
  Download,
  AlertTriangle,
  PanelRightOpen,
  PanelRightClose,
} from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { apiClient } from './api/client'
import type { HealthResponse } from './api/types'
import { FixturesDrawer } from './components/FixturesDrawer'
import { SearchPage } from './pages/SearchPage'
import { LivePage } from './pages/LivePage'
import { MatchDetailPage } from './pages/MatchDetailPage'
import { DailyPicksPage } from './pages/DailyPicksPage'
import { AppStatsPage } from './pages/AppStatsPage'
import { AssistantPage } from './pages/AssistantPage'

type PageView = 'search' | 'live' | 'daily' | 'stats' | 'assistant' | 'match'

interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>
  userChoice: Promise<{ outcome: 'accepted' | 'dismissed' }>
}

export function App() {
  const { t, i18n } = useTranslation()
  const [view, setView] = useState<PageView>('search')
  const [prevView, setPrevView] = useState<'search' | 'live' | 'daily' | 'stats' | 'assistant'>('search')
  const [selectedMatchId, setSelectedMatchId] = useState<number | null>(null)
  const [health, setHealth] = useState<HealthResponse | null>(null)
  const [refreshNonce, setRefreshNonce] = useState(0)
  const [autoRefresh, setAutoRefresh] = useState(false)
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null)
  const [isOffline, setIsOffline] = useState(!navigator.onLine)
  const [wakingServer, setWakingServer] = useState(false)
  const [installEvent, setInstallEvent] = useState<BeforeInstallPromptEvent | null>(null)
  const [drawerOpen, setDrawerOpen] = useState(() => {
    const saved = window.localStorage.getItem('calibre_drawer_open')
    if (saved === 'true') return true
    if (saved === 'false') return false
    return window.innerWidth >= 1280
  })
  const [dark, setDark] = useState(() => {
    const saved = window.localStorage.getItem('calibre_theme')
    if (saved) return saved === 'dark'
    return true
  })

  // Application du thème sombre/clair
  useEffect(() => {
    document.documentElement.classList.toggle('dark', dark)
    window.localStorage.setItem('calibre_theme', dark ? 'dark' : 'light')
  }, [dark])

  // Mémorise l'état ouvert/rabattu du volet droit
  useEffect(() => {
    window.localStorage.setItem('calibre_drawer_open', String(drawerOpen))
  }, [drawerOpen])

  // Suivi du statut réseau pour le mode hors-ligne PWA
  useEffect(() => {
    const onOnline = () => setIsOffline(false)
    const onOffline = () => setIsOffline(true)
    window.addEventListener('online', onOnline)
    window.addEventListener('offline', onOffline)
    return () => {
      window.removeEventListener('online', onOnline)
      window.removeEventListener('offline', onOffline)
    }
  }, [])

  // Capture l'événement d'installation PWA
  useEffect(() => {
    const handler = (e: Event) => {
      e.preventDefault()
      setInstallEvent(e as BeforeInstallPromptEvent)
    }
    window.addEventListener('beforeinstallprompt', handler)
    return () => window.removeEventListener('beforeinstallprompt', handler)
  }, [])

  const onSlowServer = useCallback(() => setWakingServer(true), [])
  const onLoaded = useCallback(() => {
    setWakingServer(false)
    setLastUpdated(new Date())
  }, [])

  // Vérification initiale de santé
  useEffect(() => {
    apiClient
      .getHealth(onSlowServer)
      .then((h) => {
        setHealth(h)
        onLoaded()
      })
      .catch(() => setWakingServer(false))
  }, [refreshNonce, onSlowServer, onLoaded])

  // Rafraîchissement automatique optionnel (toutes les 5 min)
  useEffect(() => {
    if (!autoRefresh) return
    const id = window.setInterval(() => setRefreshNonce((n) => n + 1), 5 * 60 * 1000)
    return () => window.clearInterval(id)
  }, [autoRefresh])

  const handleToggleLang = () => {
    const next = i18n.language === 'fr' ? 'en' : 'fr'
    i18n.changeLanguage(next)
    window.localStorage.setItem('calibre_lang', next)
    document.documentElement.lang = next
  }

  const handleOpenMatch = (matchId: number) => {
    if (view !== 'match') setPrevView(view)
    setSelectedMatchId(matchId)
    setView('match')
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }

  const handleInstall = async () => {
    if (!installEvent) return
    await installEvent.prompt()
    setInstallEvent(null)
  }

  const navItems: { id: 'search' | 'live' | 'daily' | 'stats' | 'assistant'; label: string; icon: typeof Search }[] = [
    { id: 'search', label: t('nav.search'), icon: Search },
    { id: 'live', label: t('nav.live'), icon: Radio },
    { id: 'daily', label: t('nav.daily'), icon: CalendarCheck2 },
    { id: 'stats', label: t('nav.stats'), icon: BarChart3 },
    { id: 'assistant', label: t('nav.assistant'), icon: Sparkles },
  ]

  return (
    <div className="min-h-screen bg-bg pb-20 text-ink sm:pb-0">
      {/* En-tête sticky */}
      <header className="sticky top-0 z-30 h-[61px] border-b border-borderc bg-surface/95 backdrop-blur">
        <div className="mx-auto flex h-full max-w-[1600px] items-center justify-between gap-3 px-4 sm:px-6">
          <div className="flex items-center gap-6">
            <button
              type="button"
              onClick={() => setView('search')}
              className="flex items-center gap-2.5 text-left"
            >
              <img
                src="/footvision-logo.png"
                alt="Footvision"
                className="h-9 w-9 rounded-lg border border-accent/40 object-cover shadow-sm"
              />
              <div>
                <p className="font-brand text-lg font-extrabold italic leading-none tracking-tight text-ink">
                  Foot<span className="text-accent">vision</span>
                </p>
                <p className="hidden text-[11px] text-muted sm:block">{t('tagline')}</p>
              </div>
            </button>

            <nav className="hidden items-center gap-1 sm:flex" aria-label="Navigation principale">
              {navItems.map(({ id, label, icon: Icon }) => {
                const active = view === id || (view === 'match' && prevView === id)
                return (
                  <button
                    key={id}
                    type="button"
                    onClick={() => setView(id)}
                    className={`inline-flex items-center gap-1.5 rounded-md px-3 py-2 text-sm font-medium transition-colors ${
                      active
                        ? 'bg-accentSoft text-accent'
                        : 'text-muted hover:bg-surface2 hover:text-ink'
                    }`}
                  >
                    <Icon className="h-4 w-4" aria-hidden="true" />
                    {label}
                  </button>
                )
              })}
            </nav>
          </div>

          {/* Contrôles : Langue, Thème, Rafraîchissement, Installation PWA */}
          <div className="flex items-center gap-1.5">
            {installEvent && (
              <button
                type="button"
                onClick={handleInstall}
                className="hidden items-center gap-1.5 rounded-md border border-accent bg-accentSoft px-2.5 py-1.5 text-xs font-medium text-accent md:inline-flex"
              >
                <Download className="h-3.5 w-3.5" aria-hidden="true" />
                {t('status.installApp')}
              </button>
            )}

            <button
              type="button"
              onClick={() => setAutoRefresh((v) => !v)}
              className={`hidden rounded-md border px-2 py-1.5 text-xs font-medium md:inline-flex ${
                autoRefresh
                  ? 'border-accent bg-accentSoft text-accent'
                  : 'border-borderc bg-surface2 text-muted'
              }`}
              title={autoRefresh ? t('status.autoRefreshOn') : t('status.autoRefreshOff')}
            >
              {autoRefresh ? t('status.autoRefreshOn') : t('status.autoRefreshOff')}
            </button>

            <button
              type="button"
              onClick={() => setRefreshNonce((n) => n + 1)}
              aria-label={t('status.refresh')}
              title={t('status.refresh')}
              className="rounded-md border border-borderc bg-surface2 p-2 text-ink transition-colors hover:border-accent"
            >
              <RefreshCw className="h-4 w-4" aria-hidden="true" />
            </button>

            <button
              type="button"
              onClick={handleToggleLang}
              className="rounded-md border border-borderc bg-surface2 px-2.5 py-1.5 text-xs font-semibold uppercase text-ink transition-colors hover:border-accent"
              aria-label="Changer de langue / Switch language"
            >
              {i18n.language === 'fr' ? 'FR' : 'EN'}
            </button>

            <button
              type="button"
              onClick={() => setDark((d) => !d)}
              aria-label={dark ? 'Light mode' : 'Dark mode'}
              className="rounded-md border border-borderc bg-surface2 p-2 text-ink transition-colors hover:border-accent"
            >
              {dark ? <Sun className="h-4 w-4" aria-hidden="true" /> : <Moon className="h-4 w-4" aria-hidden="true" />}
            </button>

            <button
              type="button"
              onClick={() => setDrawerOpen((v) => !v)}
              aria-expanded={drawerOpen}
              aria-label={drawerOpen ? t('drawer.closeAria') : t('drawer.openAria')}
              title={drawerOpen ? t('drawer.closeAria') : t('drawer.openAria')}
              className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-xs font-semibold transition-colors ${
                drawerOpen
                  ? 'border-accent bg-accentSoft text-accent'
                  : 'border-borderc bg-surface2 text-ink hover:border-accent'
              }`}
            >
              {drawerOpen ? (
                <PanelRightClose className="h-4 w-4" aria-hidden="true" />
              ) : (
                <PanelRightOpen className="h-4 w-4" aria-hidden="true" />
              )}
              <span className="hidden xl:inline">{t('drawer.toggleLabel')}</span>
            </button>
          </div>
        </div>
      </header>

      {/* Shell principal + volet latéral droit rabattable */}
      <div className="mx-auto flex w-full max-w-[1600px] items-start">
        <div className="min-w-0 flex-1 sm:pb-10">
          {/* Bandeaux honnêtes : avertissement légal + mode démo/live + hors-ligne + réveil Render */}
          <div className="mx-auto max-w-5xl space-y-2 px-4 pt-4 sm:px-6">
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-borderc bg-surface px-3.5 py-2 text-xs">
              <p className="flex items-center gap-2 text-muted">
                <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-amber-600 dark:text-amber-400" aria-hidden="true" />
                <span>{t('disclaimer')}</span>
              </p>
              <div className="flex items-center gap-2 tabular-nums">
                {health && (
                  <span
                    className={`rounded px-2 py-0.5 text-[11px] font-medium ${
                      health.data_mode === 'live'
                        ? 'bg-accentSoft text-accent border border-accent/30'
                        : 'bg-amber-50 text-amber-800 dark:bg-amber-950/50 dark:text-amber-300'
                    }`}
                  >
                    {health.data_mode === 'live' ? t('status.liveBadge') : t('status.demoBadge')}
                  </span>
                )}
                {lastUpdated && (
                  <span className="hidden text-[11px] text-muted sm:inline">
                    {t('status.updatedAt')}{' '}
                    {lastUpdated.toLocaleTimeString(i18n.language === 'en' ? 'en-GB' : 'fr-FR', {
                      hour: '2-digit',
                      minute: '2-digit',
                    })}
                  </span>
                )}
              </div>
            </div>

            {isOffline && (
              <div role="status" className="flex items-center gap-2 rounded-md border border-amber-700/30 bg-amber-50 px-3.5 py-2 text-xs text-amber-900 dark:border-amber-400/30 dark:bg-amber-950/40 dark:text-amber-200">
                <WifiOff className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>{t('status.offlineBanner')}</span>
              </div>
            )}

            {wakingServer && (
              <div role="status" className="rounded-md border border-accent/30 bg-accentSoft px-3.5 py-2 text-xs text-accent">
                {t('status.wakingServer')}
              </div>
            )}
          </div>

          {/* Contenu principal */}
          <main className="mx-auto max-w-5xl px-4 py-6 sm:px-6">
            {view === 'search' && (
              <SearchPage
                onSelectMatch={handleOpenMatch}
                refreshNonce={refreshNonce}
                onSlowServer={onSlowServer}
                onLoaded={onLoaded}
              />
            )}
            {view === 'live' && (
              <LivePage
                onSelectMatch={handleOpenMatch}
                refreshNonce={refreshNonce}
                onSlowServer={onSlowServer}
                onLoaded={onLoaded}
              />
            )}
            {view === 'daily' && (
              <DailyPicksPage
                onSelectMatch={handleOpenMatch}
                refreshNonce={refreshNonce}
                onSlowServer={onSlowServer}
                onLoaded={onLoaded}
              />
            )}
            {view === 'stats' && (
              <AppStatsPage
                refreshNonce={refreshNonce}
                onSlowServer={onSlowServer}
                onLoaded={onLoaded}
              />
            )}
            {view === 'assistant' && (
              <AssistantPage
                onSelectMatch={handleOpenMatch}
                onOpenDailyPicks={() => setView('daily')}
                refreshNonce={refreshNonce}
                onSlowServer={onSlowServer}
                onLoaded={onLoaded}
              />
            )}
            {view === 'match' && selectedMatchId !== null && (
              <MatchDetailPage
                matchId={selectedMatchId}
                onBack={() => setView(prevView)}
                refreshNonce={refreshNonce}
                onSlowServer={onSlowServer}
                onLoaded={onLoaded}
              />
            )}
          </main>

          <footer className="mx-auto max-w-5xl px-4 pb-6 pt-2 text-center text-[11px] text-muted sm:px-6">
            Logos :{' '}
            <a href="https://www.football-data.org" target="_blank" rel="noopener noreferrer" className="underline hover:text-ink">
              football-data.org
            </a>{' '}
            ·{' '}
            <a href="https://football-logos.cc" target="_blank" rel="noopener noreferrer" className="underline hover:text-ink">
              football-logos.cc
            </a>{' '}
            ·{' '}
            <a href="https://github.com/football-logos/football-crests" target="_blank" rel="noopener noreferrer" className="underline hover:text-ink">
              football-crests
            </a>{' '}
            ·{' '}
            <a href="https://github.com/JoseArroyave/football-logos" target="_blank" rel="noopener noreferrer" className="underline hover:text-ink">
              JoseArroyave (MIT)
            </a>{' '}
            ·{' '}
            <a href="https://www.thesportsdb.com" target="_blank" rel="noopener noreferrer" className="underline hover:text-ink">
              TheSportsDB
            </a>
          </footer>
        </div>

        {/* Volet latéral droit rabattable : pays, championnats et matchs Jour J / 4 semaines */}
        <FixturesDrawer
          open={drawerOpen}
          onToggle={() => setDrawerOpen((v) => !v)}
          onClose={() => setDrawerOpen(false)}
          onSelectMatch={handleOpenMatch}
          selectedMatchId={view === 'match' ? selectedMatchId : null}
          refreshNonce={refreshNonce}
        />
      </div>

      {/* Barre de navigation mobile fixe en bas */}
      <nav
        aria-label="Navigation mobile"
        className="fixed bottom-0 left-0 right-0 z-30 grid grid-cols-5 border-t border-borderc bg-surface/95 backdrop-blur sm:hidden"
      >
        {navItems.map(({ id, label, icon: Icon }) => {
          const active = view === id || (view === 'match' && prevView === id)
          return (
            <button
              key={id}
              type="button"
              onClick={() => setView(id)}
              className={`flex flex-col items-center gap-1 py-2.5 text-[11px] font-medium ${
                active ? 'text-accent' : 'text-muted'
              }`}
            >
              <Icon className="h-5 w-5" aria-hidden="true" />
              <span>{label}</span>
            </button>
          )
        })}
      </nav>
    </div>
  )
}

export default App
