import type { FilingAnnotationCategory } from '../../types'

export const CAT_META: Record<
  FilingAnnotationCategory,
  { label: string; bg: string; border: string; badgeBg: string; badgeText: string }
> = {
  corroborate: {
    label: '印证',
    bg: 'rgba(16, 185, 129, 0.24)',
    border: 'rgba(16, 185, 129, 0.85)',
    badgeBg: 'rgba(16, 185, 129, 0.16)',
    badgeText: '#047857',
  },
  falsify: {
    label: '证伪',
    bg: 'rgba(244, 63, 94, 0.24)',
    border: 'rgba(244, 63, 94, 0.85)',
    badgeBg: 'rgba(244, 63, 94, 0.16)',
    badgeText: '#be123c',
  },
  drift: {
    label: '口径漂移',
    bg: 'rgba(245, 158, 11, 0.26)',
    border: 'rgba(245, 158, 11, 0.85)',
    badgeBg: 'rgba(245, 158, 11, 0.18)',
    badgeText: '#b45309',
  },
  risk: {
    label: '风险提示',
    bg: 'rgba(139, 92, 246, 0.24)',
    border: 'rgba(139, 92, 246, 0.85)',
    badgeBg: 'rgba(139, 92, 246, 0.16)',
    badgeText: '#6d28d9',
  },
}

export const SOURCE_LABELS: Record<string, string> = {
  pre_pass: '滑窗预标',
  on_demand: '按需划重点',
  full_scan: '全篇扫描',
}
