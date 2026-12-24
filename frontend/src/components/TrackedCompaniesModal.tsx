import { useCallback, useEffect, useState } from 'react'
import { CalendarClock, Edit3, Loader2, Plus, Trash2, X } from 'lucide-react'
import { api } from '../api/client'
import type { TrackedCompany } from '../types'

interface TrackedCompaniesModalProps {
  open: boolean
  onClose: () => void
  onChanged: () => void
}

export function TrackedCompaniesModal({ open, onClose, onChanged }: TrackedCompaniesModalProps) {
  const [items, setItems] = useState<TrackedCompany[]>([])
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

  const loadList = useCallback(async () => {
    setLoading(true)
    try {
      const res = await api.listTrackedCompanies(true)
      setItems(res.items || [])
    } catch (err) {
      setMessage({ text: err instanceof Error ? err.message : '加载跟踪列表失败', isError: true })
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    if (!open) return
    setMessage(null)
    setEditingCode(null)
    void loadList()
  }, [open, loadList])

  if (!open) return null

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
      await loadList()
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
      await loadList()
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
      await loadList()
      onChanged()
      setMessage({ text: `已移除「${item.name || item.symbol}」` })
    } catch (err) {
      setMessage({ text: err instanceof Error ? err.message : '删除失败', isError: true })
    } finally {
      setBusyCode(null)
    }
  }

  const startEdit = (item: TrackedCompany) => {
    setEditingCode(item.canonical_code)
    setEditDate(item.next_report_date || '')
    setEditPeriod(item.next_period || '')
  }

  return (
    <div
      data-wd-modal="true"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-3 backdrop-blur-xs"
      onClick={onClose}
    >
      <div
        className="flex max-h-[88vh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl border shadow-2xl"
        style={{
          backgroundColor: 'var(--wd-surface)',
          borderColor: 'var(--wd-border)',
          color: 'var(--wd-ink)',
        }}
        onClick={(e) => e.stopPropagation()}
      >
        <div
          className="flex items-center justify-between border-b px-5 py-3.5"
          style={{ borderColor: 'var(--wd-border)' }}
        >
          <div className="flex items-center gap-2 text-sm font-bold">
            <CalendarClock className="h-4 w-4 text-amber-500" />
            <span>管理跟踪公司与财报日历</span>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭"
            className="rounded-lg p-1.5 opacity-60 hover:bg-black/5 hover:opacity-100"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 space-y-4 overflow-y-auto p-5 text-xs">
          {/* Quick-add form */}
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

          {/* Tracked list */}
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
              暂无跟踪公司。发起投研分析时会自动收录，也可以在上方手动添加。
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
                            <span className="rounded bg-black/5 px-1.5 py-0 text-[10px] opacity-70">
                              {item.market}
                            </span>
                          )}
                          <span className="rounded bg-black/5 px-1.5 py-0 text-[10px] opacity-70">
                            {item.source === 'auto_research' ? '研究自动收录' : '手动添加'}
                          </span>
                        </div>
                        <div className="text-[11px] opacity-60">
                          {item.next_report_date
                            ? `设定财报日：${item.next_report_date}${item.next_period ? ` (${item.next_period})` : ''}`
                            : '未设定日期（首页按市场自动估算）'}
                          {item.last_analyzed_period ? ` · 上次分析：${item.last_analyzed_period}` : ''}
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
                      <div
                        className="flex flex-wrap items-center gap-2 border-t pt-2"
                        style={{ borderColor: 'var(--wd-border)' }}
                      >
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
                              {
                                next_report_date: editDate.trim(),
                                next_period: editPeriod.trim(),
                              },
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
