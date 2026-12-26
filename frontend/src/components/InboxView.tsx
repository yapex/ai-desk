import { useEffect, useRef, useState } from 'react'
import {
  ArrowLeft,
  Check,
  CheckCircle2,
  ExternalLink,
  FileCode2,
  FileText,
  History,
  Link2,
  ListChecks,
  Loader2,
  PanelLeft,
  Pencil,
  Pin,
  PinOff,
  Plus,
  RotateCcw,
  Search,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  Upload,
  X,
  XCircle,
} from 'lucide-react'
import { api } from '../api/client'
import type {
  InboxBatchAction,
  InboxChannel,
  InboxChannelCounts,
  InboxDoc,
  InboxReviewStatus,
  InboxStatusCounts,
  ReaderPrefs,
  WikiProfile,
} from '../types'
import { INBOX_CHANNELS } from '../utils/knowledgeLoop'
import { InboxTriageStrip } from './InboxTriageStrip'
import {
  formatBatchActionResult,
  invertVisibleSelection,
  pruneSelectedIds,
  summarizeBatchSelection,
  toggleDocSelection,
  toggleSelectAllVisible,
} from '../utils/inboxBatch'
import {
  detectUrlSubmission,
  getDocSourceUrl,
  isStandaloneUrlText,
} from '../utils/inboxUrl'
import { stripFrontmatter, stripLeadingDuplicateH1 } from '../utils/markdown'
import {
  InboxBatchDeleteModal,
  InboxBatchIngestModal,
  type BatchIngestCompleteSummary,
} from './InboxBatchModals'
import { MarkdownArticle } from './MarkdownArticle'

interface InboxViewProps {
  docs: InboxDoc[]
  counts: InboxStatusCounts
  channelCounts?: InboxChannelCounts
  channelFilter?: 'all' | InboxChannel
  statusFilter: 'all' | InboxReviewStatus
  activeDoc: InboxDoc | null
  activeWikiId: string
  wikis: WikiProfile[]
  ingestingDocId?: string | null
  listError?: string | null
  prefs: ReaderPrefs
  aiOpen: boolean
  bgTaskStatus?: 'idle' | 'running' | 'done'
  qaThreadCount: number
  onChangeStatusFilter: (status: 'all' | InboxReviewStatus) => void
  onChangeChannelFilter?: (channel: 'all' | InboxChannel) => void
  onRefreshList: (q?: string, status?: 'all' | InboxReviewStatus, channel?: 'all' | InboxChannel) => Promise<void>
  onSelectDoc: (docId: string) => void
  onActiveDocUpdated?: (doc: InboxDoc) => void
  onCloseDoc: () => void
  onToggleSidebar: () => void
  onToggleAi: () => void
  onOpenAi: () => void
  onAskSelection: (quote: string) => void
  onSelectionChangeCoarse: (quote: string) => void
  onReviewStatusChange: (docId: string, status: InboxReviewStatus) => Promise<void>
  onApproveIngest: (
    doc: InboxDoc,
    hasQANotes: boolean,
    options?: { forceModal?: boolean }
  ) => void
  onOpenIngestReport: (runId: string) => void
  onJumpToWikiPage: (wikiId: string, relPath: string) => void
  onWikiMutated?: (wikiId: string) => Promise<void>
  onNotifyToast?: (text: string, actionLabel?: string, onAction?: () => void) => void
  onRegisterSwipeDocument?: (doc: Document) => () => void
}

const STATUS_BADGES: Record<
  InboxReviewStatus,
  { label: string; bg: string; color: string }
