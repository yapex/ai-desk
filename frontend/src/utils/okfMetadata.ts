export type OkfTrustTier = 'unverified' | 'machine-confirmed' | 'human-reviewed'
export type OkfStaleState = 'unset' | 'fresh' | 'stale' | 'malformed'

export interface OkfTrustInput {
  trust_tier?: OkfTrustTier | string
  has_trust_metadata?: boolean
  verified_stale_after_edit?: boolean
}

export interface OkfStaleInput {
  stale_state?: OkfStaleState | string
  stale_after?: string
  days_until_stale?: number | null
}

export interface OkfBadge {
  label: string
  className: string
  title?: string
}

export function formatTrustTierBadge(meta: OkfTrustInput): OkfBadge | null {
  if (!meta.has_trust_metadata) {
    return null
  }
  if (meta.trust_tier === 'human-reviewed') {
    return {
      label: '✓ 人工已核',
      className: 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300',
      title: '当前版本已经人工确认',
    }
  }
  if (meta.trust_tier === 'machine-confirmed') {
    return {
      label: '⚙ 机器核验',
      className: 'bg-sky-500/15 text-sky-700 dark:text-sky-300',
      title: '当前版本经自动流程核验，尚未人工确认',
    }
  }
  if (meta.verified_stale_after_edit) {
    return {
      label: '⚠ 编辑后待复核',
      className: 'bg-amber-500/20 text-amber-800 dark:text-amber-300',
      title: '上次确认后内容已变更，需重新复核',
    }
  }
  return {
    label: '待复核',
    className: 'bg-slate-500/15 text-slate-700 dark:text-slate-300',
    title: '尚无有效核验记录',
  }
}

export function formatStaleBadge(meta: OkfStaleInput): OkfBadge | null {
  const state = meta.stale_state || 'unset'
  if (state === 'unset') {
    return null
  }
  const datePart = (meta.stale_after || '').slice(0, 10)
  if (state === 'malformed') {
    return {
      label: '⏰ 复审日期异常',
      className: 'bg-rose-500/15 text-rose-700 dark:text-rose-300',
      title: `无法解析的 stale_after：${meta.stale_after || ''}`,
    }
  }
  if (state === 'stale') {
    const overdueDays =
      typeof meta.days_until_stale === 'number' && meta.days_until_stale < 0
        ? Math.abs(meta.days_until_stale)
        : 0
    return {
      label: datePart ? `⏰ 到期复审 (${datePart})` : '⏰ 到期复审',
      className: 'bg-rose-500/15 text-rose-700 dark:text-rose-300',
      title: overdueDays > 0 ? `已超期 ${overdueDays} 天，建议重核内容` : '已到复审日期，建议重核内容',
    }
  }
  if (typeof meta.days_until_stale === 'number' && meta.days_until_stale <= 7) {
    return {
      label: `临近复审 (${meta.days_until_stale}天)`,
      className: 'bg-amber-500/15 text-amber-800 dark:text-amber-300',
      title: datePart ? `复审截止：${datePart}` : '即将到达复审日期',
    }
  }
  return {
    label: datePart ? `复审 ${datePart}` : '已设复审',
    className: 'bg-black/5 text-current opacity-70',
    title: datePart ? `下次复审日期：${datePart}` : undefined,
  }
}
