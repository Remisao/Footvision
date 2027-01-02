import { useEffect, useRef, useState } from 'react'
import {
  AlertCircle,
  CalendarCheck2,
  CalendarDays,
  Loader2,
  Send,
  Sparkles,
  Square,
  Star,
  Trash2,
  Wrench,
} from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { apiClient, streamAgentChat } from '../api/client'
import type {
  AgentCard,
  AgentChatMessage,
  AgentStatusResponse,
  AgentToolTrace,
} from '../api/types'
import { AgentCardView } from '../components/AgentCards'

const STORAGE_MESSAGES_KEY = 'calibre_agent_messages_v1'
const STORAGE_FAV_TEAM_KEY = 'calibre_fav_team'

interface AssistantPageProps {
  onSelectMatch: (matchId: number) => void
  onOpenDailyPicks: () => void
  refreshNonce: number
  onSlowServer: () => void
  onLoaded: () => void
}

/** Rendu sûr sans dangerouslySetInnerHTML : gras (**x**), code (`x`) et listes (- ). */
function renderInline(text: string) {
  const parts = text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g)
  return parts.map((part, idx) => {
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4) {
      return (
        <strong key={idx} className="font-semibold text-ink">
          {part.slice(2, -2)}
        </strong>
      )
    }
    if (part.startsWith('`') && part.endsWith('`') && part.length > 2) {
      return (
        <code key={idx} className="rounded bg-surface2 px-1 py-0.5 font-mono text-[12px] text-accent">
          {part.slice(1, -1)}
        </code>
      )
    }
    return <span key={idx}>{part}</span>
  })
}

function SafeMessageText({ text }: { text: string }) {
  const lines = text.split('\n')
  return (
    <div className="space-y-1.5 text-sm leading-relaxed text-ink/95">
      {lines.map((line, i) => {
        const trimmed = line.trim()
        if (!trimmed) return <div key={i} className="h-1" />
        if (trimmed.startsWith('- ')) {
          return (
            <p key={i} className="flex gap-2 pl-1">
              <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-accent" aria-hidden="true" />
              <span>{renderInline(trimmed.slice(2))}</span>
            </p>
          )
        }
        return <p key={i}>{renderInline(line)}</p>
      })}
    </div>
  )
}

function loadSavedMessages(): AgentChatMessage[] {
  try {
    const raw = window.localStorage.getItem(STORAGE_MESSAGES_KEY)
    if (!raw) return []
    const parsed = JSON.parse(raw) as AgentChatMessage[]
    return Array.isArray(parsed) ? parsed.slice(-30).map((m) => ({ ...m, isStreaming: false })) : []
  } catch {
    return []
  }
}

