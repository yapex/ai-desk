import { useEffect, useRef, useState } from 'react'
import {
  ArrowRight,
  Bell,
  CalendarClock,
  Gem,
  Loader2,
  Send,
  X,
} from 'lucide-react'
import type {
  DeskRadarResponse,
  EarningsReminderItem,
  KnowledgeCardItemData,
  RecentResearchItem,
  ResearchRunRecord,
  StaleWikiPageItem,
  VicCatalogItem,
  VicOpportunityItem,
} from '../types'
import {
  computeAutoGrowHeight,
  resolveHomeInputAfterSubmit,
} from '../utils/aiDeskLayout'
import { resolveRiskGateDisplay } from '../utils/riskGateBadge'
import { QuestionTankPanel } from './QuestionTankPanel'

interface DeskHomeViewProps {
  radar: DeskRadarResponse | null
  radarLoading: boolean
  submittingIntent: boolean
  wikiNames?: string[]
  needsOnboarding?: boolean
  onOpenOnboarding?: () => void
  onManageTracked?: () => void
  onSubmitNaturalLanguage: (text: string) => void | boolean | Promise<void | boolean>
  onOpenRecentResearch: (item: RecentResearchItem) => void
  onOpenWaitingRun?: (run: ResearchRunRecord) => void
  onOpenVicWorkbench: (initialIdeaId?: string) => void
  onConvertVicItem: (item: VicCatalogItem | VicOpportunityItem) => void
  onLaunchEarningsUpdate: (item: EarningsReminderItem) => void
  onOpenLoopCard?: (card: KnowledgeCardItemData) => void
  onOpenStalePage?: (item: StaleWikiPageItem) => void
  onOpenInboxTab?: () => void
  activeWikiId?: string
}

