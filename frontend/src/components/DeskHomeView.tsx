import { useRef, useState } from 'react'
import {
  ArrowRight,
  Bell,
  BookOpen,
  CalendarClock,
  FileText,
  Gem,
  Inbox,
  Loader2,
  Moon,
  Send,
  Settings,
  X,
} from 'lucide-react'
import type {
  AgentAuthStatus,
  DeskRadarResponse,
  EarningsReminderItem,
  RecentResearchItem,
  VicOpportunityItem,
  WikiProfile,
} from '../types'
import { computeAutoGrowHeight } from '../utils/aiDeskLayout'

interface DeskHomeViewProps {
  wikis: WikiProfile[]
  activeWikiId: string
  radar: DeskRadarResponse | null
  radarLoading: boolean
  inboxPendingCount: number
  authStatus: AgentAuthStatus | null
  submittingIntent: boolean
  onSelectWiki: (wikiId: string) => void
  onSubmitNaturalLanguage: (text: string) => void
  onOpenRecentResearch: (item: RecentResearchItem) => void
  onOpenVicDigest: (runId: string) => void
  onConvertVicItem: (item: VicOpportunityItem) => void
  onLaunchEarningsUpdate: (item: EarningsReminderItem) => void
  onOpenWikiTab: () => void
  onOpenInboxTab: () => void
  onOpenFilingsTab: () => void
  onOpenAuthModal: () => void
  onOpenSettings: () => void
}

