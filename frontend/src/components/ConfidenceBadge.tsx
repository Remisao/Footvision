import { CheckCircle2, AlertTriangle, HelpCircle } from 'lucide-react'
import { useTranslation } from 'react-i18next'

interface ConfidenceBadgeProps {
  tier: 'high' | 'moderate' | 'low'
  probability?: number
  compact?: boolean
}

export function ConfidenceBadge({ tier, probability, compact = false }: ConfidenceBadgeProps) {
  const { t } = useTranslation()
  const pct = probability !== undefined ? `${Math.round(probability * 100)} %` : null

  if (tier === 'high') {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-md border border-emerald-700/20 bg-emerald-50 px-2.5 py-1 text-xs font-medium text-emerald-800 dark:border-emerald-400/25 dark:bg-emerald-950/60 dark:text-emerald-300">
        <CheckCircle2 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        <span>{compact && pct ? `≥ 80 % · ${pct}` : t('confidence.high')}</span>
      </span>
    )
  }

  if (tier === 'moderate') {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-md border border-amber-700/20 bg-amber-50 px-2.5 py-1 text-xs font-medium text-amber-800 dark:border-amber-400/25 dark:bg-amber-950/50 dark:text-amber-300">
        <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        <span>{compact && pct ? `${pct}` : t('confidence.moderate')}</span>
      </span>
    )
  }

  return (
    <span className="inline-flex items-center gap-1.5 rounded-md border border-borderc bg-surface2 px-2.5 py-1 text-xs font-medium text-muted">
      <HelpCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      <span>{compact && pct ? `${pct}` : t('confidence.low')}</span>
    </span>
  )
}
