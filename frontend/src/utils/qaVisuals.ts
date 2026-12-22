import type { QAMessageMeta, QAVisual } from '../types'

export type AiDeskTheme = 'warm' | 'clean' | 'dark'
export type WikiDeskTheme = AiDeskTheme

export const VISUAL_MIN_HEIGHT = 160
export const VISUAL_MAX_HEIGHT = 2000
export const VISUAL_DEFAULT_HEIGHT = 420

export interface VisualThemePayload {
  appearance: 'light' | 'dark'
  variables: Record<string, string>
}

export function clampVisualFrameHeight(
  raw: unknown,
  fallback: number = VISUAL_DEFAULT_HEIGHT
): number {
  const num = typeof raw === 'number' ? raw : Number.NaN
  if (!Number.isFinite(num)) {
    return Math.min(VISUAL_MAX_HEIGHT, Math.max(VISUAL_MIN_HEIGHT, Math.ceil(fallback)))
  }
  return Math.min(VISUAL_MAX_HEIGHT, Math.max(VISUAL_MIN_HEIGHT, Math.ceil(num)))
}

export function buildVisualThemePayload(theme: AiDeskTheme): VisualThemePayload {
  if (theme === 'dark') {
    return {
      appearance: 'dark',
      variables: {
        '--background': '#141413',
        '--foreground': '#ECEAE4',
        '--muted': '#1B1B19',
        '--muted-foreground': '#A1A09A',
        '--card': '#1F1F1D',
        '--card-foreground': '#ECEAE4',
        '--popover': '#262623',
        '--popover-foreground': '#ECEAE4',
        '--secondary': '#262623',
        '--secondary-foreground': '#ECEAE4',
        '--border': '#32322E',
        '--input': '#3A3A35',
        '--ring': '#60A5FA',
        '--primary': '#60A5FA',
        '--primary-foreground': '#0F172A',
        '--accent': '#60A5FA',
        '--accent-foreground': '#0F172A',
        '--accent-surface': '#1E293B',
        '--accent-surface-foreground': '#ECEAE4',
        '--destructive': '#F87171',
        '--destructive-foreground': '#FCA5A5',
        '--destructive-surface': '#301214',
        '--warning': '#FBBF24',
        '--warning-foreground': '#FCD34D',
        '--warning-surface': '#312108',
        '--success': '#34D399',
        '--success-foreground': '#6EE7B7',
        '--info': '#60A5FA',
        '--info-foreground': '#93C5FD',
        '--code-background': '#272724',
        '--code-foreground': '#ECEAE4',
        '--chart-1': '#60A5FA',
        '--chart-2': '#2DD4BF',
        '--chart-3': '#FBBF24',
        '--chart-4': '#C084FC',
        '--chart-5': '#FB7185',
        '--chart-6': '#A3E635',
        '--radius': '0.625rem',
        '--font-sans':
          '"PingFang SC", "Hiragino Sans GB", "Noto Sans SC", -apple-system, BlinkMacSystemFont, "SF Pro Text", sans-serif',
        '--font-mono':
          'ui-monospace, "SF Mono", "SFMono-Regular", Menlo, Monaco, Consolas, monospace',
      },
    }
  }

  if (theme === 'clean') {
    return {
      appearance: 'light',
      variables: {
        '--background': '#F8FAFC',
        '--foreground': '#0F172A',
        '--muted': '#F1F5F9',
        '--muted-foreground': '#475569',
        '--card': '#FFFFFF',
        '--card-foreground': '#0F172A',
        '--popover': '#FFFFFF',
        '--popover-foreground': '#0F172A',
        '--secondary': '#F1F5F9',
        '--secondary-foreground': '#0F172A',
        '--border': '#E2E8F0',
        '--input': '#CBD5E1',
        '--ring': '#1D4ED8',
        '--primary': '#1D4ED8',
        '--primary-foreground': '#FFFFFF',
        '--accent': '#1D4ED8',
        '--accent-foreground': '#FFFFFF',
        '--accent-surface': '#EFF6FF',
        '--accent-surface-foreground': '#0F172A',
        '--destructive': '#DC2626',
        '--destructive-foreground': '#B91C1C',
        '--destructive-surface': '#FEF2F2',
        '--warning': '#D97706',
        '--warning-foreground': '#B45309',
        '--warning-surface': '#FFFBEB',
        '--success': '#059669',
        '--success-foreground': '#047857',
        '--info': '#0284C7',
        '--info-foreground': '#0369A1',
        '--code-background': '#F1F5F9',
        '--code-foreground': '#0F172A',
        '--chart-1': '#1D4ED8',
        '--chart-2': '#0D9488',
        '--chart-3': '#D97706',
        '--chart-4': '#7C3AED',
        '--chart-5': '#E11D48',
        '--chart-6': '#65A30D',
        '--radius': '0.625rem',
        '--font-sans':
          '"PingFang SC", "Hiragino Sans GB", "Noto Sans SC", -apple-system, BlinkMacSystemFont, "SF Pro Text", sans-serif',
        '--font-mono':
          'ui-monospace, "SF Mono", "SFMono-Regular", Menlo, Monaco, Consolas, monospace',
      },
    }
  }

  return {
    appearance: 'light',
    variables: {
      '--background': '#FAF7F2',
      '--foreground': '#1B1F24',
      '--muted': '#F4EFE6',
      '--muted-foreground': '#5C6470',
      '--card': '#FFFFFF',
      '--card-foreground': '#1B1F24',
      '--popover': '#FFFFFF',
      '--popover-foreground': '#1B1F24',
      '--secondary': '#FBF9F5',
      '--secondary-foreground': '#1B1F24',
      '--border': '#E5DDD0',
      '--input': '#D6CCBC',
      '--ring': '#184A80',
      '--primary': '#184A80',
      '--primary-foreground': '#FFFFFF',
      '--accent': '#184A80',
      '--accent-foreground': '#FFFFFF',
      '--accent-surface': '#EDF3FA',
      '--accent-surface-foreground': '#1B1F24',
      '--destructive': '#DC2626',
      '--destructive-foreground': '#991B1B',
      '--destructive-surface': '#FEF2F2',
      '--warning': '#D97706',
      '--warning-foreground': '#92400E',
      '--warning-surface': '#FFFBEB',
      '--success': '#059669',
      '--success-foreground': '#047857',
      '--info': '#0284C7',
      '--info-foreground': '#0369A1',
      '--code-background': '#F3EFE8',
      '--code-foreground': '#1B1F24',
      '--chart-1': '#184A80',
      '--chart-2': '#0D9488',
      '--chart-3': '#D97706',
      '--chart-4': '#7C3AED',
      '--chart-5': '#E11D48',
      '--chart-6': '#65A30D',
      '--radius': '0.625rem',
      '--font-sans':
        '"PingFang SC", "Hiragino Sans GB", "Noto Sans SC", -apple-system, BlinkMacSystemFont, "SF Pro Text", sans-serif',
      '--font-mono':
        'ui-monospace, "SF Mono", "SFMono-Regular", Menlo, Monaco, Consolas, monospace',
    },
  }
}

