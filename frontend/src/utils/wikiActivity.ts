import type { WikiActivityItem } from '../types'

export type ActivityFilterMode = 'all' | 'live'

export interface ActivityDateGroup {
  date: string
  items: WikiActivityItem[]
}

function normalizeRelPath(raw: string): string {
  return (raw || '').trim().replace(/\\/g, '/').replace(/^\.\//, '').toLowerCase()
}

export function isEntryPagePath(relPath: string, entryPage = 'index.md'): boolean {
  const target = normalizeRelPath(relPath)
  const entry = normalizeRelPath(entryPage || 'index.md')
  return Boolean(target && entry && target === entry)
}

export function filterActivityItems(
  items: WikiActivityItem[],
  mode: ActivityFilterMode
): WikiActivityItem[] {
  if (mode === 'live') {
    return items.filter((item) => !item.is_raw)
  }
  return items
}

export function groupActivityByDate(items: WikiActivityItem[]): ActivityDateGroup[] {
  const byDate = new Map<string, WikiActivityItem[]>()
  for (const item of items) {
    const bucket = byDate.get(item.date)
    if (bucket) {
      bucket.push(item)
    } else {
      byDate.set(item.date, [item])
    }
  }
  return Array.from(byDate.entries())
    .sort((a, b) => (a[0] < b[0] ? 1 : a[0] > b[0] ? -1 : 0))
    .map(([date, groupItems]) => ({ date, items: groupItems }))
}

export function sliceVisibleActivityItems(
  items: WikiActivityItem[],
  expanded: boolean,
  limit = 10
): { visible: WikiActivityItem[]; hiddenCount: number } {
  if (expanded || items.length <= limit) {
    return { visible: items, hiddenCount: 0 }
  }
  return {
    visible: items.slice(0, limit),
    hiddenCount: items.length - limit,
  }
}

export function formatActionBadge(action: 'create' | 'update'): {
  label: string
  className: string
} {
  if (action === 'create') {
    return {
      label: '新增',
      className: 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300',
    }
  }
  return {
    label: '更新',
    className: 'bg-sky-500/15 text-sky-700 dark:text-sky-300',
  }
}
