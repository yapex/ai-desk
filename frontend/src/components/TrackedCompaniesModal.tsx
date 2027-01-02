import { useCallback, useEffect, useState } from 'react'
import {
  Activity,
  CalendarClock,
  CheckCircle2,
  Edit3,
  Loader2,
  Plus,
  Trash2,
  Upload,
  X,
} from 'lucide-react'
import { api } from '../api/client'
import type {
  PriceLineEntry,
  ResearchBatchRecord,
  TrackedCompany,
  TrackingAssumption,
  TrackingItem,
} from '../types'
import {
  formatTrackingStatusBadge,
  parseQuickPriceLines,
  sortTrackingItems,
} from '../utils/portfolioTrackerUi'

interface TrackedCompaniesModalProps {
  open: boolean
  onClose: () => void
  onChanged: () => void
}

type ModalTab = 'companies' | 'items' | 'assumptions_prices'

const BADGE_CLASS: Record<'ok' | 'warn' | 'danger' | 'muted', string> = {
  ok: 'bg-emerald-100 text-emerald-900 dark:bg-emerald-950/60 dark:text-emerald-200',
  warn: 'bg-amber-100 text-amber-900 dark:bg-amber-950/60 dark:text-amber-200',
  danger: 'bg-rose-100 text-rose-900 dark:bg-rose-950/60 dark:text-rose-200',
  muted: 'bg-black/5 text-current opacity-75',
}

