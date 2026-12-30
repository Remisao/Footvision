interface ProbBarProps {
  label: string
  probability: number
  sublabel?: string
  odds?: number | null
  oddsIsEstimated?: boolean
  estimatedText?: string
  highlightThreshold?: boolean
}

export function ProbBar({
  label,
  probability,
  sublabel,
  odds,
  oddsIsEstimated,
  estimatedText,
  highlightThreshold = false,
}: ProbBarProps) {
  const pct = Math.round(probability * 1000) / 10
  const fillClass =
    probability >= 0.8
      ? 'bg-emerald-600 dark:bg-emerald-400'
      : probability >= 0.65
        ? 'bg-amber-600 dark:bg-amber-400'
        : 'bg-slate-500 dark:bg-slate-400'

  const textClass =
    probability >= 0.8
      ? 'text-emerald-800 dark:text-emerald-300 font-semibold'
      : probability >= 0.65
        ? 'text-amber-800 dark:text-amber-300 font-medium'
        : 'text-ink font-medium'

  return (
    <div className="space-y-1.5">
      <div className="flex items-baseline justify-between gap-3 text-sm">
        <div className="min-w-0">
          <span className="font-medium text-ink">{label}</span>
          {sublabel && <span className="ml-2 text-xs text-muted">{sublabel}</span>}
        </div>
        <div className="flex shrink-0 items-baseline gap-2.5 tabular-nums">
          {odds !== undefined && odds !== null && (
            <span className="text-xs text-muted">
              {odds.toFixed(2)}
              {oddsIsEstimated && estimatedText ? ` (${estimatedText})` : ''}
            </span>
          )}
          <span className={`text-sm ${textClass}`}>{pct.toFixed(1)} %</span>
        </div>
      </div>
      <div className="relative h-2 w-full overflow-hidden rounded-sm bg-surface2">
        <div
          className={`h-full rounded-sm transition-[width] duration-300 ${fillClass}`}
          style={{ width: `${Math.min(100, Math.max(2, pct))}%` }}
          role="progressbar"
          aria-valuenow={Math.round(pct)}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-label={label}
        />
        {highlightThreshold && (
          <div
            className="absolute bottom-0 top-0 w-px bg-ink/40"
            style={{ left: '80%' }}
            aria-hidden="true"
          />
        )}
      </div>
    </div>
  )
}
