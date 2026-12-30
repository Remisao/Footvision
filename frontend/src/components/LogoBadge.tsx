import { useState } from 'react'

interface LogoBadgeProps {
  src: string | null | undefined
  name: string
  size?: 'xs' | 'sm' | 'md' | 'lg'
  shape?: 'square' | 'circle'
  /** Fond blanc subtil pour garder lisibles les écussons sombres en mode sombre (ex. Juventus, Ligue 1, LDC). */
  lightBacking?: boolean
}

const SIZE_CLASSES: Record<NonNullable<LogoBadgeProps['size']>, { box: string; img: string; text: string }> = {
  xs: { box: 'h-4 w-4', img: 'h-3.5 w-3.5', text: 'text-[8px]' },
  sm: { box: 'h-5 w-5', img: 'h-4 w-4', text: 'text-[9px]' },
  md: { box: 'h-7 w-7', img: 'h-5.5 w-5.5', text: 'text-[10px]' },
  lg: { box: 'h-11 w-11', img: 'h-9 w-9', text: 'text-xs' },
}

function getInitials(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean)
  if (words.length >= 2) {
    return `${words[0][0]}${words[1][0]}`.toUpperCase()
  }
  return name.slice(0, 2).toUpperCase()
}

export function LogoBadge({
  src,
  name,
  size = 'sm',
  shape = 'square',
  lightBacking = true,
}: LogoBadgeProps) {
  const [failed, setFailed] = useState(false)
  const cls = SIZE_CLASSES[size]
  const radius = shape === 'circle' ? 'rounded-full' : 'rounded-md'
  const backing = lightBacking
    ? 'bg-white/95 border border-borderc/60 dark:bg-slate-100/95 dark:border-white/20'
    : 'bg-surface2 border border-borderc'

  if (!src || failed) {
    return (
      <span
        className={`inline-flex shrink-0 items-center justify-center ${cls.box} ${radius} border border-borderc bg-surface2 font-semibold text-muted ${cls.text}`}
        aria-hidden="true"
      >
        {getInitials(name)}
      </span>
    )
  }

  return (
    <span
      className={`inline-flex shrink-0 items-center justify-center overflow-hidden p-0.5 ${cls.box} ${radius} ${backing}`}
    >
      <img
        src={src}
        alt=""
        loading="lazy"
        decoding="async"
        referrerPolicy="no-referrer"
        onError={() => setFailed(true)}
        className="h-full w-full object-contain"
      />
    </span>
  )
}
