/** Utilitaires d'affichage bilingue (espacement FR vs EN, arrondi exact à 100 %). */

export function formatPct(probability: number, lang: string, decimals = 0): string {
  const value = (probability * 100).toFixed(decimals)
  return lang === 'en' ? `${value}%` : `${value} %`
}

/** Arrondit un triplet de probabilités pour que la somme affichée soit exactement 100 %. */
export function roundTo100(probs: number[]): number[] {
  const scaled = probs.map((p) => p * 100)
  const floors = scaled.map((v) => Math.floor(v))
  let remainder = 100 - floors.reduce((a, b) => a + b, 0)
  const order = scaled
    .map((v, idx) => ({ idx, frac: v - floors[idx] }))
    .sort((a, b) => b.frac - a.frac)
  const out = [...floors]
  for (let i = 0; i < order.length && remainder > 0; i++) {
    out[order[i].idx] += 1
    remainder -= 1
  }
  return out
}

export function colonSep(lang: string): string {
  return lang === 'en' ? ':' : ' :'
}

export function getOddsSourceKey(bookmaker?: string | null, isEstimated?: boolean): string {
  const bm = (bookmaker || '').toLowerCase()
  if (bm === 'betclic_fr') return 'confidence.betclicOdd'
  if (bm === 'betclic_fr_derived') return 'confidence.betclicDerivedOdd'
  if (bm === 'odds_api_eu_avg') return 'confidence.euAvgOdd'
  if (bm === 'odds_api_eu_avg_derived') return 'confidence.euDerivedOdd'
  return isEstimated ? 'confidence.estimatedOdd' : 'confidence.liveOdd'
}