export function AssistantPage({
  onSelectMatch,
  onOpenDailyPicks,
  refreshNonce,
  onSlowServer,
  onLoaded,
}: AssistantPageProps) {
  const { t, i18n } = useTranslation()
  const lang: 'fr' | 'en' = i18n.language === 'en' ? 'en' : 'fr'

  const [status, setStatus] = useState<AgentStatusResponse | null>(null)
  const [messages, setMessages] = useState<AgentChatMessage[]>(() => loadSavedMessages())
  const [input, setInput] = useState('')
  const [favTeam, setFavTeam] = useState(() => window.localStorage.getItem(STORAGE_FAV_TEAM_KEY) || '')
  const [favDraft, setFavDraft] = useState(() => window.localStorage.getItem(STORAGE_FAV_TEAM_KEY) || '')
  const [isSending, setIsSending] = useState(false)
  const [activeTool, setActiveTool] = useState<string | null>(null)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)

  const abortRef = useRef<AbortController | null>(null)
  const endRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    apiClient
      .getAgentStatus(onSlowServer)
      .then((s) => {
        setStatus(s)
        onLoaded()
      })
      .catch(() => {
        // Mode hors-ligne : les derniers échanges restent visibles
      })
  }, [refreshNonce, onSlowServer, onLoaded])

  // Persistance locale hors-ligne des derniers échanges
  useEffect(() => {
    try {
      const compact = messages.slice(-30).map((m) => ({ ...m, isStreaming: false }))
      window.localStorage.setItem(STORAGE_MESSAGES_KEY, JSON.stringify(compact))
    } catch {
      // Ignore si stockage plein
    }
  }, [messages])

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [messages.length, isSending, activeTool])

  const saveFavoriteTeam = () => {
    const cleaned = favDraft.trim().slice(0, 60)
    setFavTeam(cleaned)
    window.localStorage.setItem(STORAGE_FAV_TEAM_KEY, cleaned)
  }

  const handleClear = () => {
    abortRef.current?.abort()
    setMessages([])
    setErrorMsg(null)
    setActiveTool(null)
    setIsSending(false)
    window.localStorage.removeItem(STORAGE_MESSAGES_KEY)
  }

  const handleStop = () => {
    abortRef.current?.abort()
    setIsSending(false)
    setActiveTool(null)
  }

  const sendMessage = async (textRaw: string) => {
    const text = textRaw.trim()
    if (!text || isSending) return

    setErrorMsg(null)
    setInput('')
    setIsSending(true)
    setActiveTool(null)

    const userMsg: AgentChatMessage = {
      id: `u-${Date.now()}`,
      role: 'user',
      content: text,
      createdAt: new Date().toISOString(),
    }
    const assistantId = `a-${Date.now() + 1}`
    const placeholder: AgentChatMessage = {
      id: assistantId,
      role: 'assistant',
      content: '',
      createdAt: new Date().toISOString(),
      tools: [],
      cards: [],
      isStreaming: true,
    }

    const historyForApi = messages
      .filter((m) => !m.isStreaming && m.content.trim().length > 0)
      .slice(-8)
      .map((m) => ({ role: m.role, content: m.content.slice(0, 1500) }))

    setMessages((prev) => [...prev, userMsg, placeholder])

    const ctrl = new AbortController()
    abortRef.current = ctrl

    try {
      await streamAgentChat(
        {
          message: text,
          lang,
          history: historyForApi,
          favorite_team: favTeam || null,
        },
        {
          signal: ctrl.signal,
          onSlowServer,
          onEvent: (event, data) => {
            if (event === 'meta') {
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === assistantId
                    ? {
                        ...m,
                        mode: (data.mode as 'claude' | 'deterministic') || m.mode,
                        model: (data.model as string) || m.model,
                      }
                    : m,
                ),
              )
            } else if (event === 'tool_start') {
              setActiveTool(String(data.tool || ''))
            } else if (event === 'tool_result') {
              setActiveTool(null)
              const trace: AgentToolTrace = {
                tool: String(data.tool || ''),
                ok: Boolean(data.ok),
                source: data.source ? String(data.source) : undefined,
                as_of: data.as_of ? String(data.as_of) : undefined,
              }
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === assistantId ? { ...m, tools: [...(m.tools || []), trace] } : m,
                ),
              )
            } else if (event === 'card') {
              const card = data as unknown as AgentCard
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === assistantId ? { ...m, cards: [...(m.cards || []), card] } : m,
                ),
              )
            } else if (event === 'notice') {
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === assistantId ? { ...m, notice: String(data.message || '') } : m,
                ),
              )
            } else if (event === 'token') {
              const chunk = String(data.text || '')
              setMessages((prev) =>
                prev.map((m) => (m.id === assistantId ? { ...m, content: m.content + chunk } : m)),
              )
            } else if (event === 'done') {
              setActiveTool(null)
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === assistantId
                    ? {
                        ...m,
                        isStreaming: false,
                        mode: (data.mode as 'claude' | 'deterministic') || m.mode,
                        model: (data.model as string) || m.model,
                      }
                    : m,
                ),
              )
              onLoaded()
            }
          },
        },
      )
    } catch (err) {
      if (err instanceof DOMException && err.name === 'AbortError') {
        setMessages((prev) =>
          prev.map((m) => (m.id === assistantId ? { ...m, isStreaming: false } : m)),
        )
      } else {
        const msg = err instanceof Error ? err.message : 'Network error'
        setErrorMsg(`${t('assistant.errorPrefix')}${msg}`)
        setMessages((prev) => prev.filter((m) => m.id !== assistantId || m.content.length > 0).map((m) =>
          m.id === assistantId ? { ...m, isStreaming: false } : m,
        ))
      }
    } finally {
      setActiveTool(null)
      setIsSending(false)
      abortRef.current = null
    }
  }

  const handleMyTeam = () => {
    if (!favTeam.trim()) {
      setErrorMsg(t('assistant.favPrompt'))
      return
    }
    void sendMessage(lang === 'en' ? `Form of ${favTeam}` : `Forme de ${favTeam}`)
  }

  const suggestions = [
    t('assistant.sug1'),
    t('assistant.sug2'),
    t('assistant.sug3'),
    t('assistant.sug4'),
    t('assistant.sug5'),
    t('assistant.sug6'),
  ]

  return (
    <div className="space-y-4">
      {/* En-tête + statut du mode */}
      <section className="rounded-xl border border-borderc bg-surface p-4 sm:p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="flex items-center gap-2 text-xl font-bold text-ink sm:text-2xl">
                <Sparkles className="h-5 w-5 text-accent" aria-hidden="true" />
                {t('assistant.title')}
              </h1>
              <span className="rounded border border-accent/35 bg-accentSoft px-2 py-0.5 text-[11px] font-medium text-accent">
                {t('assistant.badgeMvp')}
              </span>
            </div>
            <p className="text-sm text-muted">{t('assistant.subtitle')}</p>
          </div>

          {status && (
            <span
              className={`rounded-md border px-2.5 py-1 text-xs font-medium ${
                status.mode === 'claude'
                  ? 'border-accent/40 bg-accentSoft text-accent'
                  : 'border-borderc bg-surface2 text-ink'
              }`}
            >
              {status.mode === 'claude' ? t('assistant.modeClaude') : t('assistant.modeFree')}
            </span>
          )}
        </div>

        {status?.mode === 'deterministic' && (
          <p className="mt-2.5 rounded-md border border-borderc bg-surface2/70 px-3 py-2 text-xs text-muted">
            {t('assistant.modeHintFree')}
          </p>
        )}

        {/* Boutons rapides + équipe favorite locale */}
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => void sendMessage(t('assistant.quickToday'))}
            className="inline-flex items-center gap-1.5 rounded-md border border-borderc bg-surface2 px-3 py-1.5 text-xs font-medium text-ink transition-colors hover:border-accent hover:text-accent"
          >
            <CalendarDays className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
            {t('assistant.quickToday')}
          </button>
          <button
            type="button"
            onClick={() => void sendMessage(t('assistant.quickDaily'))}
            className="inline-flex items-center gap-1.5 rounded-md border border-borderc bg-surface2 px-3 py-1.5 text-xs font-medium text-ink transition-colors hover:border-accent hover:text-accent"
          >
            <CalendarCheck2 className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
            {t('assistant.quickDaily')}
          </button>
          <button
            type="button"
            onClick={onOpenDailyPicks}
            className="inline-flex items-center gap-1 rounded-md px-2 py-1.5 text-[11px] font-medium text-muted hover:text-accent hover:underline"
          >
            {t('assistant.openDailyTab')}
          </button>
          <button
            type="button"
            onClick={handleMyTeam}
            className="inline-flex items-center gap-1.5 rounded-md border border-borderc bg-surface2 px-3 py-1.5 text-xs font-medium text-ink transition-colors hover:border-accent hover:text-accent"
          >
            <Star className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
            {t('assistant.quickMyTeam')}
            {favTeam ? ` (${favTeam})` : ''}
          </button>

          <form
            onSubmit={(e) => {
              e.preventDefault()
              saveFavoriteTeam()
            }}
            className="ml-auto flex items-center gap-1.5"
          >
            <label htmlFor="fav-team-input" className="hidden text-[11px] text-muted sm:inline">
              {t('assistant.favLabel')}
            </label>
            <input
              id="fav-team-input"
              type="text"
              value={favDraft}
              onChange={(e) => setFavDraft(e.target.value)}
              placeholder={t('assistant.favPlaceholder')}
              className="w-36 rounded-md border border-borderc bg-surface2 px-2.5 py-1 text-xs text-ink placeholder:text-muted focus:border-accent focus:outline-none"
            />
            <button
              type="submit"
              className="rounded-md border border-borderc bg-surface2 px-2 py-1 text-xs font-medium text-ink hover:border-accent hover:text-accent"
            >
              {t('assistant.favSave')}
            </button>
          </form>
        </div>
      </section>

      {/* Fil de conversation */}
      <section className="flex flex-col rounded-xl border border-borderc bg-surface">
        <div className="flex items-center justify-between border-b border-borderc px-4 py-2.5 text-xs text-muted">
          <span>{t('assistant.offlineCached')}</span>
          {messages.length > 0 && (
            <button
              type="button"
              onClick={handleClear}
              className="inline-flex items-center gap-1 rounded px-2 py-1 text-muted hover:bg-surface2 hover:text-ink"
            >
              <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
              {t('assistant.clear')}
            </button>
          )}
        </div>

        <div className="max-h-[58vh] min-h-[300px] space-y-4 overflow-y-auto px-4 py-4">
          {messages.length === 0 ? (
            <div className="space-y-4 py-6 text-center">
              <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full border border-accent/35 bg-accentSoft">
                <Sparkles className="h-6 w-6 text-accent" aria-hidden="true" />
              </div>
              <div className="space-y-1">
                <p className="text-base font-semibold text-ink">{t('assistant.emptyTitle')}</p>
                <p className="mx-auto max-w-md text-xs text-muted">{t('assistant.emptyHint')}</p>
              </div>
              <div className="space-y-2">
                <p className="text-[11px] uppercase tracking-wide text-muted">{t('assistant.suggestionsTitle')}</p>
                <div className="flex flex-wrap justify-center gap-2">
                  {suggestions.map((sug) => (
                    <button
                      key={sug}
                      type="button"
                      onClick={() => void sendMessage(sug)}
                      className="rounded-full border border-borderc bg-surface2 px-3 py-1.5 text-xs text-ink transition-colors hover:border-accent hover:text-accent"
                    >
                      {sug}
                    </button>
                  ))}
                </div>
              </div>
            </div>
          ) : (
            messages.map((msg) => (
              <div
                key={msg.id}
                className={`flex ${msg.role === 'user' ? 'justify-end' : 'justify-start'}`}
              >
                <div
                  className={`max-w-[92%] space-y-2.5 rounded-xl px-3.5 py-2.5 sm:max-w-[82%] ${
                    msg.role === 'user'
                      ? 'bg-accent text-accentInk'
                      : 'border border-borderc bg-surface text-ink'
                  }`}
                >
                  {msg.role === 'assistant' && msg.tools && msg.tools.length > 0 && (
                    <div className="flex flex-wrap gap-1.5">
                      {msg.tools.map((tr, i) => (
                        <span
                          key={`${tr.tool}-${i}`}
                          className="inline-flex items-center gap-1 rounded border border-borderc bg-surface2 px-2 py-0.5 font-mono text-[10px] text-muted"
                        >
                          <Wrench className="h-3 w-3 text-accent" aria-hidden="true" />
                          {tr.tool}
                        </span>
                      ))}
                    </div>
                  )}

                  {msg.notice && (
                    <p className="rounded border border-amber-500/40 bg-amber-50 px-2.5 py-1.5 text-xs text-amber-900 dark:bg-amber-950/40 dark:text-amber-200">
                      {msg.notice}
                    </p>
                  )}

                  {msg.role === 'user' ? (
                    <p className="text-sm font-medium">{msg.content}</p>
                  ) : msg.content ? (
                    <SafeMessageText text={msg.content} />
                  ) : msg.isStreaming ? (
                    <div className="flex items-center gap-2 text-xs text-muted">
                      <Loader2 className="h-3.5 w-3.5 animate-spin text-accent" aria-hidden="true" />
                      <span>{activeTool ? `${t('assistant.toolRunning')} (${activeTool})` : '…'}</span>
                    </div>
                  ) : null}

                  {msg.role === 'assistant' && msg.cards && msg.cards.length > 0 && (
                    <div className="space-y-2.5 pt-1">
                      {msg.cards.map((c, idx) => (
                        <AgentCardView key={idx} card={c} onSelectMatch={onSelectMatch} />
                      ))}
                    </div>
                  )}
                </div>
              </div>
            ))
          )}

          {errorMsg && (
            <div role="alert" className="flex items-center gap-2 rounded-md border border-rose-500/40 bg-rose-50 px-3 py-2 text-xs text-rose-800 dark:bg-rose-950/40 dark:text-rose-200">
              <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{errorMsg}</span>
            </div>
          )}
          <div ref={endRef} />
        </div>

        {/* Zone de saisie */}
        <form
          onSubmit={(e) => {
            e.preventDefault()
            void sendMessage(input)
          }}
          className="flex items-center gap-2 border-t border-borderc p-3"
        >
          <input
            type="text"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            maxLength={1000}
            placeholder={t('assistant.placeholder')}
            disabled={isSending}
            className="min-w-0 flex-1 rounded-lg border border-borderc bg-surface2 px-3.5 py-2.5 text-sm text-ink placeholder:text-muted focus:border-accent focus:outline-none disabled:opacity-60"
          />
          {isSending ? (
            <button
              type="button"
              onClick={handleStop}
              className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-borderc bg-surface2 px-3.5 py-2.5 text-sm font-semibold text-ink hover:border-rose-500 hover:text-rose-500"
            >
              <Square className="h-4 w-4" aria-hidden="true" />
              <span className="hidden sm:inline">{t('assistant.stop')}</span>
            </button>
          ) : (
            <button
              type="submit"
              disabled={!input.trim()}
              className="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-accent px-4 py-2.5 text-sm font-semibold text-accentInk transition-opacity hover:opacity-90 disabled:opacity-40"
            >
              <Send className="h-4 w-4" aria-hidden="true" />
              <span className="hidden sm:inline">{t('assistant.send')}</span>
            </button>
          )}
        </form>
      </section>
    </div>
  )
}