export function DeskHomeView({
  radar,
  radarLoading,
  submittingIntent,
  wikiNames,
  needsOnboarding,
  onOpenOnboarding,
  onManageTracked,
  onSubmitNaturalLanguage,
  onOpenRecentResearch,
  onOpenWaitingRun,
  onOpenVicWorkbench,
  onConvertVicItem,
  onLaunchEarningsUpdate,
  onOpenLoopCard,
  onOpenStalePage,
  onOpenInboxTab,
  activeWikiId = 'yapex_ob',
}: DeskHomeViewProps) {
  const [input, setInput] = useState('')
  const [dockTab, setDockTab] = useState<'recent' | 'vic' | 'calendar' | 'relay' | 'questions'>('recent')
  const [dismissedAlerts, setDismissedAlerts] = useState<Record<string, boolean>>({})
  const textareaRef = useRef<HTMLTextAreaElement>(null)
  const submittingRef = useRef(false)

  const syncTextareaHeight = (val: string) => {
    const el = textareaRef.current
    if (!el) return
    el.style.height = 'auto'
    const { height, overflowY } = computeAutoGrowHeight({
      scrollHeight: el.scrollHeight,
      minHeight: 52,
      maxHeight: 168,
      isEmpty: !val.trim(),
    })
    el.style.height = `${height}px`
    el.style.overflowY = overflowY
  }

  useEffect(() => {
    if (!input) {
      syncTextareaHeight('')
    }
  }, [input])

  const handleSubmit = async () => {
    const q = input.trim()
    if (!q || submittingIntent || submittingRef.current) return
    submittingRef.current = true
    let submitted = false
    try {
      const result = await onSubmitNaturalLanguage(q)
      submitted = result !== false
    } catch {
      submitted = false
    } finally {
      submittingRef.current = false
    }
    setInput((prev) => resolveHomeInputAfterSubmit(prev, q, submitted))
  }

  const handleInputChange = (val: string) => {
    setInput(val)
    syncTextareaHeight(val)
  }

  const visibleAlerts = (radar?.earnings.explicit_alerts || []).filter(
    (a) => !dismissedAlerts[`${a.ticker}:${a.period}`]
  )
  const topAlert = visibleAlerts[0] || null
  const vicYesItems = radar?.vic.yes_items || []
  const vicCounts = radar?.vic.counts
  const vicTopItems = radar?.vic.top_items || []
  const vicBadgeCount = vicCounts ? vicCounts.actionable : vicYesItems.length
  const recentItems = (radar?.recent_research || []).slice(0, 6)
  const waitingRuns = radar?.waiting_human_runs || []
  const calendarItems = (radar?.earnings.calendar_items || []).slice(0, 9)

  return (
    <div
      className="flex h-full min-h-0 flex-col overflow-y-auto"
      style={{ backgroundColor: 'var(--wd-bg)', color: 'var(--wd-ink)' }}
    >
      {/* Search-engine centered workspace */}
      <div className="mx-auto flex w-full max-w-2xl flex-1 flex-col justify-center gap-5 px-4 pb-16 pt-4 sm:pt-8">
        <div className="text-center space-y-1.5">
          <h1 className="text-xl sm:text-2xl font-bold tracking-tight">随时提问，或发起深度投研</h1>
          <p className="text-xs opacity-60">
            通用问答直接进全屏弹窗作答；投研需求先弹出可配置流程卡，一键确认再执行
          </p>
        </div>

        {/* Setup banner when running in Playground mode without an LLM */}
        {needsOnboarding && (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-400/70 bg-amber-50/90 px-3.5 py-2 text-xs text-amber-900 dark:border-amber-800 dark:bg-amber-950/50 dark:text-amber-200">
            <span>当前处于 Playground 体验模式，尚未配置大模型</span>
            {onOpenOnboarding && (
              <button
                type="button"
                onClick={onOpenOnboarding}
                className="inline-flex items-center gap-1 rounded-full px-3 py-1 text-[11px] font-semibold text-white"
                style={{ backgroundColor: 'var(--wd-accent)' }}
              >
                立即配置 1 个模型
              </button>
            )}
          </div>
        )}

        {/* Waiting Human Risk-First Gate Banner */}
        {waitingRuns.length > 0 && (
          <div className="space-y-2 rounded-xl border border-amber-400/80 bg-amber-50/90 p-3 text-xs text-amber-950 dark:border-amber-700 dark:bg-amber-950/40 dark:text-amber-100">
            <div className="flex items-center justify-between gap-2 font-semibold">
              <span className="inline-flex items-center gap-1.5">
                <Bell className="h-3.5 w-3.5 text-amber-600" />
                投研闸门待人工决策（{waitingRuns.length} 家）
              </span>
              <span className="text-[11px] font-normal opacity-75">点击进入查看数据体检或排雷报告，再拍板继续或归档</span>
            </div>
            <div className="space-y-1.5">
              {waitingRuns.map((run) => {
                const isDqGate = run.current_step === 'waiting_human:data_quality_gate'
                const dqSnap = (run.l0_summary as Record<string, unknown> | undefined)?.data_quality as
                  | { badge?: string; headline?: string }
                  | undefined
                return (
                <div
                  key={run.id}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-300/60 bg-white/80 px-3 py-2 dark:border-amber-800/70 dark:bg-black/20"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2 font-semibold">
                      <span>{run.company_name}（{run.symbol}）</span>
                      <span className="rounded-full bg-amber-200/80 px-2 py-0.5 text-[10px] font-bold text-amber-950 dark:bg-amber-900/70 dark:text-amber-100">
                        {isDqGate
                          ? dqSnap?.badge || '🔴 数据体检拦截'
                          : run.risk_gate?.tier_label || run.risk_gate?.tier_code || '待核验'}
                      </span>
                    </div>
                    {(isDqGate ? dqSnap?.headline : run.risk_gate?.headline) && (
                      <div className="mt-0.5 truncate text-[11px] opacity-75">
                        {isDqGate ? dqSnap?.headline : run.risk_gate?.headline}
                      </div>
                    )}
                  </div>
                  {onOpenWaitingRun && (
                    <button
                      type="button"
                      onClick={() => onOpenWaitingRun(run)}
                      className="inline-flex shrink-0 items-center gap-1 rounded-full px-3 py-1 text-[11px] font-semibold text-white"
                      style={{ backgroundColor: 'var(--wd-accent)' }}
                    >
                      进入决策
                      <ArrowRight className="h-3 w-3" />
                    </button>
                  )}
                </div>
                )
              })}
            </div>
          </div>
        )}

        {/* Central Natural Language Omnibox */}
        <div
          className="rounded-2xl border p-3 shadow-sm transition-colors focus-within:ring-2"
          style={{
            backgroundColor: 'var(--wd-surface)',
            borderColor: 'var(--wd-border)',
            boxShadow: '0 6px 24px rgba(0,0,0,0.04)',
          }}
        >
          <textarea
            ref={textareaRef}
            value={input}
            rows={2}
            onChange={(e) => handleInputChange(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault()
                void handleSubmit()
              }
            }}
            placeholder="问双库笔记、查巴菲特观点，或说「拆一下腾讯最新一期财报」「分析标普全球」…"
            className="w-full resize-none bg-transparent text-sm leading-relaxed outline-none placeholder:opacity-45"
            style={{ minHeight: '52px', maxHeight: '168px' }}
          />
          <div
            className="mt-2 flex items-center justify-between gap-2 border-t pt-2"
            style={{ borderColor: 'var(--wd-border)' }}
          >
            <span className="truncate text-[11px] opacity-55">
              自动联动：
              {wikiNames && wikiNames.length > 0 ? wikiNames.slice(0, 2).join(' · ') : '本地知识库'}
              {' · 一手财报库'}
            </span>
            <button
              type="button"
              disabled={!input.trim() || submittingIntent}
              onClick={() => void handleSubmit()}
              className="inline-flex shrink-0 items-center gap-1.5 rounded-full px-3.5 py-1.5 text-xs font-semibold text-white transition-opacity disabled:opacity-45"
              style={{ backgroundColor: 'var(--wd-accent)' }}
            >
              {submittingIntent ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Send className="h-3.5 w-3.5" />
              )}
              发送
            </button>
          </div>
        </div>

        {/* Example quick prompts */}
        <div className="flex flex-wrap justify-center gap-2">
          {[
            '拆一下腾讯最新一期财报',
            '分析标普全球这家公司',
            '巴菲特怎么看苹果的资本配置与回购？',
          ].map((ex) => (
            <button
              key={ex}
              type="button"
              onClick={() => onSubmitNaturalLanguage(ex)}
              className="rounded-full border px-3 py-1 text-[11px] font-medium opacity-75 transition-colors hover:opacity-100"
              style={{
                backgroundColor: 'var(--wd-surface)',
                borderColor: 'var(--wd-border)',
              }}
            >
              {ex}
            </button>
          ))}
        </div>

        {/* Explicit micro-reminder for held stock whose report dropped */}
        {topAlert && (
          <div className="flex items-center justify-between gap-2 rounded-xl border border-amber-400/80 bg-amber-50/90 px-3.5 py-2 text-xs text-amber-900 dark:border-amber-800 dark:bg-amber-950/50 dark:text-amber-200">
            <div className="flex min-w-0 items-center gap-2">
              <Bell className="h-3.5 w-3.5 shrink-0" />
              <span className="truncate">
                <strong>{topAlert.name}（持仓）</strong>
                {topAlert.period} 财报已发布（{topAlert.next_report}），尚未更新拆解
              </span>
            </div>
            <div className="flex shrink-0 items-center gap-1.5">
              <button
                type="button"
                onClick={() => onLaunchEarningsUpdate(topAlert)}
                className="inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[11px] font-semibold text-white"
                style={{ backgroundColor: 'var(--wd-accent)' }}
              >
                去拆解
                <ArrowRight className="h-3 w-3" />
              </button>
              <button
                type="button"
                onClick={() =>
                  setDismissedAlerts((prev) => ({
                    ...prev,
                    [`${topAlert.ticker}:${topAlert.period}`]: true,
                  }))
                }
                className="rounded-full p-0.5 opacity-60 hover:opacity-100"
                aria-label="暂时忽略"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        )}

        {/* Lightweight Radar Dock */}
        <section className="space-y-2.5 pt-1">
          <div className="flex items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1">
              <button
                type="button"
                onClick={() => setDockTab('recent')}
                className={`rounded-lg px-2.5 py-1 text-xs font-semibold transition-colors ${
                  dockTab === 'recent' ? 'opacity-100' : 'opacity-55 hover:opacity-85'
                }`}
                style={dockTab === 'recent' ? { backgroundColor: 'var(--wd-sidebar)' } : undefined}
              >
                最近研究
              </button>
              <button
                type="button"
                onClick={() => setDockTab('vic')}
                className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-semibold transition-colors ${
                  dockTab === 'vic' ? 'opacity-100' : 'opacity-55 hover:opacity-85'
                }`}
                style={dockTab === 'vic' ? { backgroundColor: 'var(--wd-sidebar)' } : undefined}
              >
                <Gem className="h-3 w-3" />
                VIC 挖宝{vicBadgeCount > 0 ? ` (${vicBadgeCount})` : ''}
              </button>
              <button
                type="button"
                onClick={() => setDockTab('calendar')}
                className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-semibold transition-colors ${
                  dockTab === 'calendar' ? 'opacity-100' : 'opacity-55 hover:opacity-85'
                }`}
                style={dockTab === 'calendar' ? { backgroundColor: 'var(--wd-sidebar)' } : undefined}
              >
                <CalendarClock className="h-3 w-3" />
                财报日历
              </button>
              <button
                type="button"
                onClick={() => setDockTab('relay')}
                className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-semibold transition-colors ${
                  dockTab === 'relay' ? 'opacity-100' : 'opacity-55 hover:opacity-85'
                }`}
                style={dockTab === 'relay' ? { backgroundColor: 'var(--wd-sidebar)' } : undefined}
              >
                🌱 今日接力
                {(() => {
                  const total =
                    (radar?.knowledge_loop?.daily_cards?.length || 0) +
                    (radar?.knowledge_loop?.stale_page_count || 0)
                  return total > 0 ? ` (${total})` : ''
                })()}
              </button>
              <button
                type="button"
                onClick={() => setDockTab('questions')}
                className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-semibold transition-colors ${
                  dockTab === 'questions' ? 'opacity-100' : 'opacity-55 hover:opacity-85'
                }`}
                style={dockTab === 'questions' ? { backgroundColor: 'var(--wd-sidebar)' } : undefined}
              >
                ❓ 问题舱
                {(radar?.knowledge_loop?.open_questions?.length || 0) > 0
                  ? ` (${radar?.knowledge_loop?.open_questions?.length})`
                  : ''}
              </button>
            </div>
            {radar?.geminidock_health && radar.geminidock_health.enabled !== false && (
              <span className="hidden sm:inline text-[10px] opacity-50">
                GeminiDock {radar.geminidock_health.online ? '在线' : '离线'}
                {radar.geminidock_health.online && radar.geminidock_health.total_slots > 0
                  ? ` · 槽位 ${radar.geminidock_health.total_slots - radar.geminidock_health.active_total}/${radar.geminidock_health.total_slots} 空闲`
                  : ''}
              </span>
            )}
          </div>

          {radarLoading && !radar ? (
            <div className="flex items-center justify-center gap-2 py-8 text-xs opacity-55">
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
              正在聚合最近研究与雷达...
            </div>
          ) : dockTab === 'recent' ? (
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
              {recentItems.length === 0 ? (
                <div
                  className="col-span-full rounded-xl border px-4 py-6 text-center text-xs opacity-60"
                  style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
                >
                  暂无历史研究包，直接在上方输入公司名即可发起。
                </div>
              ) : (
                recentItems.slice(0, 6).map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => onOpenRecentResearch(item)}
                    className="rounded-xl border p-3 text-left transition-colors hover:border-[var(--wd-accent)] space-y-1"
                    style={{
                      backgroundColor: 'var(--wd-surface-soft)',
                      borderColor: 'var(--wd-border)',
                    }}
                  >
                    <div className="flex items-center justify-between gap-1.5">
                      <span className="truncate text-xs font-bold">
                        {item.company_name} {item.period}
                      </span>
                      <div className="flex shrink-0 items-center gap-1">
                        {item.data_quality?.badge && (
                          <span
                            title={item.data_quality.headline || item.data_quality.badge}
                            className="rounded-full border px-1.5 py-0.5 text-[10px] font-semibold"
                            style={{ borderColor: 'var(--wd-border)' }}
                          >
                            {item.data_quality.badge}
                          </span>
                        )}
                        {(() => {
                          const riskDisp = resolveRiskGateDisplay(item.risk_gate)
                          if (!riskDisp) return null
                          return (
                            <span
                              title={riskDisp.tooltip}
                              className={`rounded-full border px-1.5 py-0.5 text-[10px] font-semibold ${riskDisp.pillClass}`}
                            >
                              {riskDisp.badge}
                            </span>
                          )
                        })()}
                        <span
                          className={`shrink-0 rounded-full px-1.5 py-0.5 text-[10px] font-bold ${
                            item.status === 'running'
                              ? 'bg-blue-100 text-blue-800 dark:bg-blue-950/60 dark:text-blue-200'
                              : item.status === 'waiting_human'
                                ? 'bg-amber-100 text-amber-800 dark:bg-amber-950/60 dark:text-amber-200'
                                : item.status === 'error'
                                  ? 'bg-rose-100 text-rose-800'
                                  : item.status === 'cancelled'
                                    ? 'bg-slate-200/80 text-slate-700 dark:bg-slate-800 dark:text-slate-300'
                                    : 'bg-emerald-100 text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200'
                          }`}
                        >
                          {item.status === 'running'
                            ? '运行中'
                            : item.status === 'waiting_human'
                              ? '待决策'
                              : item.status === 'error'
                                ? '失败'
                                : item.status === 'cancelled'
                                  ? '已取消'
                                  : '可追问'}
                        </span>
                      </div>
                    </div>
                    <div className="truncate text-[11px] opacity-60">
                      {item.engine === 'hybrid'
                        ? 'Pi → GeminiDock'
                        : item.engine === 'geminidock'
                          ? 'GeminiDock'
                          : 'Pi Agent'}
                      {item.l0_passed === true ? ' · L0 全绿' : ''}
                      {item.as_of ? ` · ${item.as_of}` : ''}
                    </div>
                  </button>
                ))
              )}
            </div>
          ) : dockTab === 'vic' ? (
            <div className="space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                <span className="opacity-65">
                  {vicCounts
                    ? `共抓 ${vicCounts.total} 篇 · 三市场可挖 ${vicCounts.actionable}（Yes ${vicCounts.yes_3market} · 待筛 ${vicCounts.pending_actionable}）· 已过滤 ${vicCounts.filtered}`
                    : `共 ${vicYesItems.length} 个精选 Yes 标的`}
                </span>
                <button
                  type="button"
                  onClick={() => onOpenVicWorkbench()}
                  className="inline-flex items-center gap-1 font-semibold hover:underline"
                  style={{ color: 'var(--wd-accent)' }}
                >
                  查看全部清单 →
                </button>
              </div>
              {vicTopItems.length > 0 ? (
                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
                  {vicTopItems.slice(0, 6).map((item) => (
                    <div
                      key={item.id}
                      className="flex flex-col justify-between gap-2 rounded-xl border p-3"
                      style={{
                        backgroundColor: 'var(--wd-surface-soft)',
                        borderColor: 'var(--wd-border)',
                      }}
                    >
                      <button
                        type="button"
                        onClick={() => onOpenVicWorkbench(item.id)}
                        className="space-y-1 text-left"
                      >
                        <div className="flex items-center justify-between gap-1.5">
                          <span className="truncate text-xs font-bold">
                            ${item.ticker}{' '}
                            {item.company_cn && item.company_cn !== item.ticker ? item.company_cn : item.name}
                          </span>
                          <div className="flex shrink-0 items-center gap-1">
                            <span className="rounded bg-black/5 px-1 py-0 text-[9px] font-bold opacity-75">
                              {item.effective_priority === 'pinned' ? '置顶' : item.effective_priority}
                            </span>
                            {item.verdict === 'Yes' && (
                              <span className="rounded-full bg-emerald-100 px-1.5 py-0 text-[10px] font-bold text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200">
                                Yes
                              </span>
                            )}
                          </div>
                        </div>
                        <div className="line-clamp-2 text-[11px] opacity-70">
                          {item.one_liner || item.excerpt || item.reason || '待 AI 快筛生成摘要'}
                        </div>
                      </button>
                      <div className="flex items-center justify-between gap-1.5">
                        <span className="text-[10px] opacity-55">
                          {item.market === 'US' ? '美股' : item.market === 'HK' ? '港股' : 'A股'}
                          {item.idea_date ? ` · ${item.idea_date.slice(5)}` : ''}
                        </span>
                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => onOpenVicWorkbench(item.id)}
                            className="text-[10px] font-medium opacity-65 hover:opacity-100"
                          >
                            详情
                          </button>
                          <button
                            type="button"
                            onClick={() => onConvertVicItem(item)}
                            className="rounded-full px-2 py-0.5 text-[10px] font-semibold text-white"
                            style={{ backgroundColor: 'var(--wd-accent)' }}
                          >
                            转入投研 →
                          </button>
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              ) : (
                <div
                  className="rounded-xl border px-4 py-6 text-center text-xs opacity-60"
                  style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
                >
                  暂无可挖的 VIC 三市场标的
                </div>
              )}
            </div>
          ) : dockTab === 'relay' ? (
            <div className="space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                <span className="opacity-65">
                  未分类存量待清零：{radar?.knowledge_loop?.unclassified_spark_count ?? 0} 条 · 收件箱待审：
                  {radar?.knowledge_loop?.inbox_channel_counts?.all ?? 0} 篇
                  {(radar?.knowledge_loop?.stale_page_count ?? 0) > 0 && (
                    <span className="ml-1.5 font-semibold text-rose-700 dark:text-rose-300">
                      · 数据到期 {radar?.knowledge_loop?.stale_page_count} 页
                    </span>
                  )}
                </span>
                {onOpenInboxTab && (
                  <button
                    type="button"
                    onClick={onOpenInboxTab}
                    className="font-semibold hover:underline"
                    style={{ color: 'var(--wd-accent)' }}
                  >
                    去收件箱分诊 →
                  </button>
                )}
              </div>
              {(radar?.knowledge_loop?.stale_pages || []).length > 0 && (
                <div className="rounded-xl border border-amber-400/45 bg-amber-50/70 p-2.5 space-y-1.5 dark:bg-amber-950/25">
                  <div className="flex items-center justify-between text-[11px] font-semibold text-amber-900 dark:text-amber-200">
                    <span>
                      ⏰ 数据已到期（建议重跑更新 · {radar?.knowledge_loop?.stale_page_count ?? radar?.knowledge_loop?.stale_pages?.length ?? 0} 页）
                    </span>
                  </div>
                  <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-3">
                    {(radar?.knowledge_loop?.stale_pages || []).slice(0, 3).map((sp) => (
                      <button
                        key={`stale:${sp.wiki_id}:${sp.rel_path}`}
                        type="button"
                        onClick={() => onOpenStalePage?.(sp)}
                        className="rounded-lg border border-amber-400/40 bg-white/80 px-2.5 py-2 text-left transition-colors hover:border-amber-600 dark:bg-black/20"
                      >
                        <div className="flex items-center justify-between gap-1">
                          <span className="truncate text-[11px] font-bold">{sp.title}</span>
                          <span className="shrink-0 rounded bg-rose-500/15 px-1.5 py-0 text-[9px] font-semibold text-rose-700 dark:text-rose-300">
                            {sp.stale_state === 'malformed' ? '日期异常' : sp.stale_after.slice(0, 10)}
                          </span>
                        </div>
                        <div className="mt-0.5 truncate text-[10px] opacity-70">
                          {sp.description || sp.rel_path}
                        </div>
                      </button>
                    ))}
                  </div>
                </div>
              )}
              {(radar?.knowledge_loop?.daily_cards || []).length === 0 ? (
                <div
                  className="rounded-xl border px-4 py-6 text-center text-xs opacity-60"
                  style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
                >
                  今日暂无待唤醒卡片，前往知识库「主题卡片网」查看全量资产。
                </div>
              ) : (
                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
                  {(radar?.knowledge_loop?.daily_cards || []).map((c) => (
                    <button
                      key={`${c.wiki_id}:${c.rel_path}`}
                      type="button"
                      onClick={() => onOpenLoopCard?.(c)}
                      className="rounded-xl border p-3 text-left transition-colors hover:border-[var(--wd-accent)] space-y-1"
                      style={{
                        backgroundColor: 'var(--wd-surface-soft)',
                        borderColor: 'var(--wd-border)',
                      }}
                    >
                      <div className="flex items-center justify-between gap-1">
                        <span className="truncate text-xs font-bold">{c.title}</span>
                        <span className="shrink-0 rounded bg-black/5 px-1.5 py-0 text-[9px] font-semibold opacity-70">
                          {c.is_linked ? '跨库' : c.is_unclassified ? '未分类' : '活页'}
                        </span>
                      </div>
                      <div className="line-clamp-2 text-[11px] opacity-70">{c.summary}</div>
                      <div className="text-[10px] opacity-55">{c.topic_cluster}</div>
                    </button>
                  ))}
                </div>
              )}
            </div>
          ) : dockTab === 'questions' ? (
            <QuestionTankPanel
              wikiId={activeWikiId}
              onAskQuestion={(q) => onSubmitNaturalLanguage(q)}
            />
          ) : (
            <div className="space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                <span className="opacity-65">
                  共 {(radar?.earnings.calendar_items || []).length} 条财报提醒 · 分析过的公司自动收录
                </span>
                {onManageTracked && (
                  <button
                    type="button"
                    onClick={onManageTracked}
                    className="font-semibold hover:underline"
                    style={{ color: 'var(--wd-accent)' }}
                  >
                    管理跟踪公司
                  </button>
                )}
              </div>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                {calendarItems.length === 0 ? (
                  <div
                    className="col-span-full space-y-2 rounded-xl border px-4 py-6 text-center text-xs opacity-70"
                    style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
                  >
                    <div>暂无跟踪公司。发起公司分析后会自动加入财报日历，或点击「管理跟踪公司」手动添加。</div>
                    {onManageTracked && (
                      <button
                        type="button"
                        onClick={onManageTracked}
                        className="rounded-full px-3 py-1 text-[11px] font-semibold text-white"
                        style={{ backgroundColor: 'var(--wd-accent)' }}
                      >
                        管理跟踪公司
                      </button>
                    )}
                  </div>
                ) : (
                  calendarItems.slice(0, 6).map((c) => (
                    <button
                      key={`${c.ticker}-${c.period}`}
                      type="button"
                      onClick={() => onLaunchEarningsUpdate(c)}
                      className="rounded-xl border p-2.5 text-left transition-colors hover:border-[var(--wd-accent)] space-y-1"
                      style={{
                        backgroundColor: 'var(--wd-surface-soft)',
                        borderColor: 'var(--wd-border)',
                      }}
                    >
                      <div className="flex items-center justify-between gap-1">
                        <span className="truncate text-xs font-bold">{c.name}</span>
                        <span
                          className={`shrink-0 rounded-full px-1.5 py-0.5 text-[10px] font-bold ${
                            c.status === 'due_pending'
                              ? 'bg-amber-100 text-amber-800 dark:bg-amber-950/60 dark:text-amber-200'
                              : c.status === 'done'
                                ? 'bg-emerald-100 text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200'
                                : 'bg-black/5 opacity-70'
                          }`}
                        >
                          {c.status === 'due_pending'
                            ? '待拆'
                            : c.status === 'done'
                              ? '已拆'
                              : c.status === 'upcoming'
                                ? `${c.days_delta}天后`
                                : c.next_report.slice(5)}
                        </span>
                      </div>
                      <div className="flex items-center gap-1 truncate text-[11px] opacity-60">
                        <span className="truncate">
                          {c.tier} · {c.period} · {c.next_report}
                        </span>
                        {c.source === 'auto_estimated' && (
                          <span className="shrink-0 rounded bg-black/5 px-1 py-0 text-[9px]">
                            估算
                          </span>
                        )}
                      </div>
                    </button>
                  ))
                )}
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  )
}