export function buildVisualIframeUrl(baseUrl: string, theme: AiDeskTheme): string {
  const cleanBase = (baseUrl || '').split('#')[0]
  const payload = buildVisualThemePayload(theme)
  return `${cleanBase}#t3-theme=${encodeURIComponent(JSON.stringify(payload))}`
}

export function isSafeVisualUrl(url: string): boolean {
  const u = (url || '').trim()
  if (!u || u.includes('..') || /^javascript:/i.test(u) || /^data:/i.test(u)) return false
  if (u.startsWith('/api/qa/visuals/')) return true
  if (/^\/api\/wikis\/[^/?#]+\/asset\?/.test(u)) {
    const qIdx = u.indexOf('?')
    const params = new URLSearchParams(u.slice(qIdx + 1))
    const p = (params.get('path') || '').trim()
    return Boolean(p && !p.includes('..') && /\.html?$/i.test(p))
  }
  return false
}

export function extractMessageVisuals(meta: QAMessageMeta | undefined | null): QAVisual[] {
  const raw = meta?.visuals
  if (!Array.isArray(raw) || raw.length === 0) return []
  const out: QAVisual[] = []
  for (const item of raw) {
    if (!item || typeof item !== 'object') continue
    const id = typeof item.id === 'string' ? item.id.trim() : ''
    const kind = item.kind
    const url = typeof item.url === 'string' ? item.url.trim() : ''
    if (!id || kind !== 'html' || !isSafeVisualUrl(url)) continue
    const title = typeof item.title === 'string' && item.title.trim() ? item.title.trim() : '交互图表'
    out.push({
      id,
      kind: 'html',
      title,
      url,
      source_name: typeof item.source_name === 'string' ? item.source_name : undefined,
      height: typeof item.height === 'number' ? item.height : undefined,
      created_at: typeof item.created_at === 'string' ? item.created_at : undefined,
    })
  }
  return out
}
