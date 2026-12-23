import { useCallback, useEffect, useRef, useState } from 'react'
import {
  ArrowLeft,
  BookOpenText,
  ExternalLink,
  EyeOff,
  FileText,
  Loader2,
  Rocket,
  RotateCcw,
  Search,
  Sparkles,
  Wand2,
  X,
} from 'lucide-react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { GFM_MARKDOWN_COMPONENTS } from '../utils/markdownComponents'
import { api } from '../api/client'
import type {
  ReaderPrefs,
  VicCatalogCounts,
  VicCatalogItem,
  VicDigestDetail,
  VicItemDetail,
  VicPriority,
  VicScreenJob,
} from '../types'

interface VicWorkbenchViewProps {
  prefs: ReaderPrefs
  initialIdeaId?: string | null
  onClearInitialIdeaId?: () => void
  onBack: () => void
  onConvertToResearch: (item: VicCatalogItem) => void
  onOpenAi: (seedQuestion?: string) => void
  onDataChanged?: () => void
}

type VicTab = 'actionable' | 'yes' | 'filtered' | 'short_vault' | 'ignored' | 'all'

const PRIORITY_BADGE: Record<VicPriority, { label: string; cls: string }> = {
  pinned: {
    label: '置顶',
    cls: 'bg-amber-100 text-amber-900 border-amber-300 dark:bg-amber-950/60 dark:text-amber-200 dark:border-amber-700',
  },
  P1: {
    label: 'P1',
    cls: 'bg-emerald-100 text-emerald-900 border-emerald-300 dark:bg-emerald-950/60 dark:text-emerald-200 dark:border-emerald-700',
  },
  P2: {
    label: 'P2',
    cls: 'bg-sky-100 text-sky-900 border-sky-300 dark:bg-sky-950/60 dark:text-sky-200 dark:border-sky-700',
  },
  P3: {
    label: 'P3',
    cls: 'bg-slate-100 text-slate-700 border-slate-300 dark:bg-slate-800 dark:text-slate-300 dark:border-slate-600',
  },
}

const MARKET_LABEL: Record<string, string> = {
  US: '美股',
  HK: '港股',
  CN: 'A股',
  OTHER: '非三市场',
}

const FIVE_Q_LABELS: [string, string][] = [
  ['q1', '① 挣不挣钱 / 回报率'],
  ['q2', '② 稳定性 / 竞争格局'],
  ['q3', '③ 赚的是不是真钱'],
  ['q4', '④ 每年维持投入'],
  ['q5', '⑤ 对股东好不好'],
]