export function DeskHomeView({
  wikis,
  activeWikiId,
  radar,
  radarLoading,
  inboxPendingCount,
  authStatus,
  submittingIntent,
  onSelectWiki,
  onSubmitNaturalLanguage,
  onOpenRecentResearch,
  onOpenVicDigest,
  onConvertVicItem,
  onLaunchEarningsUpdate,
  onOpenWikiTab,
  onOpenInboxTab,
  onOpenFilingsTab,
  onOpenAuthModal,
  onOpenSettings,
}: DeskHomeViewProps) {
  const [input, setInput] = useState('')
  const [dockTab, setDockTab] = useState<'recent' | 'vic' | 'calendar'>('recent')
  const [dismissedAlerts, setDismissedAlerts] = useState<Record<string, boolean>>({})
  const textareaRef = useRef<HTMLTextAreaElement>(null)

  const handleSubmit = () => {
    const q = input.trim()
    if (!q || submittingIntent) return
    onSubmitNaturalLanguage(q)
  }

  const handleInputChange = (val: string) => {
    setInput(val)
    const el = textareaRef.current
    if (el) {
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
  }

  const visibleAlerts = (radar?.earnings.explicit_alerts || []).filter(
    (a) => !dismissedAlerts[`${a.ticker}:${a.period}`]
  )
  const topAlert = visibleAlerts[0] || null
  const vicYesItems = radar?.vic.yes_items || []
  const recentItems = (radar?.recent_research || []).slice(0, 6)
  const calendarItems = (radar?.earnings.calendar_items || []).slice(0, 9)

  const authState = authStatus?.status || 'unconfigured'
  const showAuthWarn = authState === 'expiring_soon' || authState === 'expired'
  const authPillLabel =
    authState === 'expired'
      ? 'Google 已过期'
      : authState === 'expiring_soon'
        ? `Google 剩 ${Math.max(1, Math.round(authStatus?.remaining_hours ?? 1))}h`
        : '系统就绪'

  return (
    <div
      className="flex h-full min-h-0 flex-col overflow-y-auto"
      style={{ backgroundColor: 'var(--wd-bg)', color: 'var(--wd-ink)' }}
    >
      {/* Ultra-minimal top header — no permanent left sidebar */}
      <header className="flex shrink-0 items-center justify-between gap-2 px-4 py-3 sm:px-6">
        <div className="flex min-w-0 items-center gap-2.5">
          <span className="text-sm font-bold tracking-tight whitespace-nowrap">✦ AI Desk</span>
          {wikis.length > 0 && (
            <div
              className="wd-no-scrollbar inline-flex max-w-full overflow-x-auto rounded-full border p-0.5 text-[11px]"
              style={{
                backgroundColor: 'var(--wd-surface)',
                borderColor: 'var(--wd-border)',
              }}
            >
              {wikis.map((w) => {
                const active = w.id === activeWikiId
                const shortLabel = w.id === 'warren_buffett_wiki' ? '巴菲特' : w.id === 'yapex_ob' ? 'yapex_ob' : w.name
                return (
                  <button
                    key={w.id}
                    type="button"
                    onClick={() => onSelectWiki(w.id)}
                    className={`shrink-0 rounded-full px-2.5 py-0.5 font-semibold transition-colors whitespace-nowrap ${
                      active ? 'text-white' : 'opacity-65 hover:opacity-100'
                    }`}
                    style={active ? { backgroundColor: 'var(--wd-accent)' } : undefined}
                  >
                    {shortLabel}
                  </button>
                )
              })}
            </div>
          )}
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={onOpenAuthModal}
            className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-semibold transition-colors whitespace-nowrap ${
              authState === 'expired'
                ? 'border-rose-400 bg-rose-50 text-rose-800 dark:border-rose-800 dark:bg-rose-950/60 dark:text-rose-200'
                : showAuthWarn
                  ? 'border-amber-400 bg-amber-50 text-amber-900 dark:border-amber-800 dark:bg-amber-950/60 dark:text-amber-200'
                  : 'opacity-70 hover:opacity-100'
            }`}
            style={
              !showAuthWarn
                ? { backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }
                : undefined
            }
            title={authStatus?.message || '查看 Pi Agent 授权与系统状态'}
          >
            <span
              className={`h-1.5 w-1.5 rounded-full ${
                authState === 'expired'
                  ? 'bg-rose-500'
                  : showAuthWarn
                    ? 'bg-amber-500'
                    : 'bg-emerald-500'
              }`}
            />
            {authPillLabel}
          </button>
          <button
            type="button"
            onClick={onOpenSettings}
            className="rounded-full border p-1.5 opacity-65 hover:opacity-100"
            style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
            aria-label="设置"
            title="设置"
          >
            <Settings className="h-3.5 w-3.5" />
          </button>
        </div>
      </header>

      {/* Search-engine centered workspace */}
      <div className="mx-auto flex w-full max-w-2xl flex-1 flex-col justify-center gap-5 px-4 pb-16 pt-4 sm:pt-8">
        <div className="text-center space-y-1.5">
          <h1 className="text-xl sm:text-2xl font-bold tracking-tight">随时提问，或发起深度投研</h1>
          <p className="text-xs opacity-60">
            通用问答直接进全屏弹窗作答；投研需求先弹出可配置流程卡，一键确认再执行
          </p>
        </div>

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
                handleSubmit()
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
              自动联动：yapex_ob · 巴菲特 Wiki · 一手财报库
            </span>
            <button
              type="button"
              disabled={!input.trim() || submittingIntent}
              onClick={handleSubmit}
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
                VIC 挖宝{vicYesItems.length > 0 ? ` (${vicYesItems.length})` : ''}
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
            </div>
            {radar?.geminidock_health && (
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
                recentItems.slice(0, 3).map((item) => (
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
                      <span
                        className={`shrink-0 rounded-full px-1.5 py-0.5 text-[10px] font-bold ${
                          item.status === 'running'
                            ? 'bg-blue-100 text-blue-800 dark:bg-blue-950/60 dark:text-blue-200'
                            : item.status === 'error'
                              ? 'bg-rose-100 text-rose-800'
                              : 'bg-emerald-100 text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200'
                        }`}
                      >
                        {item.status === 'running' ? '运行中' : item.status === 'error' ? '失败' : '可追问'}
                      </span>
                    </div>
                    <div className="truncate text-[11px] opacity-60">
                      {item.engine === 'geminidock' ? 'GeminiDock' : 'Pi Agent'}
                      {item.l0_passed === true ? ' · L0 全绿' : ''}
                      {item.as_of ? ` · ${item.as_of}` : ''}
                    </div>
                  </button>
                ))
              )}
            </div>
          ) : dockTab === 'vic' ? (
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
              {vicYesItems.length === 0 ? (
                <div
                  className="col-span-full rounded-xl border px-4 py-6 text-center text-xs opacity-60"
                  style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
                >
                  暂无可挖的 VIC Yes 标的
                </div>
              ) : (
                <>
                  {vicYesItems.slice(0, 2).map((item) => (
                    <div
                      key={`${item.id}-${item.ticker}`}
                      className="rounded-xl border p-3 space-y-1.5 flex flex-col justify-between"
                      style={{
                        backgroundColor: 'var(--wd-surface-soft)',
                        borderColor: 'var(--wd-border)',
                      }}
                    >
                      <button
                        type="button"
                        onClick={() => onOpenVicDigest(item.run_id)}
                        className="text-left space-y-1"
                      >
                        <div className="flex items-center justify-between gap-1">
                          <span className="truncate text-xs font-bold">
                            ${item.ticker} {item.company_cn}
                          </span>
                          <span className="shrink-0 rounded-full bg-emerald-100 px-1.5 py-0.5 text-[10px] font-bold text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200">
                            Yes
                          </span>
                        </div>
                        <div className="line-clamp-2 text-[11px] opacity-70">
                          {item.one_liner || item.reason}
                        </div>
                      </button>
                      <button
                        type="button"
                        onClick={() => onConvertVicItem(item)}
                        className="self-start rounded-full px-2 py-0.5 text-[10px] font-semibold text-white"
                        style={{ backgroundColor: 'var(--wd-accent)' }}
                      >
                        转入投研 →
                      </button>
                    </div>
                  ))}
                  {radar?.vic.latest_run_id && (
                    <button
                      type="button"
                      onClick={() => onOpenVicDigest(radar.vic.latest_run_id)}
                      className="rounded-xl border p-3 text-left transition-colors hover:border-[var(--wd-accent)] space-y-1"
                      style={{
                        backgroundColor: 'var(--wd-surface-soft)',
                        borderColor: 'var(--wd-border)',
                      }}
                    >
                      <div className="text-xs font-bold">查看完整 VIC 快筛日报</div>
                      <div className="text-[11px] opacity-65">
                        {radar.vic.latest_run_date} · Yes {radar.vic.verdict_counts.Yes || 0} / No{' '}
                        {radar.vic.verdict_counts.No || 0}
                      </div>
                    </button>
                  )}
                </>
              )}
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
              {calendarItems.length === 0 ? (
                <div
                  className="col-span-full rounded-xl border px-4 py-6 text-center text-xs opacity-60"
                  style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
                >
                  未读取到 tracking.json 财报日历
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
                    <div className="truncate text-[11px] opacity-60">
                      {c.tier} · {c.period} · {c.next_report}
                    </div>
                  </button>
                ))
              )}
            </div>
          )}
        </section>

        {/* Space Shortcuts */}
        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3 pt-1">
          <button
            type="button"
            onClick={onOpenWikiTab}
            className="flex items-center gap-2.5 rounded-xl border p-3 text-left transition-colors hover:border-[var(--wd-accent)]"
            style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
          >
            <BookOpen className="h-4 w-4 shrink-0 opacity-70" />
            <div className="min-w-0">
              <div className="text-xs font-bold">知识库</div>
              <div className="truncate text-[11px] opacity-55">yapex_ob · 巴菲特 Wiki</div>
            </div>
          </button>

          <button
            type="button"
            onClick={onOpenInboxTab}
            className="flex items-center gap-2.5 rounded-xl border p-3 text-left transition-colors hover:border-[var(--wd-accent)]"
            style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
          >
            {inboxPendingCount > 0 ? (
              <Moon className="h-4 w-4 shrink-0 opacity-70" />
            ) : (
              <Inbox className="h-4 w-4 shrink-0 opacity-70" />
            )}
            <div className="min-w-0">
              <div className="text-xs font-bold">收件箱 · 沉淀箱</div>
              <div className="truncate text-[11px] opacity-55">
                {inboxPendingCount > 0 ? `${inboxPendingCount} 篇待审放行` : '查看报告与自动沉淀'}
              </div>
            </div>
          </button>

          <button
            type="button"
            onClick={onOpenFilingsTab}
            className="flex items-center gap-2.5 rounded-xl border p-3 text-left transition-colors hover:border-[var(--wd-accent)]"
            style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
          >
            <FileText className="h-4 w-4 shrink-0 opacity-70" />
            <div className="min-w-0">
              <div className="text-xs font-bold">原始财报</div>
              <div className="truncate text-[11px] opacity-55">PDF 精读与 AI 划线</div>
            </div>
          </button>
        </div>
      </div>
    </div>
  )
}
