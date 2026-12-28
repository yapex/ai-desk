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
  if (meta.trust_tier === 'machine-confirmed') {
    return {
      label: '⚙ 机器已验',
      className: 'bg-sky-500/15 text-sky-700 dark:text-sky-300',
      title: '经程序门禁/L0 自动校验',
    }
  }
  if (meta.trust_tier === 'human-reviewed') {
    return {
      label: '✓ 已核',
      className: 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300',
      title: '已有确认记录',
    }
  }
  return null
}

export function formatStaleBadge(meta: OkfStaleInput): OkfBadge | null {
  const state = meta.stale_state || 'unset'
  if (state === 'unset') {
    return null
  }
  const datePart = (meta.stale_after || '').slice(0, 10)
  if (state === 'malformed') {
    return {
      label: '⏰ 日期异常',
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
      label: datePart ? `⏰ 数据已到期 (${datePart})` : '⏰ 数据已到期',
      className: 'bg-rose-500/15 text-rose-700 dark:text-rose-300',
      title: overdueDays > 0 ? `已超期 ${overdueDays} 天，建议用最新材料重跑更新` : '已过数据更新窗口，建议用最新材料重跑更新',
    }
  }
  if (typeof meta.days_until_stale === 'number' && meta.days_until_stale <= 7) {
    return {
      label: `临近更新 (${meta.days_until_stale}天)`,
      className: 'bg-amber-500/15 text-amber-800 dark:text-amber-300',
      title: datePart ? `预计更新窗口：${datePart}` : '即将到达更新窗口',
    }
  }
  return {
    label: datePart ? `更新窗口 ${datePart}` : '已设到期日',
    className: 'bg-black/5 text-current opacity-70',
    title: datePart ? `下次数据更新窗口：${datePart}` : undefined,
  }
}