export function VicWorkbenchView({
  prefs,
  initialIdeaId = null,
  onClearInitialIdeaId,
  onBack,
  onConvertToResearch,
  onOpenAi,
  onDataChanged,
}: VicWorkbenchViewProps) {
  const [tab, setTab] = useState<VicTab>('actionable')
  const [market, setMarket] = useState('')
  const [verdict, setVerdict] = useState('')
  const [searchInput, setSearchInput] = useState('')
  const [searchQuery, setSearchQuery] = useState('')

  const [items, setItems] = useState<VicCatalogItem[]>([])
  const [counts, setCounts] = useState<VicCatalogCounts | null>(null)
  const [batches, setBatches] = useState<
    { run_id: string; run_date: string; verdict_counts: Record<string, number>; digest_available: boolean }[]
  >([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const [selectedIds, setSelectedIds] = useState<string[]>([])
  const [screenJob, setScreenJob] = useState<VicScreenJob | null>(null)
  const [startingScreen, setStartingScreen] = useState(false)
  const [busyId, setBusyId] = useState<string | null>(null)

  const [detail, setDetail] = useState<VicItemDetail | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [detailError, setDetailError] = useState<string | null>(null)
  const [detailMode, setDetailMode] = useState<'summary' | 'original' | 'deep'>('summary')

  const [digestOpen, setDigestOpen] = useState(false)
  const [digestLoading, setDigestLoading] = useState(false)
  const [digestData, setDigestData] = useState<VicDigestDetail | null>(null)
  const [digestRunId, setDigestRunId] = useState('')

  const pollTimerRef = useRef<number | null>(null)

  useEffect(() => {
    const t = window.setTimeout(() => setSearchQuery(searchInput.trim()), 200)
    return () => window.clearTimeout(t)
  }, [searchInput])

  const loadList = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const res = await api.listVicItems({
        tab,
        market: market || undefined,
        verdict: verdict || undefined,
        q: searchQuery || undefined,
      })
      setItems(res.items || [])
      setCounts(res.counts || null)
      setBatches(res.batches || [])
      if (res.active_job) {
        setScreenJob(res.active_job)
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : '加载 VIC 候选清单失败')
    } finally {
      setLoading(false)
    }
  }, [tab, market, verdict, searchQuery])

  useEffect(() => {
    void loadList()
  }, [loadList])

  const openDetail = useCallback(async (ideaId: string) => {
    setDetailLoading(true)
    setDetailError(null)
    setDetailMode('summary')
    try {
      const res = await api.getVicItemDetail(ideaId)
      setDetail(res)
    } catch (err) {
      setDetailError(err instanceof Error ? err.message : '加载原文详情失败')
      setDetail(null)
    } finally {
      setDetailLoading(false)
    }
  }, [])

  useEffect(() => {
    if (!initialIdeaId) return
    void openDetail(initialIdeaId)
    onClearInitialIdeaId?.()
  }, [initialIdeaId, openDetail, onClearInitialIdeaId])

  // Poll active screening job every 2s and refresh list incrementally as each item finishes
  useEffect(() => {
    if (pollTimerRef.current !== null) {
      window.clearTimeout(pollTimerRef.current)
      pollTimerRef.current = null
    }
    if (!screenJob || screenJob.status !== 'running') return

    const prevCompleted = screenJob.completed
    pollTimerRef.current = window.setTimeout(() => {
      void api
        .getVicScreenJob(screenJob.job_id)
        .then((res) => {
          setScreenJob(res.job)
          if (res.job.completed > prevCompleted || res.job.status !== 'running') {
            void loadList()
            onDataChanged?.()
            if (detail && res.job.results.some((r) => r.idea_id === detail.item.id)) {
              void openDetail(detail.item.id)
            }
          }
        })
        .catch(() => {})
    }, 2000)

    return () => {
      if (pollTimerRef.current !== null) {
        window.clearTimeout(pollTimerRef.current)
        pollTimerRef.current = null
      }
    }
  }, [screenJob, loadList, onDataChanged, detail, openDetail])

  const handleStartScreen = async (opts?: { ideaIds?: string[]; allPending?: boolean }) => {
    if (startingScreen || screenJob?.status === 'running') return
    setStartingScreen(true)
    setError(null)
    try {
      const payload =
        opts?.ideaIds && opts.ideaIds.length > 0
          ? { idea_ids: opts.ideaIds }
          : opts?.allPending
            ? { all_pending: true }
            : { limit: 3 }
      const res = await api.startVicScreen(payload)
      setScreenJob(res.job)
      if (opts?.ideaIds && opts.ideaIds.length > 0) {
        setSelectedIds([])
      }
      if (res.job.status !== 'running') {
        void loadList()
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : '启动 AI 快筛失败')
    } finally {
      setStartingScreen(false)
    }
  }

  const handlePriorityChange = async (ideaId: string, val: '' | VicPriority) => {
    setBusyId(ideaId)
    try {
      const res = await api.updateVicItemState(ideaId, { user_priority: val })
      setCounts(res.counts)
      if (detail?.item.id === ideaId) {
        setDetail((prev) => (prev ? { ...prev, item: res.item } : null))
      }
      await loadList()
      onDataChanged?.()
    } catch (err) {
      setError(err instanceof Error ? err.message : '更新优先级失败')
    } finally {
      setBusyId(null)
    }
  }

  const handleToggleIgnore = async (item: VicCatalogItem) => {
    setBusyId(item.id)
    try {
      const res = await api.updateVicItemState(item.id, { ignored: !item.ignored })
      setCounts(res.counts)
      if (detail?.item.id === item.id) {
        setDetail((prev) => (prev ? { ...prev, item: res.item } : null))
      }
      await loadList()
      onDataChanged?.()
    } catch (err) {
      setError(err instanceof Error ? err.message : '更新忽略状态失败')
    } finally {
      setBusyId(null)
    }
  }

  const toggleSelect = (ideaId: string) => {
    setSelectedIds((prev) =>
      prev.includes(ideaId) ? prev.filter((x) => x !== ideaId) : prev.length >= 10 ? prev : [...prev, ideaId]
    )
  }

  const openHistoryDigest = async (runId: string) => {
    setDigestOpen(true)
    setDigestRunId(runId)
    setDigestLoading(true)
    try {
      const res = await api.getVicDigest(runId)
      setDigestData(res)
    } catch {
      setDigestData(null)
    } finally {
      setDigestLoading(false)
    }
  }

  const isScreening = startingScreen || screenJob?.status === 'running'
  const tabDefs: { key: VicTab; label: string; count?: number }[] = [
    { key: 'actionable', label: '可挖优先', count: counts?.actionable },
    { key: 'yes', label: '快筛 Yes', count: counts?.yes_3market },
    { key: 'filtered', label: '已过滤 · 非三市场', count: counts?.filtered },
    { key: 'short_vault', label: '做空 / 已入库', count: counts?.short_vault },
    { key: 'ignored', label: '已忽略', count: counts?.ignored },
    { key: 'all', label: '全部', count: counts?.total },
  ]

  return (
    <div className="flex h-full min-h-0 flex-col" style={{ backgroundColor: 'var(--wd-bg)', color: 'var(--wd-ink)' }}>
      {/* Clean top toolbar */}
      <header
        className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b px-4 py-2.5 sm:px-6"
        style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
      >
        <div className="flex min-w-0 items-center gap-2.5">
          <button
            type="button"
            onClick={onBack}
            className="inline-flex shrink-0 items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-semibold hover:bg-black/5"
            style={{ borderColor: 'var(--wd-border)' }}
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            返回案头
          </button>
          <div className="min-w-0">
            <h1 className="truncate text-sm font-bold">VIC 挖宝候选清单</h1>
            {counts && (
              <div className="truncate text-[11px] opacity-60">
                共 {counts.total} 篇 · 三市场可挖 {counts.actionable}（待筛 {counts.pending_actionable} · Yes{' '}
                {counts.yes_3market}）· 已过滤 {counts.filtered}
              </div>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            disabled={
              isScreening ||
              (selectedIds.length === 0 && (counts?.pending_actionable || 0) === 0)
            }
            onClick={() =>
              void handleStartScreen(
                selectedIds.length > 0 ? { ideaIds: selectedIds } : { allPending: true }
              )
            }
            className="inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-semibold transition-colors disabled:opacity-60"
            style={{
              borderColor: 'var(--wd-accent)',
              backgroundColor: 'var(--wd-accent-soft)',
              color: 'var(--wd-accent)',
            }}
          >
            {isScreening ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Wand2 className="h-3.5 w-3.5" />}
            {screenJob?.status === 'running'
              ? `AI 快筛中 ${screenJob.completed + screenJob.failed}/${screenJob.total}${
                  screenJob.current_ticker ? ` · ${screenJob.current_ticker}` : ''
                }`
              : selectedIds.length > 0
                ? `AI 快筛选中 (${selectedIds.length})`
                : (counts?.pending_actionable || 0) > 0
                  ? `AI 补齐全部待筛 (${counts?.pending_actionable})`
                  : '全部已快筛'}
          </button>
          {batches.length > 0 && (
            <button
              type="button"
              onClick={() => void openHistoryDigest(batches[0].run_id)}
              className="inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs font-medium opacity-75 hover:opacity-100"
              style={{ borderColor: 'var(--wd-border)' }}
            >
              <BookOpenText className="h-3.5 w-3.5" />
              历史日报
            </button>
          )}
          <button
            type="button"
            onClick={() =>
              onOpenAi('结合巴菲特 Wiki 的护城河标准，帮我比较 VIC 挖宝清单里当前最值得深挖的三市场标的。')
            }
            className="inline-flex items-center gap-1 rounded-full px-3 py-1 text-xs font-semibold text-white transition-opacity hover:opacity-90"
            style={{ backgroundColor: 'var(--wd-accent)' }}
          >
            <Sparkles className="h-3.5 w-3.5" />
            问 AI
          </button>
        </div>
      </header>

      {/* Main content */}
      <div className="flex-1 overflow-y-auto px-4 py-4 pb-24 sm:px-6">
        <div className="mx-auto max-w-5xl space-y-3.5">
          {/* Job feedback banner */}
          {screenJob && screenJob.status !== 'running' && screenJob.message && (
            <div
              className={`flex items-center justify-between gap-2 rounded-xl border px-3.5 py-2 text-xs ${
                screenJob.status === 'error'
                  ? 'border-rose-300 bg-rose-50 text-rose-800 dark:border-rose-800 dark:bg-rose-950/50 dark:text-rose-200'
                  : 'border-emerald-300 bg-emerald-50 text-emerald-900 dark:border-emerald-800 dark:bg-emerald-950/50 dark:text-emerald-200'
              }`}
            >
              <span>
                <strong>AI 快筛结果：</strong>
                {screenJob.message}
                {screenJob.results.length > 0 &&
                  `（${screenJob.results.map((r) => `${r.ticker}: ${r.verdict}`).join(' · ')}）`}
                {screenJob.errors.length > 0 && ` · 失败原因：${screenJob.errors[0].error}`}
              </span>
              <button
                type="button"
                onClick={() => setScreenJob(null)}
                className="rounded p-0.5 opacity-70 hover:opacity-100"
                aria-label="关闭通知"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          )}

          {error && (
            <div className="rounded-xl border border-rose-300 bg-rose-50 px-3.5 py-2 text-xs text-rose-800">
              {error}
            </div>
          )}

          {/* Tabs */}
          <div className="wd-no-scrollbar flex items-center gap-1.5 overflow-x-auto pb-1">
            {tabDefs.map((t) => {
              const active = tab === t.key
              return (
                <button
                  key={t.key}
                  type="button"
                  onClick={() => {
                    setTab(t.key)
                    setSelectedIds([])
                  }}
                  className={`inline-flex shrink-0 items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-semibold transition-colors whitespace-nowrap ${
                    active ? 'text-white' : 'opacity-70 hover:opacity-100'
                  }`}
                  style={
                    active
                      ? { backgroundColor: 'var(--wd-accent)', borderColor: 'var(--wd-accent)' }
                      : { backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }
                  }
                >
                  <span>{t.label}</span>
                  {typeof t.count === 'number' && (
                    <span
                      className={`rounded-full px-1.5 py-0 text-[10px] tabular-nums ${
                        active ? 'bg-white/25 text-white' : 'bg-black/5 opacity-75'
                      }`}
                    >
                      {t.count}
                    </span>
                  )}
                </button>
              )
            })}
          </div>

          {/* Search & Filters */}
          <div className="flex flex-wrap items-center gap-2">
            <div
              className="flex min-w-[200px] flex-1 items-center gap-2 rounded-xl border px-3 py-1.5 text-xs"
              style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
            >
              <Search className="h-3.5 w-3.5 shrink-0 opacity-50" />
              <input
                type="search"
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                placeholder="搜代码 / 公司名 / 作者 / 简介..."
                className="w-full bg-transparent outline-none"
              />
            </div>
            <select
              value={market}
              onChange={(e) => setMarket(e.target.value)}
              className="rounded-xl border px-2.5 py-1.5 text-xs outline-none"
              style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
            >
              <option value="">全部市场</option>
              <option value="US">美股</option>
              <option value="HK">港股</option>
              <option value="CN">A股</option>
              <option value="OTHER">非三市场</option>
            </select>
            <select
              value={verdict}
              onChange={(e) => setVerdict(e.target.value)}
              className="rounded-xl border px-2.5 py-1.5 text-xs outline-none"
              style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
            >
              <option value="">全部判档</option>
              <option value="pending">待筛</option>
              <option value="Yes">Yes</option>
              <option value="No">No</option>
              <option value="Too Hard">Too Hard</option>
            </select>
          </div>

          {/* List */}
          {loading ? (
            <div className="flex items-center justify-center gap-2 py-16 text-xs opacity-60">
              <Loader2 className="h-4 w-4 animate-spin" />
              正在聚合 VIC 原文库与筛选规则...
            </div>
          ) : items.length === 0 ? (
            <div
              className="rounded-2xl border px-4 py-12 text-center text-xs opacity-60"
              style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
            >
              当前筛选条件下没有标的
            </div>
          ) : (
            <div className="space-y-2">
              {items.map((item) => {
                const prio = PRIORITY_BADGE[item.effective_priority] || PRIORITY_BADGE.P2
                const checked = selectedIds.includes(item.id)
                const isBusy = busyId === item.id
                const isRunningThis = screenJob?.status === 'running' && screenJob.current_id === item.id

                return (
                  <div
                    key={item.id}
                    className="rounded-2xl border p-3.5 transition-colors hover:border-[var(--wd-accent)]/60"
                    style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                  >
                    <div className="flex flex-col gap-2.5 sm:flex-row sm:items-start sm:justify-between">
                      {/* Left main info */}
                      <div className="flex min-w-0 flex-1 items-start gap-2.5">
                        {item.workup_eligible && !item.ignored && (
                          <input
                            type="checkbox"
                            checked={checked}
                            disabled={isScreening}
                            onChange={() => toggleSelect(item.id)}
                            aria-label={`选择 ${item.ticker}`}
                            className="mt-1 h-3.5 w-3.5 shrink-0 accent-[var(--wd-accent)]"
                          />
                        )}
                        <div className="min-w-0 flex-1 space-y-1">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span
                              className={`inline-flex items-center rounded-md border px-1.5 py-0 text-[10px] font-bold ${prio.cls}`}
                              title={
                                item.priority_source === 'user'
                                  ? '手动设置优先级'
                                  : item.priority_source === 'ai'
                                    ? 'AI 快筛建议优先级'
                                    : '规则自动初排'
                              }
                            >
                              {prio.label}
                              {item.priority_source === 'user' ? '·手' : item.priority_source === 'ai' ? '·AI' : ''}
                            </span>
                            <button
                              type="button"
                              onClick={() => void openDetail(item.id)}
                              className="text-left text-sm font-bold hover:underline"
                            >
                              ${item.ticker}{' '}
                              <span className="font-semibold">
                                {item.company_cn && item.company_cn !== item.ticker
                                  ? item.company_cn
                                  : item.name}
                              </span>
                            </button>
                            <span
                              className={`rounded-full px-1.5 py-0 text-[10px] font-semibold ${
                                item.workup_eligible
                                  ? 'bg-black/5 opacity-75'
                                  : 'bg-rose-50 text-rose-700 dark:bg-rose-950/50 dark:text-rose-200'
                              }`}
                            >
                              {MARKET_LABEL[item.market] || item.market}
                            </span>
                            {item.verdict ? (
                              <span
                                className={`rounded-full px-1.5 py-0 text-[10px] font-bold ${
                                  item.verdict === 'Yes'
                                    ? 'bg-emerald-100 text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200'
                                    : item.verdict === 'No'
                                      ? 'bg-rose-100 text-rose-800 dark:bg-rose-950/60 dark:text-rose-200'
                                      : 'bg-amber-100 text-amber-800 dark:bg-amber-950/60 dark:text-amber-200'
                                }`}
                              >
                                {item.verdict}
                              </span>
                            ) : (
                              <span className="rounded-full bg-black/5 px-1.5 py-0 text-[10px] opacity-55">
                                待筛
                              </span>
                            )}
                            {item.side === 'short' && (
                              <span className="rounded-full bg-rose-100 px-1.5 py-0 text-[10px] font-bold text-rose-800">
                                做空
                              </span>
                            )}
                            {item.in_vault && (
                              <span className="rounded-full bg-indigo-100 px-1.5 py-0 text-[10px] font-bold text-indigo-800">
                                已入库
                              </span>
                            )}
                            {item.deep_file && (
                              <span className="rounded-full bg-blue-100 px-1.5 py-0 text-[10px] font-bold text-blue-800">
                                已深挖
                              </span>
                            )}
                            {isRunningThis && (
                              <span className="inline-flex items-center gap-1 rounded-full bg-amber-100 px-1.5 py-0 text-[10px] font-semibold text-amber-800">
                                <Loader2 className="h-2.5 w-2.5 animate-spin" />
                                快筛中
                              </span>
                            )}
                          </div>

                          {(item.one_liner || item.excerpt) && (
                            <p className="line-clamp-2 text-xs leading-relaxed opacity-85">
                              {item.one_liner || item.excerpt}
                            </p>
                          )}
                          {item.reason && (
                            <p className="line-clamp-2 text-[11px] leading-relaxed opacity-65">
                              判据：{item.reason}
                            </p>
                          )}
                          {!item.workup_eligible && item.ineligible_reason && (
                            <p className="text-[11px] text-rose-700 dark:text-rose-300">
                              过滤原因：{item.ineligible_reason}
                            </p>
                          )}
                          <div className="flex flex-wrap items-center gap-2 text-[11px] opacity-55">
                            <span>idea {item.idea_date || '—'}</span>
                            <span>·</span>
                            <span>作者 {item.author || '未知'}</span>
                            {item.chars > 0 && (
                              <>
                                <span>·</span>
                                <span>{(item.chars / 1000).toFixed(1)}k 字符</span>
                              </>
                            )}
                            {item.ai_screened_at && (
                              <>
                                <span>·</span>
                                <span>AI 筛于 {item.ai_screened_at.slice(0, 10)}</span>
                              </>
                            )}
                          </div>
                        </div>
                      </div>

                      {/* Right actions */}
                      <div className="flex shrink-0 flex-wrap items-center gap-1.5 sm:justify-end">
                        <button
                          type="button"
                          onClick={() => void openDetail(item.id)}
                          className="inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium hover:bg-black/5"
                          style={{ borderColor: 'var(--wd-border)' }}
                        >
                          <FileText className="h-3 w-3" />
                          详情
                        </button>
                        {item.workup_eligible && (
                          <button
                            type="button"
                            disabled={isScreening}
                            onClick={() => void handleStartScreen({ ideaIds: [item.id] })}
                            className="inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium hover:bg-black/5 disabled:opacity-50"
                            style={{ borderColor: 'var(--wd-border)' }}
                            title="调用大模型执行芒格门 + 五问快筛"
                          >
                            <Wand2 className="h-3 w-3" />
                            {item.verdict ? '重筛' : 'AI 快筛'}
                          </button>
                        )}
                        {item.workup_eligible && (
                          <button
                            type="button"
                            onClick={() => onConvertToResearch(item)}
                            className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-[11px] font-semibold text-white"
                            style={{ backgroundColor: 'var(--wd-accent)' }}
                          >
                            <Rocket className="h-3 w-3" />
                            转入投研
                          </button>
                        )}
                        <select
                          aria-label={`调整 ${item.ticker} 优先级`}
                          disabled={isBusy}
                          value={item.user_priority}
                          onChange={(e) => void handlePriorityChange(item.id, e.target.value as '' | VicPriority)}
                          className="rounded-lg border px-1.5 py-1 text-[11px] outline-none disabled:opacity-50"
                          style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
                        >
                          <option value="">自动排</option>
                          <option value="pinned">置顶</option>
                          <option value="P1">P1</option>
                          <option value="P2">P2</option>
                          <option value="P3">P3</option>
                        </select>
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => void handleToggleIgnore(item)}
                          className="inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] opacity-70 hover:bg-black/5 hover:opacity-100 disabled:opacity-40"
                          style={{ borderColor: 'var(--wd-border)' }}
                          title={item.ignored ? '恢复到原分类' : '忽略 / 暂缓'}
                        >
                          {item.ignored ? <RotateCcw className="h-3 w-3" /> : <EyeOff className="h-3 w-3" />}
                          {item.ignored ? '恢复' : '忽略'}
                        </button>
                      </div>
                    </div>
                  </div>
                )
              })}
            </div>
          )}
        </div>
      </div>

      {/* Item Detail Drawer / Modal */}
      {(detail || detailLoading || detailError) && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-2 sm:p-6"
          onClick={() => {
            setDetail(null)
            setDetailError(null)
          }}
        >
          <div
            className="flex max-h-[90vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl border shadow-2xl"
            style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
            onClick={(e) => e.stopPropagation()}
          >
            <div
              className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b px-4 py-3"
              style={{ borderColor: 'var(--wd-border)' }}
            >
              <div className="min-w-0">
                <div className="truncate text-sm font-bold">
                  {detail
                    ? `$${detail.item.ticker} ${detail.item.company_cn || detail.item.name}`
                    : '加载中…'}
                </div>
                {detail && (
                  <div className="text-[11px] opacity-60">
                    {MARKET_LABEL[detail.item.market] || detail.item.market}
                    {detail.item.exchange ? ` · ${detail.item.exchange}` : ''} · idea{' '}
                    {detail.item.idea_date || '—'} · 作者 {detail.item.author || '未知'}
                  </div>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-1.5">
                {detail && (
                  <>
                    <button
                      type="button"
                      onClick={() =>
                        onOpenAi(
                          `请结合巴菲特 Wiki 的标准，帮我深度评估 VIC 线索 $${detail.item.ticker}（${detail.item.company_cn}）：${
                            detail.item.one_liner || detail.item.excerpt
                          }`
                        )
                      }
                      className="inline-flex items-center gap-1 rounded-full px-3 py-1 text-xs font-semibold text-white"
                      style={{ backgroundColor: 'var(--wd-accent)' }}
                    >
                      <Sparkles className="h-3.5 w-3.5" />
                      问 AI 聊这篇
                    </button>
                    {detail.item.workup_eligible && (
                      <>
                        <button
                          type="button"
                          disabled={isScreening}
                          onClick={() => void handleStartScreen({ ideaIds: [detail.item.id] })}
                          className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium hover:bg-black/5 disabled:opacity-50"
                          style={{ borderColor: 'var(--wd-border)' }}
                        >
                          <Wand2 className="h-3.5 w-3.5" />
                          {detail.item.verdict ? 'AI 重筛' : 'AI 快筛'}
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            const it = detail.item
                            setDetail(null)
                            onConvertToResearch(it)
                          }}
                          className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-2.5 py-1 text-xs font-semibold text-white hover:bg-emerald-700"
                        >
                          <Rocket className="h-3.5 w-3.5" />
                          转入投研
                        </button>
                      </>
                    )}
                    {detail.item.link && (
                      <a
                        href={detail.item.link}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-xs hover:bg-black/5"
                        style={{ borderColor: 'var(--wd-border)' }}
                      >
                        <ExternalLink className="h-3.5 w-3.5" />
                        原文
                      </a>
                    )}
                  </>
                )}
                <button
                  type="button"
                  onClick={() => {
                    setDetail(null)
                    setDetailError(null)
                  }}
                  className="rounded-lg p-1 opacity-65 hover:bg-black/5 hover:opacity-100"
                  aria-label="关闭详情"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
            </div>

            {detail && (
              <div
                className="flex shrink-0 items-center gap-1 border-b px-4 py-1.5 text-xs"
                style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
              >
                <button
                  type="button"
                  onClick={() => setDetailMode('summary')}
                  className={`rounded-lg px-2.5 py-1 font-semibold ${
                    detailMode === 'summary' ? 'bg-white shadow-sm dark:bg-black/30' : 'opacity-60 hover:opacity-100'
                  }`}
                >
                  快筛摘要与五问
                </button>
                <button
                  type="button"
                  onClick={() => setDetailMode('original')}
                  className={`rounded-lg px-2.5 py-1 font-semibold ${
                    detailMode === 'original' ? 'bg-white shadow-sm dark:bg-black/30' : 'opacity-60 hover:opacity-100'
                  }`}
                >
                  VIC 原文
                </button>
                {detail.deep_markdown && (
                  <button
                    type="button"
                    onClick={() => setDetailMode('deep')}
                    className={`rounded-lg px-2.5 py-1 font-semibold ${
                      detailMode === 'deep' ? 'bg-white shadow-sm dark:bg-black/30' : 'opacity-60 hover:opacity-100'
                    }`}
                  >
                    深挖初判报告
                  </button>
                )}
              </div>
            )}

            <div className="flex-1 overflow-y-auto p-4 sm:p-6">
              {detailLoading ? (
                <div className="flex items-center justify-center gap-2 py-16 text-xs opacity-60">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  正在加载原文与五问摘要...
                </div>
              ) : detailError ? (
                <div className="rounded-xl border border-rose-300 bg-rose-50 px-4 py-3 text-xs text-rose-800">
                  {detailError}
                </div>
              ) : detail && detailMode === 'summary' ? (
                <div className="space-y-4 text-xs leading-relaxed">
                  {detail.item.one_liner ? (
                    <div>
                      <div className="mb-1 font-bold opacity-70">一句话生意模式</div>
                      <p>{detail.item.one_liner}</p>
                    </div>
                  ) : detail.item.excerpt ? (
                    <div>
                      <div className="mb-1 font-bold opacity-70">作者摘要</div>
                      <p className="opacity-85">{detail.item.excerpt}</p>
                    </div>
                  ) : null}
                  {detail.item.why_author && (
                    <div>
                      <div className="mb-1 font-bold opacity-70">作者核心论点</div>
                      <p>{detail.item.why_author}</p>
                    </div>
                  )}
                  {detail.item.reason && (
                    <div
                      className="rounded-xl border p-3"
                      style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
                    >
                      <div className="mb-1 font-bold">
                        判档理由（{detail.item.verdict || '待筛'}）
                      </div>
                      <p>{detail.item.reason}</p>
                    </div>
                  )}
                  {!detail.item.workup_eligible && detail.item.ineligible_reason && (
                    <div className="rounded-xl border border-rose-300 bg-rose-50 p-3 text-rose-800 dark:border-rose-800 dark:bg-rose-950/40 dark:text-rose-200">
                      <strong>过滤原因：</strong>
                      {detail.item.ineligible_reason}
                    </div>
                  )}
                  {Object.keys(detail.item.five_q || {}).length > 0 ? (
                    <div>
                      <div className="mb-1.5 font-bold opacity-70">投资人五问（作者口径 🟡）</div>
                      <div
                        className="divide-y overflow-hidden rounded-xl border"
                        style={{ borderColor: 'var(--wd-border)' }}
                      >
                        {FIVE_Q_LABELS.map(([key, label]) => {
                          const val = detail.item.five_q[key]
                          if (!val) return null
                          return (
                            <div key={key} className="grid gap-1 px-3 py-2 sm:grid-cols-[160px_1fr]">
                              <div className="font-semibold opacity-75">{label}</div>
                              <div>{val}</div>
                            </div>
                          )
                        })}
                      </div>
                    </div>
                  ) : !detail.item.reason ? (
                    <div className="space-y-4">
                      <div
                        className="flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3.5 py-3"
                        style={{ backgroundColor: 'var(--wd-accent-soft)', borderColor: 'var(--wd-accent)' }}
                      >
                        <div className="space-y-0.5">
                          <div className="font-bold">尚未生成 AI 推荐理由与投资人五问</div>
                          <div className="text-[11px] opacity-75">
                            以下直接展示 VIC 原文；也可点击右侧按钮立即生成结构化推荐理由。
                          </div>
                        </div>
                        {detail.item.workup_eligible && (
                          <button
                            type="button"
                            disabled={isScreening}
                            onClick={() => void handleStartScreen({ ideaIds: [detail.item.id] })}
                            className="inline-flex shrink-0 items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-60"
                            style={{ backgroundColor: 'var(--wd-accent)' }}
                          >
                            {isScreening ? (
                              <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            ) : (
                              <Wand2 className="h-3.5 w-3.5" />
                            )}
                            {isScreening ? '正在 AI 快筛…' : '立即 AI 快筛生成理由'}
                          </button>
                        )}
                      </div>
                      {detail.original_markdown && (
                        <div className="space-y-2 border-t pt-3" style={{ borderColor: 'var(--wd-border)' }}>
                          <div className="text-[11px] font-bold opacity-65">VIC 原文</div>
                          <article
                            className={`wiki-prose min-w-0 ${prefs.font_family === 'serif' ? 'font-serif' : ''}`}
                            style={{ fontSize: `${Math.min(prefs.font_size, 15)}px`, lineHeight: prefs.line_height }}
                          >
                            <ReactMarkdown remarkPlugins={[remarkGfm]} components={GFM_MARKDOWN_COMPONENTS}>
                              {detail.original_markdown}
                            </ReactMarkdown>
                          </article>
                        </div>
                      )}
                    </div>
                  ) : (
                    <div
                      className="rounded-xl border px-3.5 py-3 opacity-70"
                      style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
                    >
                      尚未生成五问快筛摘要。{detail.item.workup_eligible ? '可点击右上角「AI 快筛」即时生成。' : '可切换「VIC 原文」阅读全文。'}
                    </div>
                  )}
                  {detail.item.top_l1_to_verify && (
                    <div
                      className="rounded-xl border px-3.5 py-2.5"
                      style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
                    >
                      <strong>待核一手财报证据：</strong>
                      {detail.item.top_l1_to_verify}
                    </div>
                  )}
                </div>
              ) : detail && detailMode === 'original' ? (
                <div className="space-y-2">
                  {detail.truncated && (
                    <div className="rounded-lg border border-amber-300 bg-amber-50 px-3 py-1.5 text-[11px] text-amber-800">
                      原文较长，已截断展示前 80,000 字符。
                    </div>
                  )}
                  <article
                    className={`wiki-prose min-w-0 ${prefs.font_family === 'serif' ? 'font-serif' : ''}`}
                    style={{ fontSize: `${Math.min(prefs.font_size, 15)}px`, lineHeight: prefs.line_height }}
                  >
                    <ReactMarkdown remarkPlugins={[remarkGfm]} components={GFM_MARKDOWN_COMPONENTS}>
                      {detail.original_markdown || '暂无本地原文文件'}
                    </ReactMarkdown>
                  </article>
                </div>
              ) : detail && detailMode === 'deep' ? (
                <article
                  className={`wiki-prose min-w-0 ${prefs.font_family === 'serif' ? 'font-serif' : ''}`}
                  style={{ fontSize: `${Math.min(prefs.font_size, 16)}px`, lineHeight: prefs.line_height }}
                >
                  <ReactMarkdown remarkPlugins={[remarkGfm]} components={GFM_MARKDOWN_COMPONENTS}>
                    {detail.deep_markdown}
                  </ReactMarkdown>
                </article>
              ) : null}
            </div>
          </div>
        </div>
      )}

      {/* Historical Digest Viewer Modal */}
      {digestOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-2 sm:p-6"
          onClick={() => setDigestOpen(false)}
        >
          <div
            className="flex max-h-[88vh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl border shadow-2xl"
            style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
            onClick={(e) => e.stopPropagation()}
          >
            <div
              className="flex shrink-0 items-center justify-between gap-2 border-b px-4 py-3"
              style={{ borderColor: 'var(--wd-border)' }}
            >
              <div className="flex items-center gap-2">
                <span className="text-sm font-bold">历史 VIC 快筛日报</span>
                {batches.length > 1 && (
                  <select
                    value={digestRunId}
                    onChange={(e) => void openHistoryDigest(e.target.value)}
                    className="rounded-lg border px-2 py-0.5 text-xs outline-none"
                    style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
                  >
                    {batches.map((b) => (
                      <option key={b.run_id} value={b.run_id}>
                        {b.run_date || b.run_id}
                      </option>
                    ))}
                  </select>
                )}
              </div>
              <button
                type="button"
                onClick={() => setDigestOpen(false)}
                className="rounded-lg p-1 opacity-65 hover:bg-black/5 hover:opacity-100"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="flex-1 overflow-y-auto p-5">
              {digestLoading ? (
                <div className="flex items-center justify-center gap-2 py-12 text-xs opacity-60">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  正在加载历史日报...
                </div>
              ) : digestData?.digest_markdown ? (
                <article
                  className={`wiki-prose min-w-0 ${prefs.font_family === 'serif' ? 'font-serif' : ''}`}
                  style={{ fontSize: `${Math.min(prefs.font_size, 15)}px`, lineHeight: prefs.line_height }}
                >
                  <ReactMarkdown remarkPlugins={[remarkGfm]} components={GFM_MARKDOWN_COMPONENTS}>
                    {digestData.digest_markdown}
                  </ReactMarkdown>
                </article>
              ) : (
                <div className="py-12 text-center text-xs opacity-60">暂无该批次日报内容</div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
