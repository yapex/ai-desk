import { useMemo, useState } from 'react'
import {
  AlertTriangle,
  Calendar,
  ChevronDown,
  ChevronUp,
  Clock,
  RefreshCw,
} from 'lucide-react'
import type { WikiActivityItem, WikiActivityResponse } from '../types'
import {
  filterActivityItems,
  formatActionBadge,
  groupActivityByDate,
  sliceVisibleActivityItems,
  type ActivityFilterMode,
} from '../utils/wikiActivity'

interface WikiActivityDashboardProps {
  activity: WikiActivityResponse | null
  loading: boolean
  onRefresh: () => void
  onNavigatePage: (relPath: string) => void
}

const DEFAULT_RECENT_LIMIT = 10

function ActivityItemRow({
  item,
  onNavigatePage,
}: {
  item: WikiActivityItem
  onNavigatePage: (relPath: string) => void
}) {
  const badge = formatActionBadge(item.action)
  return (
    <button
      type="button"
      onClick={() => onNavigatePage(item.rel_path)}
      className="flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors hover:bg-black/5 dark:hover:bg-white/5"
    >
      <div className="flex min-w-0 items-center gap-2">
        <span className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] font-semibold ${badge.className}`}>
          {badge.label}
        </span>
        <span className="truncate font-medium" style={{ color: 'var(--wd-ink)' }}>
          {item.title || item.rel_path}
        </span>
      </div>
      <span className="shrink-0 truncate max-w-[140px] text-[10px] opacity-55">
        {item.folder || item.page_type || '根目录'}
      </span>
    </button>
  )
}

export function WikiActivityDashboard({
  activity,
  loading,
  onRefresh,
  onNavigatePage,
}: WikiActivityDashboardProps) {
  const [collapsed, setCollapsed] = useState(false)
  const [filterMode, setFilterMode] = useState<ActivityFilterMode>('all')
  const [recentExpanded, setRecentExpanded] = useState(false)

  const recentItems = activity?.recent_items || []
  const hasLive = useMemo(() => recentItems.some((x) => !x.is_raw), [recentItems])
  const hasRaw = useMemo(() => recentItems.some((x) => x.is_raw), [recentItems])
  const showFilterToggle = hasLive && hasRaw

  const effectiveMode: ActivityFilterMode = showFilterToggle ? filterMode : 'all'
  const filteredRecent = useMemo(
    () => filterActivityItems(recentItems, effectiveMode),
    [recentItems, effectiveMode]
  )
  const { visible: visibleRecent, hiddenCount } = useMemo(
    () => sliceVisibleActivityItems(filteredRecent, recentExpanded, DEFAULT_RECENT_LIMIT),
    [filteredRecent, recentExpanded]
  )
  const groupedRecent = useMemo(() => groupActivityByDate(visibleRecent), [visibleRecent])

  const todayItems = activity?.today_items || []
  const duplicates = activity?.today_duplicates || []
  const windowDays = activity?.window_days || 14

  return (
    <section
      aria-label="产出动态仪表盘"
      className="mb-6 rounded-xl border"
      style={{
        backgroundColor: 'var(--wd-surface-soft)',
        borderColor: 'var(--wd-border)',
      }}
    >
      {/* Header */}
      <div
        className={`flex flex-wrap items-center justify-between gap-2 px-3.5 py-2.5 ${
          collapsed ? '' : 'border-b'
        }`}
        style={{ borderColor: 'var(--wd-border)' }}
      >
        <div className="flex min-w-0 items-center gap-2">
          <span className="text-xs font-bold tracking-wide" style={{ color: 'var(--wd-ink)' }}>
            产出动态
          </span>
          {activity && (
            <span className="text-[11px] opacity-55">
              基准 {activity.today} · 近 {windowDays} 天去重今日
            </span>
          )}
        </div>
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={onRefresh}
            disabled={loading}
            title="刷新产出统计"
            className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] opacity-70 transition-colors hover:bg-black/5 hover:opacity-100 disabled:opacity-40"
          >
            <RefreshCw className={`h-3 w-3 ${loading ? 'animate-spin' : ''}`} />
            <span className="hidden sm:inline">刷新</span>
          </button>
          <button
            type="button"
            onClick={() => setCollapsed((v) => !v)}
            title={collapsed ? '展开产出动态' : '收起产出动态'}
            className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] opacity-70 transition-colors hover:bg-black/5 hover:opacity-100"
          >
            {collapsed ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronUp className="h-3.5 w-3.5" />}
            <span className="hidden sm:inline">{collapsed ? '展开' : '收起'}</span>
          </button>
        </div>
      </div>

      {!collapsed && (
        <div className="space-y-4 p-3.5">
          {loading && !activity ? (
            <div className="py-3 text-center text-xs opacity-55">正在计算今日与近 {windowDays} 天产出…</div>
          ) : !activity ? (
            <div className="py-2 text-xs opacity-55">暂未加载产出统计</div>
          ) : (
            <>
              {/* Section 1: Today */}
              <div className="space-y-1.5">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5 text-xs font-semibold">
                    <Calendar className="h-3.5 w-3.5" style={{ color: 'var(--wd-accent)' }} />
                    <span>今日产出（{activity.today_total} 项）</span>
                  </div>
                </div>

                {duplicates.length > 0 && (
                  <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-2.5 py-2 text-[11px] text-amber-800 dark:text-amber-200 space-y-1">
                    <div className="flex items-center gap-1.5 font-semibold">
                      <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
                      <span>今日重复内容提醒（{duplicates.length} 项）</span>
                    </div>
                    <ul className="space-y-0.5 pl-5 list-disc">
                      {duplicates.map((dup, idx) => (
                        <li key={`${dup.rel_path}:${dup.kind}:${idx}`} className="leading-relaxed">
                          <button
                            type="button"
                            onClick={() => onNavigatePage(dup.rel_path)}
                            className="font-medium underline decoration-dotted hover:opacity-80"
                          >
                            {dup.title}
                          </button>
                          <span className="opacity-80">：{dup.detail}</span>
                          {dup.matches.length > 0 && (
                            <span className="opacity-75">
                              （对照：
                              {dup.matches.map((m, mi) => (
                                <span key={m}>
                                  {mi > 0 ? '、' : ''}
                                  <button
                                    type="button"
                                    onClick={() => onNavigatePage(m)}
                                    className="underline decoration-dotted hover:opacity-100"
                                  >
                                    {m.split('/').pop() || m}
                                  </button>
                                </span>
                              ))}
                              ）
                            </span>
                          )}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                {todayItems.length === 0 ? (
                  <div className="px-1 text-xs opacity-55">
                    今日（{activity.today}）暂无新增或变更页面
                  </div>
                ) : (
                  <div
                    className="rounded-lg border p-1"
                    style={{
                      backgroundColor: 'var(--wd-surface)',
                      borderColor: 'var(--wd-border)',
                    }}
                  >
                    {todayItems.map((item) => (
                      <ActivityItemRow
                        key={item.rel_path}
                        item={item}
                        onNavigatePage={onNavigatePage}
                      />
                    ))}
                  </div>
                )}
              </div>

              {/* Section 2: Recent 14 days (deduped against today) */}
              <div className="space-y-1.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5 text-xs font-semibold">
                    <Clock className="h-3.5 w-3.5 opacity-70" />
                    <span>
                      最近 {windowDays} 天产出（{activity.recent_total} 项 · 已去重今日）
                    </span>
                  </div>
                  {showFilterToggle && (
                    <div
                      className="inline-flex rounded-md border p-0.5 text-[10px]"
                      style={{
                        backgroundColor: 'var(--wd-surface)',
                        borderColor: 'var(--wd-border)',
                      }}
                    >
                      {(['all', 'live'] as const).map((m) => (
                        <button
                          key={m}
                          type="button"
                          onClick={() => {
                            setFilterMode(m)
                            setRecentExpanded(false)
                          }}
                          className={`rounded px-2 py-0.5 font-medium transition-colors ${
                            effectiveMode === m ? 'text-white' : 'opacity-65 hover:opacity-100'
                          }`}
                          style={
                            effectiveMode === m
                              ? { backgroundColor: 'var(--wd-accent)' }
                              : undefined
                          }
                        >
                          {m === 'all' ? '全部' : '仅活页'}
                        </button>
                      ))}
                    </div>
                  )}
                </div>

                {groupedRecent.length === 0 ? (
                  <div className="px-1 text-xs opacity-55">
                    近 {windowDays} 天（{activity.window_start} ~ {activity.window_end}）暂无其他变更
                  </div>
                ) : (
                  <div
                    className="rounded-lg border p-2 space-y-2.5"
                    style={{
                      backgroundColor: 'var(--wd-surface)',
                      borderColor: 'var(--wd-border)',
                    }}
                  >
                    {groupedRecent.map((group) => (
                      <div key={group.date} className="space-y-0.5">
                        <div className="px-2 text-[10px] font-semibold tracking-wide opacity-55">
                          {group.date}
                        </div>
                        {group.items.map((item) => (
                          <ActivityItemRow
                            key={item.rel_path}
                            item={item}
                            onNavigatePage={onNavigatePage}
                          />
                        ))}
                      </div>
                    ))}

                    {(hiddenCount > 0 || recentExpanded) && filteredRecent.length > DEFAULT_RECENT_LIMIT && (
                      <button
                        type="button"
                        onClick={() => setRecentExpanded((v) => !v)}
                        className="w-full rounded-md py-1 text-center text-[11px] font-medium transition-colors hover:bg-black/5 dark:hover:bg-white/5"
                        style={{ color: 'var(--wd-accent)' }}
                      >
                        {recentExpanded
                          ? '收起列表'
                          : `展开全部 ${filteredRecent.length} 项（还有 ${hiddenCount} 项）`}
                      </button>
                    )}
                  </div>
                )}
              </div>
            </>
          )}
        </div>
      )}
    </section>
  )
}
