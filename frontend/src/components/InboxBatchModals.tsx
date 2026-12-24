import { useEffect, useRef, useState } from 'react'
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  ExternalLink,
  History,
  Loader2,
  OctagonX,
  SkipForward,
  Trash2,
  X,
  XCircle,
} from 'lucide-react'
import { api } from '../api/client'
import type { InboxDoc, InboxReviewStatus, WikiProfile } from '../types'

const STATUS_LABELS: Record<InboxReviewStatus, { label: string; bg: string; color: string }> = {
  pending: {
    label: '待审阅',
    bg: 'rgba(245, 158, 11, 0.16)',
    color: '#b45309',
  },
  ingested: {
    label: '已入库',
    bg: 'rgba(16, 185, 129, 0.16)',
    color: '#047857',
  },
  rejected: {
    label: '暂不入库',
    bg: 'rgba(100, 116, 139, 0.16)',
    color: '#475569',
  },
}

interface InboxBatchDeleteModalProps {
  open: boolean
  docs: InboxDoc[]
  submitting: boolean
  error: string | null
  onClose: () => void
  onConfirm: () => Promise<void>
}

export function InboxBatchDeleteModal({
  open,
  docs,
  submitting,
  error,
  onClose,
  onConfirm,
}: InboxBatchDeleteModalProps) {
  if (!open) return null

  const previewDocs = docs.slice(0, 8)
  const remainingCount = Math.max(0, docs.length - previewDocs.length)
  const pendingCount = docs.filter((d) => (d.review_status || 'pending') === 'pending').length
  const pinnedCount = docs.filter((d) => d.pinned).length
  const hasHighRisk = pendingCount > 0 || pinnedCount > 0

  return (
    <div
      data-wd-modal="true"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4 backdrop-blur-[2px]"
      onClick={() => {
        if (!submitting) onClose()
      }}
    >
      <div
        className="w-full max-w-lg rounded-2xl border p-5 shadow-2xl space-y-4"
        style={{
          backgroundColor: 'var(--wd-surface)',
          borderColor: 'var(--wd-border)',
          color: 'var(--wd-ink)',
        }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2">
            <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-rose-500/12 text-rose-600">
              <Trash2 className="h-4 w-4" />
            </div>
            <div>
              <h3 className="text-sm font-bold">确认批量删除 {docs.length} 篇稿件快照</h3>
              <p className="mt-0.5 text-[11px] opacity-65">
                删除快照不可恢复，已入库 Wiki 的文件不受影响
              </p>
            </div>
          </div>
          <button
            type="button"
            disabled={submitting}
            onClick={onClose}
            aria-label="关闭"
            className="rounded-lg p-1 opacity-60 hover:bg-black/5 hover:opacity-100 disabled:opacity-30"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {hasHighRisk && (
          <div className="flex items-start gap-2 rounded-xl border border-amber-400/50 bg-amber-500/10 px-3 py-2 text-xs text-amber-800 dark:text-amber-200">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
            <div>
              选中稿件包含{' '}
              {[
                pendingCount > 0 ? `${pendingCount} 篇待审阅` : '',
                pinnedCount > 0 ? `${pinnedCount} 篇置顶` : '',
              ]
                .filter(Boolean)
                .join('、')}
              ，删除前请确认不再需要保留这些快照。
            </div>
          </div>
        )}

        <div
          className="max-h-56 overflow-y-auto rounded-xl border p-2.5 space-y-1.5"
          style={{
            backgroundColor: 'var(--wd-surface-soft)',
            borderColor: 'var(--wd-border)',
          }}
        >
          {previewDocs.map((doc) => {
            const st = STATUS_LABELS[doc.review_status || 'pending'] || STATUS_LABELS.pending
            return (
              <div
                key={doc.doc_id}
                className="flex items-center justify-between gap-2 rounded-lg border px-2.5 py-1.5 text-xs"
                style={{
                  backgroundColor: 'var(--wd-surface)',
                  borderColor: 'var(--wd-border)',
                }}
              >
                <span className="min-w-0 flex-1 truncate font-medium">{doc.title}</span>
                <div className="flex shrink-0 items-center gap-1">
                  {doc.pinned && (
                    <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-amber-700">
                      置顶
                    </span>
                  )}
                  <span
                    className="rounded-full px-2 py-0.5 text-[10px] font-bold"
                    style={{ backgroundColor: st.bg, color: st.color }}
                  >
                    {st.label}
                  </span>
                </div>
              </div>
            )
          })}
          {remainingCount > 0 && (
            <div className="pt-1 text-center text-[11px] opacity-60">其余 {remainingCount} 篇</div>
          )}
        </div>

        {error && (
          <div className="rounded-lg border border-rose-300 bg-rose-50 px-3 py-2 text-xs text-rose-700">
            {error}
          </div>
        )}

        <div className="flex items-center justify-end gap-2">
          <button
            type="button"
            disabled={submitting}
            onClick={onClose}
            className="rounded-lg border px-3.5 py-1.5 text-xs font-medium hover:bg-black/5 disabled:opacity-45"
            style={{ borderColor: 'var(--wd-border)' }}
          >
            取消
          </button>
          <button
            type="button"
            disabled={submitting || docs.length === 0}
            onClick={() => void onConfirm()}
            className="flex items-center gap-1.5 rounded-lg bg-rose-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-45"
          >
            {submitting ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Trash2 className="h-3.5 w-3.5" />
            )}
            {submitting ? '正在删除...' : `确认删除 (${docs.length})`}
          </button>
        </div>
      </div>
    </div>
  )
}

