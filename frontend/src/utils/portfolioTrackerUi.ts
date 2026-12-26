export interface ParsedPriceLineInput {
  action: string
  threshold: number
  status: 'healthy'
  triggered_at: null
  note: string
}

export function formatTrackingStatusBadge(status: string): { label: string; tone: 'ok' | 'warn' | 'danger' | 'muted' } {
  switch (status) {
    case 'triggered':
    case 'escalated':
      return { label: status === 'triggered' ? '触发' : '已升级', tone: 'danger' }
    case 'leading':
    case 'watch':
      return { label: '领先预警', tone: 'warn' }
    case 'confirmed':
    case 'done':
    case 'healthy':
      return {
        label: status === 'confirmed' ? '强确认' : status === 'done' ? '已核销' : '健康',
        tone: 'ok',
      }
    case 'invalid':
    case 'expired':
      return { label: status === 'invalid' ? '已失效' : '已过期', tone: 'muted' }
    default:
      return { label: status === 'open' ? '待核销' : status, tone: 'muted' }
  }
}

export function parseQuickPriceLines(raw: string): ParsedPriceLineInput[] {
  const parts = raw
    .split(/[,，;\n]/)
    .map((s) => s.trim())
    .filter(Boolean)
  const out: ParsedPriceLineInput[] = []
  for (const part of parts) {
    const idx = part.indexOf(':') >= 0 ? part.indexOf(':') : part.indexOf('：')
    if (idx <= 0) continue
    const action = part.slice(0, idx).trim()
    const thr = Number(part.slice(idx + 1).trim())
    if (!action || !Number.isFinite(thr) || thr <= 0) continue
    out.push({ action, threshold: thr, status: 'healthy', triggered_at: null, note: '' })
  }
  return out
}

export function sortTrackingItems<T extends { status: string; due: string | null; id: string }>(
  items: T[],
  todayIso: string
): T[] {
  return [...items].sort((a, b) => {
    const aOpen = a.status === 'open' ? 0 : 1
    const bOpen = b.status === 'open' ? 0 : 1
    if (aOpen !== bOpen) return aOpen - bOpen
    const aOver = a.due && a.due < todayIso && a.status === 'open' ? 0 : 1
    const bOver = b.due && b.due < todayIso && b.status === 'open' ? 0 : 1
    if (aOver !== bOver) return aOver - bOver
    const aDue = a.due || '9999-99-99'
    const bDue = b.due || '9999-99-99'
    if (aDue !== bDue) return aDue.localeCompare(bDue)
    return a.id.localeCompare(b.id)
  })
}
