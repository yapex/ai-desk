import { useEffect, useRef, useState } from 'react'
import {
  AlertTriangle,
  Archive,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  ExternalLink,
  FileCheck2,
  FileCode2,
  History,
  Loader2,
  RotateCcw,
  SkipForward,
  SlidersHorizontal,
  X,
} from 'lucide-react'
import { api } from '../api/client'
import type {
  InboxDoc,
  InboxIngestOverrides,
  InboxIngestPlan,
  WikiProfile,
  WritebackIntent,
  WritebackRun,
} from '../types'
import type { WritebackInboxDocInfo } from './WritebackModal'

interface InboxIngestModalProps {
  open: boolean
  doc: WritebackInboxDocInfo | null
  wikis: WikiProfile[]
  defaultWikiId: string
  onClose: () => void
  onOpenFullEditor: (doc: WritebackInboxDocInfo) => void
  onOpenHistoryReport: (runId: string) => void
  onNavigatePage: (wikiId: string, relPath: string) => void
  onWikiMutated: (wikiId: string) => Promise<void>
  onInboxIngested: (doc: InboxDoc) => Promise<void>
  onInboxReverted: () => Promise<void>
  onIngestSuccess?: (run: WritebackRun, title: string) => void
}

const OB_CATEGORIES = ['精读', '对话产出', '随机概念', '随机漫步', '播客', '未分类']