> = {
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

export function InboxView({
  docs,
  counts,
  channelCounts,
  channelFilter = 'all',
  statusFilter,
  activeDoc,
  activeWikiId,
  wikis,
  ingestingDocId = null,
  listError = null,
  prefs,
  aiOpen,
  bgTaskStatus = 'idle',
  qaThreadCount,
  onChangeStatusFilter,
  onChangeChannelFilter,
  onRefreshList,
  onSelectDoc,
  onActiveDocUpdated,
  onCloseDoc,
  onToggleSidebar,
  onToggleAi,
  onOpenAi,
  onAskSelection,
  onSelectionChangeCoarse,
  onReviewStatusChange,
  onApproveIngest,
  onOpenIngestReport,
  onJumpToWikiPage,
  onWikiMutated,
  onNotifyToast,
  onRegisterSwipeDocument,
}: InboxViewProps) {
  const [searchQ, setSearchQ] = useState('')
  const [importOpen, setImportOpen] = useState(false)
  const [importTitle, setImportTitle] = useState('')
  const [importFormat, setImportFormat] = useState<'auto' | 'markdown' | 'html'>('auto')
  const [importContent, setImportContent] = useState('')
  const [forceRawText, setForceRawText] = useState(false)
  const [selectedPdfFile, setSelectedPdfFile] = useState<File | null>(null)
  const [pdfParseMode, setPdfParseMode] = useState<'auto' | 'pymupdf' | 'mineru'>('auto')
  const [submitting, setSubmitting] = useState(false)
  const [editingTitle, setEditingTitle] = useState(false)
  const [titleDraft, setTitleDraft] = useState('')
  const [savingTitle, setSavingTitle] = useState(false)
  const [importErr, setImportErr] = useState<string | null>(null)
  const [actionErr, setActionErr] = useState<string | null>(null)
  const [dragOver, setDragOver] = useState(false)

  const [batchMode, setBatchMode] = useState(false)
  const [selectedIds, setSelectedIds] = useState<string[]>([])
  const [lastAnchorId, setLastAnchorId] = useState<string | null>(null)
  const [batchBusy, setBatchBusy] = useState(false)
  const [batchDeleteOpen, setBatchDeleteOpen] = useState(false)
  const [batchDeleteErr, setBatchDeleteErr] = useState<string | null>(null)
  const [batchIngestOpen, setBatchIngestOpen] = useState(false)
  const [batchNotice, setBatchNotice] = useState<string | null>(null)

  const [selectionPopup, setSelectionPopup] = useState<{
    quote: string
    x: number
    y: number
  } | null>(null)

  const mdRef = useRef<HTMLDivElement>(null)
  const iframeRef = useRef<HTMLIFrameElement>(null)
  const iframeCleanupRef = useRef<(() => void) | null>(null)
  const selectAllCheckboxRef = useRef<HTMLInputElement>(null)
  const onSelectionChangeCoarseRef = useRef(onSelectionChangeCoarse)
  onSelectionChangeCoarseRef.current = onSelectionChangeCoarse

  const visibleIds = docs.map((d) => d.doc_id)
  const selectionSummary = summarizeBatchSelection(docs, selectedIds)
  const selectedDocs = docs.filter((d) => selectionSummary.selectedVisibleIds.includes(d.doc_id))
  const eligibleIngestDocs = docs.filter((d) =>
    selectionSummary.eligibleIngestIds.includes(d.doc_id)
  )

  useEffect(() => {
    setSelectedIds((prev) => {
      const next = pruneSelectedIds(prev, docs.map((d) => d.doc_id))
      if (next.length === prev.length && next.every((id, idx) => id === prev[idx])) {
        return prev
      }
      return next
    })
  }, [docs])

  useEffect(() => {
    if (selectAllCheckboxRef.current) {
      selectAllCheckboxRef.current.indeterminate = selectionSummary.someVisibleSelected
    }
  }, [selectionSummary.someVisibleSelected])

  useEffect(() => {
    if (!batchMode) return
    const onKeyDown = (e: KeyboardEvent) => {
      if (
        e.key === 'Escape' &&
        !activeDoc &&
        !importOpen &&
        !batchDeleteOpen &&
        !batchIngestOpen &&
        !batchBusy
      ) {
        setBatchMode(false)
        setSelectedIds([])
        setLastAnchorId(null)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [batchMode, activeDoc, importOpen, batchDeleteOpen, batchIngestOpen, batchBusy])

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void onRefreshList(searchQ, statusFilter, channelFilter)
    }, 180)
    return () => window.clearTimeout(timer)
  }, [searchQ, statusFilter, channelFilter, onRefreshList])

  useEffect(() => {
    setSelectionPopup(null)
    setEditingTitle(false)
    setTitleDraft(activeDoc?.title || '')
    onSelectionChangeCoarseRef.current('')
    iframeCleanupRef.current?.()
    iframeCleanupRef.current = null
    return () => {
      onSelectionChangeCoarseRef.current('')
      iframeCleanupRef.current?.()
      iframeCleanupRef.current = null
    }
  }, [activeDoc?.doc_id])

  const captureRangeSelection = (
    sel: Selection | null,
    containerEl: HTMLElement | null,
    offsetRect?: DOMRect | null
  ) => {
    if (!sel || sel.isCollapsed || sel.rangeCount === 0) {
      setSelectionPopup(null)
      onSelectionChangeCoarseRef.current('')
      return
    }
    const range = sel.getRangeAt(0)
    if (containerEl && !containerEl.contains(range.commonAncestorContainer)) {
      return
    }
    const text = sel.toString().trim()
    if (text.length < 2) {
      setSelectionPopup(null)
      onSelectionChangeCoarseRef.current('')
      return
    }
    const clipped = text.slice(0, 1200)
    const rangeRect = range.getBoundingClientRect()
    const isCoarse =
      typeof window !== 'undefined' &&
      window.matchMedia('(pointer: coarse), (any-pointer: coarse)').matches
    if (isCoarse) {
      onSelectionChangeCoarseRef.current(clipped)
      setSelectionPopup(null)
    } else if (rangeRect.width > 0 || rangeRect.height > 0) {
      const baseLeft = offsetRect ? offsetRect.left : 0
      const baseTop = offsetRect ? offsetRect.top : 0
      setSelectionPopup({
        quote: clipped,
        x: Math.min(window.innerWidth - 110, Math.max(90, baseLeft + rangeRect.left + rangeRect.width / 2)),
        y: Math.max(62, baseTop + rangeRect.top - 10),
      })
    }
  }

  // Selection watcher for Markdown Inbox docs
  useEffect(() => {
    if (!activeDoc || activeDoc.format !== 'markdown') return
    const onMouseUp = () => {
      captureRangeSelection(window.getSelection(), mdRef.current, null)
    }
    const onSelectionChange = () => {
      if (window.matchMedia('(pointer: coarse), (any-pointer: coarse)').matches) {
        captureRangeSelection(window.getSelection(), mdRef.current, null)
      } else {
        const sel = window.getSelection()
        if (!sel || sel.isCollapsed || sel.rangeCount === 0 || sel.toString().trim().length < 2) {
          setSelectionPopup(null)
        }
      }
    }
    document.addEventListener('mouseup', onMouseUp)
    document.addEventListener('selectionchange', onSelectionChange)
    return () => {
      document.removeEventListener('mouseup', onMouseUp)
      document.removeEventListener('selectionchange', onSelectionChange)
    }
  }, [activeDoc])

  const bindIframeSelection = () => {
    iframeCleanupRef.current?.()
    iframeCleanupRef.current = null
    const iframeEl = iframeRef.current
    const doc = iframeEl?.contentDocument
    if (!iframeEl || !doc) return
    const handleSel = () => {
      const frameRect = iframeEl.getBoundingClientRect()
      captureRangeSelection(doc.getSelection(), doc.body, frameRect)
    }
    const handleSelChange = () => {
      if (window.matchMedia('(pointer: coarse), (any-pointer: coarse)').matches) {
        handleSel()
      } else {
        const sel = doc.getSelection()
        if (!sel || sel.isCollapsed || sel.rangeCount === 0 || sel.toString().trim().length < 2) {
          setSelectionPopup(null)
        }
      }
    }
    doc.addEventListener('mouseup', handleSel)
    doc.addEventListener('touchend', handleSel)
    doc.addEventListener('selectionchange', handleSelChange)
    const detachSwipe = onRegisterSwipeDocument?.(doc)
    iframeCleanupRef.current = () => {
      doc.removeEventListener('mouseup', handleSel)
      doc.removeEventListener('touchend', handleSel)
      doc.removeEventListener('selectionchange', handleSelChange)
      detachSwipe?.()
    }
  }

  const formatFileSize = (bytes: number) => {
    if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
    if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`
    return `${bytes} B`
  }

  const handleFilePick = async (file: File | undefined) => {
    if (!file) return
    const name = file.name || ''
    const isPdf = /\.pdf$/i.test(name) || file.type === 'application/pdf'
    if (isPdf) {
      setSelectedPdfFile(file)
      setImportContent('')
      setForceRawText(false)
      setImportErr(null)
      setActionErr(null)
      setImportFormat('markdown')
      setImportTitle(name.replace(/\.pdf$/i, '').trim())
      setImportOpen(true)
      return
    }
    if (/\.(md|markdown|html|htm|txt)$/i.test(name)) {
      setSelectedPdfFile(null)
      setForceRawText(true)
      setImportErr(null)
      setActionErr(null)
      const text = await file.text()
      setImportContent(text)
      if (!importTitle.trim()) {
        setImportTitle(name.replace(/\.(md|markdown|html|htm|txt)$/i, ''))
      }
      if (/\.html?$/i.test(name)) setImportFormat('html')
      else setImportFormat('markdown')
      setImportOpen(true)
      return
    }
    const msg = `暂不支持直接导入「${name}」，当前支持 .pdf / .md / .html / .txt`
    setActionErr(msg)
    if (importOpen) setImportErr(msg)
  }

  const detectedUrl = !selectedPdfFile ? detectUrlSubmission(importContent) : null
  const willFetchUrl = Boolean(detectedUrl && !forceRawText)

  const handleCloseImport = () => {
    setImportOpen(false)
    setSelectedPdfFile(null)
    setForceRawText(false)
    setImportErr(null)
  }

  const handleOpenImport = () => {
    setImportErr(null)
    setImportOpen(true)
  }

  const handleSubmitImport = async () => {
    if (!selectedPdfFile && !importContent.trim()) {
      setImportErr('请粘贴网址 / 分享文案 / 正文，或选择本地 PDF / Markdown / HTML 文件')
      return
    }
    setSubmitting(true)
    setImportErr(null)
    try {
      const created = selectedPdfFile
        ? await api.uploadInboxFile({
            file: selectedPdfFile,
            title: importTitle.trim() || undefined,
            source_hint: '网页端拖拽/上传 PDF',
            parse_mode: pdfParseMode,
          })
        : willFetchUrl && detectedUrl
          ? await api.submitInboxUrl({
              url: detectedUrl,
              title: importTitle.trim() || undefined,
              parse_mode: pdfParseMode,
            })
          : await api.submitInboxDoc({
              title: importTitle.trim() || undefined,
              format: importFormat,
              content: importContent,
              source_hint: '网页端手动投稿',
              auto_format: importFormat !== 'html',
            })
      setImportOpen(false)
      setImportTitle('')
      setImportContent('')
      setForceRawText(false)
      setSelectedPdfFile(null)
      setPdfParseMode('auto')
      await onRefreshList(searchQ, statusFilter)
      onSelectDoc(created.doc_id)
    } catch (err) {
      setImportErr(err instanceof Error ? err.message : willFetchUrl ? '网址抓取失败' : '导入失败')
    } finally {
      setSubmitting(false)
    }
  }

  const handleTogglePin = async (doc: InboxDoc) => {
    setActionErr(null)
    try {
      await api.updateInboxDoc(doc.doc_id, { pinned: !doc.pinned })
      await onRefreshList(searchQ, statusFilter)
    } catch (err) {
      setActionErr(err instanceof Error ? `置顶失败：${err.message}` : '置顶操作失败')
    }
  }

  const handleDelete = async (doc: InboxDoc) => {
    setActionErr(null)
    try {
      await api.deleteInboxDoc(doc.doc_id)
      if (activeDoc?.doc_id === doc.doc_id) onCloseDoc()
      await onRefreshList(searchQ, statusFilter)
    } catch (err) {
      setActionErr(err instanceof Error ? `删除失败：${err.message}` : '删除操作失败')
    }
  }

  const handleSaveActiveTitle = async () => {
    if (!activeDoc || savingTitle) return
    const nextTitle = titleDraft.trim()
    if (!nextTitle) {
      setActionErr('标题不能为空')
      return
    }
    if (nextTitle === activeDoc.title) {
      setEditingTitle(false)
      return
    }
    setSavingTitle(true)
    setActionErr(null)
    try {
      const updated = await api.updateInboxDoc(activeDoc.doc_id, { title: nextTitle })
      onActiveDocUpdated?.({
        ...activeDoc,
        ...updated,
        markdown_content: activeDoc.markdown_content,
        context_text: activeDoc.context_text,
      })
      setEditingTitle(false)
      await onRefreshList(searchQ, statusFilter)
      onNotifyToast?.(`已更新标题为《${updated.title}》`)
    } catch (err) {
      setActionErr(err instanceof Error ? `修改标题失败：${err.message}` : '修改标题失败')
    } finally {
      setSavingTitle(false)
    }
  }

  const handleQuickIngestFromCard = (doc: InboxDoc) => {
    onApproveIngest(doc, (doc.question_count || 0) > 0)
  }

  const handleToggleBatchMode = () => {
    if (batchBusy) return
    setActionErr(null)
    setBatchNotice(null)
    if (batchMode) {
      setBatchMode(false)
      setSelectedIds([])
      setLastAnchorId(null)
    } else {
      setBatchMode(true)
      setSelectedIds([])
      setLastAnchorId(null)
    }
  }

  const handleToggleCardSelect = (docId: string, shiftKey: boolean) => {
    if (batchBusy) return
    const next = toggleDocSelection(selectedIds, docId, visibleIds, lastAnchorId, shiftKey)
    setSelectedIds(next.selectedIds)
    setLastAnchorId(next.anchorId)
  }

  const handleRunBatchSimple = async (
    action: Exclude<InboxBatchAction, 'delete' | 'ingest'>,
    docIds: string[],
    reviewStatus?: 'pending' | 'rejected'
  ) => {
    if (docIds.length === 0 || batchBusy) return
    setBatchBusy(true)
    setActionErr(null)
    setBatchNotice(null)
    try {
      const res = await api.batchInboxDocs({
        action,
        doc_ids: docIds,
        review_status: reviewStatus,
      })
      const msg = formatBatchActionResult({
        action,
        review_status: reviewStatus,
        succeeded: res.succeeded,
        skipped: res.skipped,
        failed: res.failed,
      })
      setBatchNotice(msg)
      onNotifyToast?.(msg)
      if (res.failed > 0) {
        const failedIds = res.results.filter((r) => r.status === 'error').map((r) => r.doc_id)
        setSelectedIds(failedIds)
      } else {
        setSelectedIds([])
        setLastAnchorId(null)
      }
      await onRefreshList(searchQ, statusFilter)
    } catch (err) {
      setActionErr(err instanceof Error ? `批量操作失败：${err.message}` : '批量操作失败')
    } finally {
      setBatchBusy(false)
    }
  }

  const handleConfirmBatchDelete = async () => {
    const ids = selectionSummary.selectedVisibleIds
    if (ids.length === 0 || batchBusy) return
    setBatchBusy(true)
    setBatchDeleteErr(null)
    setActionErr(null)
    setBatchNotice(null)
    try {
      const res = await api.batchInboxDocs({
        action: 'delete',
        doc_ids: ids,
      })
      if (activeDoc && res.deleted_ids?.includes(activeDoc.doc_id)) {
        onCloseDoc()
      }
      const msg = formatBatchActionResult({
        action: 'delete',
        succeeded: res.succeeded,
        skipped: res.skipped,
        failed: res.failed,
      })
      setBatchDeleteOpen(false)
      setBatchNotice(msg)
      onNotifyToast?.(msg)
      if (res.failed > 0) {
        const failedIds = res.results.filter((r) => r.status === 'error').map((r) => r.doc_id)
        setSelectedIds(failedIds)
      } else {
        setSelectedIds([])
        setLastAnchorId(null)
      }
      await onRefreshList(searchQ, statusFilter)
    } catch (err) {
      setBatchDeleteErr(err instanceof Error ? `批量删除失败：${err.message}` : '批量删除失败')
    } finally {
      setBatchBusy(false)
    }
  }

  const handleBatchIngestComplete = async (summary: BatchIngestCompleteSummary) => {
    const msg = formatBatchActionResult({
      action: 'ingest',
      succeeded: summary.succeededIds.length,
      skipped: selectionSummary.ingestedIds.length + summary.cancelledIds.length,
      failed: summary.failedIds.length,
    })
    setBatchNotice(msg)
    onNotifyToast?.(msg)
    if (summary.failedIds.length > 0 || summary.cancelledIds.length > 0) {
      setSelectedIds([...summary.failedIds, ...summary.cancelledIds])
    } else {
      setSelectedIds([])
      setLastAnchorId(null)
    }
    await onRefreshList(searchQ, statusFilter)
    if (summary.succeededIds.length > 0 && summary.targetWikiId) {
      await onWikiMutated?.(summary.targetWikiId)
    }
  }

  const statusBreakdownText = [
    selectionSummary.pendingIds.length > 0 ? `待审 ${selectionSummary.pendingIds.length}` : '',
    selectionSummary.rejectedIds.length > 0 ? `暂不入库 ${selectionSummary.rejectedIds.length}` : '',
    selectionSummary.ingestedIds.length > 0 ? `已入库 ${selectionSummary.ingestedIds.length}` : '',
  ]
    .filter(Boolean)
    .join(' · ')

  const wikiNameById = (wid: string) =>
    wikis.find((w) => w.id === wid)?.name || wid

  const activeBadge = activeDoc
    ? STATUS_BADGES[activeDoc.review_status || 'pending'] || STATUS_BADGES.pending
    : null
  const activeSourceUrl = getDocSourceUrl(activeDoc)

  return (
    <div className="flex h-full min-w-0 flex-1 flex-col">
      {/* Header */}
      <header
        className="flex min-h-12 shrink-0 flex-wrap items-center justify-between gap-2 border-b px-3 py-1.5 lg:px-5"
        style={{
          backgroundColor: 'var(--wd-surface-soft)',
          borderColor: 'var(--wd-border)',
        }}
      >
        <div className="flex min-w-0 items-center gap-2">
          <button
            type="button"
            onClick={onToggleSidebar}
            className="rounded-lg p-1.5 hover:bg-black/5"
            title="展开/收起侧栏"
          >
            <PanelLeft className="h-4 w-4" />
          </button>
          {activeDoc ? (
            <>
              <button
                type="button"
                onClick={onCloseDoc}
                className="flex items-center gap-1 rounded-lg border px-2 py-1 text-xs font-medium hover:bg-black/5"
                style={{ borderColor: 'var(--wd-border)' }}
              >
                <ArrowLeft className="h-3.5 w-3.5" />
                返回列表
              </button>
              <span className="max-w-[200px] truncate text-sm font-semibold sm:max-w-[340px]">
                {activeDoc.title}
              </span>
              {activeBadge && (
                <span
                  className="hidden sm:inline-flex shrink-0 rounded-full px-2 py-0.5 text-[10px] font-bold"
                  style={{ backgroundColor: activeBadge.bg, color: activeBadge.color }}
                >
                  {activeBadge.label}
                </span>
              )}
            </>
          ) : (
            <span className="text-sm font-semibold">审稿收件箱 · Wiki-Desk 入口</span>
          )}
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-1.5">
          {activeDoc ? (
            <>
              {activeDoc.review_status === 'ingested' ? (
                <>
                  {activeDoc.ingested_paths && activeDoc.ingested_paths.length > 0 && (
                    <button
                      type="button"
                      onClick={() =>
                        onJumpToWikiPage(
                          activeDoc.ingested_wiki_id || activeWikiId,
                          activeDoc.ingested_paths[0]
                        )
                      }
                      className="flex items-center gap-1 rounded-lg bg-emerald-600 px-2.5 py-1 text-xs font-semibold text-white hover:bg-emerald-700"
                    >
                      <CheckCircle2 className="h-3.5 w-3.5" />
                      去 Wiki 查看 ↗
                    </button>
                  )}
                  {activeDoc.ingested_run_id && (
                    <button
                      type="button"
                      onClick={() => onOpenIngestReport(activeDoc.ingested_run_id)}
                      className="flex items-center gap-1 rounded-lg border px-2 py-1 text-xs font-medium hover:bg-black/5"
                      style={{ borderColor: 'var(--wd-border)' }}
                      title="查看 Diff / Lint 报告或 Git 回滚"
                    >
                      <History className="h-3.5 w-3.5" />
                      <span className="hidden sm:inline">报告 / 回滚</span>
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() =>
                      onApproveIngest(
                        activeDoc,
                        qaThreadCount > 0 || (activeDoc.question_count || 0) > 0,
                        { forceModal: true }
                      )
                    }
                    className="rounded-lg border px-2 py-1 text-xs font-medium hover:bg-black/5"
                    style={{ borderColor: 'var(--wd-border)' }}
                  >
                    再次入库
                  </button>
                </>
              ) : (
                <>
                  <button
                    type="button"
                    disabled={Boolean(ingestingDocId)}
                    onClick={() =>
                      onApproveIngest(
                        activeDoc,
                        qaThreadCount > 0 || (activeDoc.question_count || 0) > 0
                      )
                    }
                    className="flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
                    title="一键合规入库（单篇直达，可随时撤销回滚）"
                  >
                    {ingestingDocId === activeDoc.doc_id ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Check className="h-3.5 w-3.5" />
                    )}
                    {ingestingDocId === activeDoc.doc_id ? '入库中...' : '同意入库'}
                  </button>
                  <button
                    type="button"
                    disabled={Boolean(ingestingDocId)}
                    onClick={() =>
                      onApproveIngest(
                        activeDoc,
                        qaThreadCount > 0 || (activeDoc.question_count || 0) > 0,
                        { forceModal: true }
                      )
                    }
                    className="rounded-lg border p-1 opacity-70 hover:bg-black/5 hover:opacity-100 disabled:opacity-40"
                    style={{ borderColor: 'var(--wd-border)' }}
                    title="自定义入库位置与选项"
                    aria-label="自定义入库位置与选项"
                  >
                    <SlidersHorizontal className="h-3.5 w-3.5" />
                  </button>
                  {activeDoc.review_status !== 'rejected' ? (
                    <button
                      type="button"
                      onClick={() => void onReviewStatusChange(activeDoc.doc_id, 'rejected')}
                      className="flex items-center gap-1 rounded-lg border px-2 py-1 text-xs font-medium opacity-75 hover:bg-black/5 hover:opacity-100"
                      style={{ borderColor: 'var(--wd-border)' }}
                    >
                      <XCircle className="h-3.5 w-3.5" />
                      <span className="hidden md:inline">暂不入库</span>
                    </button>
                  ) : (
                    <button
                      type="button"
                      onClick={() => void onReviewStatusChange(activeDoc.doc_id, 'pending')}
                      className="rounded-lg border px-2 py-1 text-xs font-medium hover:bg-black/5"
                      style={{ borderColor: 'var(--wd-border)' }}
                    >
                      恢复待审
                    </button>
                  )}
                </>
              )}

              {activeSourceUrl && (
                <a
                  href={activeSourceUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="flex items-center gap-1 rounded-lg border px-2 py-1 text-xs hover:bg-black/5"
                  style={{ borderColor: 'var(--wd-border)' }}
                  title={activeSourceUrl}
                >
                  <ExternalLink className="h-3.5 w-3.5" />
                  <span className="hidden sm:inline">原文链接</span>
                </a>
              )}

              {activeDoc.format === 'html' && (
                <a
                  href={activeDoc.raw_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="flex items-center gap-1 rounded-lg border px-2 py-1 text-xs hover:bg-black/5"
                  style={{ borderColor: 'var(--wd-border)' }}
                >
                  <ExternalLink className="h-3.5 w-3.5" />
                  <span className="hidden sm:inline">原样网页</span>
                </a>
              )}

              <button
                type="button"
                onClick={onToggleAi}
                aria-label="问 AI"
                title="问 AI"
                className="flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-semibold transition-colors"
                style={
                  aiOpen
                    ? { backgroundColor: 'var(--wd-accent)', borderColor: 'var(--wd-accent)', color: '#fff' }
                    : { backgroundColor: 'var(--wd-accent-soft)', borderColor: 'var(--wd-accent)', color: 'var(--wd-accent)' }
                }
              >
                {bgTaskStatus !== 'idle' && !aiOpen ? (
                  <span
                    className={`h-2 w-2 rounded-full ${
                      bgTaskStatus === 'done' ? 'bg-emerald-500' : 'animate-pulse bg-amber-500'
                    }`}
                  />
                ) : (
                  <Sparkles className="h-3.5 w-3.5" />
                )}
                <span className="hidden sm:inline">问 AI</span>
                <kbd className="hidden sm:inline rounded bg-black/10 px-1 py-0.5 font-mono text-[10px]">
                  ⌘K
                </kbd>
              </button>
            </>
          ) : (
            <>
              <button
                type="button"
                disabled={!batchMode && docs.length === 0 && counts.all === 0}
                onClick={handleToggleBatchMode}
                className="flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors disabled:opacity-45"
                style={
                  batchMode
                    ? {
                        backgroundColor: 'var(--wd-accent-soft)',
                        borderColor: 'var(--wd-accent)',
                        color: 'var(--wd-accent)',
                      }
                    : {
                        backgroundColor: 'var(--wd-surface)',
                        borderColor: 'var(--wd-border)',
                      }
                }
              >
                {batchMode ? <X className="h-3.5 w-3.5" /> : <ListChecks className="h-3.5 w-3.5" />}
                {batchMode ? '退出批量' : '批量操作'}
              </button>
              <button
                type="button"
                onClick={handleOpenImport}
                className="flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-semibold text-white"
                style={{ backgroundColor: 'var(--wd-accent)' }}
              >
                <Plus className="h-3.5 w-3.5" />
                投稿 / 导入
              </button>
            </>
          )}
        </div>
      </header>

      {/* Body (100% Full-Width Immersive Reading / Review Queue) */}
      {activeDoc ? (
        activeDoc.format === 'html' ? (
          <div className="flex-1 bg-white">
            <iframe
              ref={iframeRef}
              src={activeDoc.raw_url}
              title={activeDoc.title}
              className="h-full w-full border-0"
              onLoad={bindIframeSelection}
            />
          </div>
        ) : (
          <div className="flex-1 overflow-y-auto px-3 py-5 sm:px-6 sm:py-8">
            <article
              ref={mdRef}
              className="mx-auto max-w-[840px] rounded-2xl border px-5 py-6 shadow-xs sm:px-10 sm:py-9"
              style={{
                backgroundColor: 'var(--wd-surface)',
                borderColor: 'var(--wd-border)',
                '--wd-font-size': `${prefs.font_size}px`,
                '--wd-line-height': String(prefs.line_height),
              } as React.CSSProperties}
            >
              <div
                className="mb-5 flex flex-wrap items-center justify-between gap-2 border-b pb-3"
                style={{ borderColor: 'var(--wd-border)' }}
              >
                <div className="min-w-0 flex-1">
                  {editingTitle ? (
                    <div className="flex flex-wrap items-center gap-1.5">
                      <input
                        type="text"
                        value={titleDraft}
                        onChange={(e) => setTitleDraft(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') {
                            e.preventDefault()
                            void handleSaveActiveTitle()
                          } else if (e.key === 'Escape') {
                            setEditingTitle(false)
                            setTitleDraft(activeDoc.title)
                          }
                        }}
                        autoFocus
                        className="min-w-[200px] flex-1 rounded-lg border px-2.5 py-1 text-sm font-semibold outline-none"
                        style={{
                          borderColor: 'var(--wd-accent)',
                          backgroundColor: 'var(--wd-surface-soft)',
                        }}
                      />
                      <button
                        type="button"
                        disabled={savingTitle}
                        onClick={() => void handleSaveActiveTitle()}
                        className="rounded-lg bg-emerald-600 px-2.5 py-1 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
                      >
                        {savingTitle ? '保存中...' : '保存'}
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setEditingTitle(false)
                          setTitleDraft(activeDoc.title)
                        }}
                        className="rounded-lg border px-2 py-1 text-xs hover:bg-black/5"
                        style={{ borderColor: 'var(--wd-border)' }}
                      >
                        取消
                      </button>
                    </div>
                  ) : (
                    <div className="flex items-center gap-1.5">
                      <h1 className="text-xl font-bold">{activeDoc.title}</h1>
                      <button
                        type="button"
                        onClick={() => {
                          setTitleDraft(activeDoc.title)
                          setEditingTitle(true)
                        }}
                        className="shrink-0 rounded-md p-1 opacity-45 hover:bg-black/5 hover:opacity-100"
                        title="编辑标题"
                        aria-label="编辑标题"
                      >
                        <Pencil className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  )}
                  {(activeDoc.source_hint || activeSourceUrl) && (
                    <div className="mt-1 flex flex-wrap items-center gap-2 text-xs opacity-65">
                      {activeDoc.source_hint && (
                        <span className="truncate">来源：{activeDoc.source_hint}</span>
                      )}
                      {activeSourceUrl && (
                        <a
                          href={activeSourceUrl}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex shrink-0 items-center gap-0.5 font-medium underline-offset-2 hover:underline"
                          style={{ color: 'var(--wd-accent)' }}
                        >
                          原文 ↗
                        </a>
                      )}
                    </div>
                  )}
                </div>
                <button
                  type="button"
                  onClick={onOpenAi}
                  className="shrink-0 rounded-lg px-2.5 py-1 text-xs font-medium"
                  style={{ backgroundColor: 'var(--wd-accent-soft)', color: 'var(--wd-accent)' }}
                >
                  ✦ 结合 Wiki 提问本文
                </button>
              </div>
              <InboxTriageStrip
                doc={activeDoc}
                wikiId={activeWikiId}
                onDocUpdated={(updated) => onActiveDocUpdated?.(updated)}
                onJumpToWikiPage={onJumpToWikiPage}
                onNotify={(m) => onNotifyToast?.(m)}
              />
              <MarkdownArticle
                markdown={stripLeadingDuplicateH1(
                  stripFrontmatter(activeDoc.markdown_content || ''),
                  activeDoc.title
                )}
              />
            </article>
          </div>
        )
      ) : (
        <div
          className={`flex-1 overflow-y-auto p-4 sm:p-6 transition-colors ${
            dragOver ? 'bg-blue-500/10' : ''
          }`}
          onDragOver={(e) => {
            e.preventDefault()
            setDragOver(true)
          }}
          onDragLeave={() => setDragOver(false)}
          onDrop={(e) => {
            e.preventDefault()
            setDragOver(false)
            void handleFilePick(e.dataTransfer.files?.[0])
          }}
        >
          <div className="mx-auto max-w-3xl space-y-4">
            {batchNotice && (
              <div
                role="status"
                className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-emerald-400/40 bg-emerald-500/10 px-3.5 py-2 text-xs text-emerald-800 dark:text-emerald-200"
              >
                <span className="min-w-0 flex-1 font-medium">{batchNotice}</span>
                <button
                  type="button"
                  onClick={() => setBatchNotice(null)}
                  className="shrink-0 underline"
                >
                  关闭
                </button>
              </div>
            )}
            {(listError || actionErr) && (
              <div
                role="alert"
                className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-rose-300 bg-rose-50/90 px-3.5 py-2 text-xs text-rose-800"
              >
                <span className="min-w-0 flex-1">{actionErr || `加载收件箱失败：${listError}`}</span>
                <div className="flex shrink-0 items-center gap-2">
                  {listError && (
                    <button
                      type="button"
                      onClick={() => void onRefreshList(searchQ, statusFilter)}
                      className="rounded-md bg-rose-700 px-2.5 py-0.5 text-[11px] font-semibold text-white hover:bg-rose-800"
                    >
                      重试
                    </button>
                  )}
                  {actionErr && (
                    <button
                      type="button"
                      onClick={() => setActionErr(null)}
                      className="underline"
                    >
                      关闭
                    </button>
                  )}
                </div>
              </div>
            )}
            {/* Status Tabs */}
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap gap-1.5">
                {(
                  [
                    ['all', `全部 (${counts.all})`],
                    ['pending', `待审阅 (${counts.pending})`],
                    ['ingested', `已入库 (${counts.ingested})`],
                    ['rejected', `暂不入库 (${counts.rejected})`],
                  ] as const
                ).map(([st, label]) => (
                  <button
                    key={st}
                    type="button"
                    onClick={() => onChangeStatusFilter(st)}
                    className="rounded-full border px-3 py-1 text-xs font-medium transition-colors"
                    style={
                      statusFilter === st
                        ? {
                            backgroundColor: 'var(--wd-accent-soft)',
                            borderColor: 'var(--wd-accent)',
                            color: 'var(--wd-accent)',
                          }
                        : {
                            backgroundColor: 'var(--wd-surface)',
                            borderColor: 'var(--wd-border)',
                          }
                    }
                  >
                    {label}
                  </button>
                ))}
              </div>
              <span className="text-[11px] opacity-55">
                粘贴网址（自动抓取）、正文或拖拽 `.pdf` / `.md` / `.html` 文件到此投稿
              </span>
            </div>

            {onChangeChannelFilter && (
              <div className="flex flex-wrap gap-1.5">
                {INBOX_CHANNELS.map((ch) => {
                  const cnt = channelCounts ? channelCounts[ch.id] ?? 0 : undefined
                  const active = channelFilter === ch.id
                  return (
                    <button
                      key={ch.id}
                      type="button"
                      onClick={() => onChangeChannelFilter(ch.id)}
                      className={`rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition-colors ${
                        active ? 'text-white' : 'opacity-75 hover:opacity-100'
                      }`}
                      style={
                        active
                          ? { backgroundColor: 'var(--wd-accent)', borderColor: 'var(--wd-accent)' }
                          : { backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }
                      }
                    >
                      {ch.emoji ? `${ch.emoji} ` : ''}
                      {ch.label}
                      {cnt !== undefined ? ` (${cnt})` : ''}
                    </button>
                  )
                })}
              </div>
            )}

            {/* Search */}
            <div
              className="flex items-center gap-2 rounded-xl border px-3 py-2"
              style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
            >
              <Search className="h-4 w-4 opacity-50" />
              <input
                type="text"
                value={searchQ}
                onChange={(e) => setSearchQ(e.target.value)}
                placeholder="筛选收件箱稿件标题、来源或 Doc ID..."
                className="flex-1 bg-transparent text-sm outline-none"
              />
            </div>

            {batchMode && (
              <div
                className="flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3 py-2 text-xs"
                style={{
                  backgroundColor: 'var(--wd-surface-soft)',
                  borderColor: 'var(--wd-border)',
                }}
              >
                <div className="flex flex-wrap items-center gap-2">
                  <label className="flex cursor-pointer items-center gap-1.5 font-medium select-none">
                    <input
                      ref={selectAllCheckboxRef}
                      type="checkbox"
                      checked={selectionSummary.allVisibleSelected}
                      disabled={docs.length === 0 || batchBusy}
                      onChange={() => {
                        setSelectedIds(toggleSelectAllVisible(selectedIds, visibleIds))
                        setLastAnchorId(null)
                      }}
                      className="h-3.5 w-3.5 accent-[var(--wd-accent)]"
                    />
                    <span>
                      {selectionSummary.allVisibleSelected
                        ? '取消全选'
                        : `全选当前 (${docs.length})`}
                    </span>
                  </label>
                  <button
                    type="button"
                    disabled={docs.length === 0 || batchBusy}
                    onClick={() => {
                      setSelectedIds(invertVisibleSelection(selectedIds, visibleIds))
                      setLastAnchorId(null)
                    }}
                    className="rounded-md border px-2 py-0.5 text-[11px] hover:bg-black/5 disabled:opacity-40"
                    style={{ borderColor: 'var(--wd-border)' }}
                  >
                    反选
                  </button>
                  {selectionSummary.total > 0 && (
                    <button
                      type="button"
                      disabled={batchBusy}
                      onClick={() => {
                        setSelectedIds([])
                        setLastAnchorId(null)
                      }}
                      className="rounded-md px-2 py-0.5 text-[11px] opacity-70 hover:bg-black/5 hover:opacity-100 disabled:opacity-40"
                    >
                      清空
                    </button>
                  )}
                </div>

                <div className="flex flex-wrap items-center gap-2 text-[11px]">
                  <span className="font-semibold">
                    已选 {selectionSummary.total} / {docs.length} 篇
                  </span>
                  {statusBreakdownText && (
                    <span className="opacity-70">{statusBreakdownText}</span>
                  )}
                  <span className="hidden sm:inline opacity-50">Shift+点击可连选</span>
                </div>
              </div>
            )}

            {docs.length === 0 ? (
              <div
                className="space-y-2 rounded-2xl border border-dashed p-12 text-center text-xs opacity-60"
                style={{ borderColor: 'var(--wd-border)' }}
              >
                <p>当前筛选下暂无收件箱稿件</p>
                <p>可通过右上角「+ 投稿 / 导入」上传或由 Agent 调用 POST /api/docs 投稿到这里审阅入库。</p>
              </div>
            ) : (
              <div className="space-y-2.5">
                {docs.map((doc) => {
                  const badge = STATUS_BADGES[doc.review_status || 'pending'] || STATUS_BADGES.pending
                  const isSelected = batchMode && selectedIds.includes(doc.doc_id)
                  const docSourceUrl = getDocSourceUrl(doc)
                  return (
                    <div
                      key={doc.doc_id}
                      onClick={
                        batchMode
                          ? (e) => handleToggleCardSelect(doc.doc_id, e.shiftKey)
                          : undefined
                      }
                      className={`rounded-xl border p-3.5 transition-colors ${
                        batchMode ? 'cursor-pointer select-none' : 'hover:border-blue-400/60'
                      }`}
                      style={
                        isSelected
                          ? {
                              backgroundColor: 'var(--wd-accent-soft)',
                              borderColor: 'var(--wd-accent)',
                            }
                          : {
                              backgroundColor: 'var(--wd-surface)',
                              borderColor: 'var(--wd-border)',
                            }
                      }
                    >
                      <div className="flex items-start justify-between gap-3">
                        {batchMode ? (
                          <div className="flex min-w-0 flex-1 items-start gap-2.5">
                            <input
                              type="checkbox"
                              checked={isSelected}
                              disabled={batchBusy}
                              aria-label={`选择 ${doc.title}`}
                              onClick={(e) => {
                                e.stopPropagation()
                                handleToggleCardSelect(doc.doc_id, e.shiftKey)
                              }}
                              onChange={() => {}}
                              className="mt-1 h-4 w-4 shrink-0 cursor-pointer accent-[var(--wd-accent)]"
                            />
                            <div className="min-w-0 flex-1 text-left">
                              <div className="flex flex-wrap items-center gap-2">
                                {doc.format === 'html' ? (
                                  <FileCode2 className="h-4 w-4 shrink-0 text-amber-600" />
                                ) : (
                                  <FileText className="h-4 w-4 shrink-0 text-blue-600" />
                                )}
                                <span className="truncate text-sm font-semibold">{doc.title}</span>
                                <span
                                  className="rounded-full px-2 py-0.5 text-[10px] font-bold"
                                  style={{ backgroundColor: badge.bg, color: badge.color }}
                                >
                                  {badge.label}
                                </span>
                                {doc.pinned && (
                                  <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-amber-700">
                                    置顶
                                  </span>
                                )}
                              </div>
                              <div className="mt-1 flex flex-wrap items-center gap-2 pl-6 text-[11px] opacity-60">
                                <span>/d/{doc.doc_id}</span>
                                <span>· {doc.format.toUpperCase()}</span>
                                {doc.question_count > 0 && <span>· 已问 {doc.question_count} 题</span>}
                                {doc.source_hint && <span className="truncate">· {doc.source_hint}</span>}
                                {docSourceUrl && (
                                  <a
                                    href={docSourceUrl}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    onClick={(e) => e.stopPropagation()}
                                    className="shrink-0 font-medium underline-offset-2 hover:underline"
                                    style={{ color: 'var(--wd-accent)' }}
                                  >
                                    · 原文 ↗
                                  </a>
                                )}
                              </div>
                            </div>
                          </div>
                        ) : (
                          <button
                            type="button"
                            onClick={() => onSelectDoc(doc.doc_id)}
                            className="min-w-0 flex-1 text-left"
                          >
                            <div className="flex flex-wrap items-center gap-2">
                              {doc.format === 'html' ? (
                                <FileCode2 className="h-4 w-4 shrink-0 text-amber-600" />
                              ) : (
                                <FileText className="h-4 w-4 shrink-0 text-blue-600" />
                              )}
                              <span className="truncate text-sm font-semibold">{doc.title}</span>
                              <span
                                className="rounded-full px-2 py-0.5 text-[10px] font-bold"
                                style={{ backgroundColor: badge.bg, color: badge.color }}
                              >
                                {badge.label}
                              </span>
                              {doc.pinned && (
                                <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-amber-700">
                                  置顶
                                </span>
                              )}
                            </div>
                            <div className="mt-1 flex flex-wrap items-center gap-2 pl-6 text-[11px] opacity-60">
                              <span>/d/{doc.doc_id}</span>
                              <span>· {doc.format.toUpperCase()}</span>
                              {doc.question_count > 0 && <span>· 已问 {doc.question_count} 题</span>}
                              {doc.source_hint && <span className="truncate">· {doc.source_hint}</span>}
                              {docSourceUrl && (
                                <a
                                  href={docSourceUrl}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  onClick={(e) => e.stopPropagation()}
                                  className="shrink-0 font-medium underline-offset-2 hover:underline"
                                  style={{ color: 'var(--wd-accent)' }}
                                >
                                  · 原文 ↗
                                </a>
                              )}
                            </div>
                          </button>
                        )}

                        <div className="flex shrink-0 items-center gap-1">
                          {batchMode ? (
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation()
                                onSelectDoc(doc.doc_id)
                              }}
                              className="rounded-lg border px-2.5 py-1 text-[11px] font-medium hover:bg-black/5"
                              style={{
                                backgroundColor: 'var(--wd-surface)',
                                borderColor: 'var(--wd-border)',
                              }}
                            >
                              查看
                            </button>
                          ) : (
                            <>
                              {doc.review_status !== 'ingested' ? (
                                <button
                                  type="button"
                                  disabled={Boolean(ingestingDocId)}
                                  onClick={() => handleQuickIngestFromCard(doc)}
                                  className="flex items-center gap-1 rounded-lg bg-emerald-600/12 px-2.5 py-1 text-[11px] font-semibold text-emerald-700 hover:bg-emerald-600/20 disabled:opacity-50"
                                  title="一键合规入库（单篇直达，可随时撤销回滚）"
                                >
                                  {ingestingDocId === doc.doc_id ? (
                                    <Loader2 className="h-3 w-3 animate-spin" />
                                  ) : (
                                    <Check className="h-3 w-3" />
                                  )}
                                  {ingestingDocId === doc.doc_id ? '入库中...' : '同意入库'}
                                </button>
                              ) : doc.ingested_run_id ? (
                                <button
                                  type="button"
                                  onClick={() => onOpenIngestReport(doc.ingested_run_id)}
                                  className="flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium hover:bg-black/5"
                                  style={{ borderColor: 'var(--wd-border)' }}
                                >
                                  <History className="h-3 w-3" />
                                  报告
                                </button>
                              ) : null}
                              <button
                                type="button"
                                onClick={() => void handleTogglePin(doc)}
                                title={doc.pinned ? '取消置顶' : '置顶'}
                                className={`rounded-lg p-1.5 hover:bg-black/5 ${
                                  doc.pinned ? 'text-amber-600' : 'opacity-50'
                                }`}
                              >
                                <Pin className="h-3.5 w-3.5" />
                              </button>
                              <button
                                type="button"
                                onClick={() => void handleDelete(doc)}
                                title="删除快照"
                                className="rounded-lg p-1.5 opacity-50 hover:bg-red-500/10 hover:text-red-600 hover:opacity-100"
                              >
                                <Trash2 className="h-3.5 w-3.5" />
                              </button>
                            </>
                          )}
                        </div>
                      </div>

                      {doc.review_status !== 'ingested' && (
                        <InboxTriageStrip
                          compact
                          doc={doc}
                          wikiId={activeWikiId}
                          onDocUpdated={() => void onRefreshList(searchQ, statusFilter, channelFilter)}
                          onJumpToWikiPage={onJumpToWikiPage}
                          onNotify={(m) => onNotifyToast?.(m)}
                        />
                      )}

                      {doc.review_status === 'ingested' && doc.ingested_paths?.length > 0 && (
                        <div className="mt-2 flex flex-wrap items-center gap-1.5 pl-6 text-[11px]">
                          <span className="opacity-60">
                            已入库（{wikiNameById(doc.ingested_wiki_id || activeWikiId)}）：
                          </span>
                          {doc.ingested_paths
                            .filter(
                              (rp) =>
                                rp.endsWith('.md') &&
                                rp !== 'index.md' &&
                                rp !== 'log.md' &&
                                rp !== 'wiki/log.md' &&
                                !rp.includes('_archive/')
                            )
                            .slice(0, 4)
                            .map((rp) => (
                              <button
                                key={rp}
                                type="button"
                                onClick={() =>
                                  onJumpToWikiPage(doc.ingested_wiki_id || activeWikiId, rp)
                                }
                                className="rounded-md border px-2 py-0.5 font-mono text-[10px] hover:underline"
                                style={{
                                  backgroundColor: 'var(--wd-accent-soft)',
                                  borderColor: 'var(--wd-border)',
                                  color: 'var(--wd-accent)',
                                }}
                              >
                                {rp} ↗
                              </button>
                            ))}
                        </div>
                      )}
                    </div>
                  )
                })}
              </div>
            )}
          </div>
        </div>
      )}

      {/* Bottom Fixed Batch Action Bar */}
      {!activeDoc && batchMode && (
        <div
          className="shrink-0 border-t px-4 py-2.5 pb-[max(0.625rem,env(safe-area-inset-bottom))] lg:px-6"
          style={{
            backgroundColor: 'var(--wd-surface-soft)',
            borderColor: 'var(--wd-border)',
          }}
        >
          <div className="mx-auto flex max-w-3xl flex-wrap items-center justify-between gap-2">
            <div className="text-xs font-semibold">
              {selectionSummary.total > 0
                ? `已选 ${selectionSummary.total} 篇`
                : '请勾选要批量处理的稿件'}
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                disabled={batchBusy || selectionSummary.eligibleIngestIds.length === 0}
                onClick={() => setBatchIngestOpen(true)}
                className="flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-40"
              >
                <Check className="h-3.5 w-3.5" />
                批量入库
                {selectionSummary.eligibleIngestIds.length > 0 &&
                  ` (${selectionSummary.eligibleIngestIds.length})`}
              </button>

              <button
                type="button"
                disabled={batchBusy || selectionSummary.pendingIds.length === 0}
                onClick={() =>
                  void handleRunBatchSimple('set_status', selectionSummary.pendingIds, 'rejected')
                }
                className="flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-xs font-medium hover:bg-black/5 disabled:opacity-40"
                style={{
                  backgroundColor: 'var(--wd-surface)',
                  borderColor: 'var(--wd-border)',
                }}
              >
                {batchBusy ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <XCircle className="h-3.5 w-3.5" />
                )}
                暂不入库
                {selectionSummary.pendingIds.length > 0 && ` (${selectionSummary.pendingIds.length})`}
              </button>

              {(statusFilter === 'rejected' || selectionSummary.rejectedIds.length > 0) && (
                <button
                  type="button"
                  disabled={batchBusy || selectionSummary.rejectedIds.length === 0}
                  onClick={() =>
                    void handleRunBatchSimple('set_status', selectionSummary.rejectedIds, 'pending')
                  }
                  className="flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-xs font-medium hover:bg-black/5 disabled:opacity-40"
                  style={{
                    backgroundColor: 'var(--wd-surface)',
                    borderColor: 'var(--wd-border)',
                  }}
                >
                  <RotateCcw className="h-3.5 w-3.5" />
                  恢复待审
                  {selectionSummary.rejectedIds.length > 0 &&
                    ` (${selectionSummary.rejectedIds.length})`}
                </button>
              )}

              {(selectionSummary.unpinnedIds.length > 0 || selectionSummary.total === 0) && (
                <button
                  type="button"
                  disabled={batchBusy || selectionSummary.unpinnedIds.length === 0}
                  onClick={() => void handleRunBatchSimple('pin', selectionSummary.unpinnedIds)}
                  className="flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-xs font-medium hover:bg-black/5 disabled:opacity-40"
                  style={{
                    backgroundColor: 'var(--wd-surface)',
                    borderColor: 'var(--wd-border)',
                  }}
                >
                  <Pin className="h-3.5 w-3.5" />
                  置顶
                  {selectionSummary.unpinnedIds.length > 0 &&
                    ` (${selectionSummary.unpinnedIds.length})`}
                </button>
              )}

              {selectionSummary.pinnedIds.length > 0 && (
                <button
                  type="button"
                  disabled={batchBusy}
                  onClick={() => void handleRunBatchSimple('unpin', selectionSummary.pinnedIds)}
                  className="flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-xs font-medium hover:bg-black/5 disabled:opacity-40"
                  style={{
                    backgroundColor: 'var(--wd-surface)',
                    borderColor: 'var(--wd-border)',
                  }}
                >
                  <PinOff className="h-3.5 w-3.5" />
                  取消置顶 ({selectionSummary.pinnedIds.length})
                </button>
              )}

              <button
                type="button"
                disabled={batchBusy || selectionSummary.total === 0}
                onClick={() => {
                  setBatchDeleteErr(null)
                  setBatchDeleteOpen(true)
                }}
                className="flex items-center gap-1 rounded-lg border border-rose-300 bg-rose-500/10 px-2.5 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-500/20 disabled:opacity-40 dark:border-rose-800 dark:text-rose-300"
              >
                <Trash2 className="h-3.5 w-3.5" />
                删除
                {selectionSummary.total > 0 && ` (${selectionSummary.total})`}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Batch Delete Confirm Modal */}
      <InboxBatchDeleteModal
        open={batchDeleteOpen}
        docs={selectedDocs}
        submitting={batchBusy}
        error={batchDeleteErr}
        onClose={() => {
          setBatchDeleteOpen(false)
          setBatchDeleteErr(null)
        }}
        onConfirm={handleConfirmBatchDelete}
      />

      {/* Batch Ingest Progress Modal */}
      <InboxBatchIngestModal
        open={batchIngestOpen}
        docs={eligibleIngestDocs}
        skippedIngestedCount={selectionSummary.ingestedIds.length}
        wikis={wikis}
        defaultWikiId={activeWikiId}
        onClose={() => setBatchIngestOpen(false)}
        onJumpToWikiPage={onJumpToWikiPage}
        onOpenIngestReport={onOpenIngestReport}
        onComplete={handleBatchIngestComplete}
      />

      {/* Desktop Floating Selection Capsule (Markdown + HTML iframe) */}
      {activeDoc && selectionPopup && (
        <div
          onMouseDown={(e) => e.preventDefault()}
          className="fixed z-40 flex -translate-x-1/2 -translate-y-full items-center gap-1 rounded-full border px-2 py-1 shadow-xl"
          style={{
            left: selectionPopup.x,
            top: selectionPopup.y,
            backgroundColor: 'var(--wd-surface)',
            borderColor: 'var(--wd-border)',
          }}
        >
          <button
            type="button"
            onClick={() => {
              const quote = selectionPopup.quote
              setSelectionPopup(null)
              window.getSelection()?.removeAllRanges()
              try {
                iframeRef.current?.contentDocument?.getSelection()?.removeAllRanges()
              } catch {
                // ignore
              }
              onAskSelection(quote)
            }}
            className="flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-semibold text-white"
            style={{ backgroundColor: 'var(--wd-accent)' }}
          >
            <Sparkles className="h-3 w-3" />
            问 AI
          </button>
        </div>
      )}

      {/* Import / Submit Modal */}
      {importOpen && (
        <div
          data-wd-modal="true"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4 backdrop-blur-xs"
          onClick={handleCloseImport}
        >
          <div
            className="w-full max-w-xl rounded-2xl border p-5 shadow-2xl space-y-4"
            style={{
              backgroundColor: 'var(--wd-surface)',
              borderColor: 'var(--wd-border)',
            }}
            onClick={(e) => e.stopPropagation()}
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => {
              e.preventDefault()
              void handleFilePick(e.dataTransfer.files?.[0])
            }}
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold">投稿 / 导入报告到收件箱（审阅后入库）</h3>
              <button
                type="button"
                onClick={handleCloseImport}
                className="rounded-lg p-1 opacity-60 hover:bg-black/5"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="grid grid-cols-3 gap-2">
              <input
                type="text"
                value={importTitle}
                onChange={(e) => setImportTitle(e.target.value)}
                placeholder="可选标题（留空将自动生成合适报告名）"
                className={`${selectedPdfFile || willFetchUrl ? 'col-span-3' : 'col-span-2'} rounded-lg border px-3 py-1.5 text-xs outline-none`}
                style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
              />
              {!selectedPdfFile && !willFetchUrl && (
                <select
                  value={importFormat}
                  onChange={(e) => setImportFormat(e.target.value as 'auto' | 'markdown' | 'html')}
                  className="rounded-lg border px-2 py-1.5 text-xs outline-none"
                  style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
                >
                  <option value="auto">自动识别格式</option>
                  <option value="markdown">Markdown</option>
                  <option value="html">HTML</option>
                </select>
              )}
            </div>

            <label
              className="flex cursor-pointer items-center justify-center gap-2 rounded-xl border border-dashed py-3 text-xs opacity-75 hover:opacity-100"
              style={{ borderColor: 'var(--wd-border)' }}
            >
              <Upload className="h-4 w-4" />
              <span>选择本地 .pdf / .md / .html 文件，或在下方直接粘贴网址 / 分享文案 / 全文</span>
              <input
                type="file"
                accept=".pdf,.md,.markdown,.html,.htm,.txt,application/pdf"
                className="hidden"
                onChange={(e) => {
                  void handleFilePick(e.target.files?.[0])
                  e.target.value = ''
                }}
              />
            </label>

            {selectedPdfFile ? (
              <div
                className="space-y-3 rounded-xl border p-3.5 text-xs"
                style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-2">
                    <FileText className="h-4 w-4 shrink-0 text-blue-600" />
                    <span className="truncate font-semibold">{selectedPdfFile.name}</span>
                    <span className="shrink-0 opacity-60">{formatFileSize(selectedPdfFile.size)}</span>
                  </div>
                  <button
                    type="button"
                    onClick={() => setSelectedPdfFile(null)}
                    className="shrink-0 rounded-md px-2 py-0.5 text-[11px] opacity-70 hover:bg-black/5 hover:opacity-100"
                  >
                    移除
                  </button>
                </div>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <label className="text-[11px] opacity-70" htmlFor="inbox-pdf-parse-mode">
                    PDF 解析方式
                  </label>
                  <select
                    id="inbox-pdf-parse-mode"
                    value={pdfParseMode}
                    onChange={(e) =>
                      setPdfParseMode(e.target.value as 'auto' | 'pymupdf' | 'mineru')
                    }
                    className="rounded-lg border px-2 py-1 text-xs outline-none"
                    style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                  >
                    <option value="auto">智能解析（极速提取，扫描件自动 MinerU）</option>
                    <option value="mineru">强制 MinerU 深度排版/OCR</option>
                  </select>
                </div>
              </div>
            ) : (
              <div className="space-y-2">
                {detectedUrl && !forceRawText && (
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-emerald-500/10 px-3 py-1.5 text-[11px] text-emerald-700 dark:text-emerald-300">
                    <div className="flex min-w-0 flex-1 items-center gap-1.5">
                      <Link2 className="h-3.5 w-3.5 shrink-0" />
                      <span className="truncate">
                        已自动识别为网址，提交将智能抓取正文：{detectedUrl}
                      </span>
                    </div>
                    <button
                      type="button"
                      onClick={() => setForceRawText(true)}
                      className="shrink-0 font-medium underline-offset-2 hover:underline"
                    >
                      按纯文本提交
                    </button>
                  </div>
                )}
                {detectedUrl && forceRawText && (
                  <div
                    className="flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-1.5 text-[11px] opacity-80"
                    style={{
                      borderColor: 'var(--wd-border)',
                      backgroundColor: 'var(--wd-surface-soft)',
                    }}
                  >
                    <span>当前按纯文本提交</span>
                    <button
                      type="button"
                      onClick={() => setForceRawText(false)}
                      className="shrink-0 font-medium underline-offset-2 hover:underline"
                      style={{ color: 'var(--wd-accent)' }}
                    >
                      恢复自动抓取
                    </button>
                  </div>
                )}
                <textarea
                  rows={8}
                  autoFocus
                  value={importContent}
                  onChange={(e) => {
                    const nextVal = e.target.value
                    setImportContent(nextVal)
                    if (!nextVal.trim()) setForceRawText(false)
                    if (importErr) setImportErr(null)
                  }}
                  onKeyDown={(e) => {
                    if (submitting) return
                    if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
                      e.preventDefault()
                      void handleSubmitImport()
                    } else if (
                      e.key === 'Enter' &&
                      !e.shiftKey &&
                      willFetchUrl &&
                      isStandaloneUrlText(importContent)
                    ) {
                      e.preventDefault()
                      void handleSubmitImport()
                    }
                  }}
                  placeholder="粘贴文章网址（公众号 / 网页 / PDF）、微信分享文案，或直接粘贴 Markdown / HTML 正文..."
                  className="w-full rounded-xl border p-3 font-mono text-xs outline-none"
                  style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
                />
              </div>
            )}

            {importErr && <div className="text-xs text-red-500">{importErr}</div>}

            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={handleCloseImport}
                className="rounded-lg border px-3 py-1.5 text-xs"
                style={{ borderColor: 'var(--wd-border)' }}
              >
                取消
              </button>
              <button
                type="button"
                disabled={submitting}
                onClick={() => void handleSubmitImport()}
                className="flex items-center gap-1.5 rounded-lg px-4 py-1.5 text-xs font-semibold text-white disabled:opacity-50"
                style={{ backgroundColor: 'var(--wd-accent)' }}
              >
                {submitting && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                {submitting
                  ? willFetchUrl
                    ? '正在智能抓取内容...'
                    : selectedPdfFile
                      ? '正在解析 PDF 并投稿...'
                      : importFormat !== 'html'
                        ? '正在整理并投稿...'
                        : '提交中...'
                  : willFetchUrl
                    ? '抓取并投稿'
                    : '投稿并打开审阅'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