export function TrackedCompaniesModal({ open, onClose, onChanged }: TrackedCompaniesModalProps) {
  const [activeTab, setActiveTab] = useState<ModalTab>('companies')
  const [items, setItems] = useState<TrackedCompany[]>([])
  const [trackItems, setTrackItems] = useState<TrackingItem[]>([])
  const [assumptions, setAssumptions] = useState<TrackingAssumption[]>([])
  const [priceLines, setPriceLines] = useState<PriceLineEntry[]>([])
  const [loading, setLoading] = useState(false)
  const [message, setMessage] = useState<{ text: string; isError?: boolean } | null>(null)

  const [symbol, setSymbol] = useState('')
  const [name, setName] = useState('')
  const [tier, setTier] = useState<'持仓' | '观察'>('观察')
  const [nextReportDate, setNextReportDate] = useState('')
  const [nextPeriod, setNextPeriod] = useState('')
  const [adding, setAdding] = useState(false)

  const [editingCode, setEditingCode] = useState<string | null>(null)
  const [editDate, setEditDate] = useState('')
  const [editPeriod, setEditPeriod] = useState('')
  const [busyCode, setBusyCode] = useState<string | null>(null)
  const [headerBusy, setHeaderBusy] = useState<'import' | 'watch' | 'batch' | null>(null)
  const [activeBatch, setActiveBatch] = useState<ResearchBatchRecord | null>(null)

  // Tracking item form
  const [itemCompany, setItemCompany] = useState('')
  const [itemContent, setItemContent] = useState('')
  const [itemTrigger, setItemTrigger] = useState<'到期' | '条件' | '事件'>('到期')
  const [itemDue, setItemDue] = useState('')
  const [itemFalsifier, setItemFalsifier] = useState('')
  const [itemSource, setItemSource] = useState('')
  const [resolvingId, setResolvingId] = useState<string | null>(null)
  const [resolveNote, setResolveNote] = useState('')
  const [itemStatusFilter, setItemStatusFilter] = useState<'open' | 'all'>('open')

  // Assumption & price-line forms
  const [assumpCompany, setAssumpCompany] = useState('')
  const [assumpHypothesis, setAssumpHypothesis] = useState('')
  const [assumpVerify, setAssumpVerify] = useState('')
  const [assumpFalsifier, setAssumpFalsifier] = useState('')
  const [assumpType, setAssumpType] = useState<'比率型' | '绝对点位型' | '分位型' | '事件型'>('比率型')
  const [plCompany, setPlCompany] = useState('')
  const [plSource, setPlSource] = useState('')
  const [plRaw, setPlRaw] = useState('')

  const loadAll = useCallback(async () => {
    setLoading(true)
    try {
      const [coRes, itRes, asRes, plRes] = await Promise.all([
        api.listTrackedCompanies(true),
        api.listTrackingItems({ status: itemStatusFilter, include_frozen: true }),
        api.listTrackingAssumptions({ status: 'all' }),
        api.listPriceLines(),
      ])
      setItems(coRes.items || [])
      setTrackItems(itRes.items || [])
      setAssumptions(asRes.items || [])
      setPriceLines(plRes.items || [])
    } catch (err) {
      setMessage({ text: err instanceof Error ? err.message : '加载跟踪台账失败', isError: true })
    } finally {
      setLoading(false)
    }
  }, [itemStatusFilter])

  useEffect(() => {
    if (!open) return
    setMessage(null)
    setEditingCode(null)
    setResolvingId(null)
    void loadAll()
  }, [open, loadAll])

  if (!open) return null

  const todayIso = new Date().toISOString().slice(0, 10)
  const sortedTrackItems = sortTrackingItems(trackItems, todayIso)

  const handleAdd = async () => {
    const cleanSymbol = symbol.trim()
    if (!cleanSymbol) {
      setMessage({ text: '请输入标的代码（如 00700.HK / AAPL / 600519.SH）', isError: true })
      return
    }
    setAdding(true)
    setMessage(null)
    try {
      await api.upsertTrackedCompany({
        symbol: cleanSymbol,
        name: name.trim(),
        tier,
        tracking_enabled: true,
        next_report_date: nextReportDate.trim(),
        next_period: nextPeriod.trim(),
      })
      setSymbol('')
      setName('')
      setNextReportDate('')
      setNextPeriod('')
      await loadAll()
      onChanged()
      setMessage({ text: '已添加跟踪标的，财报日历已自动同步' })
    } catch (err) {
      setMessage({ text: err instanceof Error ? err.message : '添加失败', isError: true })
    } finally {
      setAdding(false)
    }
  }

  const handlePatch = async (
    code: string,
    patch: Parameters<typeof api.patchTrackedCompany>[1],
    okText: string
  ) => {
    setBusyCode(code)
    setMessage(null)
    try {
      await api.patchTrackedCompany(code, patch)
      await loadAll()
      onChanged()
      setMessage({ text: okText })
    } catch (err) {
      setMessage({ text: err instanceof Error ? err.message : '更新失败', isError: true })
    } finally {
      setBusyCode(null)
    }
  }

  const handleDelete = async (item: TrackedCompany) => {
    setBusyCode(item.canonical_code)
    setMessage(null)
    try {
      await api.deleteTrackedCompany(item.canonical_code)
      if (editingCode === item.canonical_code) setEditingCode(null)
      await loadAll()
      onChanged()
      setMessage({ text: `已移除「${item.name || item.symbol}」` })
    } catch (err) {
      setMessage({ text: err instanceof Error ? err.message : '删除失败', isError: true })
    } finally {
      setBusyCode(null)
    }
  }

  const handleImportLegacy = async () => {
    setHeaderBusy('import')
    setMessage(null)
    try {
      const res = await api.importTrackingJson({})
      const s = res.stats || {}
      await loadAll()
      onChanged()
      setMessage({
        text: `已无损导入：公司 ${s.companies ?? 0} / 跟踪项 ${s.items ?? 0} / 假设 ${s.assumptions ?? 0} / 价格线 ${s.price_lines ?? 0}`,
      })
    } catch (err) {
      setMessage({ text: err instanceof Error ? err.message : '导入失败（检查 AI_DESK_PORTFOLIO_TRACKING_PATH）', isError: true })
    } finally {
      setHeaderBusy(null)
    }
  }

  const handleProbePriceWatch = async () => {
    setHeaderBusy('watch')
    setMessage(null)
    try {
      const res = await api.runPriceWatch({ dry_run: true })
      const summary = res.alert_text
        ? `价格线测活（dry-run）：触发/预警 ${res.alert_count} 家`
        : `价格线测活完成：检查 ${res.checked_count} 家，失败 ${res.failed.length} 家，无新破线`
      setMessage({ text: summary, isError: res.all_failed })
    } catch (err) {
      setMessage({ text: err instanceof Error ? err.message : '测活失败', isError: true })
    } finally {
      setHeaderBusy(null)
    }
  }

  useEffect(() => {
    if (!open || !activeBatch || activeBatch.status !== 'running') return
    const timer = window.setInterval(() => {
      void api
        .getResearchBatch(activeBatch.id)
        .then((res) => setActiveBatch(res.batch))
        .catch(() => {})
    }, 3000)
    return () => window.clearInterval(timer)
  }, [open, activeBatch?.id, activeBatch?.status])

  const handleBatchHoldingsWorkup = async () => {
    if (!window.confirm('确认启动全部持仓公司三件套批量重跑？（按当前 quota_policy 与并发度排队执行，排雷未通过的标的将挂起等待人工决策）')) {
      return
    }
    setHeaderBusy('batch')
    setMessage(null)
    try {
      const res = await api.startResearchBatch({
        scope: 'holdings',
        rings: ['risk', '3r', 'teardown'],
        topology: 'risk_first_gate',
      })
      setActiveBatch(res.batch)
      setMessage({
        text: `已启动全持仓三件套批次 ${res.batch.id}（共 ${res.batch.total_count} 家，并发=${res.batch.concurrency}，引擎=${res.batch.engine}）`,
      })
    } catch (err) {
      setMessage({ text: err instanceof Error ? err.message : '启动批量重跑失败', isError: true })
    } finally {
      setHeaderBusy(null)
    }
  }

  const handleAddTrackItem = async () => {
    if (!itemCompany.trim() || !itemContent.trim()) {
      setMessage({ text: '请填写公司与跟踪内容', isError: true })
      return
    }
    setAdding(true)
    setMessage(null)
    try {
      await api.createTrackingItem({
        company: itemCompany.trim(),
        content: itemContent.trim(),
        trigger_type: itemTrigger,
        due: itemTrigger === '到期' ? itemDue.trim() : null,
        falsifier: itemTrigger === '条件' ? itemFalsifier.trim() : null,
        source: itemSource.trim() || '手动录入',
      })
      setItemContent('')
      setItemDue('')
      setItemFalsifier('')
      await loadAll()
      onChanged()
      setMessage({ text: '已新增跟踪项' })
    } catch (err) {
      setMessage({ text: err instanceof Error ? err.message : '新增跟踪项失败', isError: true })
    } finally {
      setAdding(false)
    }
  }

  const handleResolveItem = async (id: string, status: 'done' | 'expired' | 'escalated') => {
    if (!resolveNote.trim()) {
      setMessage({ text: '核销必须填写一句话证据', isError: true })
      return
    }
    setBusyCode(id)
    setMessage(null)
    try {
      await api.resolveTrackingItem(id, { status, note: resolveNote.trim() })
      setResolvingId(null)
      setResolveNote('')
      await loadAll()
      onChanged()
      setMessage({ text: `${id} 已核销（${status}）` })
    } catch (err) {
      setMessage({ text: err instanceof Error ? err.message : '核销失败', isError: true })
    } finally {
      setBusyCode(null)
    }
  }

  const handleAddAssumption = async () => {
    if (!assumpCompany.trim() || !assumpHypothesis.trim()) {
      setMessage({ text: '请填写公司与可证伪假设', isError: true })
      return
    }
    setAdding(true)
    setMessage(null)
    try {
      await api.upsertTrackingAssumption({
        company: assumpCompany.trim(),
        hypothesis: assumpHypothesis.trim(),
        verify: assumpVerify.trim(),
        falsifier: assumpFalsifier.trim(),
        type: assumpType,
        status: 'healthy',
      })
      setAssumpHypothesis('')
      setAssumpVerify('')
      setAssumpFalsifier('')
      await loadAll()
      onChanged()
      setMessage({ text: '已保存投资假设' })
    } catch (err) {
      setMessage({ text: err instanceof Error ? err.message : '保存假设失败', isError: true })
    } finally {
      setAdding(false)
    }
  }

  const handleSavePriceLines = async () => {
    const parsed = parseQuickPriceLines(plRaw)
    if (!plCompany.trim() || parsed.length === 0) {
      setMessage({ text: '请填写公司并按「动作:阈值」格式输入价格线', isError: true })
      return
    }
    setAdding(true)
    setMessage(null)
    try {
      await api.upsertPriceLines({
        company: plCompany.trim(),
        source_report: plSource.trim(),
        lines: parsed,
        preserve_existing_status: true,
      })
      setPlRaw('')
      await loadAll()
      onChanged()
      setMessage({ text: `已保存 ${parsed.length} 条价格线` })
    } catch (err) {
      setMessage({ text: err instanceof Error ? err.message : '保存价格线失败', isError: true })
    } finally {
      setAdding(false)
    }
  }

  const startEdit = (item: TrackedCompany) => {
    setEditingCode(item.canonical_code)
    setEditDate(item.next_report_date || '')
    setEditPeriod(item.next_period || '')
  }

  const tabs: Array<{ id: ModalTab; label: string; count: number }> = [
    { id: 'companies', label: '公司与日历', count: items.length },
    { id: 'items', label: '跟踪项台账', count: trackItems.filter((x) => x.status === 'open').length },
    { id: 'assumptions_prices', label: '假设与价格线', count: assumptions.length + priceLines.length },
  ]

  return (
    <div
      data-wd-modal="true"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-3 backdrop-blur-xs"
      onClick={onClose}
    >
      <div
        className="flex max-h-[88vh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl border shadow-2xl"
        style={{
          backgroundColor: 'var(--wd-surface)',
          borderColor: 'var(--wd-border)',
          color: 'var(--wd-ink)',
        }}
        onClick={(e) => e.stopPropagation()}
      >
        <div
          className="flex flex-wrap items-center justify-between gap-2 border-b px-5 py-3.5"
          style={{ borderColor: 'var(--wd-border)' }}
        >
          <div className="flex items-center gap-2 text-sm font-bold">
            <CalendarClock className="h-4 w-4 text-amber-500" />
            <span>长期跟踪台账与财报日历</span>
          </div>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              disabled={headerBusy !== null}
              onClick={() => void handleBatchHoldingsWorkup()}
              className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-[11px] font-semibold text-white disabled:opacity-50"
              style={{ backgroundColor: 'var(--wd-accent)' }}
            >
              {headerBusy === 'batch' ? <Loader2 className="h-3 w-3 animate-spin" /> : <CheckCircle2 className="h-3 w-3" />}
              一键重跑全部持仓三件套
            </button>
            <button
              type="button"
              disabled={headerBusy !== null}
              onClick={() => void handleImportLegacy()}
              className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-[11px] hover:bg-black/5 disabled:opacity-50"
              style={{ borderColor: 'var(--wd-border)' }}
            >
              {headerBusy === 'import' ? <Loader2 className="h-3 w-3 animate-spin" /> : <Upload className="h-3 w-3" />}
              导入旧 tracking.json
            </button>
            <button
              type="button"
              disabled={headerBusy !== null}
              onClick={() => void handleProbePriceWatch()}
              className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-[11px] hover:bg-black/5 disabled:opacity-50"
              style={{ borderColor: 'var(--wd-border)' }}
            >
              {headerBusy === 'watch' ? <Loader2 className="h-3 w-3 animate-spin" /> : <Activity className="h-3 w-3" />}
              测活价格线
            </button>
            <button
              type="button"
              onClick={onClose}
              aria-label="关闭"
              className="rounded-lg p-1.5 opacity-60 hover:bg-black/5 hover:opacity-100"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        <div className="flex gap-1 border-b px-5 pt-2" style={{ borderColor: 'var(--wd-border)' }}>
          {tabs.map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => setActiveTab(t.id)}
              className={`border-b-2 px-3 py-2 text-xs font-semibold transition ${
                activeTab === t.id ? 'border-amber-500 opacity-100' : 'border-transparent opacity-60 hover:opacity-90'
              }`}
            >
              {t.label}
              <span className="ml-1.5 rounded bg-black/5 px-1.5 py-0.5 font-mono text-[10px]">{t.count}</span>
            </button>
          ))}
        </div>

        <div className="flex-1 space-y-4 overflow-y-auto p-5 text-xs">
          {activeBatch && (
            <div
              className="rounded-xl border p-3 space-y-1.5"
              style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-semibold">
                  批量进度：{activeBatch.title}（{activeBatch.id}）
                </span>
                <span className="font-mono text-[11px] opacity-75">
                  状态={activeBatch.status} · 完成 {activeBatch.done_count}/{activeBatch.total_count}
                  {activeBatch.waiting_count > 0 ? ` · 待人工决策 ${activeBatch.waiting_count}` : ''}
                  {activeBatch.error_count > 0 ? ` · 失败 ${activeBatch.error_count}` : ''}
                </span>
              </div>
              <div className="h-1.5 w-full overflow-hidden rounded-full bg-black/10">
                <div
                  className="h-full rounded-full transition-all"
                  style={{
                    width: `${activeBatch.total_count > 0 ? Math.min(100, Math.round(((activeBatch.done_count + activeBatch.waiting_count + activeBatch.error_count) / activeBatch.total_count) * 100)) : 0}%`,
                    backgroundColor: 'var(--wd-accent)',
                  }}
                />
              </div>
            </div>
          )}
          {activeTab === 'companies' && (
            <>
              <div
                className="space-y-3 rounded-xl border p-3.5"
                style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
              >
                <div className="font-semibold opacity-75">新增跟踪公司（日期留空自动按市场估算）</div>
                <div className="grid gap-2.5 sm:grid-cols-3">
                  <input
                    type="text"
                    value={symbol}
                    onChange={(e) => setSymbol(e.target.value)}
                    placeholder="00700.HK / AAPL / 600519.SH"
                    className="rounded-lg border px-2.5 py-1.5 font-mono text-xs outline-none"
                    style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                  />
                  <input
                    type="text"
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    placeholder="公司名称（可选）"
                    className="rounded-lg border px-2.5 py-1.5 text-xs outline-none"
                    style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                  />
                  <select
                    value={tier}
                    onChange={(e) => setTier(e.target.value === '持仓' ? '持仓' : '观察')}
                    className="rounded-lg border px-2.5 py-1.5 text-xs outline-none"
                    style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                  >
                    <option value="观察">观察</option>
                    <option value="持仓">持仓</option>
                  </select>
                </div>
                <div className="flex flex-wrap items-center gap-2.5">
                  <input
                    type="text"
                    value={nextReportDate}
                    onChange={(e) => setNextReportDate(e.target.value)}
                    placeholder="下次财报日 YYYY-MM-DD（留空自动估算）"
                    className="min-w-[200px] flex-1 rounded-lg border px-2.5 py-1.5 font-mono text-xs outline-none"
                    style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                  />
                  <input
                    type="text"
                    value={nextPeriod}
                    onChange={(e) => setNextPeriod(e.target.value)}
                    placeholder="报告期 如 2026Q4"
                    className="w-36 rounded-lg border px-2.5 py-1.5 font-mono text-xs outline-none"
                    style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                  />
                  <button
                    type="button"
                    disabled={adding}
                    onClick={() => void handleAdd()}
                    className="inline-flex items-center gap-1 rounded-lg px-3.5 py-1.5 text-xs font-semibold text-white disabled:opacity-50"
                    style={{ backgroundColor: 'var(--wd-accent)' }}
                  >
                    {adding ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Plus className="h-3.5 w-3.5" />}
                    添加跟踪
                  </button>
                </div>
              </div>

              {loading ? (
                <div className="flex items-center justify-center gap-2 py-8 opacity-60">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  正在加载跟踪列表...
                </div>
              ) : items.length === 0 ? (
                <div
                  className="rounded-xl border px-4 py-8 text-center opacity-60"
                  style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
                >
                  暂无跟踪公司。发起投研分析时会自动收录，也可以在上方手动添加或导入旧 tracking.json。
                </div>
              ) : (
                <div className="space-y-2">
                  {items.map((item) => {
                    const isBusy = busyCode === item.canonical_code
                    const isEditing = editingCode === item.canonical_code
                    const nextTier = item.tier === '持仓' ? '观察' : '持仓'
                    return (
                      <div
                        key={item.canonical_code}
                        className="space-y-2 rounded-xl border p-3"
                        style={{
                          backgroundColor: 'var(--wd-surface-soft)',
                          borderColor: 'var(--wd-border)',
                          opacity: item.tracking_enabled ? 1 : 0.65,
                        }}
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="min-w-0 space-y-0.5">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="font-bold">{item.name || item.symbol}</span>
                              <span className="font-mono text-[11px] opacity-65">{item.symbol}</span>
                              {item.market && (
                                <span className="rounded bg-black/5 px-1.5 py-0 text-[10px] opacity-70">{item.market}</span>
                              )}
                              <span className="rounded bg-black/5 px-1.5 py-0 text-[10px] opacity-70">
                                {item.source === 'auto_research' ? '研究自动收录' : item.source === 'imported_tracking_json' ? '导入台账' : '手动添加'}
                              </span>
                            </div>
                            <div className="text-[11px] opacity-60">
                              {item.next_report_date
                                ? `设定财报日：${item.next_report_date}${item.next_period ? ` (${item.next_period})` : ''}`
                                : '未设定日期（首页按市场自动估算）'}
                              {item.last_analyzed_period ? ` · 上次分析：${item.last_analyzed_period}` : ''}
                              {item.frozen_since ? ` · 冻结自：${item.frozen_since}` : ''}
                            </div>
                          </div>

                          <div className="flex flex-wrap items-center gap-1.5">
                            <button
                              type="button"
                              disabled={isBusy}
                              onClick={() =>
                                void handlePatch(
                                  item.canonical_code,
                                  { tier: nextTier },
                                  `已切换「${item.name || item.symbol}」为${nextTier}`
                                )
                              }
                              className={`rounded-full px-2.5 py-0.5 text-[10px] font-semibold ${
                                item.tier === '持仓'
                                  ? 'bg-amber-100 text-amber-900 dark:bg-amber-950/60 dark:text-amber-200'
                                  : 'border opacity-75 hover:opacity-100'
                              }`}
                              style={item.tier === '持仓' ? undefined : { borderColor: 'var(--wd-border)' }}
                              title={`点击切换为${nextTier}`}
                            >
                              {item.tier}
                            </button>
                            <button
                              type="button"
                              disabled={isBusy}
                              onClick={() =>
                                void handlePatch(
                                  item.canonical_code,
                                  { tracking_enabled: !item.tracking_enabled },
                                  item.tracking_enabled ? '已暂停财报提醒' : '已恢复财报提醒'
                                )
                              }
                              className="rounded-lg border px-2 py-0.5 text-[10px] hover:bg-black/5 disabled:opacity-50"
                              style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                            >
                              {item.tracking_enabled ? '提醒中' : '已暂停'}
                            </button>
                            <button
                              type="button"
                              disabled={isBusy}
                              onClick={() => (isEditing ? setEditingCode(null) : startEdit(item))}
                              className="rounded-lg border p-1 opacity-70 hover:opacity-100"
                              style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                              aria-label="编辑日期"
                              title="编辑财报日期与报告期"
                            >
                              <Edit3 className="h-3.5 w-3.5" />
                            </button>
                            <button
                              type="button"
                              disabled={isBusy}
                              onClick={() => void handleDelete(item)}
                              className="rounded-lg border p-1 text-rose-500 opacity-75 hover:opacity-100 disabled:opacity-40"
                              style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                              aria-label="删除跟踪"
                              title="删除跟踪"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          </div>
                        </div>

                        {isEditing && (
                          <div className="flex flex-wrap items-center gap-2 border-t pt-2" style={{ borderColor: 'var(--wd-border)' }}>
                            <input
                              type="text"
                              value={editDate}
                              onChange={(e) => setEditDate(e.target.value)}
                              placeholder="YYYY-MM-DD（留空自动估算）"
                              className="min-w-[180px] flex-1 rounded-lg border px-2 py-1 font-mono text-[11px] outline-none"
                              style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                            />
                            <input
                              type="text"
                              value={editPeriod}
                              onChange={(e) => setEditPeriod(e.target.value)}
                              placeholder="报告期 如 2026FY"
                              className="w-32 rounded-lg border px-2 py-1 font-mono text-[11px] outline-none"
                              style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                            />
                            <button
                              type="button"
                              disabled={isBusy}
                              onClick={() => {
                                void handlePatch(
                                  item.canonical_code,
                                  { next_report_date: '', next_period: '' },
                                  '已清空日期，改回自动估算'
                                ).then(() => setEditingCode(null))
                              }}
                              className="rounded-lg border px-2.5 py-1 text-[11px] opacity-75 hover:opacity-100"
                              style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                            >
                              清空改回自动估算
                            </button>
                            <button
                              type="button"
                              disabled={isBusy}
                              onClick={() => {
                                void handlePatch(
                                  item.canonical_code,
                                  { next_report_date: editDate.trim(), next_period: editPeriod.trim() },
                                  '已保存财报日期'
                                ).then(() => setEditingCode(null))
                              }}
                              className="rounded-lg px-3 py-1 text-[11px] font-semibold text-white"
                              style={{ backgroundColor: 'var(--wd-accent)' }}
                            >
                              保存
                            </button>
                          </div>
                        )}
                      </div>
                    )
                  })}
                </div>
              )}
            </>
          )}

          {activeTab === 'items' && (
            <>
              <div
                className="space-y-2.5 rounded-xl border p-3.5"
                style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
              >
                <div className="flex items-center justify-between">
                  <span className="font-semibold opacity-75">新增跟踪项</span>
                  <select
                    value={itemStatusFilter}
                    onChange={(e) => setItemStatusFilter(e.target.value === 'all' ? 'all' : 'open')}
                    className="rounded border px-2 py-0.5 text-[11px] outline-none"
                    style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                  >
                    <option value="open">仅看 open</option>
                    <option value="all">查看全部</option>
                  </select>
                </div>
                <div className="grid gap-2 sm:grid-cols-3">
                  <input
                    type="text"
                    value={itemCompany}
                    onChange={(e) => setItemCompany(e.target.value)}
                    placeholder="公司名或代码（如 腾讯控股）"
                    className="rounded-lg border px-2.5 py-1.5 text-xs outline-none"
                    style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                  />
                  <select
                    value={itemTrigger}
                    onChange={(e) => setItemTrigger(e.target.value as '到期' | '条件' | '事件')}
                    className="rounded-lg border px-2.5 py-1.5 text-xs outline-none"
                    style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                  >
                    <option value="到期">到期</option>
                    <option value="条件">条件</option>
                    <option value="事件">事件</option>
                  </select>
                  <input
                    type="text"
                    value={itemSource}
                    onChange={(e) => setItemSource(e.target.value)}
                    placeholder="来源报告（如 2026Q3拆解）"
                    className="rounded-lg border px-2.5 py-1.5 text-xs outline-none"
                    style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                  />
                </div>
                <div className="flex flex-wrap gap-2">
                  <input
                    type="text"
                    value={itemContent}
                    onChange={(e) => setItemContent(e.target.value)}
                    placeholder="跟踪内容（一句话）"
                    className="min-w-[200px] flex-1 rounded-lg border px-2.5 py-1.5 text-xs outline-none"
                    style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                  />
                  {itemTrigger === '到期' && (
                    <input
                      type="text"
                      value={itemDue}
                      onChange={(e) => setItemDue(e.target.value)}
                      placeholder="YYYY-MM-DD"
                      className="w-32 rounded-lg border px-2.5 py-1.5 font-mono text-xs outline-none"
                      style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                    />
                  )}
                  {itemTrigger === '条件' && (
                    <input
                      type="text"
                      value={itemFalsifier}
                      onChange={(e) => setItemFalsifier(e.target.value)}
                      placeholder="失效阈值"
                      className="w-40 rounded-lg border px-2.5 py-1.5 text-xs outline-none"
                      style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                    />
                  )}
                  <button
                    type="button"
                    disabled={adding}
                    onClick={() => void handleAddTrackItem()}
                    className="rounded-lg px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-50"
                    style={{ backgroundColor: 'var(--wd-accent)' }}
                  >
                    入账
                  </button>
                </div>
              </div>

              <div className="space-y-2">
                {sortedTrackItems.length === 0 ? (
                  <div className="rounded-xl border px-4 py-8 text-center opacity-60" style={{ borderColor: 'var(--wd-border)' }}>
                    当前筛选下无跟踪项。
                  </div>
                ) : (
                  sortedTrackItems.map((it) => {
                    const badge = formatTrackingStatusBadge(it.status)
                    return (
                      <div
                        key={it.id}
                        className="space-y-1.5 rounded-xl border p-3"
                        style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="font-mono text-[11px] font-bold">{it.id}</span>
                            <span className="font-semibold">{it.company}</span>
                            <span className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${BADGE_CLASS[badge.tone]}`}>
                              {badge.label}
                            </span>
                            <span className="rounded bg-black/5 px-1.5 py-0 text-[10px] opacity-70">{it.trigger_type}</span>
                            {it.due && <span className="font-mono text-[10px] opacity-65">到期 {it.due}</span>}
                          </div>
                          {it.status === 'open' && (
                            <button
                              type="button"
                              onClick={() => setResolvingId(resolvingId === it.id ? null : it.id)}
                              className="inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[10px] hover:bg-black/5"
                              style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                            >
                              <CheckCircle2 className="h-3 w-3" />
                              核销
                            </button>
                          )}
                        </div>
                        <div className="text-xs">{it.content}</div>
                        {it.falsifier && <div className="text-[11px] opacity-70">阈值：{it.falsifier}</div>}
                        {it.resolved_note && <div className="text-[11px] text-emerald-700 dark:text-emerald-300">证据：{it.resolved_note}</div>}
                        {resolvingId === it.id && (
                          <div className="flex flex-wrap items-center gap-1.5 border-t pt-2" style={{ borderColor: 'var(--wd-border)' }}>
                            <input
                              type="text"
                              value={resolveNote}
                              onChange={(e) => setResolveNote(e.target.value)}
                              placeholder="验证✓/反转✗ + 一句话证据"
                              className="min-w-[180px] flex-1 rounded border px-2 py-1 text-[11px] outline-none"
                              style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                            />
                            <button type="button" onClick={() => void handleResolveItem(it.id, 'done')} className="rounded bg-emerald-600 px-2.5 py-1 text-[10px] font-semibold text-white">done</button>
                            <button type="button" onClick={() => void handleResolveItem(it.id, 'escalated')} className="rounded bg-rose-600 px-2.5 py-1 text-[10px] font-semibold text-white">escalated</button>
                            <button type="button" onClick={() => void handleResolveItem(it.id, 'expired')} className="rounded bg-slate-500 px-2.5 py-1 text-[10px] font-semibold text-white">expired</button>
                          </div>
                        )}
                      </div>
                    )
                  })
                )}
              </div>
            </>
          )}

          {activeTab === 'assumptions_prices' && (
            <div className="space-y-4">
              {/* Assumptions section */}
              <div className="space-y-2 rounded-xl border p-3.5" style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}>
                <div className="font-semibold opacity-80">投资假设（五态反证账本）</div>
                <div className="grid gap-2 sm:grid-cols-3">
                  <input type="text" value={assumpCompany} onChange={(e) => setAssumpCompany(e.target.value)} placeholder="公司名" className="rounded border px-2 py-1 text-xs outline-none" style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }} />
                  <select value={assumpType} onChange={(e) => setAssumpType(e.target.value as '比率型' | '绝对点位型' | '分位型' | '事件型')} className="rounded border px-2 py-1 text-xs outline-none" style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}>
                    <option value="比率型">比率型</option>
                    <option value="绝对点位型">绝对点位型</option>
                    <option value="分位型">分位型</option>
                    <option value="事件型">事件型</option>
                  </select>
                  <input type="text" value={assumpVerify} onChange={(e) => setAssumpVerify(e.target.value)} placeholder="验证数据源" className="rounded border px-2 py-1 text-xs outline-none" style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }} />
                </div>
                <div className="flex flex-wrap gap-2">
                  <input type="text" value={assumpHypothesis} onChange={(e) => setAssumpHypothesis(e.target.value)} placeholder="假设陈述（必须可证伪）" className="min-w-[180px] flex-1 rounded border px-2 py-1 text-xs outline-none" style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }} />
                  <input type="text" value={assumpFalsifier} onChange={(e) => setAssumpFalsifier(e.target.value)} placeholder="失效阈值" className="w-44 rounded border px-2 py-1 text-xs outline-none" style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }} />
                  <button type="button" disabled={adding} onClick={() => void handleAddAssumption()} className="rounded px-3 py-1 text-xs font-semibold text-white" style={{ backgroundColor: 'var(--wd-accent)' }}>添加假设</button>
                </div>
                <div className="space-y-1.5 pt-1">
                  {assumptions.map((a) => {
                    const badge = formatTrackingStatusBadge(a.status)
                    return (
                      <div key={a.id} className="flex flex-wrap items-center justify-between gap-2 rounded border px-2.5 py-1.5" style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}>
                        <div className="min-w-0 flex-1 space-y-0.5">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="font-mono text-[10px] font-bold">{a.id}</span>
                            <span className="font-semibold">{a.company}</span>
                            <span className={`rounded-full px-1.5 py-0 text-[10px] ${BADGE_CLASS[badge.tone]}`}>{badge.label}</span>
                            <span className="text-[11px]">{a.hypothesis}</span>
                          </div>
                          {a.falsifier && <div className="text-[10px] opacity-65">失效：{a.falsifier}</div>}
                        </div>
                        <select
                          value={a.status}
                          onChange={(e) =>
                            void api.patchTrackingAssumption(a.id, { status: e.target.value }).then(() => {
                              void loadAll()
                              onChanged()
                            })
                          }
                          className="rounded border px-1.5 py-0.5 text-[10px] outline-none"
                          style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                        >
                          <option value="healthy">healthy</option>
                          <option value="leading">leading</option>
                          <option value="triggered">triggered</option>
                          <option value="confirmed">confirmed</option>
                          <option value="invalid">invalid</option>
                        </select>
                      </div>
                    )
                  })}
                </div>
              </div>

              {/* Price-lines section */}
              <div className="space-y-2 rounded-xl border p-3.5" style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}>
                <div className="font-semibold opacity-80">价格线哨兵（单向升级，永不自动降级）</div>
                <div className="flex flex-wrap gap-2">
                  <input type="text" value={plCompany} onChange={(e) => setPlCompany(e.target.value)} placeholder="公司名" className="w-28 rounded border px-2 py-1 text-xs outline-none" style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }} />
                  <input type="text" value={plSource} onChange={(e) => setPlSource(e.target.value)} placeholder="来源报告" className="w-32 rounded border px-2 py-1 text-xs outline-none" style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }} />
                  <input type="text" value={plRaw} onChange={(e) => setPlRaw(e.target.value)} placeholder="击球线:375, 公平上限:415" className="min-w-[180px] flex-1 rounded border px-2 py-1 font-mono text-xs outline-none" style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }} />
                  <button type="button" disabled={adding} onClick={() => void handleSavePriceLines()} className="rounded px-3 py-1 text-xs font-semibold text-white" style={{ backgroundColor: 'var(--wd-accent)' }}>保存价格线</button>
                </div>
                <div className="space-y-1.5 pt-1">
                  {priceLines.map((pl) => (
                    <div key={pl.canonical_code} className="space-y-1 rounded border px-2.5 py-2" style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}>
                      <div className="flex items-center justify-between">
                        <div className="flex items-center gap-1.5">
                          <span className="font-bold">{pl.company}</span>
                          <span className="font-mono text-[10px] opacity-65">{pl.ticker}</span>
                          {pl.last_price !== null && <span className="font-mono text-[10px] opacity-70">上次收盘 {pl.last_price} ({pl.last_checked})</span>}
                        </div>
                        <button
                          type="button"
                          onClick={() => void api.deletePriceLines(pl.canonical_code).then(() => { void loadAll(); onChanged() })}
                          className="text-rose-500 opacity-70 hover:opacity-100"
                          title="移除价格线"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        {pl.lines.map((ln) => {
                          const b = formatTrackingStatusBadge(ln.status)
                          return (
                            <span key={ln.action} className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${BADGE_CLASS[b.tone]}`}>
                              {ln.action} {ln.threshold} · {b.label}
                            </span>
                          )
                        })}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}
        </div>

        <div
          className="flex items-center justify-between gap-2 border-t px-5 py-3 text-xs"
          style={{ borderColor: 'var(--wd-border)' }}
        >
          <div>
            {message && (
              <span className={message.isError ? 'text-rose-500' : 'text-emerald-600'}>
                {message.text}
              </span>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border px-3.5 py-1.5 text-xs"
            style={{ borderColor: 'var(--wd-border)' }}
          >
            完成
          </button>
        </div>
      </div>
    </div>
  )
}