export function InboxIngestModal({
  open,
  doc,
  wikis,
  defaultWikiId,
  onClose,
  onOpenFullEditor,
  onOpenHistoryReport,
  onNavigatePage,
  onWikiMutated,
  onInboxIngested,
  onInboxReverted,
  onIngestSuccess,
}: InboxIngestModalProps) {
  const [targetWikiId, setTargetWikiId] = useState('')
  const [includeQaNotes, setIncludeQaNotes] = useState(false)
  const [showAdvanced, setShowAdvanced] = useState(false)
  const [overrides, setOverrides] = useState<InboxIngestOverrides>({})

  const [plan, setPlan] = useState<InboxIngestPlan | null>(null)
  const [selectedIds, setSelectedIds] = useState<string[]>([])
  const [loadingPlan, setLoadingPlan] = useState(false)
  const [executing, setExecuting] = useState(false)
  const [reverting, setReverting] = useState(false)
  const [confirmRevert, setConfirmRevert] = useState(false)
  const [diffExpanded, setDiffExpanded] = useState(false)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [resultRun, setResultRun] = useState<WritebackRun | null>(null)
  const planReqSeqRef = useRef(0)
  const overrideTimerRef = useRef<number | null>(null)

  const refreshPlan = async (
    docId: string,
    wikiIdArg?: string,
    qaFlag?: boolean,
    ovArg?: InboxIngestOverrides
  ) => {
    const reqSeq = ++planReqSeqRef.current
    setLoadingPlan(true)
    setErrorMsg(null)
    try {
      const hasOv = ovArg && Object.keys(ovArg).length > 0
      const p = await api.planInboxIngest(docId, {
        wiki_id: wikiIdArg || undefined,
        include_qa_notes: Boolean(qaFlag),
        overrides: hasOv ? ovArg : undefined,
      })
      if (reqSeq !== planReqSeqRef.current) return
      setPlan(p)
      const defaults = (p.items || [])
        .filter((it) => it.selectable && it.default_selected)
        .map((it) => it.id)
      setSelectedIds(defaults)
      if (!wikiIdArg && p.wiki_id) {
        setTargetWikiId(p.wiki_id)
      }
      if (p.single_defaults && (!ovArg || Object.keys(ovArg).length === 0)) {
        setOverrides({
          intent: p.single_defaults.intent,
          page_type: p.single_defaults.page_type,
          category: p.single_defaults.category,
          company: p.single_defaults.company,
          title: p.single_defaults.title,
        })
      }
    } catch (err) {
      if (reqSeq !== planReqSeqRef.current) return
      setErrorMsg(err instanceof Error ? err.message : '自动规划入库方案失败')
    } finally {
      if (reqSeq === planReqSeqRef.current) {
        setLoadingPlan(false)
      }
    }
  }

  useEffect(() => {
    if (!open || !doc) return
    if (overrideTimerRef.current !== null) {
      window.clearTimeout(overrideTimerRef.current)
      overrideTimerRef.current = null
    }
    const initialWiki = wikis.find((w) => w.id === 'yapex_ob')?.id || defaultWikiId || wikis[0]?.id || ''
    setTargetWikiId(initialWiki)
    setIncludeQaNotes(Boolean(doc.hasQANotes))
    setShowAdvanced(false)
    setOverrides({})
    setResultRun(null)
    setConfirmRevert(false)
    setDiffExpanded(false)
    setPlan(null)
    setSelectedIds([])
    void refreshPlan(doc.docId, initialWiki, Boolean(doc.hasQANotes), {})
    return () => {
      if (overrideTimerRef.current !== null) {
        window.clearTimeout(overrideTimerRef.current)
        overrideTimerRef.current = null
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, doc?.docId])

  if (!open || !doc) return null

  const handleWikiChange = (nextWikiId: string) => {
    setTargetWikiId(nextWikiId)
    void refreshPlan(doc.docId, nextWikiId, includeQaNotes, showAdvanced ? overrides : {})
  }

  const handleApplyOverrides = (patch: Partial<InboxIngestOverrides>, debounce = false) => {
    const next = { ...overrides, ...patch }
    setOverrides(next)
    if (overrideTimerRef.current !== null) {
      window.clearTimeout(overrideTimerRef.current)
      overrideTimerRef.current = null
    }
    if (debounce) {
      overrideTimerRef.current = window.setTimeout(() => {
        overrideTimerRef.current = null
        void refreshPlan(doc.docId, targetWikiId, includeQaNotes, next)
      }, 280)
    } else {
      void refreshPlan(doc.docId, targetWikiId, includeQaNotes, next)
    }
  }

  const toggleItem = (itemId: string) => {
    setSelectedIds((prev) =>
      prev.includes(itemId) ? prev.filter((id) => id !== itemId) : [...prev, itemId]
    )
  }

  const handleExecute = async () => {
    setExecuting(true)
    setErrorMsg(null)
    try {
      const hasOv = plan?.can_customize_single && showAdvanced && Object.keys(overrides).length > 0
      const isMulti = (plan?.items?.length || 0) > 1
      const res = await api.executeInboxIngest(doc.docId, {
        wiki_id: targetWikiId || plan?.wiki_id || undefined,
        include_qa_notes: includeQaNotes,
        overrides: hasOv ? overrides : undefined,
        selected_item_ids: isMulti ? selectedIds : undefined,
      })
      await onInboxIngested(res.doc)
      await onWikiMutated(res.run.wiki_id)
      if (!res.run.lint_report?.regressed && onIngestSuccess) {
        onIngestSuccess(res.run, doc.title)
        onClose()
      } else {
        setResultRun(res.run)
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '执行合规入库失败')
    } finally {
      setExecuting(false)
    }
  }

  const handleRevert = async () => {
    if (!resultRun) return
    setReverting(true)
    setErrorMsg(null)
    try {
      const updated = await api.revertWritebackRun(resultRun.id)
      setResultRun(updated)
      setConfirmRevert(false)
      await onWikiMutated(updated.wiki_id)
      await onInboxReverted()
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Git 回滚失败')
    } finally {
      setReverting(false)
    }
  }

  const modeBadge =
    plan?.strategy === 'invest_workup_bundle'
      ? plan.mode === 'update_existing'
        ? { label: '三环整包 · 更新旧版（先存档）', bg: 'rgba(217, 119, 6, 0.14)', color: '#b45309' }
        : { label: '三环整包 · 全新公司建档', bg: 'rgba(16, 185, 129, 0.14)', color: '#047857' }
      : plan?.strategy === 'html_multipage_auto'
        ? { label: '多页 HTML 智能拆解', bg: 'rgba(14, 165, 233, 0.14)', color: '#0369a1' }
        : plan?.strategy === 'declared_manifest'
          ? { label: '清单整包入库', bg: 'rgba(37, 99, 235, 0.12)', color: '#1d4ed8' }
          : { label: '单页自动入库', bg: 'rgba(100, 116, 139, 0.14)', color: '#475569' }

  const isMultiItem = (plan?.items?.length || 0) > 1
  const defaultGroup = (plan?.items || []).filter((it) => it.default_selected)
  const restGroup = (plan?.items || []).filter((it) => !it.default_selected)
  const selectedCount = isMultiItem
    ? selectedIds.length
    : (plan?.to_write?.length || 0)

  return (
    <div
      data-wd-modal="true"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-3 sm:p-5 backdrop-blur-[2px]"
      onClick={onClose}
    >
      <div
        className="flex max-h-[90vh] w-full max-w-xl flex-col overflow-hidden rounded-2xl border shadow-2xl"
        style={{
          backgroundColor: 'var(--wd-surface)',
          borderColor: 'var(--wd-border)',
          color: 'var(--wd-ink)',
        }}
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div
          className="flex items-center justify-between gap-2 border-b px-4 py-3"
          style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
        >
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-600" />
              <span className="truncate text-sm font-bold">
                {resultRun ? '入库完成 · 审计结果' : '确认入库'}
              </span>
              {plan && !resultRun && (
                <span
                  className="hidden sm:inline-flex shrink-0 rounded-full px-2 py-0.5 text-[10px] font-bold"
                  style={{ backgroundColor: modeBadge.bg, color: modeBadge.color }}
                >
                  {modeBadge.label}
                </span>
              )}
            </div>
            <div className="mt-0.5 truncate pl-6 text-[11px] opacity-60">{doc.title}</div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="shrink-0 rounded-lg p-1.5 opacity-60 hover:bg-black/5 hover:opacity-100"
            aria-label="关闭"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Error */}
        {errorMsg && (
          <div className="flex items-center justify-between gap-2 border-b border-rose-300 bg-rose-50/90 px-4 py-2 text-xs text-rose-700">
            <span>{errorMsg}</span>
            <button type="button" onClick={() => setErrorMsg(null)} className="underline">
              关闭
            </button>
          </div>
        )}

        {/* Body */}
        {!resultRun ? (
          <div className="flex-1 overflow-y-auto p-4 sm:p-5 space-y-3.5">
            {/* Compact Target Wiki Selector */}
            <div
              className="flex items-center justify-between gap-3 rounded-xl border px-3 py-2"
              style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
            >
              <span className="shrink-0 text-xs font-semibold opacity-70">入库目标</span>
              <select
                value={targetWikiId}
                onChange={(e) => handleWikiChange(e.target.value)}
                className="min-w-0 flex-1 bg-transparent text-right text-xs font-semibold outline-none"
              >
                {wikis.map((w) => (
                  <option key={w.id} value={w.id}>
                    {w.name}
                  </option>
                ))}
              </select>
            </div>

            {loadingPlan && !plan ? (
              <div className="flex items-center justify-center gap-2 py-12 text-xs opacity-65">
                <Loader2 className="h-4 w-4 animate-spin" />
                正在分析整包结构与知识库现存记录...
              </div>
            ) : plan ? (
              <>
                <div className="text-xs leading-relaxed opacity-85">
                  {plan.summary_text}
                </div>

                {isMultiItem ? (
                  <>
                    {/* Group 1: Default selected items */}
                    <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/6 px-3 py-2.5 space-y-2">
                      <div className="flex items-center justify-between gap-2 text-[11px] font-bold text-emerald-700 dark:text-emerald-300">
                        <span className="flex items-center gap-1.5">
                          <FileCheck2 className="h-3.5 w-3.5" />
                          默认选入（可取消勾选 · {defaultGroup.filter((it) => selectedIds.includes(it.id)).length}/{defaultGroup.length}）
                        </span>
                      </div>
                      <div className="space-y-1.5">
                        {defaultGroup.map((it) => {
                          const checked = selectedIds.includes(it.id)
                          return (
                            <label
                              key={it.id}
                              className={`block rounded-lg border px-2.5 py-2 transition-opacity ${
                                it.selectable ? 'cursor-pointer' : 'opacity-60'
                              } ${checked ? '' : 'opacity-65'}`}
                              style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                            >
                              <div className="flex items-start gap-2">
                                <input
                                  type="checkbox"
                                  checked={checked}
                                  disabled={!it.selectable}
                                  onChange={() => toggleItem(it.id)}
                                  className="mt-0.5 accent-emerald-600"
                                />
                                <div className="min-w-0 flex-1">
                                  <div className="flex flex-wrap items-baseline justify-between gap-2">
                                    <span className="text-xs font-semibold">{it.label}</span>
                                    <span className="text-[10px] opacity-60">{it.reason}</span>
                                  </div>
                                  {it.target_rel_path && (
                                    <div className="mt-0.5 truncate font-mono text-[10px] opacity-70">
                                      {it.target_rel_path}
                                    </div>
                                  )}
                                  {checked && it.archive_from_path && (
                                    <div className="mt-1 flex items-start gap-1 rounded bg-amber-500/10 px-1.5 py-0.5 font-mono text-[10px] text-amber-800 dark:text-amber-300 break-all">
                                      <Archive className="mt-0.5 h-3 w-3 shrink-0" />
                                      <span>
                                        将先存档旧版：{it.archive_from_path} → {it.archive_to_path}
                                      </span>
                                    </div>
                                  )}
                                </div>
                              </div>
                            </label>
                          )
                        })}
                      </div>
                    </div>

                    {/* Group 2: Remaining pages for user confirmation */}
                    {restGroup.length > 0 && (
                      <div
                        className="rounded-xl border px-3 py-2.5 space-y-2"
                        style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
                      >
                        <div className="flex items-center gap-1.5 text-[11px] font-bold opacity-70">
                          <SkipForward className="h-3.5 w-3.5" />
                          其余页面（默认未选，确认是否加入 · {restGroup.filter((it) => selectedIds.includes(it.id)).length}/{restGroup.length}）
                        </div>
                        <div className="space-y-1.5">
                          {restGroup.map((it) => {
                            const checked = selectedIds.includes(it.id)
                            return (
                              <label
                                key={it.id}
                                className={`block rounded-lg border px-2.5 py-2 transition-colors ${
                                  it.selectable ? 'cursor-pointer hover:border-emerald-500/40' : 'opacity-60'
                                }`}
                                style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                              >
                                <div className="flex items-start gap-2">
                                  <input
                                    type="checkbox"
                                    checked={checked}
                                    disabled={!it.selectable}
                                    onChange={() => toggleItem(it.id)}
                                    className="mt-0.5 accent-emerald-600"
                                  />
                                  <div className="min-w-0 flex-1">
                                    <div className="flex flex-wrap items-baseline justify-between gap-2">
                                      <span className="flex items-center gap-1.5 text-xs font-medium">
                                        {it.label}
                                        {!it.selectable && (
                                          <span className="rounded bg-black/8 px-1.5 py-0.5 text-[9px] font-semibold opacity-75">
                                            仅参考
                                          </span>
                                        )}
                                      </span>
                                      <span className="text-[10px] opacity-60">{it.reason}</span>
                                    </div>
                                    {checked && it.target_rel_path && (
                                      <div className="mt-0.5 truncate font-mono text-[10px] text-emerald-700 dark:text-emerald-300">
                                        将写入：{it.target_rel_path}
                                      </div>
                                    )}
                                  </div>
                                </div>
                              </label>
                            )
                          })}
                        </div>
                      </div>
                    )}
                  </>
                ) : (
                  <>
                    {/* Single-doc concise view */}
                    <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/6 px-3 py-2.5 space-y-2">
                      <div className="flex items-center gap-1.5 text-[11px] font-bold text-emerald-700 dark:text-emerald-300">
                        <FileCheck2 className="h-3.5 w-3.5" />
                        将写入知识库（{plan.to_write.length} 项）
                      </div>
                      <div className="space-y-1.5">
                        {plan.to_write.map((w, idx) => (
                          <div
                            key={idx}
                            className="rounded-lg border px-2.5 py-1.5"
                            style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span className="text-xs font-semibold">{w.title}</span>
                              <span className="text-[10px] opacity-60">{w.description}</span>
                            </div>
                            <div className="mt-0.5 truncate font-mono text-[10px] opacity-70">
                              {w.target_rel_path}
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                  </>
                )}

                {/* QA notes option (only if user actually asked questions on this doc) */}
                {doc.hasQANotes && (
                  <label className="flex cursor-pointer items-center gap-2 rounded-xl border px-3 py-2 text-xs"
                    style={{ borderColor: 'var(--wd-border)' }}
                  >
                    <input
                      type="checkbox"
                      checked={includeQaNotes}
                      onChange={(e) => {
                        const val = e.target.checked
                        setIncludeQaNotes(val)
                        void refreshPlan(doc.docId, targetWikiId, val, showAdvanced ? overrides : {})
                      }}
                      className="accent-emerald-600"
                    />
                    <span>一并附带本篇收件箱伴读问答纪要</span>
                  </label>
                )}

                {/* Single-doc optional collapsed drawer */}
                {plan.can_customize_single && (
                  <div className="pt-0.5">
                    <div className="flex items-center justify-between">
                      <button
                        type="button"
                        onClick={() => setShowAdvanced((v) => !v)}
                        className="flex items-center gap-1 text-[11px] font-medium opacity-60 hover:opacity-100"
                      >
                        <SlidersHorizontal className="h-3 w-3" />
                        {showAdvanced ? '▾ 收起高级调整' : '▸ 高级调整（可选微调位置/标题）'}
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          onClose()
                          onOpenFullEditor(doc)
                        }}
                        className="text-[11px] opacity-55 hover:underline hover:opacity-95"
                      >
                        打开完整 AI 编审器 ↗
                      </button>
                    </div>

                    {showAdvanced && (
                      <div
                        className="mt-2 grid gap-2.5 rounded-xl border p-3 sm:grid-cols-2"
                        style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
                      >
                        <div>
                          <label className="mb-1 block text-[10px] font-semibold opacity-65">入库标题</label>
                          <input
                            type="text"
                            value={overrides.title ?? ''}
                            onChange={(e) => handleApplyOverrides({ title: e.target.value }, true)}
                            className="w-full rounded-lg border px-2 py-1 text-xs outline-none"
                            style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                          />
                        </div>
                        <div>
                          <label className="mb-1 block text-[10px] font-semibold opacity-65">落位类型</label>
                          <select
                            value={overrides.intent || 'raw'}
                            onChange={(e) =>
                              handleApplyOverrides({ intent: e.target.value as WritebackIntent })
                            }
                            className="w-full rounded-lg border px-2 py-1 text-xs outline-none"
                            style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                          >
                            <option value="raw">收件到 raw/</option>
                            <option value="new_topic">新建专题/活页</option>
                            <option value="update_live">追加更新既有活页</option>
                          </select>
                        </div>
                        {(overrides.intent || 'raw') === 'raw' && (
                          <>
                            <div>
                              <label className="mb-1 block text-[10px] font-semibold opacity-65">raw 分类</label>
                              <select
                                value={overrides.category || '精读'}
                                onChange={(e) => handleApplyOverrides({ category: e.target.value })}
                                className="w-full rounded-lg border px-2 py-1 text-xs outline-none"
                                style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                              >
                                {OB_CATEGORIES.map((c) => (
                                  <option key={c} value={c}>
                                    {c}
                                  </option>
                                ))}
                              </select>
                            </div>
                            <div>
                              <label className="mb-1 block text-[10px] font-semibold opacity-65">
                                归属公司（填则入 raw/reports/）
                              </label>
                              <input
                                type="text"
                                value={overrides.company ?? ''}
                                placeholder="留空则入 raw/ideas/"
                                onChange={(e) =>
                                  handleApplyOverrides({
                                    company: e.target.value,
                                    page_type: e.target.value.trim() ? 'report' : 'idea',
                                  }, true)
                                }
                                className="w-full rounded-lg border px-2 py-1 text-xs outline-none"
                                style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                              />
                            </div>
                          </>
                        )}
                      </div>
                    )}
                  </div>
                )}
              </>
            ) : null}

            {/* Footer Actions */}
            <div className="flex items-center justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={onClose}
                className="rounded-lg border px-3.5 py-2 text-xs font-medium hover:bg-black/5"
                style={{ borderColor: 'var(--wd-border)' }}
              >
                取消
              </button>
              <button
                type="button"
                disabled={loadingPlan || executing || !plan || selectedCount === 0}
                onClick={() => void handleExecute()}
                className="flex items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-45"
              >
                {executing ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Check className="h-3.5 w-3.5" />
                )}
                {executing
                  ? '正在合规入库、Lint 校验与提交...'
                  : isMultiItem
                    ? `确认入库（已选 ${selectedCount} 项）`
                    : '确认入库'}
              </button>
            </div>
          </div>
        ) : (
          /* Post-execution concise verification & Git revert view */
          <div className="flex-1 overflow-y-auto p-4 sm:p-5 space-y-4">
            <div
              className="flex flex-wrap items-center justify-between gap-2 rounded-xl border p-3"
              style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
            >
              <div className="space-y-0.5">
                <div className="flex items-center gap-2 text-xs font-bold">
                  <span>
                    {resultRun.status === 'committed'
                      ? '✓ 已原子提交到 Git'
                      : resultRun.status === 'reverted'
                        ? '↺ 已通过 git revert 完整撤销'
                        : resultRun.status}
                  </span>
                  {resultRun.lint_report?.regressed ? (
                    <span className="flex items-center gap-1 rounded-full bg-rose-500/15 px-2 py-0.5 text-[10px] text-rose-700">
                      <AlertTriangle className="h-3 w-3" />
                      Lint 红线上升
                    </span>
                  ) : (
                    <span className="rounded-full bg-emerald-500/15 px-2 py-0.5 text-[10px] text-emerald-700">
                      Lint 红线零退化
                    </span>
                  )}
                </div>
                <div className="font-mono text-[11px] opacity-65">
                  commit:{' '}
                  {resultRun.commit_after ? resultRun.commit_after.slice(0, 8) : '(none)'}
                  {resultRun.revert_commit ? ` → revert ${resultRun.revert_commit.slice(0, 8)}` : ''}
                </div>
              </div>

              {resultRun.status === 'committed' && resultRun.commit_after && (
                <div className="flex items-center gap-1.5">
                  {confirmRevert ? (
                    <>
                      <button
                        type="button"
                        disabled={reverting}
                        onClick={() => void handleRevert()}
                        className="flex items-center gap-1 rounded-lg bg-rose-600 px-2.5 py-1.5 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-50"
                      >
                        {reverting ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <RotateCcw className="h-3.5 w-3.5" />
                        )}
                        确认撤销
                      </button>
                      <button
                        type="button"
                        onClick={() => setConfirmRevert(false)}
                        className="rounded-lg border px-2 py-1.5 text-xs"
                        style={{ borderColor: 'var(--wd-border)' }}
                      >
                        取消
                      </button>
                    </>
                  ) : (
                    <button
                      type="button"
                      onClick={() => setConfirmRevert(true)}
                      className="flex items-center gap-1 rounded-lg border border-rose-300 bg-rose-50/80 px-2.5 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-100"
                    >
                      <RotateCcw className="h-3.5 w-3.5" />
                      一键 Git 回滚
                    </button>
                  )}
                </div>
              )}
            </div>

            {resultRun.target_paths.length > 0 && resultRun.status !== 'reverted' && (
              <div className="space-y-1.5">
                <div className="text-xs font-bold opacity-75">本次写入 / 归档文件（点击直达）</div>
                <div className="space-y-1">
                  {resultRun.target_paths
                    .filter((p) => p.endsWith('.md') && p !== 'index.md' && p !== 'log.md' && p !== 'wiki/log.md')
                    .map((p) => (
                      <button
                        key={p}
                        type="button"
                        onClick={() => {
                          onNavigatePage(resultRun.wiki_id, p)
                          onClose()
                        }}
                        className="flex w-full items-center justify-between gap-2 rounded-lg border px-3 py-1.5 text-left font-mono text-[11px] hover:border-emerald-500/60"
                        style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
                      >
                        <span className="truncate">{p}</span>
                        <ExternalLink className="h-3 w-3 shrink-0 opacity-60" />
                      </button>
                    ))}
                </div>
              </div>
            )}

            {resultRun.diff_summary && (
              <div>
                <button
                  type="button"
                  onClick={() => setDiffExpanded((v) => !v)}
                  className="flex items-center gap-1 text-xs font-semibold opacity-75 hover:opacity-100"
                >
                  {diffExpanded ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
                  <FileCode2 className="h-3.5 w-3.5" />
                  查看 Git Diff
                </button>
                {diffExpanded && (
                  <pre
                    className="mt-2 max-h-56 overflow-auto rounded-xl border p-3 font-mono text-[10px] leading-relaxed"
                    style={{ backgroundColor: 'var(--wd-code-bg)', borderColor: 'var(--wd-border)' }}
                  >
                    {resultRun.diff_summary}
                  </pre>
                )}
              </div>
            )}

            <div className="flex items-center justify-between gap-2 pt-1">
              <button
                type="button"
                onClick={() => {
                  onClose()
                  onOpenHistoryReport(resultRun.id)
                }}
                className="flex items-center gap-1 rounded-lg border px-3 py-1.5 text-xs font-medium hover:bg-black/5"
                style={{ borderColor: 'var(--wd-border)' }}
              >
                <History className="h-3.5 w-3.5" />
                完整 Lint 明细与历史
              </button>
              <button
                type="button"
                onClick={onClose}
                className="rounded-lg bg-emerald-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700"
              >
                完成
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