export interface BatchIngestItemRow {
  doc: InboxDoc
  status: 'pending' | 'running' | 'ok' | 'error' | 'cancelled'
  error?: string
  runId?: string
  wikiId?: string
  primaryPath?: string
}

export interface BatchIngestCompleteSummary {
  succeededIds: string[]
  failedIds: string[]
  cancelledIds: string[]
  targetWikiId: string
}

interface InboxBatchIngestModalProps {
  open: boolean
  docs: InboxDoc[]
  skippedIngestedCount: number
  wikis: WikiProfile[]
  defaultWikiId: string
  onClose: () => void
  onJumpToWikiPage: (wikiId: string, relPath: string) => void
  onOpenIngestReport: (runId: string) => void
  onComplete: (summary: BatchIngestCompleteSummary) => Promise<void>
}

export function InboxBatchIngestModal({
  open,
  docs,
  skippedIngestedCount,
  wikis,
  defaultWikiId,
  onClose,
  onJumpToWikiPage,
  onOpenIngestReport,
  onComplete,
}: InboxBatchIngestModalProps) {
  const [phase, setPhase] = useState<'idle' | 'running' | 'done'>('idle')
  const [targetWikiId, setTargetWikiId] = useState('')
  const [includeQaNotes, setIncludeQaNotes] = useState(false)
  const [rows, setRows] = useState<BatchIngestItemRow[]>([])
  const [currentIdx, setCurrentIdx] = useState(0)
  const [stopRequested, setStopRequested] = useState(false)
  const cancelRef = useRef(false)
  const wasOpenRef = useRef(false)

  useEffect(() => {
    if (open && !wasOpenRef.current) {
      const initialWiki =
        wikis.find((w) => w.id === 'yapex_ob')?.id || defaultWikiId || wikis[0]?.id || ''
      setPhase('idle')
      setTargetWikiId(initialWiki)
      setIncludeQaNotes(false)
      setRows(docs.map((doc) => ({ doc, status: 'pending' })))
      setCurrentIdx(0)
      setStopRequested(false)
      cancelRef.current = false
    }
    wasOpenRef.current = open
  }, [open, docs, wikis, defaultWikiId])

  if (!open) return null

  const hasAnyQaNotes = docs.some((d) => (d.question_count || 0) > 0)

  const pickPrimaryPath = (paths: string[]): string => {
    const filtered = paths.filter(
      (rp) =>
        rp.endsWith('.md') &&
        rp !== 'index.md' &&
        rp !== 'log.md' &&
        rp !== 'wiki/log.md' &&
        !rp.includes('_archive/')
    )
    return filtered[0] || ''
  }

  const handleStart = async () => {
    if (docs.length === 0) return
    cancelRef.current = false
    setStopRequested(false)
    setPhase('running')
    setCurrentIdx(0)
    const initialRows: BatchIngestItemRow[] = docs.map((doc) => ({ doc, status: 'pending' }))
    setRows(initialRows)

    const succeededIds: string[] = []
    const failedIds: string[] = []
    const cancelledIds: string[] = []

    for (let i = 0; i < docs.length; i++) {
      if (cancelRef.current) {
        cancelledIds.push(docs[i].doc_id)
        setRows((prev) =>
          prev.map((r, idx) => (idx === i ? { ...r, status: 'cancelled' } : r))
        )
        continue
      }

      const doc = docs[i]
      setCurrentIdx(i + 1)
      setRows((prev) =>
        prev.map((r, idx) => (idx === i ? { ...r, status: 'running' } : r))
      )

      try {
        const res = await api.executeInboxIngest(doc.doc_id, {
          wiki_id: targetWikiId || undefined,
          include_qa_notes: includeQaNotes,
        })
        const run = res.run
        const targetPaths = run?.target_paths || res.doc?.ingested_paths || []
        const primaryPath = pickPrimaryPath(targetPaths)
        succeededIds.push(doc.doc_id)
        setRows((prev) =>
          prev.map((r, idx) =>
            idx === i
              ? {
                  ...r,
                  doc: res.doc || r.doc,
                  status: 'ok',
                  runId: run?.id || '',
                  wikiId: run?.wiki_id || targetWikiId,
                  primaryPath,
                }
              : r
          )
        )
      } catch (err) {
        const msg = err instanceof Error ? err.message : '入库执行失败'
        failedIds.push(doc.doc_id)
        setRows((prev) =>
          prev.map((r, idx) => (idx === i ? { ...r, status: 'error', error: msg } : r))
        )
      }
    }

    setPhase('done')
    await onComplete({
      succeededIds,
      failedIds,
      cancelledIds,
      targetWikiId,
    })
  }

  const handleRequestStop = () => {
    cancelRef.current = true
    setStopRequested(true)
  }

  const okCount = rows.filter((r) => r.status === 'ok').length
  const errCount = rows.filter((r) => r.status === 'error').length
  const cancelledCount = rows.filter((r) => r.status === 'cancelled').length
  const finishedCount = okCount + errCount + cancelledCount
  const progressPct = docs.length > 0 ? Math.round((finishedCount / docs.length) * 100) : 0
  const runningRow = rows.find((r) => r.status === 'running')

  return (
    <div
      data-wd-modal="true"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-3 sm:p-5 backdrop-blur-[2px]"
      onClick={() => {
        if (phase !== 'running') onClose()
      }}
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
          style={{
            backgroundColor: 'var(--wd-surface-soft)',
            borderColor: 'var(--wd-border)',
          }}
        >
          <div className="flex items-center gap-2 min-w-0">
            <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-600" />
            <span className="truncate text-sm font-bold">
              {phase === 'idle'
                ? `确认批量入库（${docs.length} 篇）`
                : phase === 'running'
                  ? `批量入库执行中（${finishedCount}/${docs.length}）`
                  : '批量入库结果报告'}
            </span>
          </div>
          <button
            type="button"
            disabled={phase === 'running'}
            onClick={onClose}
            aria-label="关闭"
            className="shrink-0 rounded-lg p-1.5 opacity-60 hover:bg-black/5 hover:opacity-100 disabled:opacity-30"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-4 sm:p-5 space-y-3.5">
          {phase === 'idle' && (
            <>
              <div
                className="flex items-center justify-between gap-3 rounded-xl border px-3 py-2"
                style={{
                  backgroundColor: 'var(--wd-surface-soft)',
                  borderColor: 'var(--wd-border)',
                }}
              >
                <span className="shrink-0 text-xs font-semibold opacity-70">入库目标</span>
                <select
                  value={targetWikiId}
                  onChange={(e) => setTargetWikiId(e.target.value)}
                  className="min-w-0 flex-1 bg-transparent text-right text-xs font-semibold outline-none"
                >
                  {wikis.map((w) => (
                    <option key={w.id} value={w.id}>
                      {w.name}
                    </option>
                  ))}
                </select>
              </div>

              {skippedIngestedCount > 0 && (
                <div className="flex items-center gap-2 rounded-xl border border-amber-400/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-800 dark:text-amber-200">
                  <SkipForward className="h-3.5 w-3.5 shrink-0" />
                  <span>已自动跳过 {skippedIngestedCount} 篇已入库稿件，仅处理下方待入库项。</span>
                </div>
              )}

              {hasAnyQaNotes && (
                <label
                  className="flex cursor-pointer items-center gap-2 rounded-xl border px-3 py-2 text-xs"
                  style={{ borderColor: 'var(--wd-border)' }}
                >
                  <input
                    type="checkbox"
                    checked={includeQaNotes}
                    onChange={(e) => setIncludeQaNotes(e.target.checked)}
                    className="accent-emerald-600"
                  />
                  <span>一并附带伴读问答纪要（仅对有问答记录的稿件生效）</span>
                </label>
              )}

              <div className="space-y-1.5">
                <div className="text-[11px] font-semibold opacity-65">
                  将按默认策略逐篇合规入库并独立提交 Git（{docs.length} 篇）
                </div>
                <div
                  className="max-h-60 overflow-y-auto rounded-xl border p-2.5 space-y-1.5"
                  style={{
                    backgroundColor: 'var(--wd-surface-soft)',
                    borderColor: 'var(--wd-border)',
                  }}
                >
                  {docs.map((doc) => {
                    const st =
                      STATUS_LABELS[doc.review_status || 'pending'] || STATUS_LABELS.pending
                    return (
                      <div
                        key={doc.doc_id}
                        className="flex items-center justify-between gap-2 rounded-lg border px-2.5 py-1.5 text-xs"
                        style={{
                          backgroundColor: 'var(--wd-surface)',
                          borderColor: 'var(--wd-border)',
                        }}
                      >
                        <div className="min-w-0 flex-1">
                          <div className="truncate font-medium">{doc.title}</div>
                          <div className="mt-0.5 text-[10px] opacity-55">
                            /d/{doc.doc_id} · {doc.format.toUpperCase()}
                            {doc.question_count > 0 ? ` · 已问 ${doc.question_count} 题` : ''}
                          </div>
                        </div>
                        <span
                          className="shrink-0 rounded-full px-2 py-0.5 text-[10px] font-bold"
                          style={{ backgroundColor: st.bg, color: st.color }}
                        >
                          {st.label}
                        </span>
                      </div>
                    )
                  })}
                </div>
              </div>
            </>
          )}

          {phase === 'running' && (
            <div className="space-y-2">
              <div className="flex items-center justify-between gap-2 text-xs font-medium">
                <span className="truncate">
                  {runningRow
                    ? `正在入库 ${currentIdx} / ${docs.length}：《${runningRow.doc.title}》`
                    : `已完成 ${finishedCount} / ${docs.length}`}
                </span>
                <span className="shrink-0 tabular-nums opacity-70">{progressPct}%</span>
              </div>
              <div className="h-2 w-full overflow-hidden rounded-full bg-black/10">
                <div
                  className="h-full rounded-full bg-emerald-600 transition-all duration-200"
                  style={{ width: `${progressPct}%` }}
                />
              </div>
              {stopRequested && (
                <div className="text-[11px] text-amber-700">
                  已请求停止：将在当前篇提交完成后停止后续稿件。
                </div>
              )}
            </div>
          )}

          {phase === 'done' && (
            <div
              className="flex flex-wrap items-center gap-2 rounded-xl border px-3 py-2.5 text-xs font-semibold"
              style={{
                backgroundColor: 'var(--wd-surface-soft)',
                borderColor: 'var(--wd-border)',
              }}
            >
              <span className="rounded-full bg-emerald-500/15 px-2.5 py-0.5 text-emerald-700">
                成功 {okCount}
              </span>
              <span className="rounded-full bg-rose-500/15 px-2.5 py-0.5 text-rose-700">
                失败 {errCount}
              </span>
              {cancelledCount > 0 && (
                <span className="rounded-full bg-amber-500/15 px-2.5 py-0.5 text-amber-800">
                  已中止 {cancelledCount}
                </span>
              )}
              {skippedIngestedCount > 0 && (
                <span className="rounded-full bg-slate-500/15 px-2.5 py-0.5 text-slate-700">
                  已跳过 {skippedIngestedCount}
                </span>
              )}
            </div>
          )}

          {(phase === 'running' || phase === 'done') && (
            <div className="max-h-72 overflow-y-auto space-y-1.5">
              {rows.map((row) => (
                <div
                  key={row.doc.doc_id}
                  className="rounded-xl border px-3 py-2 text-xs"
                  style={{
                    backgroundColor: 'var(--wd-surface-soft)',
                    borderColor: 'var(--wd-border)',
                  }}
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="flex min-w-0 flex-1 items-start gap-2">
                      {row.status === 'running' && (
                        <Loader2 className="mt-0.5 h-3.5 w-3.5 shrink-0 animate-spin text-emerald-600" />
                      )}
                      {row.status === 'ok' && (
                        <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-600" />
                      )}
                      {row.status === 'error' && (
                        <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-600" />
                      )}
                      {row.status === 'cancelled' && (
                        <OctagonX className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-600" />
                      )}
                      {row.status === 'pending' && (
                        <span className="mt-1.5 h-2 w-2 shrink-0 rounded-full bg-black/20" />
                      )}
                      <div className="min-w-0 flex-1">
                        <div className="truncate font-medium">{row.doc.title}</div>
                        {row.status === 'error' && row.error && (
                          <div className="mt-0.5 text-[11px] text-rose-600 break-words">
                            {row.error}
                          </div>
                        )}
                        {row.status === 'cancelled' && (
                          <div className="mt-0.5 text-[11px] opacity-60">已中止，未执行入库</div>
                        )}
                        {row.status === 'ok' && row.primaryPath && (
                          <button
                            type="button"
                            onClick={() => {
                              onJumpToWikiPage(row.wikiId || targetWikiId, row.primaryPath!)
                              onClose()
                            }}
                            className="mt-1 inline-flex max-w-full items-center gap-1 rounded border px-1.5 py-0.5 font-mono text-[10px] hover:underline"
                            style={{
                              backgroundColor: 'var(--wd-accent-soft)',
                              borderColor: 'var(--wd-border)',
                              color: 'var(--wd-accent)',
                            }}
                          >
                            <span className="truncate">{row.primaryPath}</span>
                            <ExternalLink className="h-2.5 w-2.5 shrink-0" />
                          </button>
                        )}
                      </div>
                    </div>

                    {row.status === 'ok' && row.runId && (
                      <button
                        type="button"
                        onClick={() => {
                          onClose()
                          onOpenIngestReport(row.runId!)
                        }}
                        className="flex shrink-0 items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium hover:bg-black/5"
                        style={{ borderColor: 'var(--wd-border)' }}
                      >
                        <History className="h-3 w-3" />
                        报告 / 回滚
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Footer */}
        <div
          className="flex items-center justify-end gap-2 border-t px-4 py-3"
          style={{
            backgroundColor: 'var(--wd-surface-soft)',
            borderColor: 'var(--wd-border)',
          }}
        >
          {phase === 'idle' && (
            <>
              <button
                type="button"
                onClick={onClose}
                className="rounded-lg border px-3.5 py-1.5 text-xs font-medium hover:bg-black/5"
                style={{ borderColor: 'var(--wd-border)' }}
              >
                取消
              </button>
              <button
                type="button"
                disabled={docs.length === 0 || !targetWikiId}
                onClick={() => void handleStart()}
                className="flex items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-45"
              >
                <Check className="h-3.5 w-3.5" />
                确认批量入库 ({docs.length})
              </button>
            </>
          )}
          {phase === 'running' && (
            <button
              type="button"
              disabled={stopRequested}
              onClick={handleRequestStop}
              className="flex items-center gap-1.5 rounded-lg border border-amber-400 bg-amber-500/15 px-3.5 py-1.5 text-xs font-semibold text-amber-800 hover:bg-amber-500/25 disabled:opacity-50"
            >
              <OctagonX className="h-3.5 w-3.5" />
              {stopRequested ? '正在停止...' : '停止后续'}
            </button>
          )}
          {phase === 'done' && (
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg bg-emerald-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700"
            >
              完成
            </button>
          )}
        </div>
      </div>
    </div>
  )
}
