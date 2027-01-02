import type { RiskGateSnapshot } from '../types'

export type RiskTrafficSignal = 'green' | 'yellow' | 'red'

export interface RiskGateDisplay {
  signal: RiskTrafficSignal
  badge: string
  tooltip: string
  pillClass: string
  bannerClass: string
  needsAttention: boolean
}

const PILL_CLASS_BY_SIGNAL: Record<RiskTrafficSignal, string> = {
  green:
    'border-emerald-300/70 bg-emerald-100 text-emerald-800 dark:border-emerald-800/70 dark:bg-emerald-950/60 dark:text-emerald-200',
  yellow:
    'border-amber-300/70 bg-amber-100 text-amber-900 dark:border-amber-800/70 dark:bg-amber-950/60 dark:text-amber-200',
  red: 'border-rose-300/70 bg-rose-100 text-rose-800 dark:border-rose-800/70 dark:bg-rose-950/60 dark:text-rose-200',
}

const BANNER_CLASS_BY_SIGNAL: Record<RiskTrafficSignal, string> = {
  green:
    'border-emerald-300/70 bg-emerald-50/80 text-emerald-950 dark:border-emerald-800/70 dark:bg-emerald-950/30 dark:text-emerald-100',
  yellow:
    'border-amber-400/70 bg-amber-50/80 text-amber-950 dark:border-amber-700/70 dark:bg-amber-950/30 dark:text-amber-100',
  red: 'border-rose-400/70 bg-rose-50/80 text-rose-950 dark:border-rose-700/70 dark:bg-rose-950/30 dark:text-rose-100',
}

function inferSignalAndBadge(rg: RiskGateSnapshot): { signal: RiskTrafficSignal; badge: string } {
  const tier = (rg.tier_code || '').toLowerCase()
  const l0Ok = rg.l0_passed !== false
  const isRedTier = tier === 'medium_high' || tier === 'high' || tier === 'exclude'

  let signal: RiskTrafficSignal
  if (rg.signal === 'green' || rg.signal === 'yellow' || rg.signal === 'red') {
    signal = rg.signal
  } else if (isRedTier) {
    signal = 'red'
  } else if (!l0Ok || !tier || tier === 'unknown') {
    signal = 'yellow'
  } else if (tier === 'low') {
    signal = 'green'
  } else if (tier === 'medium') {
    signal = 'yellow'
  } else {
    signal = 'yellow'
  }

  let badge = (rg.badge || '').trim()
  if (!badge) {
    if (tier === 'medium_high') {
      badge = '🔴 排雷中高风险'
    } else if (tier === 'high') {
      badge = '🔴 排雷高风险'
    } else if (tier === 'exclude') {
      badge = '🔴 排雷排除'
    } else if (!l0Ok || !tier || tier === 'unknown') {
      badge = '🟡 排雷待核'
    } else if (tier === 'low') {
      badge = '🟢 排雷低风险'
    } else if (tier === 'medium') {
      badge = '🟡 排雷中风险'
    } else {
      badge = '🟡 排雷待核'
    }
  }

  return { signal, badge }
}

export function resolveRiskGateDisplay(rg?: RiskGateSnapshot | null): RiskGateDisplay | null {
  if (!rg || typeof rg !== 'object') return null
  const hasPayload = Boolean(rg.badge || rg.signal || rg.tier_code || rg.tier_label || rg.headline)
  if (!hasPayload) return null

  const { signal, badge } = inferSignalAndBadge(rg)
  const parts: string[] = [badge]
  if (rg.headline) parts.push(rg.headline)
  if (rg.red_flags && rg.red_flags.length > 0) parts.push(`命中红灯：${rg.red_flags.join('；')}`)
  if (rg.top_doubt) parts.push(`最大疑点：${rg.top_doubt}`)

  return {
    signal,
    badge,
    tooltip: parts.join(' | '),
    pillClass: PILL_CLASS_BY_SIGNAL[signal],
    bannerClass: BANNER_CLASS_BY_SIGNAL[signal],
    needsAttention: signal === 'red' || signal === 'yellow',
  }
}
