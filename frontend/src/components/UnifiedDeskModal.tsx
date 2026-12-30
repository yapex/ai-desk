import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  Bell,
  BookOpen,
  Check,
  ChevronDown,
  ChevronRight,
  Copy,
  Download,
  ExternalLink,
  FilePlus2,
  FileText,
  Globe,
  History,
  Loader2,
  Plus,
  RotateCcw,
  Search,
  Send,
  Sparkles,
  Square,
  Trash2,
  X,
  Zap,
} from 'lucide-react'
import { api } from '../api/client'
import type {
  ActiveQATask,
  AppConfig,
  IrDownloadJob,
  IrSuggestion,
  LLMTaskSlot,
  QACitation,
  QAMessage,
  QAMessageMeta,
  QAMode,
  QAThread,
  UnifiedModalMode,
  WikiPreset,
  WikiSearchResponse,
  WritebackRun,
} from '../types'
import {
  computeAutoGrowHeight,
  formatIrDownloadStage,
  formatResearchStatusLabel,
  resolveActiveBackgroundSummary,
  resolveDeskAutoScrollTarget,
  resolveMobileFabState,
  resolveModalViewportBox,
  resolveQaErrorActions,
  resolveSearchHitsExpanded,
  resolveUnifiedModalLayout,
  type BackgroundTaskItem,
  type UnreadDoneItem,
} from '../utils/aiDeskLayout'
import { linkifyAiWikilinks } from '../utils/markdown'
import { extractMessageVisuals } from '../utils/qaVisuals'
import {
  formatModalSelectionActionLabel,
  isEditableSelectionNode,
  isEventInsideElement,
  normalizeSelectionQuote,
  resolveTapSelectionQuote,
  shouldDismissSelectionPopup,
} from '../utils/selectionPopup'
import { MarkdownArticle } from './MarkdownArticle'
import { QaVisualCard } from './QaVisualCard'

const DEFAULT_FILING_PROMPTS = [
  '对照 Wiki 既有判断，这条披露是否构成印证或证伪？',
  '拆解本页关键数据、会计口径变化与同比/环比驱动。',
  '本页是否有管理层叙事漂移、指引收窄或潜在现金流风险？',
]

const DEFAULT_INBOX_PROMPTS = [
  '对照当前 Wiki 判断，这份稿件是否值得入库，有没有冲突？',
  '提炼本稿件的核心结论、关键数据依据与潜在反证风险。',
  '哪些内容适合消化进既有公司活页，哪些更适合新开专题或留存 raw？',
]

interface UnifiedDeskModalProps {
  modalMode: UnifiedModalMode
  onChangeModalMode: (next: UnifiedModalMode) => void
  hasReturnAnchor?: boolean
  onReturnToQaAnchor?: () => void
  config: AppConfig | null
  scopeType: 'wiki' | 'inbox' | 'filing' | 'research'
  scopeId: string
  wikiId: string
  wikiName: string
  hasZgIndex: boolean
  linkedWikis?: { id: string; name: string }[]
  scopeLabel: string
  currentPagePath: string
  currentPageTitle: string
  filingContext?: {
    filingPath: string
    pageNumber?: number
    entityPath?: string
    title?: string
  }
  initialQuery?: string
  initialQueryCounter?: number
  pendingQuote: string
  pendingQuestion?: string
  autoSubmitPendingQuestion?: boolean
  presets: WikiPreset[]
  activeThread: QAThread | null
  threads: QAThread[]
  activeTasks: ActiveQATask[]
  coarseSelection: string
  onClearQuote: () => void
  onClearPendingQuestion?: () => void
  onSelectThread: (threadId: string | null) => void
  onDeleteThread: (threadId: string) => void
  onThreadUpdated: (threadId: string) => Promise<void>
  onActiveTasksChange: (tasks: ActiveQATask[]) => void
  onBgStatusChange?: (status: 'idle' | 'running' | 'done') => void
  onNavigateWikilink: (relPath: string) => void
  onResolveWikilink: (rawTarget: string) => void
  onOpenFilingLink?: (relPath: string) => void
  onOpenCrossWikiLink?: (wikiId: string, relPath: string, anchor?: string) => void
  onOpenWritebackMessage: (msg: QAMessage) => void
  onOpenWritebackThread: (thread: QAThread) => void
  onQuickSaveThread?: (thread: QAThread) => Promise<{ run: WritebackRun; targetPath: string; title: string } | null>
  onOpenWritebackRun?: (runId: string) => void
  onOpenRoutingSettings: () => void
  onOpenAuthGuard?: () => void
  onNotifyToast: (msg: string, actionLabel?: string, onAction?: () => void) => void
  onAskSelectionFromFab: (overrideQuote?: string) => void
}

function getSlotLabel(config: AppConfig | null, slot: LLMTaskSlot): string {
  if (!config) return '未配置'
  const pid = config.task_routes?.[slot] || config.default_profile_id
  const prof = config.llm_profiles?.find((p) => p.id === pid) || config.llm_profiles?.[0]
  return prof ? prof.name : '未配置'
}

function computeElapsedSec(meta: QAMessageMeta | undefined, nowMs: number, fallbackCreatedAt?: string): number {
  const iso = meta?.started_at || fallbackCreatedAt || ''
  if (!iso) return typeof meta?.elapsed_sec === 'number' ? meta.elapsed_sec : 0
  const ts = Date.parse(iso)
  if (Number.isNaN(ts)) return typeof meta?.elapsed_sec === 'number' ? meta.elapsed_sec : 0
  return Math.max(0, Math.floor((nowMs - ts) / 1000))
}

function syncTextareaHeight(
  el: HTMLTextAreaElement | null,
  minHeight: number,
  maxHeight: number
): void {
  if (!el) return
  if (!el.value) {
    const res = computeAutoGrowHeight({
      scrollHeight: minHeight,
      minHeight,
      maxHeight,
      isEmpty: true,
    })
    el.style.height = `${res.height}px`
    el.style.overflowY = res.overflowY
    return
  }
  // Reset to 0px so scrollHeight measures exact wrapped text + vertical padding
  // without being inflated by rows attribute or prior inline height.
  el.style.height = '0px'
  const res = computeAutoGrowHeight({
    scrollHeight: el.scrollHeight,
    minHeight,
    maxHeight,
    isEmpty: false,
  })
  el.style.height = `${res.height}px`
  el.style.overflowY = res.overflowY
}

export function UnifiedDeskModal({
  modalMode,
  onChangeModalMode,
  hasReturnAnchor = false,
  onReturnToQaAnchor,
  config,
  scopeType,
  scopeId,
  wikiId,
  wikiName,
  hasZgIndex,
  linkedWikis = [],
  scopeLabel,
  currentPagePath,
  currentPageTitle,
  filingContext,
  initialQuery = '',
  initialQueryCounter = 0,
  pendingQuote,
  pendingQuestion,
  autoSubmitPendingQuestion = false,
  presets,
  activeThread,
  threads,
  activeTasks,
  coarseSelection,
  onClearQuote,
  onClearPendingQuestion,
  onSelectThread,
  onDeleteThread,
  onThreadUpdated,
  onActiveTasksChange,
  onBgStatusChange,
  onNavigateWikilink,
  onResolveWikilink,
  onOpenFilingLink,
  onOpenCrossWikiLink,
  onOpenWritebackMessage,
  onOpenWritebackThread,
  onQuickSaveThread,
  onOpenWritebackRun,
  onOpenRoutingSettings,
  onOpenAuthGuard,
  onNotifyToast,
  onAskSelectionFromFab,
}: UnifiedDeskModalProps) {
  const tapSelectionRef = useRef<{ text: string; ts: number } | null>(null)
  const modalSelectionBarRef = useRef<HTMLDivElement>(null)
  const modalPopupInteractingRef = useRef(false)
  const modalPopupResetTimerRef = useRef<number | null>(null)
  const modalTapSelectionRef = useRef<{ text: string; ts: number } | null>(null)
  const [modalTouchSelection, setModalTouchSelection] = useState('')
  const [modalDesktopPopup, setModalDesktopPopup] = useState<{
    text: string
    x: number
    y: number
  } | null>(null)
  const [modalCopied, setModalCopied] = useState(false)
  const [composerInput, setComposerInput] = useState('')
  const [searchMode, setSearchMode] = useState<'auto' | 'zg' | 'lexical'>('auto')
  const [searchLoading, setSearchLoading] = useState(false)
  const [searchResult, setSearchResult] = useState<WikiSearchResponse | null>(null)
  const [searchError, setSearchError] = useState<string | null>(null)
  const [hitsExpandedOverride, setHitsExpandedOverride] = useState<boolean | null>(null)

  const [includeCurrentPage, setIncludeCurrentPage] = useState(true)
  const [federatedOverrideByWiki, setFederatedOverrideByWiki] = useState<Record<string, boolean>>({})
  const hasLinkedWikis = Boolean(wikiId) && linkedWikis.length > 0
  const effectiveFederated = hasLinkedWikis && (federatedOverrideByWiki[wikiId] ?? true)
  const linkedWikiIdsKey = linkedWikis.map((w) => w.id).join(',')
  const [composerMode, setComposerMode] = useState<QAMode>('qa')
  const [modePickerOpen, setModePickerOpen] = useState(false)
  const [expandedCits, setExpandedCits] = useState<Record<string, boolean>>({})
  const [quickSavingThread, setQuickSavingThread] = useState(false)
  const [quickSavedBanner, setQuickSavedBanner] = useState<{
    runId: string
    title: string
    targetPath: string
  } | null>(null)

  // Opt-in firsthand ir-materials + invest-db state
  const [attachedIrCodes, setAttachedIrCodes] = useState<string[]>([])
  const [irSuggestion, setIrSuggestion] = useState<IrSuggestion | null>(null)
  const [dismissedIrKey, setDismissedIrKey] = useState('')
  const [activeIrJob, setActiveIrJob] = useState<IrDownloadJob | null>(null)
  const [irDownloadAutoContinue, setIrDownloadAutoContinue] = useState(true)
  const [dlSymbol, setDlSymbol] = useState('')
  const [dlMode, setDlMode] = useState<'prepare' | 'filings' | 'transcript'>('prepare')
  const [dlYear, setDlYear] = useState('')
  const [dlPeriod, setDlPeriod] = useState('')
  const [dlFilingKind, setDlFilingKind] = useState('annual')
  const [dlIncludeBundle, setDlIncludeBundle] = useState(false)
  const [irDlStarting, setIrDlStarting] = useState(false)

  // Live streaming state keyed by threadId (or temp key while starting) so minimizing NEVER aborts
  const [liveStreams, setLiveStreams] = useState<
    Record<
      string,
      {
        text: string
        citations: QACitation[]
        mode: QAMode
        meta: QAMessageMeta
        messageId?: string
        modelLabel?: string
        question?: string
        quote?: string
        error?: string | null
      }
    >
  >({})
  const [webRouteError, setWebRouteError] = useState<string | null>(null)
  const [cancellingIds, setCancellingIds] = useState<Record<string, boolean>>({})
  const [unreadDone, setUnreadDone] = useState<UnreadDoneItem[]>([])
  const [multiListOpen, setMultiListOpen] = useState(false)
  const [mobileHistoryOpen, setMobileHistoryOpen] = useState(false)
  const [viewportWidth, setViewportWidth] = useState<number>(() =>
    typeof window !== 'undefined' ? window.innerWidth : 1280
  )
  const [isCoarsePointer, setIsCoarsePointer] = useState<boolean>(() =>
    typeof window !== 'undefined' && typeof window.matchMedia === 'function'
      ? window.matchMedia('(pointer: coarse), (any-pointer: coarse)').matches
      : false
  )
  const [visualViewportRect, setVisualViewportRect] = useState<{
    height: number
    offsetTop: number
  } | null>(null)
  const visualViewportHeight = visualViewportRect?.height ?? null
  const [nowMs, setNowMs] = useState(() => Date.now())
  const [notifPerm, setNotifPerm] = useState<string>(() =>
    typeof window !== 'undefined' && 'Notification' in window ? Notification.permission : 'unsupported'
  )

  const composerInputRef = useRef<HTMLTextAreaElement>(null)
  const scrollBodyRef = useRef<HTMLDivElement>(null)
  const hitsSectionRef = useRef<HTMLElement>(null)
  const streamEndRef = useRef<HTMLDivElement>(null)
  const backdropPointerDownRef = useRef(false)
  const abortMapRef = useRef<Record<string, AbortController>>({})
  const modalModeRef = useRef(modalMode)
  modalModeRef.current = modalMode
  const activeThreadRef = useRef(activeThread)
  activeThreadRef.current = activeThread
  const prevRunningIdsRef = useRef<Set<string>>(new Set())

  const isOpen = modalMode === 'maximized'

  // Keep a 1s clock while any message/task is running
  const hasAnyRunning = useMemo(() => {
    if (Object.keys(liveStreams).length > 0) return true
    if (activeTasks.length > 0) return true
    if (activeIrJob && activeIrJob.status === 'running') return true
    if (quickSavingThread) return true
    return Boolean(activeThread?.messages?.some((m) => m.role === 'assistant' && m.status === 'running'))
  }, [liveStreams, activeTasks, activeIrJob, quickSavingThread, activeThread])

  useEffect(() => {
    if (!hasAnyRunning) return
    const timer = window.setInterval(() => setNowMs(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [hasAnyRunning])

  // Sync external initialQuery triggers (e.g. tag search / missing wikilink)
  useEffect(() => {
    if (initialQueryCounter > 0) {
      setComposerInput(initialQuery)
      setHitsExpandedOverride(null)
      if (initialQuery.trim()) {
        onSelectThread(null)
      }
      window.setTimeout(() => {
        composerInputRef.current?.focus()
        composerInputRef.current?.select()
      }, 60)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialQueryCounter])

  const clearModalSelectionUi = useCallback(() => {
    if (modalPopupResetTimerRef.current !== null) {
      window.clearTimeout(modalPopupResetTimerRef.current)
      modalPopupResetTimerRef.current = null
    }
    modalPopupInteractingRef.current = false
    modalTapSelectionRef.current = null
    setModalTouchSelection('')
    setModalDesktopPopup(null)
  }, [])

  const handleDismissModalSelection = useCallback(() => {
    clearModalSelectionUi()
    window.getSelection()?.removeAllRanges()
  }, [clearModalSelectionUi])

  const handleApplyModalSelectionQuote = useCallback(
    (rawQuote: string) => {
      clearModalSelectionUi()
      const clipped = normalizeSelectionQuote(rawQuote)
      if (!clipped) return
      window.getSelection()?.removeAllRanges()
      onAskSelectionFromFab(clipped)
      composerInputRef.current?.focus()
    },
    [clearModalSelectionUi, onAskSelectionFromFab]
  )

  const handleCopyModalSelection = useCallback(async () => {
    if (!modalDesktopPopup?.text) return
    try {
      await navigator.clipboard.writeText(modalDesktopPopup.text)
      setModalCopied(true)
      window.setTimeout(() => setModalCopied(false), 1200)
    } catch {
      // ignore clipboard errors
    }
  }, [modalDesktopPopup?.text])

  // Clear unread badge and reset transient popovers when modal opens/closes
  useEffect(() => {
    if (!isOpen) {
      setMobileHistoryOpen(false)
      clearModalSelectionUi()
      return
    }
    setMultiListOpen(false)
    clearModalSelectionUi()
    if (activeThread?.id) {
      setUnreadDone((prev) => prev.filter((item) => item.threadId !== activeThread.id))
    }
    window.setTimeout(() => {
      composerInputRef.current?.focus({ preventScroll: true })
    }, 60)
  }, [isOpen, activeThread?.id, clearModalSelectionUi])

  useEffect(() => {
    if (mobileHistoryOpen) {
      clearModalSelectionUi()
    }
  }, [mobileHistoryOpen, clearModalSelectionUi])

  // Reactive viewport width and coarse pointer detection (supports iPad rotation & split view)
  useEffect(() => {
    if (typeof window === 'undefined') return
    const updateViewport = () => setViewportWidth(window.innerWidth)
    window.addEventListener('resize', updateViewport)
    window.addEventListener('orientationchange', updateViewport)

    const mq =
      typeof window.matchMedia === 'function'
        ? window.matchMedia('(pointer: coarse), (any-pointer: coarse)')
        : null
    const updatePointer = () => {
      if (mq) setIsCoarsePointer(mq.matches)
    }
    if (mq) {
      setIsCoarsePointer(mq.matches)
      if (typeof mq.addEventListener === 'function') {
        mq.addEventListener('change', updatePointer)
      } else {
        mq.addListener(updatePointer)
      }
    }
    return () => {
      window.removeEventListener('resize', updateViewport)
      window.removeEventListener('orientationchange', updateViewport)
      if (mq) {
        if (typeof mq.removeEventListener === 'function') {
          mq.removeEventListener('change', updatePointer)
        } else {
          mq.removeListener(updatePointer)
        }
      }
    }
  }, [])

  // Clear unread if activeThread finishes while visible
  useEffect(() => {
    if (!activeThread?.id || !isOpen) return
    setUnreadDone((prev) => prev.filter((item) => item.threadId !== activeThread.id))
  }, [activeThread?.id, isOpen])

  // Keyboard shortcut: Escape minimizes while keeping active streams alive
  useEffect(() => {
    if (!isOpen) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault()
        const hasSession = Boolean(activeThreadRef.current || Object.keys(liveStreams).length > 0 || activeTasks.length > 0)
        onChangeModalMode(hasSession ? 'minimized' : 'closed')
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [isOpen, onChangeModalMode, liveStreams, activeTasks.length])

  // Live debounced local wiki search (only before starting/entering a session)
  useEffect(() => {
    if (!isOpen || !wikiId || Boolean(activeThread) || Object.keys(liveStreams).length > 0) return
    const q = composerInput.trim()
    if (!q) {
      setSearchResult(null)
      setSearchError(null)
      return
    }
    let cancelled = false
    const timer = window.setTimeout(async () => {
      setSearchLoading(true)
      setSearchError(null)
      try {
        const res = await api.searchWiki(wikiId, q, searchMode, 12, effectiveFederated)
        if (!cancelled) setSearchResult(res)
      } catch (err) {
        if (!cancelled) setSearchError(err instanceof Error ? err.message : '检索失败')
      } finally {
        if (!cancelled) setSearchLoading(false)
      }
    }, 180)
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [isOpen, wikiId, composerInput, searchMode, effectiveFederated, linkedWikiIdsKey, activeThread, liveStreams])

  // Track active background polling for recovered GD/T3 tasks without an active local SSE
  useEffect(() => {
    const runningWithoutLocal = activeTasks.filter((t) => !abortMapRef.current[t.thread_id])
    const activeRunningOnThread =
      activeThread?.id &&
      !abortMapRef.current[activeThread.id] &&
      activeThread.messages?.some((m) => m.role === 'assistant' && m.status === 'running')

    if (runningWithoutLocal.length === 0 && !activeRunningOnThread) return

    const timer = window.setInterval(async () => {
      try {
        const res = await api.listActiveQA()
        const nextTasks = res.tasks || []
        const prevIds = prevRunningIdsRef.current
        const nextIds = new Set(nextTasks.map((t) => t.thread_id))

        // Detect newly finished tasks that were running previously
        for (const oldTid of prevIds) {
          if (!nextIds.has(oldTid)) {
            await onThreadUpdated(oldTid).catch(() => {})
            const prevTask = activeTasks.find((t) => t.thread_id === oldTid)
            const labelTitle = prevTask?.thread_title || '外网深挖研究'
            if (modalModeRef.current !== 'maximized') {
              setUnreadDone((prev) =>
                prev.some((x) => x.threadId === oldTid) ? prev : [{ threadId: oldTid, title: labelTitle }, ...prev]
              )
              onNotifyToast(`已完成：${labelTitle}`, '立即查看', () => {
                onSelectThread(oldTid)
                onChangeModalMode('maximized')
              })
              if (
                typeof document !== 'undefined' &&
                document.hidden &&
                'Notification' in window &&
                Notification.permission === 'granted'
              ) {
                const n = new Notification('AI Desk 研究已完成', {
                  body: labelTitle,
                })
                n.onclick = () => {
                  window.focus()
                  onSelectThread(oldTid)
                  onChangeModalMode('maximized')
                  n.close()
                }
              }
            }
          }
        }
        prevRunningIdsRef.current = nextIds
        onActiveTasksChange(nextTasks)

        if (activeRunningOnThread && activeThread?.id) {
          await onThreadUpdated(activeThread.id).catch(() => {})
        }
      } catch {
        // silent retry
      }
    }, 2000)
    return () => window.clearInterval(timer)
  }, [
    activeTasks,
    activeThread,
    onActiveTasksChange,
    onThreadUpdated,
    onNotifyToast,
    onSelectThread,
    onChangeModalMode,
  ])

  useEffect(() => {
    prevRunningIdsRef.current = new Set(activeTasks.map((t) => t.thread_id))
  }, [activeTasks])

  // Notify parent views of background status dot
  const runningBadgeItems: BackgroundTaskItem[] = useMemo(() => {
    const byTid = new Map<string, BackgroundTaskItem>()
    for (const t of activeTasks) {
      byTid.set(t.thread_id, {
        messageId: t.message_id,
        threadId: t.thread_id,
        title: t.thread_title || '研究任务',
        stage: String(t.meta?.stage || 'running'),
        elapsedSec: computeElapsedSec(t.meta, nowMs, t.created_at),
      })
    }
    for (const [k, ls] of Object.entries(liveStreams)) {
      if (k.startsWith('pending:')) continue
      byTid.set(k, {
        messageId: ls.messageId || k,
        threadId: k,
        title: (activeThread?.id === k ? activeThread.title : ls.question) || '研究任务',
        stage: String(ls.meta?.stage || 'running'),
        elapsedSec: computeElapsedSec(ls.meta, nowMs),
      })
    }
    if (activeIrJob && activeIrJob.status === 'running') {
      byTid.set(`ir:${activeIrJob.id}`, {
        messageId: activeIrJob.id,
        threadId: activeThread?.id || '',
        title: `拉取 ${activeIrJob.code} 一手材料`,
        stage: activeIrJob.stage === 'indexing' ? 'indexing' : 'downloading',
        elapsedSec: computeElapsedSec({ started_at: activeIrJob.started_at }, nowMs),
      })
    }
    if (quickSavingThread) {
      byTid.set('wb:quick-save', {
        messageId: 'wb:quick-save',
        threadId: activeThread?.id || '',
        title: '正在总结保存整场对话',
        stage: 'preparing',
        elapsedSec: 0,
      })
    }
    return Array.from(byTid.values())
  }, [activeTasks, liveStreams, activeIrJob, quickSavingThread, nowMs, activeThread])

  const minimizedThreadInfo = useMemo(() => {
    if (!activeThread || modalMode !== 'minimized') return null
    return { threadId: activeThread.id, title: activeThread.title || '上次对话' }
  }, [activeThread, modalMode])

  const bgSummary = useMemo(
    () => resolveActiveBackgroundSummary(runningBadgeItems, minimizedThreadInfo, unreadDone),
    [runningBadgeItems, minimizedThreadInfo, unreadDone]
  )

  useEffect(() => {
    onBgStatusChange?.(bgSummary.visible ? bgSummary.level : 'idle')
  }, [bgSummary.visible, bgSummary.level, onBgStatusChange])

  const notifyCompletionIfHidden = useCallback(
    (tid: string, title: string) => {
      if (modalModeRef.current === 'maximized') {
        if (activeThreadRef.current?.id === tid) return
      }
      setUnreadDone((prev) =>
        prev.some((x) => x.threadId === tid) ? prev : [{ threadId: tid, title }, ...prev]
      )
      onNotifyToast(`研究已完成：${title}`, '立即查看', () => {
        onSelectThread(tid)
        onChangeModalMode('maximized')
      })
      if (
        typeof document !== 'undefined' &&
        document.hidden &&
        'Notification' in window &&
        Notification.permission === 'granted'
      ) {
        const n = new Notification('AI Desk 研究已完成', { body: title })
        n.onclick = () => {
          window.focus()
          onSelectThread(tid)
          onChangeModalMode('maximized')
          n.close()
        }
      }
    },
    [onNotifyToast, onSelectThread, onChangeModalMode]
  )

  const sendTurn = useCallback(
    async (opts: {
      question: string
      mode: QAMode
      quote?: string
      presetId?: string
      threadId?: string | null
      profileId?: string
      newThread?: boolean
      irCodesOverride?: string[]
    }) => {
      const qText = opts.question.trim()
      if (!qText && !opts.presetId) return
      if (!scopeId) return

      setWebRouteError(null)
      clearModalSelectionUi()
      const usedQuote = (opts.quote ?? pendingQuote).trim()
      const targetThreadId = opts.newThread ? null : (opts.threadId ?? activeThread?.id ?? null)
      const displayQ = qText || presets.find((p) => p.id === opts.presetId)?.label || '执行分析'
      const effectiveIrCodes =
        scopeType === 'wiki' ? (opts.irCodesOverride ?? attachedIrCodes) : []

      if (opts.mode === 'overview') {
        setHitsExpandedOverride(null)
      } else {
        setHitsExpandedOverride(false)
      }
      setComposerInput('')
      onClearQuote()

      const tempKey = targetThreadId || `pending:${Date.now()}`
      const ctrl = new AbortController()
      abortMapRef.current[tempKey] = ctrl
      let resolvedTid = targetThreadId || ''

      setLiveStreams((prev) => ({
        ...prev,
        [tempKey]: {
          text: '',
          citations: [],
          mode: opts.mode,
          meta: {
            stage: opts.mode === 'research' ? 'starting' : 'running',
            started_at: new Date().toISOString(),
            allow_web: opts.mode === 'research',
          },
          question: displayQ,
          quote: usedQuote,
          error: null,
        },
      }))

      try {
        await api.askQAStream(
          {
            scope_type: scopeType,
            scope_id: scopeId,
            wiki_id: scopeType === 'inbox' ? wikiId || undefined : undefined,
            page_path: currentPagePath,
            quote: usedQuote,
            question: qText || undefined,
            preset: opts.presetId,
            include_current_page: scopeType === 'wiki' ? includeCurrentPage : undefined,
            thread_id: targetThreadId,
            profile_id: opts.profileId,
            mode: opts.mode,
            allow_web: opts.mode === 'research' ? true : undefined,
            filing_path: scopeType === 'filing' ? filingContext?.filingPath : undefined,
            page_number:
              scopeType === 'filing' && filingContext?.pageNumber && filingContext.pageNumber > 0
                ? filingContext.pageNumber
                : undefined,
            entity_path: scopeType === 'filing' ? filingContext?.entityPath || undefined : undefined,
            ir_codes: effectiveIrCodes.length > 0 ? effectiveIrCodes : undefined,
            federated: effectiveFederated,
          },
          {
            onMeta: (meta) => {
              resolvedTid = meta.thread_id
              if (tempKey !== resolvedTid) {
                abortMapRef.current[resolvedTid] = ctrl
                delete abortMapRef.current[tempKey]
              }
              setLiveStreams((prev) => {
                const next = { ...prev }
                const cur = next[tempKey] || next[resolvedTid]
                delete next[tempKey]
                next[resolvedTid] = {
                  text: cur?.text || '',
                  citations: meta.citations || [],
                  mode: meta.mode || opts.mode,
                  meta: { ...(cur?.meta || {}), ...(meta.meta || {}), protocol: meta.protocol },
                  messageId: meta.message_id,
                  modelLabel: meta.model_label,
                  question: displayQ,
                  quote: usedQuote,
                  error: null,
                }
                return next
              })
              if (!targetThreadId && modalModeRef.current !== 'minimized' && modalModeRef.current !== 'closed') {
                onSelectThread(resolvedTid)
              }
            },
            onStatus: (st) => {
              const key = st.thread_id || resolvedTid || tempKey
              setLiveStreams((prev) => {
                const cur = prev[key]
                if (!cur) return prev
                return {
                  ...prev,
                  [key]: {
                    ...cur,
                    messageId: st.message_id || cur.messageId,
                    meta: {
                      ...cur.meta,
                      stage: st.stage,
                      queue_waiting: st.queue_waiting,
                      active_slots: st.active_slots,
                      total_slots: st.total_slots,
                      gd_job_id: st.gd_job_id || cur.meta.gd_job_id,
                      model: st.model || cur.meta.model,
                      elapsed_sec: st.elapsed_sec,
                      can_answer_now: st.can_answer_now ?? cur.meta.can_answer_now,
                      tool_trace: st.tool_trace ?? cur.meta.tool_trace,
                    },
                  },
                }
              })
            },
            onDelta: (delta) => {
              const key = resolvedTid || tempKey
              setLiveStreams((prev) => {
                const cur = prev[key]
                if (!cur) return prev
                return { ...prev, [key]: { ...cur, text: cur.text + delta } }
              })
            },
            onDone: (done) => {
              resolvedTid = done.thread_id
            },
            onError: (err) => {
              const key = resolvedTid || tempKey
              setLiveStreams((prev) => {
                const cur = prev[key]
                if (!cur) return prev
                return { ...prev, [key]: { ...cur, error: err } }
              })
            },
          },
          ctrl.signal
        )

        if (resolvedTid) {
          await onThreadUpdated(resolvedTid)
          if (opts.mode === 'research') {
            notifyCompletionIfHidden(resolvedTid, displayQ.slice(0, 28))
          }
          const activeRes = await api.listActiveQA().catch(() => null)
          if (activeRes) onActiveTasksChange(activeRes.tasks || [])
        }
      } catch (err) {
        const errMsg = err instanceof Error ? err.message : '请求失败'
        if ((err as Error).name !== 'AbortError') {
          if (opts.mode === 'research' && errMsg.includes('联网')) {
            setWebRouteError(errMsg)
          } else {
            onNotifyToast(`请求失败：${errMsg}`)
          }
          if (resolvedTid) {
            await onThreadUpdated(resolvedTid).catch(() => {})
          }
        }
      } finally {
        const finalKey = resolvedTid || tempKey
        delete abortMapRef.current[tempKey]
        delete abortMapRef.current[finalKey]
        setLiveStreams((prev) => {
          const next = { ...prev }
          delete next[tempKey]
          delete next[finalKey]
          return next
        })
      }
    },
    [
      scopeType,
      scopeId,
      wikiId,
      currentPagePath,
      pendingQuote,
      activeThread?.id,
      presets,
      includeCurrentPage,
      attachedIrCodes,
      effectiveFederated,
      filingContext,
      onClearQuote,
      clearModalSelectionUi,
      onSelectThread,
      onThreadUpdated,
      onActiveTasksChange,
      onNotifyToast,
      notifyCompletionIfHidden,
    ]
  )

  // Incoming pendingQuestion (auto-submit for home natural-language QA, prefill for filing annotations)
  useEffect(() => {
    const trimmed = (pendingQuestion || '').trim()
    if (!trimmed) return
    if (autoSubmitPendingQuestion && scopeId) {
      setComposerMode('qa')
      setComposerInput('')
      onClearPendingQuestion?.()
      void sendTurn({
        question: trimmed,
        mode: 'qa',
        newThread: true,
      })
      return
    }
    setComposerInput(pendingQuestion || '')
    onClearPendingQuestion?.()
    window.setTimeout(() => composerInputRef.current?.focus(), 80)
  }, [pendingQuestion, autoSubmitPendingQuestion, scopeId, onClearPendingQuestion, sendTurn])

  // Proactive local ir-materials / invest-db detection (never auto-attaches without user consent)
  const effectiveIrProbeQuery = useMemo(() => {
    const typed = composerInput.trim()
    if (typed) return typed
    const firstUserMsg = activeThread?.messages?.find((m) => m.role === 'user')?.content || ''
    return firstUserMsg || activeThread?.title || ''
  }, [composerInput, activeThread?.messages, activeThread?.title])

  useEffect(() => {
    if (!isOpen || scopeType !== 'wiki' || !wikiId) {
      return
    }
    if (!effectiveIrProbeQuery && !currentPagePath) {
      setIrSuggestion(null)
      return
    }
    let cancelled = false
    const timer = window.setTimeout(async () => {
      try {
        const res = await api.suggestIrMaterials({
          query: effectiveIrProbeQuery,
          wikiId,
          pagePath: currentPagePath,
        })
        if (cancelled) return
        if (res.detected && res.code) {
          setIrSuggestion(res)
          if (res.suggested_download) {
            setDlSymbol(res.suggested_download.symbol || res.symbol || res.code)
            setDlMode(res.suggested_download.mode)
            setDlYear(res.suggested_download.year ? String(res.suggested_download.year) : '')
            setDlPeriod(res.suggested_download.period || '')
            setDlFilingKind(res.suggested_download.filing_kind || 'annual')
            setDlIncludeBundle(Boolean(res.suggested_download.include_bundle))
          } else {
            setDlSymbol(res.symbol || res.code)
          }
        } else {
          setIrSuggestion(null)
        }
      } catch {
        // non-blocking proactive hint
      }
    }, 260)
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [isOpen, scopeType, wikiId, effectiveIrProbeQuery, currentPagePath])

  // Poll async data-pipeline download job and auto-continue Q&A when ready
  useEffect(() => {
    if (!activeIrJob || activeIrJob.status !== 'running') return
    let cancelled = false
    const timer = window.setInterval(async () => {
      try {
        const res = await api.getIrJob(activeIrJob.id)
        if (cancelled) return
        const nextJob = res.job
        setActiveIrJob(nextJob)
        if (nextJob.status === 'done') {
          const nextCodes = attachedIrCodes.includes(nextJob.code)
            ? attachedIrCodes
            : [...attachedIrCodes, nextJob.code]
          setAttachedIrCodes(nextCodes)
          if (nextJob.inventory && nextJob.inventory.detected) {
            setIrSuggestion(nextJob.inventory)
          }
          if (modalModeRef.current !== 'maximized') {
            onNotifyToast(`已拉取 ${nextJob.code} 一手材料`, '立即查看', () => {
              onChangeModalMode('maximized')
            })
          } else {
            onNotifyToast(`已拉取 ${nextJob.code} 一手材料并挂载`)
          }
          if (irDownloadAutoContinue) {
            const baseQ =
              composerInput.trim() ||
              activeThreadRef.current?.messages?.find((m) => m.role === 'user')?.content ||
              activeThreadRef.current?.title ||
              ''
            if (baseQ) {
              void sendTurn({
                question: activeThreadRef.current
                  ? `已完成 ${nextJob.code} 一手材料拉取并授权关联，请结合刚下载的财报/电话会与 invest-db 数据补充回答上述问题：${baseQ}`
                  : baseQ,
                mode: activeThreadRef.current ? 'qa' : 'overview',
                newThread: !activeThreadRef.current,
                irCodesOverride: nextCodes,
              })
            }
          }
        } else if (nextJob.status === 'error') {
          onNotifyToast(`拉取 ${nextJob.code} 失败：${nextJob.error || '请检查参数或网络'}`)
        }
      } catch {
        // silent retry
      }
    }, 1500)
    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
  }, [
    activeIrJob,
    attachedIrCodes,
    irDownloadAutoContinue,
    composerInput,
    sendTurn,
    onNotifyToast,
    onChangeModalMode,
  ])

  const handleAttachIrAndQuery = (code: string) => {
    const nextCodes = attachedIrCodes.includes(code) ? attachedIrCodes : [...attachedIrCodes, code]
    setAttachedIrCodes(nextCodes)
    if (activeThread) {
      const firstQ = activeThread.messages?.find((m) => m.role === 'user')?.content || activeThread.title
      void sendTurn({
        question: `请结合已授权关联的 ${code} 本机一手财报、电话会与 invest-db 财务数据，补充核验并回答：${firstQ}`,
        mode: 'qa',
        irCodesOverride: nextCodes,
      })
    } else if (composerInput.trim()) {
      scrollBodyRef.current?.scrollTo({ top: 0, behavior: 'smooth' })
      void sendTurn({
        question: composerInput.trim(),
        mode: composerMode === 'research' ? 'research' : 'overview',
        newThread: true,
        irCodesOverride: nextCodes,
      })
    }
  }

  const handleStartIrDownload = async () => {
    const sym = dlSymbol.trim() || irSuggestion?.symbol || irSuggestion?.code || ''
    if (!sym) return
    setIrDlStarting(true)
    try {
      const parsedYear = dlYear.trim() ? Number.parseInt(dlYear.trim(), 10) : null
      const res = await api.startIrDownload({
        symbol: sym,
        mode: dlMode,
        year: dlMode === 'filings' && parsedYear && !Number.isNaN(parsedYear) ? parsedYear : null,
        filing_kind: dlFilingKind,
        period: dlMode === 'transcript' ? dlPeriod.trim().toUpperCase() : '',
        include_bundle: dlMode === 'prepare' ? dlIncludeBundle : false,
      })
      setActiveIrJob(res.job)
    } catch (err) {
      onNotifyToast(err instanceof Error ? err.message : '启动拉取失败')
    } finally {
      setIrDlStarting(false)
    }
  }

  const handleCancelIrDownload = async () => {
    if (!activeIrJob) return
    try {
      const res = await api.cancelIrJob(activeIrJob.id)
      setActiveIrJob(res.job)
      onNotifyToast('已取消一手材料拉取')
    } catch (err) {
      onNotifyToast(err instanceof Error ? err.message : '取消失败')
    }
  }

  const handleComposerSubmit = () => {
    const q = composerInput.trim()
    if (!q) return
    if (!activeThread && !currentLive) {
      if (scopeType === 'wiki') {
        const nextMode = composerMode === 'research' ? 'research' : 'overview'
        if (nextMode === 'overview') {
          scrollBodyRef.current?.scrollTo({ top: 0, behavior: 'smooth' })
        }
        void sendTurn({
          question: q,
          mode: nextMode,
          newThread: true,
        })
      } else {
        void sendTurn({
          question: q,
          mode: composerMode === 'research' ? 'research' : 'qa',
          newThread: true,
        })
      }
      return
    }
    void sendTurn({
      question: q,
      mode: composerMode === 'overview' ? 'qa' : composerMode,
    })
  }

  const handleStartWebResearch = (topicOverride?: string) => {
    const baseQ =
      topicOverride ||
      composerInput.trim() ||
      activeThread?.messages?.find((m) => m.role === 'user')?.content ||
      activeThread?.title ||
      ''
    if (!baseQ) return
    setComposerMode('research')
    setHitsExpandedOverride(false)
    void sendTurn({
      question: topicOverride
        ? topicOverride
        : activeThread
          ? `基于上述库内预整合与缺口诊断，请联网查证并补齐完整时间轴、一手数据与出处：${baseQ}`
          : baseQ,
      mode: 'research',
      threadId: activeThread?.id || null,
    })
  }

  const handleAnswerNow = async (msgId: string) => {
    setCancellingIds((prev) => ({ ...prev, [`fast:${msgId}`]: true }))
    try {
      await api.answerNowQAMessage(msgId)
      onNotifyToast('已切入「立刻回答」模式')
    } catch (err) {
      onNotifyToast(err instanceof Error ? err.message : '切换立刻回答失败')
    } finally {
      setCancellingIds((prev) => ({ ...prev, [`fast:${msgId}`]: false }))
    }
  }

  const handleCancelMessage = async (msgId: string, tid: string) => {
    setCancellingIds((prev) => ({ ...prev, [msgId]: true }))
    try {
      await api.cancelQAMessage(msgId)
      await onThreadUpdated(tid)
      const activeRes = await api.listActiveQA().catch(() => null)
      if (activeRes) onActiveTasksChange(activeRes.tasks || [])
      onNotifyToast('已取消排队')
    } catch (err) {
      onNotifyToast(err instanceof Error ? err.message : '取消失败（可能已开始执行）')
    } finally {
      setCancellingIds((prev) => ({ ...prev, [msgId]: false }))
    }
  }

  const handleRetrySameRoute = (question: string, mode: 'qa' | 'research') => {
    const q = question.trim()
    if (!q) return
    setComposerMode(mode)
    void sendTurn({
      question: q,
      mode,
      threadId: activeThread?.id || null,
    })
  }

  const handleRetryWithPi = (question: string) => {
    const piProf = config?.llm_profiles?.find((p) => p.protocol === 'pi')
    if (!piProf) {
      onOpenRoutingSettings()
      return
    }
    setComposerMode('research')
    void sendTurn({
      question,
      mode: 'research',
      profileId: piProf.id,
    })
  }

  const handleRequestDesktopNotif = async () => {
    if (typeof window === 'undefined' || !('Notification' in window)) return
    const res = await Notification.requestPermission()
    setNotifPerm(res)
    if (res === 'granted') onNotifyToast('已开启后台完成后桌面提醒')
  }

  const handleJumpAndMinimize = (relPath: string) => {
    onNavigateWikilink(relPath)
  }

  const currentLive = activeThread?.id
    ? liveStreams[activeThread.id]
    : Object.entries(liveStreams).find(([k]) => k.startsWith('pending:'))?.[1]

  const messages = activeThread?.messages || []
  const completedTurnCount = messages.filter((m) => m.role === 'assistant' && m.status === 'done').length
  const firstAssistant = messages.find((m) => m.role === 'assistant')
  const overviewMsg = firstAssistant && firstAssistant.mode === 'overview' ? firstAssistant : null
  const otherMessages = overviewMsg ? messages.filter((m) => m.id !== overviewMsg.id && !(m.role === 'user' && m === messages[0])) : messages

  const hasMultiTurn = otherMessages.length > 0 || Boolean(currentLive && currentLive.mode !== 'overview')
  const isOverviewActive = Boolean(overviewMsg || currentLive?.mode === 'overview')
  const shouldShowHitsExpanded = resolveSearchHitsExpanded({
    hasSearchResult: Boolean(searchResult),
    userOverride: hitsExpandedOverride,
    hasMultiTurn,
  })

  const liveMode = currentLive?.mode ?? null
  const hasOverview = Boolean(overviewMsg)
  const otherMsgCount = otherMessages.length

  // Keep first-turn AI overview at top; only scroll to chat end on follow-up/QA/research turns
  useEffect(() => {
    const target = resolveDeskAutoScrollTarget({
      isOpen,
      isOverviewOnly: hasOverview && otherMsgCount === 0,
      hasMultiTurn,
      liveMode,
    })
    if (target === 'top') {
      scrollBodyRef.current?.scrollTo({ top: 0, behavior: 'smooth' })
    } else if (target === 'chat-end') {
      streamEndRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
    }
  }, [isOpen, activeThread?.id, hasOverview, otherMsgCount, hasMultiTurn, liveMode])

  const activeRouteLabel = getSlotLabel(config, composerMode)
  const researchRouteLabel = getSlotLabel(config, 'research')
  const overviewRouteLabel = getSlotLabel(config, 'overview')

  const hasSessionView = Boolean(activeThread || currentLive)
  const modalLayout = resolveUnifiedModalLayout({
    viewportWidth,
    isCoarsePointer,
    modalMode,
  })

  // Watch text selection inside the modal scroll stream so users can quote & follow up on mobile and desktop
  useEffect(() => {
    if (!isOpen) {
      clearModalSelectionUi()
      return
    }

    const scheduleInteractionReset = (delayMs: number) => {
      if (modalPopupResetTimerRef.current !== null) {
        window.clearTimeout(modalPopupResetTimerRef.current)
      }
      modalPopupResetTimerRef.current = window.setTimeout(() => {
        modalPopupResetTimerRef.current = null
        modalPopupInteractingRef.current = false
      }, delayMs)
    }

    const clearIfNotInteracting = () => {
      if (
        shouldDismissSelectionPopup({
          isCollapsed: true,
          isInteractingWithPopup: modalPopupInteractingRef.current,
        })
      ) {
        setModalTouchSelection('')
        setModalDesktopPopup(null)
      }
    }

    const inspectModalSelection = (showDesktopPopup: boolean) => {
      const container = scrollBodyRef.current
      if (!container) return
      const sel = window.getSelection()
      if (!sel || sel.isCollapsed || sel.rangeCount === 0) {
        clearIfNotInteracting()
        return
      }
      const range = sel.getRangeAt(0)
      if (!container.contains(range.commonAncestorContainer)) {
        clearIfNotInteracting()
        return
      }
      const activeEditableInsideContainer = Boolean(
        document.activeElement &&
          container.contains(document.activeElement) &&
          isEditableSelectionNode(document.activeElement)
      )
      if (
        activeEditableInsideContainer ||
        isEditableSelectionNode(range.commonAncestorContainer) ||
        isEditableSelectionNode(range.startContainer) ||
        isEditableSelectionNode(range.endContainer)
      ) {
        clearIfNotInteracting()
        return
      }
      const text = normalizeSelectionQuote(sel.toString())
      if (!text) {
        clearIfNotInteracting()
        return
      }
      if (modalLayout.useTouchFab) {
        setModalDesktopPopup(null)
        setModalTouchSelection(text)
      } else if (showDesktopPopup) {
        const rect = range.getBoundingClientRect()
        if (rect.width > 0 || rect.height > 0) {
          setModalTouchSelection('')
          setModalDesktopPopup({
            text,
            x: Math.min(window.innerWidth - 110, Math.max(90, rect.left + rect.width / 2)),
            y: Math.max(62, rect.top - 10),
          })
        }
      }
    }

    const onSelectionChange = () => {
      if (modalLayout.useTouchFab) {
        inspectModalSelection(false)
      } else {
        const sel = window.getSelection()
        if (
          shouldDismissSelectionPopup({
            isCollapsed: !sel || sel.isCollapsed,
            isInteractingWithPopup: modalPopupInteractingRef.current,
          })
        ) {
          setModalDesktopPopup(null)
        }
      }
    }

    const onMouseUp = (e: MouseEvent) => {
      if (isEventInsideElement(modalSelectionBarRef.current, e.target)) {
        scheduleInteractionReset(0)
        return
      }
      modalPopupInteractingRef.current = false
      inspectModalSelection(true)
    }

    const onTouchEnd = (e: TouchEvent) => {
      if (isEventInsideElement(modalSelectionBarRef.current, e.target)) {
        scheduleInteractionReset(450)
        return
      }
      modalPopupInteractingRef.current = false
      if (modalLayout.useTouchFab) {
        inspectModalSelection(false)
      }
    }

    const scroller = scrollBodyRef.current
    const onScroll = () => {
      setModalDesktopPopup(null)
    }

    document.addEventListener('selectionchange', onSelectionChange)
    document.addEventListener('mouseup', onMouseUp)
    document.addEventListener('touchend', onTouchEnd)
    scroller?.addEventListener('scroll', onScroll, { passive: true })
    return () => {
      if (modalPopupResetTimerRef.current !== null) {
        window.clearTimeout(modalPopupResetTimerRef.current)
        modalPopupResetTimerRef.current = null
      }
      document.removeEventListener('selectionchange', onSelectionChange)
      document.removeEventListener('mouseup', onMouseUp)
      document.removeEventListener('touchend', onTouchEnd)
      scroller?.removeEventListener('scroll', onScroll)
    }
  }, [isOpen, modalLayout.useTouchFab, clearModalSelectionUi])
  const isMobileSheet = modalLayout.isMobileSheet
  const canWritebackThread = Boolean(
    activeThread && messages.some((m) => m.role === 'assistant' && m.status === 'done')
  )

  useEffect(() => {
    if (
      typeof window === 'undefined' ||
      !isOpen ||
      !(isMobileSheet || modalLayout.useTouchFab) ||
      !window.visualViewport
    ) {
      setVisualViewportRect(null)
      return
    }
    const vv = window.visualViewport
    const syncVv = () => {
      setVisualViewportRect({
        height: Math.round(vv.height),
        offsetTop: Math.max(0, Math.round(vv.offsetTop || 0)),
      })
    }
    syncVv()
    vv.addEventListener('resize', syncVv)
    vv.addEventListener('scroll', syncVv)
    return () => {
      vv.removeEventListener('resize', syncVv)
      vv.removeEventListener('scroll', syncVv)
    }
  }, [isOpen, isMobileSheet, modalLayout.useTouchFab])

  const composerMinHeight = !isMobileSheet ? 40 : 28
  const composerMaxHeight = isMobileSheet
    ? Math.min(144, Math.max(88, Math.round((visualViewportHeight ?? 640) * 0.3)))
    : 168
  const hasPendingQuote = Boolean(pendingQuote)
  const viewportBox = resolveModalViewportBox({
    isMobileSheet,
    useTouchFab: modalLayout.useTouchFab,
    visualViewportHeight,
    visualViewportOffsetTop: visualViewportRect?.offsetTop ?? 0,
  })

  useLayoutEffect(() => {
    syncTextareaHeight(composerInputRef.current, composerMinHeight, composerMaxHeight)
  }, [
    composerInput,
    isOpen,
    viewportWidth,
    visualViewportHeight,
    activeThread?.id,
    hasPendingQuote,
    composerMinHeight,
    composerMaxHeight,
  ])

  const fabState = useMemo(
    () =>
      resolveMobileFabState({
        coarseSelection,
        scopeType,
        filingPageNumber: filingContext?.pageNumber,
        bgSummary,
        runningCount: runningBadgeItems.length,
        firstRunningElapsedSec: runningBadgeItems[0]?.elapsedSec || 0,
        hasReturnAnchor,
      }),
    [coarseSelection, scopeType, filingContext?.pageNumber, bgSummary, runningBadgeItems, hasReturnAnchor]
  )

  const handleStartNewSession = () => {
    onSelectThread(null)
    setComposerInput('')
    setSearchResult(null)
    setSearchError(null)
    setHitsExpandedOverride(null)
    setAttachedIrCodes([])
    setDismissedIrKey('')
    setQuickSavedBanner(null)
    setMobileHistoryOpen(false)
    window.setTimeout(() => composerInputRef.current?.focus(), 60)
  }

  useEffect(() => {
    setQuickSavedBanner(null)
  }, [activeThread?.id])

  const handleQuickSaveWholeThread = async () => {
    if (!activeThread || !onQuickSaveThread || quickSavingThread) return
    setQuickSavingThread(true)
    setQuickSavedBanner(null)
    try {
      const saved = await onQuickSaveThread(activeThread)
      if (saved) {
        setQuickSavedBanner({
          runId: saved.run.id,
          title: saved.title,
          targetPath: saved.targetPath,
        })
      }
    } finally {
      setQuickSavingThread(false)
    }
  }

  const renderResearchProgressCard = (
    meta: QAMessageMeta | undefined,
    msgId: string | undefined,
    tid: string,
    createdAt?: string,
    isLive?: boolean
  ) => {
    const elapsed = computeElapsedSec(meta, nowMs, createdAt)
    const info = formatResearchStatusLabel(meta, elapsed)
    return (
      <div
        className="rounded-xl border p-3.5 space-y-2.5 text-xs"
        style={{
          backgroundColor: 'var(--wd-surface-soft)',
          borderColor: info.isSlow ? 'rgba(245, 158, 11, 0.55)' : 'var(--wd-accent)',
        }}
      >
        <div className="flex items-start justify-between gap-2">
          <div className="flex items-center gap-2 font-semibold">
            {info.canCancel ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin text-amber-500" />
            ) : (
              <Globe className="h-3.5 w-3.5 animate-pulse" style={{ color: 'var(--wd-accent)' }} />
            )}
            <span>{info.headline}</span>
          </div>
          <span className="font-mono text-[11px] opacity-65 tabular-nums">{elapsed}s</span>
        </div>
        <div className="text-[11px] opacity-75">{info.detail}</div>
        {Array.isArray(meta?.tool_trace) && meta.tool_trace.length > 0 && (
          <div
            className="rounded-lg border px-2.5 py-1.5 font-mono text-[10px] opacity-75 space-y-0.5 max-h-20 overflow-y-auto"
            style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
          >
            {meta.tool_trace.map((line, i) => (
              <div key={`${i}-${line.slice(0, 12)}`} className="truncate">
                ▸ {line}
              </div>
            ))}
          </div>
        )}
        {info.slowHint && (
          <div className="flex items-start gap-1.5 rounded-lg bg-amber-500/10 px-2.5 py-1.5 text-[11px] text-amber-700 dark:text-amber-300">
            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            <span>{info.slowHint}</span>
          </div>
        )}
        <div className="flex flex-wrap items-center gap-2 pt-1">
          {msgId && (meta?.can_answer_now || elapsed >= 2) && (
            <button
              type="button"
              disabled={Boolean(cancellingIds[`fast:${msgId}`])}
              onClick={() => void handleAnswerNow(msgId)}
              className="inline-flex items-center gap-1 rounded-full border border-amber-400 bg-amber-50 px-2.5 py-1 text-[11px] font-bold text-amber-900 hover:bg-amber-100 disabled:opacity-50 dark:border-amber-700 dark:bg-amber-950/60 dark:text-amber-200"
            >
              <Zap className="h-3 w-3" />
              {cancellingIds[`fast:${msgId}`] ? '切换中…' : '立刻回答'}
            </button>
          )}
          <button
            type="button"
            onClick={() => onChangeModalMode('minimized')}
            className="rounded-lg border px-2.5 py-1 text-[11px] font-medium hover:bg-black/5"
            style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
          >
            先回正文阅读（后台继续查）
          </button>
          {info.canCancel && msgId && (
            <button
              type="button"
              disabled={Boolean(cancellingIds[msgId])}
              onClick={() => void handleCancelMessage(msgId, tid)}
              className="rounded-lg border border-rose-300 bg-rose-50 px-2.5 py-1 text-[11px] font-medium text-rose-700 hover:bg-rose-100 disabled:opacity-50"
            >
              {cancellingIds[msgId] ? '取消中…' : '取消排队'}
            </button>
          )}
          {notifPerm === 'default' && (
            <button
              type="button"
              onClick={() => void handleRequestDesktopNotif()}
              className="ml-auto flex items-center gap-1 rounded-lg px-2 py-1 text-[11px] opacity-70 hover:opacity-100"
            >
              <Bell className="h-3 w-3" />
              完成后桌面提醒
            </button>
          )}
          {isLive && meta?.protocol !== 'gemini_dock' && (
            <button
              type="button"
              onClick={() => abortMapRef.current[tid]?.abort()}
              className="ml-auto flex items-center gap-1 rounded-lg bg-rose-500 px-2 py-1 text-[11px] text-white"
            >
              <Square className="h-3 w-3" />
              停止
            </button>
          )}
        </div>
      </div>
    )
  }

  return (
    <>
      {/* Persistent Fullscreen Modal Layer (Hidden instead of unmounted when minimized/closed to keep streams alive) */}
      {isOpen && (
        <div
          data-wd-modal="true"
          className={`fixed z-50 flex items-stretch justify-center bg-black/40 backdrop-blur-[2px] ${
            viewportBox.backdropHeightPx !== null ? 'inset-x-0' : 'inset-0'
          } ${
            isMobileSheet
              ? 'p-0'
              : viewportBox.backdropHeightPx !== null
                ? 'px-2 sm:px-3'
                : 'p-2 sm:p-3'
          }`}
          style={
            viewportBox.backdropHeightPx !== null
              ? {
                  top: `${viewportBox.backdropTopPx ?? 0}px`,
                  height: `${viewportBox.backdropHeightPx}px`,
                  ...(viewportBox.backdropPaddingTopPx !== null
                    ? { paddingTop: `${viewportBox.backdropPaddingTopPx}px` }
                    : {}),
                  ...(viewportBox.backdropPaddingBottomPx !== null
                    ? { paddingBottom: `${viewportBox.backdropPaddingBottomPx}px` }
                    : {}),
                }
              : undefined
          }
          onPointerDown={(e) => {
            backdropPointerDownRef.current = e.target === e.currentTarget
          }}
          onClick={(e) => {
            if (backdropPointerDownRef.current && e.target === e.currentTarget) {
              const hasSession = Boolean(activeThread || runningBadgeItems.length > 0 || Object.keys(liveStreams).length > 0)
              onChangeModalMode(hasSession ? 'minimized' : 'closed')
            }
            backdropPointerDownRef.current = false
          }}
        >
          <div
            className={`flex w-full flex-col overflow-hidden transition-[border-radius,box-shadow] ${
              isMobileSheet
                ? 'rounded-none border-0 shadow-none h-[100dvh]'
                : 'h-full max-w-none rounded-2xl border shadow-2xl'
            }`}
            style={{
              backgroundColor: 'var(--wd-surface)',
              borderColor: 'var(--wd-border)',
              color: 'var(--wd-ink)',
              ...(viewportBox.cardHeightPx !== null
                ? { height: `${viewportBox.cardHeightPx}px` }
                : {}),
              ...(viewportBox.cardMaxHeightPx !== null
                ? { maxHeight: `${viewportBox.cardMaxHeightPx}px` }
                : {}),
              ...(isMobileSheet
                ? { paddingTop: 'env(safe-area-inset-top, 0px)' }
                : {}),
            }}
          >
            {/* Pure Header Bar (zero input; single unified composer sits at bottom) */}
            <div
              className="flex shrink-0 items-center justify-between gap-2 border-b px-3.5 py-2.5"
              style={{ borderColor: 'var(--wd-border)' }}
            >
              <div className="flex min-w-0 flex-1 items-center gap-2">
                {isMobileSheet && (
                  <button
                    type="button"
                    onClick={() => setMobileHistoryOpen((v) => !v)}
                    aria-label="打开历史会话"
                    className="relative inline-flex shrink-0 items-center gap-1 rounded-lg border px-2 py-1.5 text-xs font-medium hover:bg-black/5"
                    style={{ borderColor: 'var(--wd-border)' }}
                  >
                    <History className="h-3.5 w-3.5" />
                    <span className="font-mono text-[10px]">{threads.length}</span>
                    {runningBadgeItems.length > 0 && (
                      <span className="h-1.5 w-1.5 rounded-full animate-pulse bg-amber-500" />
                    )}
                  </button>
                )}
                {composerMode === 'research' ? (
                  <Globe className="h-4 w-4 shrink-0 text-sky-500" />
                ) : (
                  <Sparkles className="h-4 w-4 shrink-0 text-amber-500" />
                )}
                {isMobileSheet ? (
                  <button
                    type="button"
                    onClick={() => setMobileHistoryOpen(true)}
                    className="min-w-0 flex-1 truncate text-left text-sm font-semibold"
                  >
                    {activeThread?.title ||
                      currentLive?.question ||
                      (scopeType === 'wiki' ? `问 AI · ${wikiName}` : `问 AI · ${scopeLabel}`)}
                  </button>
                ) : (
                  <div className="min-w-0 flex-1 truncate text-sm font-semibold">
                    {activeThread?.title ||
                      currentLive?.question ||
                      (scopeType === 'wiki' ? `问 AI · ${wikiName}` : `问 AI · ${scopeLabel}`)}
                  </div>
                )}
              </div>

              <div className="flex shrink-0 items-center gap-1.5">
                {isMobileSheet && (
                  <button
                    type="button"
                    onClick={handleStartNewSession}
                    aria-label="新对话"
                    title="新对话"
                    className="shrink-0 rounded-lg border p-1.5 opacity-80 hover:bg-black/5"
                    style={{ borderColor: 'var(--wd-border)' }}
                  >
                    <Plus className="h-3.5 w-3.5" />
                  </button>
                )}

                {canWritebackThread && activeThread && (
                  <button
                    type="button"
                    disabled={quickSavingThread}
                    onClick={() => void handleQuickSaveWholeThread()}
                    title="一键总结整理整场对话并合规保存到 Wiki"
                    className="inline-flex shrink-0 items-center gap-1 rounded-lg border px-2 py-1.5 text-xs font-semibold hover:bg-black/5 disabled:opacity-60"
                    style={{
                      borderColor: 'var(--wd-accent)',
                      backgroundColor: 'var(--wd-accent-soft)',
                      color: 'var(--wd-accent)',
                    }}
                  >
                    {quickSavingThread ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Sparkles className="h-3.5 w-3.5" />
                    )}
                    <span className="hidden sm:inline">{quickSavingThread ? '总结保存中…' : '一键保存整场'}</span>
                    <span className="sm:hidden">{quickSavingThread ? '保存中' : '保存整场'}</span>
                  </button>
                )}

                <button
                  type="button"
                  onClick={() => {
                    const hasSession = Boolean(activeThread || runningBadgeItems.length > 0 || Object.keys(liveStreams).length > 0)
                    onChangeModalMode(hasSession ? 'minimized' : 'closed')
                  }}
                  aria-label="收起并保活对话"
                  title="收起并保活对话 (Esc)"
                  className="shrink-0 rounded-lg border p-1.5 opacity-75 hover:bg-black/5 hover:opacity-100"
                  style={{ borderColor: 'var(--wd-border)' }}
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>

            {/* Mode + Context Subbar */}
            <div
              className={
                isMobileSheet
                  ? 'wd-no-scrollbar flex shrink-0 items-center gap-1.5 overflow-x-auto whitespace-nowrap border-b px-3 py-2 text-[11px]'
                  : 'flex shrink-0 flex-wrap items-center justify-between gap-2 border-b px-3.5 py-2 text-[11px]'
              }
              style={{
                backgroundColor: 'var(--wd-surface-soft)',
                borderColor: 'var(--wd-border)',
                color: 'var(--wd-muted)',
              }}
            >
              <div className={isMobileSheet ? 'flex shrink-0 items-center gap-1.5' : 'flex flex-wrap items-center gap-1.5'}>
                <span
                  className="inline-flex shrink-0 items-center gap-1 rounded-full border px-2.5 py-0.5 font-medium"
                  style={
                    composerMode === 'research'
                      ? {
                          backgroundColor: 'rgba(14, 165, 233, 0.14)',
                          borderColor: 'rgba(14, 165, 233, 0.6)',
                          color: '#0284c7',
                        }
                      : {
                          backgroundColor: 'var(--wd-accent-soft)',
                          borderColor: 'var(--wd-accent)',
                          color: 'var(--wd-accent)',
                        }
                  }
                >
                  {composerMode === 'overview' && <Zap className="h-3 w-3" />}
                  {composerMode === 'qa' && <Sparkles className="h-3 w-3" />}
                  {composerMode === 'research' && <Globe className="h-3 w-3" />}
                  {composerMode === 'overview'
                    ? '快整合模式'
                    : composerMode === 'research'
                      ? '外网深挖 · 可切立刻回答'
                      : '深度思考 · 运行中可切立刻回答'}
                </span>

                <button
                  type="button"
                  onClick={() => setModePickerOpen((v) => !v)}
                  className="shrink-0 rounded-full border px-2 py-0.5 opacity-70 hover:opacity-100"
                  style={{ borderColor: 'var(--wd-border)' }}
                >
                  {modePickerOpen ? '收起' : '切换模式'}
                </button>

                {modePickerOpen &&
                  (['overview', 'qa', 'research'] as const).map((m) => {
                    const active = composerMode === m
                    return (
                      <button
                        key={m}
                        type="button"
                        onClick={() => {
                          setComposerMode(m)
                          setModePickerOpen(false)
                        }}
                        className="inline-flex shrink-0 items-center gap-1 rounded-full border px-2 py-0.5 font-medium transition-colors"
                        style={
                          active
                            ? {
                                backgroundColor: 'var(--wd-surface)',
                                borderColor: 'var(--wd-accent)',
                                color: 'var(--wd-accent)',
                              }
                            : { borderColor: 'var(--wd-border)' }
                        }
                      >
                        {m === 'overview' ? '库内快整合' : m === 'qa' ? '深度思考' : '外网深挖'}
                      </button>
                    )
                  })}

                <button
                  type="button"
                  onClick={onOpenRoutingSettings}
                  title="点击切换场景模型路由"
                  className="ml-1 shrink-0 truncate max-w-[160px] rounded px-1.5 py-0.5 opacity-75 hover:underline"
                >
                  {composerMode === 'overview'
                    ? overviewRouteLabel
                    : composerMode === 'research'
                      ? researchRouteLabel
                      : activeRouteLabel}
                </button>
              </div>

              <div className="flex shrink-0 items-center gap-1.5">
                {hasLinkedWikis && (
                  <button
                    type="button"
                    onClick={() =>
                      setFederatedOverrideByWiki((prev) => ({
                        ...prev,
                        [wikiId]: !effectiveFederated,
                      }))
                    }
                    title={
                      effectiveFederated
                        ? `当前联合参考库：${linkedWikis.map((w) => w.name).join('、')}（点击切换仅查当前库）`
                        : `点击同时联查参考库：${linkedWikis.map((w) => w.name).join('、')}`
                    }
                    className={`inline-flex shrink-0 items-center gap-1 rounded-full border px-2 py-0.5 font-medium transition-colors ${
                      effectiveFederated
                        ? 'border-amber-500/60 bg-amber-500/15 text-amber-700 dark:text-amber-300'
                        : 'border-dashed opacity-75 hover:opacity-100'
                    }`}
                    style={!effectiveFederated ? { borderColor: 'var(--wd-border)' } : undefined}
                  >
                    <span className="truncate max-w-[160px]">
                      {effectiveFederated
                        ? `🔗 + ${linkedWikis.length === 1 ? linkedWikis[0].name : `${linkedWikis.length} 个参考库`}`
                        : '+ 联查参考库'}
                    </span>
                  </button>
                )}
                {scopeType === 'wiki' &&
                  attachedIrCodes.map((code) => (
                    <button
                      key={code}
                      type="button"
                      onClick={() => setAttachedIrCodes((prev) => prev.filter((c) => c !== code))}
                      title={`点击移除一手资料库关联：${code}`}
                      className="inline-flex shrink-0 items-center gap-1 rounded-full border border-emerald-400/70 bg-emerald-500/10 px-2 py-0.5 font-medium text-emerald-700 dark:text-emerald-300"
                    >
                      <span>📄 一手库：{code}</span>
                      <X className="h-3 w-3" />
                    </button>
                  ))}
                {currentPagePath && (
                  <button
                    type="button"
                    onClick={() => setIncludeCurrentPage((v) => !v)}
                    className="inline-flex shrink-0 items-center gap-1 rounded-full border px-2 py-0.5 font-medium"
                    style={
                      includeCurrentPage
                        ? {
                            backgroundColor: 'var(--wd-accent-soft)',
                            borderColor: 'var(--wd-accent)',
                            color: 'var(--wd-accent)',
                          }
                        : { borderColor: 'var(--wd-border)', borderStyle: 'dashed' }
                    }
                  >
                    <span className="truncate max-w-[140px]">
                      {includeCurrentPage
                        ? scopeType === 'filing' && filingContext?.pageNumber
                          ? `📎 财报 p.${filingContext.pageNumber}`
                          : scopeType === 'inbox'
                            ? `📎 稿件：${scopeLabel}`
                            : `📎 ${currentPageTitle || scopeLabel}`
                        : '+ 带入当前页'}
                    </span>
                    {includeCurrentPage && <X className="h-3 w-3" />}
                  </button>
                )}
              </div>
            </div>

            {/* Body Split (Desktop History Sidebar in Maximized Mode / Mobile Overlay History Drawer) */}
            <div className="relative flex min-h-0 flex-1 overflow-hidden">
              {modalLayout.showDesktopHistorySidebar && (
                <aside
                  className="flex w-[220px] shrink-0 flex-col border-r p-2.5 overflow-y-auto space-y-2"
                  style={{
                    backgroundColor: 'var(--wd-surface-soft)',
                    borderColor: 'var(--wd-border)',
                  }}
                >
                  <button
                    type="button"
                    onClick={handleStartNewSession}
                    className="flex w-full items-center justify-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-semibold text-white"
                    style={{ backgroundColor: 'var(--wd-accent)' }}
                  >
                    <Plus className="h-3.5 w-3.5" />
                    新研究提问
                  </button>
                  <div className="px-1 pt-1 text-[10px] font-semibold uppercase tracking-wider opacity-55">
                    历史会话（{threads.length}）
                  </div>
                  <div className="space-y-1">
                    {threads.map((t) => {
                      const active = activeThread?.id === t.id
                      const running = runningBadgeItems.some((r) => r.threadId === t.id)
                      return (
                        <div
                          key={t.id}
                          className="group flex items-center gap-1 rounded-lg border px-2 py-1.5 text-xs"
                          style={
                            active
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
                          <button
                            type="button"
                            onClick={() => onSelectThread(t.id)}
                            className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
                          >
                            {running && (
                              <span className="h-2 w-2 shrink-0 animate-pulse rounded-full bg-amber-500" />
                            )}
                            <span className="truncate">{t.title}</span>
                          </button>
                          <button
                            type="button"
                            onClick={() => onDeleteThread(t.id)}
                            title="删除会话"
                            className="hidden shrink-0 opacity-50 hover:text-rose-500 hover:opacity-100 group-hover:block"
                          >
                            <Trash2 className="h-3 w-3" />
                          </button>
                        </div>
                      )
                    })}
                  </div>
                </aside>
              )}

              {isMobileSheet && mobileHistoryOpen && (
                <div className="absolute inset-0 z-20 flex">
                  <div
                    className="flex h-full w-[84%] max-w-[300px] flex-col border-r p-3 shadow-2xl space-y-2.5"
                    style={{
                      backgroundColor: 'var(--wd-surface)',
                      borderColor: 'var(--wd-border)',
                    }}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-bold">历史研究（{threads.length}）</span>
                      <button
                        type="button"
                        onClick={() => setMobileHistoryOpen(false)}
                        aria-label="关闭历史会话"
                        className="rounded-lg p-1.5 opacity-70 hover:bg-black/5"
                      >
                        <X className="h-4 w-4" />
                      </button>
                    </div>
                    <button
                      type="button"
                      onClick={handleStartNewSession}
                      className="flex w-full items-center justify-center gap-1.5 rounded-xl px-3 py-2 text-xs font-semibold text-white"
                      style={{ backgroundColor: 'var(--wd-accent)' }}
                    >
                      <Plus className="h-3.5 w-3.5" />
                      新研究提问 / 检索
                    </button>
                    <div className="flex-1 overflow-y-auto space-y-1.5 pr-0.5">
                      {threads.map((t) => {
                        const active = activeThread?.id === t.id
                        const running = runningBadgeItems.some((r) => r.threadId === t.id)
                        const doneUnread = unreadDone.some((d) => d.threadId === t.id)
                        return (
                          <div
                            key={t.id}
                            className="flex items-center gap-1.5 rounded-xl border px-2.5 py-2 text-xs"
                            style={
                              active
                                ? {
                                    backgroundColor: 'var(--wd-accent-soft)',
                                    borderColor: 'var(--wd-accent)',
                                    color: 'var(--wd-accent)',
                                  }
                                : {
                                    backgroundColor: 'var(--wd-surface-soft)',
                                    borderColor: 'var(--wd-border)',
                                  }
                            }
                          >
                            <button
                              type="button"
                              onClick={() => {
                                onSelectThread(t.id)
                                setMobileHistoryOpen(false)
                              }}
                              className="flex min-w-0 flex-1 items-center gap-2 text-left"
                            >
                              {running ? (
                                <span className="h-2 w-2 shrink-0 animate-pulse rounded-full bg-amber-500" />
                              ) : doneUnread ? (
                                <span className="h-2 w-2 shrink-0 rounded-full bg-emerald-500" />
                              ) : null}
                              <span className="truncate font-medium">{t.title}</span>
                            </button>
                            <button
                              type="button"
                              onClick={() => onDeleteThread(t.id)}
                              aria-label="删除会话"
                              className="shrink-0 rounded-lg p-1.5 opacity-60 hover:bg-black/5 hover:text-rose-500 hover:opacity-100"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          </div>
                        )
                      })}
                      {threads.length === 0 && (
                        <div className="py-6 text-center text-xs opacity-55">暂无历史会话</div>
                      )}
                    </div>
                  </div>
                  <button
                    type="button"
                    aria-label="关闭历史抽屉遮罩"
                    onClick={() => setMobileHistoryOpen(false)}
                    className="flex-1 bg-black/30"
                  />
                </div>
              )}

              {/* Right Main Single-Flow Stream */}
              <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
                <div className="relative flex min-h-0 flex-1 flex-col overflow-hidden">
                <div
                  ref={scrollBodyRef}
                  className="min-h-0 flex-1 overflow-y-auto p-3.5 sm:p-4 space-y-3.5"
                >
                  {webRouteError && (
                    <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-300 bg-amber-50/90 px-3 py-2 text-xs text-amber-800">
                      <span>{webRouteError}</span>
                      <button
                        type="button"
                        onClick={onOpenRoutingSettings}
                        className="rounded-md bg-amber-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-amber-700"
                      >
                        前往设置配置联网路由
                      </button>
                    </div>
                  )}

                  {quickSavedBanner && (
                    <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-emerald-400/70 bg-emerald-500/10 px-3 py-2.5 text-xs">
                      <div className="min-w-0 flex-1 space-y-0.5">
                        <div className="font-semibold text-emerald-800 dark:text-emerald-300 truncate">
                          ✅ 已总结保存整场对话：《{quickSavedBanner.title}》
                        </div>
                        {quickSavedBanner.targetPath && (
                          <div className="truncate font-mono text-[10px] opacity-70">
                            {quickSavedBanner.targetPath}
                          </div>
                        )}
                      </div>
                      <div className="flex shrink-0 items-center gap-1.5">
                        {quickSavedBanner.targetPath && (
                          <button
                            type="button"
                            onClick={() => handleJumpAndMinimize(quickSavedBanner.targetPath)}
                            className="rounded-lg bg-emerald-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-emerald-700"
                          >
                            打开新笔记
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() => onOpenWritebackRun?.(quickSavedBanner.runId)}
                          className="rounded-lg border px-2.5 py-1 text-[11px] font-medium hover:bg-black/5"
                          style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                        >
                          查看 Diff / 撤销
                        </button>
                      </div>
                    </div>
                  )}

                  {/* Active async IR material download card */}
                  {activeIrJob && activeIrJob.status === 'running' && (() => {
                    const elapsed = computeElapsedSec({ started_at: activeIrJob.started_at }, nowMs)
                    const stInfo = formatIrDownloadStage(activeIrJob.stage, elapsed)
                    return (
                      <div
                        className="rounded-xl border p-3 text-xs space-y-2"
                        style={{
                          borderColor: 'rgba(16, 185, 129, 0.55)',
                          backgroundColor: 'rgba(16, 185, 129, 0.08)',
                        }}
                      >
                        <div className="flex items-center justify-between gap-2 font-semibold text-emerald-800 dark:text-emerald-300">
                          <span className="flex items-center gap-1.5">
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            <span>{stInfo.headline} · {activeIrJob.code}</span>
                          </span>
                          <span className="font-mono text-[11px] opacity-70">{elapsed}s</span>
                        </div>
                        <div className="text-[11px] opacity-80">{stInfo.detail}</div>
                        <div className="flex flex-wrap items-center gap-2">
                          <button
                            type="button"
                            onClick={() => onChangeModalMode('minimized')}
                            className="rounded-lg border px-2.5 py-1 text-[11px] hover:bg-black/5"
                            style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                          >
                            先回正文阅读（后台继续拉取）
                          </button>
                          <button
                            type="button"
                            onClick={() => void handleCancelIrDownload()}
                            className="rounded-lg border border-rose-300 bg-rose-50 px-2.5 py-1 text-[11px] text-rose-700 hover:bg-rose-100"
                          >
                            取消拉取
                          </button>
                        </div>
                      </div>
                    )
                  })()}

                  {/* Proactive opt-in suggestion card for local ir-materials / invest-db & on-demand downloads */}
                  {scopeType === 'wiki' &&
                    irSuggestion?.detected &&
                    irSuggestion.code &&
                    (!activeIrJob || activeIrJob.status !== 'running') && (() => {
                      const code = irSuggestion.code
                      const isAttached = attachedIrCodes.includes(code)
                      const suggestDl = irSuggestion.suggested_download
                      const key = `${code}:${suggestDl ? `${suggestDl.mode}-${suggestDl.year || ''}-${suggestDl.period || ''}` : 'local'}`
                      if (dismissedIrKey === key) return null
                      const showLocalOptIn = Boolean(irSuggestion.has_local_materials || irSuggestion.has_invest_db) && !isAttached
                      const showDownloadOptIn = Boolean(suggestDl)
                      if (!showLocalOptIn && !showDownloadOptIn) return null
                      return (
                        <div className="rounded-xl border border-emerald-400/60 bg-emerald-500/8 p-3 text-xs space-y-2.5">
                          {showLocalOptIn && (
                            <div className="space-y-1.5">
                              <div className="flex flex-wrap items-center justify-between gap-2">
                                <span className="font-semibold text-emerald-800 dark:text-emerald-300">
                                  📄 检测到本机一手资料库有「{irSuggestion.display_name || code}」
                                </span>
                                <button
                                  type="button"
                                  onClick={() => setDismissedIrKey(key)}
                                  className="text-[11px] opacity-60 hover:opacity-100"
                                >
                                  暂不
                                </button>
                              </div>
                              <div className="text-[11px] opacity-80">{irSuggestion.summary_text}</div>
                              <div className="flex flex-wrap items-center gap-2 pt-0.5">
                                <button
                                  type="button"
                                  onClick={() => handleAttachIrAndQuery(code)}
                                  className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-emerald-700"
                                >
                                  ✓ 关联并查询一手库
                                </button>
                                <button
                                  type="button"
                                  onClick={() =>
                                    setAttachedIrCodes((prev) => (prev.includes(code) ? prev : [...prev, code]))
                                  }
                                  className="rounded-lg border px-2.5 py-1 text-[11px] font-medium hover:bg-black/5"
                                  style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                                >
                                  仅挂载
                                </button>
                              </div>
                            </div>
                          )}

                          {showDownloadOptIn && suggestDl && (
                            <div className={`space-y-2 ${showLocalOptIn ? 'border-t pt-2 border-emerald-400/30' : ''}`}>
                              <div className="flex items-center justify-between gap-2 font-semibold text-sky-800 dark:text-sky-300">
                                <span className="flex items-center gap-1.5">
                                  <Download className="h-3.5 w-3.5" />
                                  {suggestDl.label}
                                </span>
                                {!showLocalOptIn && (
                                  <button
                                    type="button"
                                    onClick={() => setDismissedIrKey(key)}
                                    className="text-[11px] font-normal opacity-60 hover:opacity-100"
                                  >
                                    暂不
                                  </button>
                                )}
                              </div>
                              <div className="flex flex-wrap items-center gap-2 text-[11px]">
                                <input
                                  type="text"
                                  value={dlSymbol}
                                  onChange={(e) => setDlSymbol(e.target.value)}
                                  placeholder="代码 如 AAPL / 00700.HK"
                                  className="w-28 rounded-lg border px-2 py-1 font-mono outline-none"
                                  style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                                />
                                <select
                                  value={dlMode}
                                  onChange={(e) => setDlMode(e.target.value as 'prepare' | 'filings' | 'transcript')}
                                  className="rounded-lg border px-2 py-1 outline-none"
                                  style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                                >
                                  <option value="prepare">最新财报+电话会</option>
                                  <option value="filings">指定年份财报</option>
                                  <option value="transcript">指定季度电话会</option>
                                </select>
                                {dlMode === 'filings' && (
                                  <>
                                    <input
                                      type="text"
                                      value={dlYear}
                                      onChange={(e) => setDlYear(e.target.value)}
                                      placeholder="年份 2025"
                                      className="w-20 rounded-lg border px-2 py-1 font-mono outline-none"
                                      style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                                    />
                                    <select
                                      value={dlFilingKind}
                                      onChange={(e) => setDlFilingKind(e.target.value)}
                                      className="rounded-lg border px-2 py-1 outline-none"
                                      style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                                    >
                                      <option value="annual">年报</option>
                                      <option value="interim">中报</option>
                                      <option value="quarterly">季报</option>
                                    </select>
                                  </>
                                )}
                                {dlMode === 'transcript' && (
                                  <input
                                    type="text"
                                    value={dlPeriod}
                                    onChange={(e) => setDlPeriod(e.target.value)}
                                    placeholder="2026Q3"
                                    className="w-24 rounded-lg border px-2 py-1 font-mono outline-none"
                                    style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                                  />
                                )}
                                <label className="inline-flex items-center gap-1 cursor-pointer">
                                  <input
                                    type="checkbox"
                                    checked={irDownloadAutoContinue}
                                    onChange={(e) => setIrDownloadAutoContinue(e.target.checked)}
                                  />
                                  <span>拉完自动续答</span>
                                </label>
                                <button
                                  type="button"
                                  disabled={irDlStarting}
                                  onClick={() => void handleStartIrDownload()}
                                  className="inline-flex items-center gap-1 rounded-lg bg-sky-600 px-2.5 py-1 font-semibold text-white hover:bg-sky-700 disabled:opacity-50"
                                >
                                  <Download className="h-3 w-3" />
                                  {irDlStarting ? '启动中…' : '确认拉取一手材料'}
                                </button>
                              </div>
                            </div>
                          )}
                        </div>
                      )
                    })()}

                  {/* Empty state: Resume last thread + Quick presets */}
                  {!composerInput.trim() && !activeThread && !currentLive && (
                    <div className="space-y-3">
                      {threads.length > 0 && (
                        <div className="space-y-1.5">
                          <div className="text-[11px] font-semibold opacity-55">
                            继续上次研究
                          </div>
                          <button
                            type="button"
                            onClick={() => onSelectThread(threads[0].id)}
                            className="flex w-full items-center justify-between gap-2 rounded-xl border border-dashed px-3.5 py-2.5 text-left text-xs transition-colors hover:border-blue-400"
                            style={{
                              backgroundColor: 'var(--wd-accent-soft)',
                              borderColor: 'var(--wd-accent)',
                            }}
                          >
                            <span className="truncate font-semibold" style={{ color: 'var(--wd-accent)' }}>
                              ✦ {threads[0].title}
                            </span>
                            {modalLayout.showKeyboardHints && (
                              <kbd className="rounded bg-black/5 px-1.5 py-0.5 font-mono text-[10px]">
                                ⌘J
                              </kbd>
                            )}
                          </button>
                        </div>
                      )}

                      <div className="space-y-1.5">
                        <div className="text-[11px] font-semibold opacity-55">
                          {scopeType === 'filing'
                            ? '财报精读快捷指令'
                            : scopeType === 'inbox'
                              ? '收件箱审稿快捷指令'
                              : '快捷研究指令'}
                        </div>
                        <div className="grid gap-1.5 sm:grid-cols-2">
                          {scopeType === 'wiki' &&
                            presets.map((p) => (
                              <button
                                key={p.id}
                                type="button"
                                onClick={() =>
                                  void sendTurn({
                                    question: p.prompt,
                                    presetId: p.id,
                                    mode: 'overview',
                                    newThread: true,
                                  })
                                }
                                className="rounded-xl border px-3 py-2 text-left text-xs transition-colors hover:border-blue-400"
                                style={{
                                  backgroundColor: 'var(--wd-surface-soft)',
                                  borderColor: 'var(--wd-border)',
                                }}
                              >
                                <div className="font-semibold">✦ {p.label}</div>
                              </button>
                            ))}
                          {scopeType === 'filing' &&
                            DEFAULT_FILING_PROMPTS.map((p) => (
                              <button
                                key={p}
                                type="button"
                                onClick={() => void sendTurn({ question: p, mode: 'qa' })}
                                className="rounded-xl border px-3 py-2 text-left text-xs transition-colors hover:border-blue-400"
                                style={{
                                  backgroundColor: 'var(--wd-surface-soft)',
                                  borderColor: 'var(--wd-border)',
                                }}
                              >
                                ✦ {p}
                              </button>
                            ))}
                          {scopeType === 'inbox' &&
                            DEFAULT_INBOX_PROMPTS.map((p) => (
                              <button
                                key={p}
                                type="button"
                                onClick={() => void sendTurn({ question: p, mode: 'qa' })}
                                className="rounded-xl border px-3 py-2 text-left text-xs transition-colors hover:border-blue-400"
                                style={{
                                  backgroundColor: 'var(--wd-surface-soft)',
                                  borderColor: 'var(--wd-border)',
                                }}
                              >
                                ✦ {p}
                              </button>
                            ))}
                        </div>
                      </div>
                    </div>
                  )}

                  {/* Typing banner (zero LLM cost until Enter) */}
                  {composerInput.trim() && !isOverviewActive && !activeThread && !currentLive && (
                    <button
                      type="button"
                      onClick={handleComposerSubmit}
                      className="flex w-full items-center justify-between gap-2 rounded-xl border border-dashed px-3.5 py-2.5 text-left transition-colors hover:border-solid"
                      style={{
                        borderColor: 'var(--wd-accent)',
                        backgroundColor: 'var(--wd-accent-soft)',
                      }}
                    >
                      <div>
                        <div className="text-xs font-bold" style={{ color: 'var(--wd-accent)' }}>
                          ✦ {modalLayout.showKeyboardHints ? '按 Enter 触发快模型整合' : '点此触发快模型整合'}：「{composerInput.trim()}」
                        </div>
                        <div className="text-[11px] opacity-70">
                          {modalLayout.showKeyboardHints
                            ? '打字时仅跑本地极速检索，点击下方命中可零延迟直跳；回车即在上方整合并诊断缺口'
                            : '打字时仅跑本地极速检索，点下方命中直跳；点此即可整合并诊断缺口'}
                        </div>
                      </div>
                      {modalLayout.showKeyboardHints && (
                        <kbd className="rounded bg-black/5 px-1.5 py-0.5 font-mono text-[10px]">
                          Enter
                        </kbd>
                      )}
                    </button>
                  )}

                  {/* Upper Half: Google AI Overview Card */}
                  {(overviewMsg || currentLive?.mode === 'overview') && (() => {
                    const text = overviewMsg ? overviewMsg.content : currentLive?.text || ''
                    const cits = overviewMsg ? overviewMsg.citations : currentLive?.citations || []
                    const isRunning = overviewMsg
                      ? overviewMsg.status === 'running'
                      : Boolean(currentLive && !currentLive.error)
                    const hasGap = Boolean(overviewMsg?.meta?.has_gap)
                    const errTxt =
                      overviewMsg?.status === 'error'
                        ? overviewMsg.content
                        : currentLive?.error || ''

                    return (
                      <section
                        className="rounded-xl border p-3.5 space-y-2.5"
                        style={{
                          borderColor: 'var(--wd-accent)',
                          backgroundColor: 'var(--wd-accent-soft)',
                        }}
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2 text-xs font-bold" style={{ color: 'var(--wd-accent)' }}>
                          <span className="flex flex-wrap items-center gap-1.5">
                            <Zap className="h-3.5 w-3.5" />
                            快模型预整合（{cits.length} 篇命中笔记）
                            {Array.isArray(overviewMsg?.meta?.federated_wikis) &&
                              overviewMsg.meta.federated_wikis.length > 0 && (
                                <span className="rounded-full bg-amber-500/15 px-2 py-0.5 text-[10px] font-semibold text-amber-700 dark:text-amber-300">
                                  🔗 参照 {overviewMsg.meta.federated_wikis.map((w) => w.name).join('、')}
                                </span>
                              )}
                          </span>
                          <div className="flex items-center gap-2 text-[11px] font-normal">
                            {isRunning && (
                              <span className="flex items-center gap-1">
                                <Loader2 className="h-3 w-3 animate-spin" />
                                生成中…
                              </span>
                            )}
                          </div>
                        </div>

                        {errTxt ? (
                          <div className="rounded-lg bg-rose-500/10 p-2.5 text-xs text-rose-700">
                            {errTxt}
                          </div>
                        ) : text ? (
                          <>
                            {extractMessageVisuals(overviewMsg?.meta).length > 0 && (
                              <div className="space-y-2.5">
                                {extractMessageVisuals(overviewMsg?.meta).map((v) => (
                                  <QaVisualCard key={v.id} visual={v} isMobileSheet={isMobileSheet} />
                                ))}
                              </div>
                            )}
                            <div className="ai-reply-prose text-xs">
                              <MarkdownArticle
                                markdown={linkifyAiWikilinks(text)}
                                onNavigateWikilink={handleJumpAndMinimize}
                                onResolveWikilink={(raw) => onResolveWikilink(raw)}
                                onOpenFilingLink={(rel) => onOpenFilingLink?.(rel)}
                                onOpenCrossWikiLink={(wid, rel, anc) => onOpenCrossWikiLink?.(wid, rel, anc)}
                              />
                            </div>
                          </>
                        ) : (
                          <div className="flex items-center gap-2 text-xs opacity-70">
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            正在盘点库内已有记录并诊断缺口…
                          </div>
                        )}

                        {/* Gap Diagnosis Callout */}
                        {!isRunning && hasGap && (
                          <div className="rounded-xl border border-dashed border-amber-400/80 bg-amber-500/10 p-2.5 space-y-2 text-xs">
                            <div className="flex items-center gap-1.5 font-bold text-amber-700 dark:text-amber-300">
                              <AlertTriangle className="h-3.5 w-3.5" />
                              检测到知识库缺口（建议外网深挖补齐一手资料）
                            </div>
                            <div className="flex flex-wrap items-center gap-2">
                              <button
                                type="button"
                                onClick={() => handleStartWebResearch()}
                                className="inline-flex items-center gap-1 rounded-lg border border-sky-400/70 bg-sky-500/15 px-2.5 py-1 text-[11px] font-semibold text-sky-700 hover:bg-sky-500/25 dark:text-sky-300"
                              >
                                <Globe className="h-3.5 w-3.5" />
                                开启外网深挖研究
                              </button>
                            </div>
                          </div>
                        )}

                        {overviewMsg && overviewMsg.status === 'done' && (
                          <div className="flex flex-wrap items-center justify-between gap-2 border-t pt-2 text-[11px]" style={{ borderColor: 'var(--wd-border)' }}>
                            <div className="flex flex-wrap items-center gap-2">
                              {activeThread && (
                                <button
                                  type="button"
                                  disabled={quickSavingThread}
                                  onClick={() => void handleQuickSaveWholeThread()}
                                  className="inline-flex items-center gap-1 rounded-md px-2 py-0.5 font-semibold text-white hover:opacity-90 disabled:opacity-50"
                                  style={{ backgroundColor: 'var(--wd-accent)' }}
                                >
                                  <Sparkles className="h-3 w-3" />
                                  {quickSavingThread ? '总结保存中…' : completedTurnCount >= 2 ? `一键保存整场（${completedTurnCount} 轮）` : '一键总结保存'}
                                </button>
                              )}
                              {activeThread && (
                                <button
                                  type="button"
                                  onClick={() => onOpenWritebackThread(activeThread)}
                                  className="inline-flex items-center gap-1 rounded-md px-2 py-0.5 font-medium hover:underline"
                                  style={{ backgroundColor: 'var(--wd-surface)', color: 'var(--wd-accent)' }}
                                >
                                  自定义整理
                                </button>
                              )}
                              <button
                                type="button"
                                onClick={() => onOpenWritebackMessage(overviewMsg)}
                                className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 opacity-70 hover:opacity-100 hover:underline"
                              >
                                <FilePlus2 className="h-3 w-3" />
                                仅沉淀本条
                              </button>
                              {!hasGap && (
                                <button
                                  type="button"
                                  onClick={() => handleStartWebResearch()}
                                  className="inline-flex items-center gap-1 rounded-md px-2 py-0.5 font-medium text-sky-600 hover:underline"
                                >
                                  <Globe className="h-3 w-3" />
                                  仍要外网核查
                                </button>
                              )}
                            </div>
                            <span className="opacity-55">{overviewMsg.model_label}</span>
                          </div>
                        )}
                      </section>
                    )
                  })()}

                  {/* Multi-turn Conversation Bubbles (Research / QA Follow-ups) */}
                  {otherMessages.map((msg) => {
                    if (msg.role === 'user') {
                      return (
                        <div key={msg.id} className="flex flex-col items-end space-y-1">
                          {msg.quote && (
                            <div
                              className="max-w-[90%] rounded-xl border-l-2 px-3 py-1.5 text-[11px] opacity-80 line-clamp-3"
                              style={{
                                backgroundColor: 'var(--wd-surface-soft)',
                                borderColor: 'var(--wd-accent)',
                              }}
                            >
                              “{msg.quote}”
                            </div>
                          )}
                          <div
                            className="max-w-[88%] rounded-2xl rounded-tr-sm px-3.5 py-2 text-xs leading-relaxed text-white whitespace-pre-wrap"
                            style={{ backgroundColor: 'var(--wd-accent)' }}
                          >
                            {msg.content}
                          </div>
                        </div>
                      )
                    }

                    if (msg.status === 'running') {
                      return (
                        <div key={msg.id}>
                          {renderResearchProgressCard(msg.meta, msg.id, msg.thread_id, msg.created_at, false)}
                        </div>
                      )
                    }

                    const citsOpen = expandedCits[msg.id] ?? false
                    const isWeb = msg.mode === 'research'
                    return (
                      <div
                        key={msg.id}
                        className="rounded-2xl border p-3.5 space-y-2.5"
                        style={{
                          backgroundColor: 'var(--wd-surface-soft)',
                          borderColor: isWeb ? 'rgba(14, 165, 233, 0.5)' : 'var(--wd-border)',
                        }}
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="flex items-center gap-1.5 font-semibold" style={isWeb ? { color: '#0284c7' } : undefined}>
                              {isWeb ? <Globe className="h-3.5 w-3.5" /> : <Sparkles className="h-3.5 w-3.5 text-amber-500" />}
                              {isWeb ? '外网深挖查证' : '库内回答'}
                            </span>
                            {Array.isArray(msg.meta?.ir_codes) && msg.meta.ir_codes.length > 0 && (
                              <span className="rounded-full bg-emerald-500/15 px-2 py-0.5 text-[10px] font-semibold text-emerald-700 dark:text-emerald-300">
                                📄 已关联 {msg.meta.ir_codes.join(', ')}
                              </span>
                            )}
                            {Array.isArray(msg.meta?.federated_wikis) && msg.meta.federated_wikis.length > 0 && (
                              <span className="rounded-full bg-amber-500/15 px-2 py-0.5 text-[10px] font-semibold text-amber-700 dark:text-amber-300">
                                🔗 参照 {msg.meta.federated_wikis.map((w) => w.name).join('、')}
                              </span>
                            )}
                            {msg.meta?.used_fallback && (
                              <span
                                className="rounded-full bg-amber-500/15 px-2 py-0.5 text-[10px] font-semibold text-amber-700 dark:text-amber-300"
                                title={msg.meta.fallback_reason || undefined}
                              >
                                已自动切备用路由
                              </span>
                            )}
                          </div>
                          {msg.citations && msg.citations.length > 0 && (
                            <button
                              type="button"
                              onClick={() => setExpandedCits((prev) => ({ ...prev, [msg.id]: !citsOpen }))}
                              className="flex items-center gap-1 opacity-75 hover:opacity-100"
                            >
                              {citsOpen ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
                              <BookOpen className="h-3 w-3" />
                              引用 {msg.citations.length} 篇
                            </button>
                          )}
                        </div>
                        {citsOpen && msg.citations && (
                          <div className="flex flex-wrap gap-1.5 border-b pb-2" style={{ borderColor: 'var(--wd-border)' }}>
                            {msg.citations.map((c) => {
                              const isFilingCit = c.kind === 'filing'
                              const isReportCit = c.kind === 'research_report'
                              const isCrossWikiCit = c.kind === 'cross_wiki' && Boolean(c.wiki_id)
                              return (
                                <button
                                  key={`${c.kind || 'wiki'}:${c.wiki_id || ''}:${c.rel_path}`}
                                  type="button"
                                  onClick={() => {
                                    if (isReportCit) {
                                      onChangeModalMode('minimized')
                                    } else if (isFilingCit) {
                                      onOpenFilingLink?.(c.rel_path)
                                    } else if (isCrossWikiCit && c.wiki_id) {
                                      onOpenCrossWikiLink?.(c.wiki_id, c.rel_path)
                                    } else {
                                      handleJumpAndMinimize(c.rel_path)
                                    }
                                  }}
                                  className="rounded px-2 py-0.5 text-[10px] font-medium hover:underline"
                                  style={
                                    isReportCit
                                      ? { backgroundColor: 'rgba(99, 102, 241, 0.14)', color: '#4338ca' }
                                      : isFilingCit
                                        ? { backgroundColor: 'rgba(16, 185, 129, 0.14)', color: '#047857' }
                                        : isCrossWikiCit
                                          ? { backgroundColor: 'rgba(245, 158, 11, 0.16)', color: '#b45309' }
                                          : { backgroundColor: 'var(--wd-accent-soft)', color: 'var(--wd-accent)' }
                                  }
                                >
                                  {isReportCit
                                    ? `📑 ${c.title}`
                                    : isFilingCit
                                      ? `📄 ${c.tier ? `[${c.tier}] ` : ''}${c.title}`
                                      : isCrossWikiCit
                                        ? `🔗 [${c.wiki_name || c.wiki_id}] ${c.title}`
                                        : c.title}
                                </button>
                              )
                            })}
                          </div>
                        )}
                        {msg.status === 'error' || msg.status === 'cancelled' ? (
                          <div className="space-y-2">
                            <div className="rounded-lg border border-rose-300 bg-rose-50/80 p-2.5 text-xs text-rose-700">
                              {msg.content || (msg.status === 'cancelled' ? '已取消排队' : '请求失败')}
                            </div>
                            <div className="flex flex-wrap gap-2">
                              {(() => {
                                const idx = messages.findIndex((m) => m.id === msg.id)
                                const prevUser = idx > 0 ? messages[idx - 1] : null
                                const prevQuestion =
                                  (prevUser?.role === 'user' ? prevUser.content : '') ||
                                  activeThread?.title ||
                                  ''
                                const actions = resolveQaErrorActions(msg, {
                                  hasResearchRoute: Boolean(
                                    config?.task_routes?.research ||
                                      config?.llm_profiles?.some((p) => p.protocol === 'gemini_dock')
                                  ),
                                  hasPiProfile: Boolean(
                                    config?.llm_profiles?.some((p) => p.protocol === 'pi')
                                  ),
                                })
                                return actions.map((act) => {
                                  if (act.kind === 'reauth_pi') {
                                    return (
                                      <button
                                        key={act.kind}
                                        type="button"
                                        onClick={() => (onOpenAuthGuard ? onOpenAuthGuard() : onOpenRoutingSettings())}
                                        className="rounded-lg bg-amber-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-amber-700"
                                      >
                                        {act.label}
                                      </button>
                                    )
                                  }
                                  if (act.kind === 'retry_same_route') {
                                    return (
                                      <button
                                        key={act.kind}
                                        type="button"
                                        onClick={() => handleRetrySameRoute(prevQuestion, act.mode || 'qa')}
                                        className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-[11px] font-medium hover:bg-black/5"
                                        style={{ borderColor: 'var(--wd-border)' }}
                                      >
                                        <RotateCcw className="h-3 w-3" />
                                        {act.label}
                                      </button>
                                    )
                                  }
                                  if (act.kind === 'switch_web_research') {
                                    return (
                                      <button
                                        key={act.kind}
                                        type="button"
                                        onClick={() => handleStartWebResearch(prevQuestion)}
                                        className="rounded-lg bg-sky-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-sky-700"
                                      >
                                        {act.label}
                                      </button>
                                    )
                                  }
                                  return (
                                    <button
                                      key={act.kind}
                                      type="button"
                                      onClick={() => handleRetryWithPi(prevQuestion)}
                                      className="rounded-lg bg-sky-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-sky-700"
                                    >
                                      {act.label}
                                    </button>
                                  )
                                })
                              })()}
                            </div>
                          </div>
                        ) : (
                          <div className="space-y-2.5">
                            {extractMessageVisuals(msg.meta).length > 0 && (
                              <div className="space-y-2.5">
                                {extractMessageVisuals(msg.meta).map((v) => (
                                  <QaVisualCard key={v.id} visual={v} isMobileSheet={isMobileSheet} />
                                ))}
                              </div>
                            )}
                            <div className="ai-reply-prose">
                              <MarkdownArticle
                                markdown={linkifyAiWikilinks(msg.content)}
                                onNavigateWikilink={handleJumpAndMinimize}
                                onResolveWikilink={(raw) => onResolveWikilink(raw)}
                                onOpenFilingLink={(rel) => onOpenFilingLink?.(rel)}
                                onOpenCrossWikiLink={(wid, rel, anc) => onOpenCrossWikiLink?.(wid, rel, anc)}
                              />
                            </div>
                          </div>
                        )}
                        {msg.status === 'done' && (
                          <div className="flex flex-wrap items-center justify-between gap-2 border-t pt-1.5 text-[11px]" style={{ borderColor: 'var(--wd-border)' }}>
                            <div className="flex flex-wrap items-center gap-2">
                              {activeThread && (
                                <button
                                  type="button"
                                  disabled={quickSavingThread}
                                  onClick={() => void handleQuickSaveWholeThread()}
                                  className="inline-flex items-center gap-1 rounded-md px-2 py-0.5 font-semibold text-white hover:opacity-90 disabled:opacity-50"
                                  style={{ backgroundColor: 'var(--wd-accent)' }}
                                >
                                  <Sparkles className="h-3 w-3" />
                                  {quickSavingThread
                                    ? '总结保存中…'
                                    : completedTurnCount >= 2
                                      ? `一键保存整场（${completedTurnCount} 轮）`
                                      : '一键总结保存'}
                                </button>
                              )}
                              {activeThread && (
                                <button
                                  type="button"
                                  onClick={() => onOpenWritebackThread(activeThread)}
                                  className="inline-flex items-center gap-1 rounded-md px-2 py-0.5 font-medium hover:underline"
                                  style={{ backgroundColor: 'var(--wd-accent-soft)', color: 'var(--wd-accent)' }}
                                >
                                  自定义整理
                                </button>
                              )}
                              <button
                                type="button"
                                onClick={() => onOpenWritebackMessage(msg)}
                                className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 opacity-70 hover:opacity-100 hover:underline"
                              >
                                <FilePlus2 className="h-3 w-3" />
                                仅沉淀本条
                              </button>
                            </div>
                            <span className="text-[10px] opacity-50">{msg.model_label}</span>
                          </div>
                        )}
                      </div>
                    )
                  })}

                  {/* Active live stream bubble for non-overview turns */}
                  {currentLive && currentLive.mode !== 'overview' && (
                    <div className="space-y-2">
                      {currentLive.question && !messages.some((m) => m.role === 'user' && m.content === currentLive.question) && (
                        <div className="flex flex-col items-end">
                          <div
                            className="max-w-[88%] rounded-2xl rounded-tr-sm px-3.5 py-2 text-xs text-white"
                            style={{ backgroundColor: 'var(--wd-accent)' }}
                          >
                            {currentLive.question}
                          </div>
                        </div>
                      )}
                      {currentLive.error ? (
                        <div className="rounded-xl border border-rose-300 bg-rose-50/90 p-3 text-xs text-rose-700">
                          {currentLive.error}
                        </div>
                      ) : currentLive.text ? (
                        <div
                          className="rounded-2xl border p-3.5 ai-reply-prose"
                          style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
                        >
                          <MarkdownArticle
                            markdown={linkifyAiWikilinks(currentLive.text)}
                            onNavigateWikilink={handleJumpAndMinimize}
                            onResolveWikilink={(raw) => onResolveWikilink(raw)}
                            onOpenFilingLink={(rel) => onOpenFilingLink?.(rel)}
                            onOpenCrossWikiLink={(wid, rel, anc) => onOpenCrossWikiLink?.(wid, rel, anc)}
                          />
                        </div>
                      ) : (
                        renderResearchProgressCard(
                          currentLive.meta,
                          currentLive.messageId,
                          activeThread?.id || '',
                          undefined,
                          true
                        )
                      )}
                    </div>
                  )}

                  <div ref={streamEndRef} />

                  {/* Lower Half: Native Hybrid Search Results */}
                  {searchError && <div className="text-xs text-rose-500">{searchError}</div>}
                  {searchResult && (() => {
                    const primaryTotal = searchResult.page_hits.length + searchResult.content_hits.length
                    const federatedGroupsWithHits = (searchResult.federated_results || []).filter(
                      (g) => g.page_hits.length > 0 || g.content_hits.length > 0
                    )
                    const federatedTotal = federatedGroupsWithHits.reduce(
                      (sum, g) => sum + g.page_hits.length + g.content_hits.length,
                      0
                    )
                    if (primaryTotal === 0 && federatedTotal === 0) return null
                    return (
                    <section ref={hitsSectionRef} className="space-y-2 pt-1">
                      <div className="flex items-center justify-between text-[11px] font-semibold opacity-65">
                        <button
                          type="button"
                          aria-expanded={shouldShowHitsExpanded}
                          onClick={() => {
                            const next = !shouldShowHitsExpanded
                            setHitsExpandedOverride(next)
                            if (next) {
                              window.requestAnimationFrame(() => {
                                hitsSectionRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
                              })
                            }
                          }}
                          className="flex cursor-pointer items-center gap-1 hover:opacity-100"
                        >
                          {shouldShowHitsExpanded ? (
                            <ChevronDown className="h-3.5 w-3.5" />
                          ) : (
                            <ChevronRight className="h-3.5 w-3.5" />
                          )}
                          <Search className="h-3 w-3" />
                          <span>
                            库内搜索结果（{primaryTotal} 条 · {searchResult.engine} · {searchResult.elapsed_ms}ms
                            {federatedTotal > 0 ? ` · 另含参考库 ${federatedTotal} 条` : ''}）
                          </span>
                        </button>
                        <div className="flex items-center gap-1">
                          {(['auto', 'zg', 'lexical'] as const).map((m) => (
                            <button
                              key={m}
                              type="button"
                              disabled={m === 'zg' && !hasZgIndex}
                              onClick={() => {
                                setSearchMode(m)
                                setHitsExpandedOverride(true)
                              }}
                              className="cursor-pointer rounded px-1.5 py-0.5 text-[10px] disabled:opacity-40"
                              style={
                                searchMode === m
                                  ? { backgroundColor: 'var(--wd-accent-soft)', color: 'var(--wd-accent)' }
                                  : undefined
                              }
                            >
                              {m === 'auto' ? '混合' : m === 'zg' ? 'zg' : '文本'}
                            </button>
                          ))}
                        </div>
                      </div>

                      {shouldShowHitsExpanded && (
                        <div className="space-y-2">
                          {searchResult.page_hits.length > 0 && (
                            <div className="space-y-1">
                              {searchResult.page_hits.map((hit) => (
                                <button
                                  key={hit.rel_path}
                                  type="button"
                                  onClick={() => handleJumpAndMinimize(hit.rel_path)}
                                  className="flex w-full items-center justify-between gap-3 rounded-xl border px-3 py-2 text-left transition-colors hover:border-blue-400/60"
                                  style={{
                                    backgroundColor: 'var(--wd-surface-soft)',
                                    borderColor: 'var(--wd-border)',
                                  }}
                                >
                                  <div className="min-w-0 flex-1">
                                    <div className="flex items-center gap-1.5 text-xs font-semibold">
                                      <FileText className="h-3.5 w-3.5 shrink-0 opacity-60" />
                                      <span className="truncate">{hit.title}</span>
                                      {hit.page_type && (
                                        <span
                                          className="rounded px-1.5 py-0.5 text-[10px]"
                                          style={{ backgroundColor: 'var(--wd-accent-soft)', color: 'var(--wd-accent)' }}
                                        >
                                          {hit.page_type}
                                        </span>
                                      )}
                                    </div>
                                    {hit.description && (
                                      <div className="truncate pl-5 text-[11px] opacity-75">
                                        {hit.description}
                                      </div>
                                    )}
                                    <div className="truncate pl-5 text-[10px] opacity-55">{hit.rel_path}</div>
                                  </div>
                                  <ExternalLink className="h-3 w-3 shrink-0 opacity-40" />
                                </button>
                              ))}
                            </div>
                          )}

                          {searchResult.content_hits.length > 0 && (
                            <div className="space-y-1.5">
                              {searchResult.content_hits.map((hit, idx) => (
                                <button
                                  key={`${hit.rel_path}-${hit.line_start}-${idx}`}
                                  type="button"
                                  onClick={() => handleJumpAndMinimize(hit.rel_path)}
                                  className="block w-full rounded-xl border p-2.5 text-left transition-colors hover:border-blue-400/60"
                                  style={{
                                    backgroundColor: 'var(--wd-surface-soft)',
                                    borderColor: 'var(--wd-border)',
                                  }}
                                >
                                  <div className="mb-1 flex items-center justify-between gap-2 text-[11px]">
                                    <span className="font-semibold" style={{ color: 'var(--wd-accent)' }}>
                                      {hit.title}
                                      {hit.heading ? ` · ${hit.heading}` : ''}
                                    </span>
                                    <span className="font-mono text-[10px] opacity-50">
                                      {hit.rel_path}:{hit.line_start}
                                    </span>
                                  </div>
                                  <div className="line-clamp-2 text-[11px] opacity-80 leading-relaxed">
                                    {hit.snippet}
                                  </div>
                                </button>
                              ))}
                            </div>
                          )}

                          {federatedGroupsWithHits.map((grp) => (
                            <div
                              key={grp.wiki_id}
                              className="space-y-1.5 rounded-xl border border-amber-500/35 bg-amber-500/5 p-2.5"
                            >
                              <div className="flex items-center justify-between gap-2 text-[11px] font-semibold text-amber-700 dark:text-amber-300">
                                <span>
                                  🔗 参考库对照 · {grp.wiki_name}（{grp.page_hits.length + grp.content_hits.length} 条）
                                </span>
                                <span className="font-mono text-[10px] opacity-70">
                                  {grp.engine} · {grp.elapsed_ms}ms
                                </span>
                              </div>
                              {grp.page_hits.length > 0 && (
                                <div className="space-y-1">
                                  {grp.page_hits.map((hit) => (
                                    <button
                                      key={`${grp.wiki_id}:page:${hit.rel_path}`}
                                      type="button"
                                      onClick={() => onOpenCrossWikiLink?.(grp.wiki_id, hit.rel_path)}
                                      className="flex w-full items-center justify-between gap-3 rounded-lg border px-2.5 py-1.5 text-left transition-colors hover:border-amber-500/60"
                                      style={{
                                        backgroundColor: 'var(--wd-surface)',
                                        borderColor: 'var(--wd-border)',
                                      }}
                                    >
                                      <div className="min-w-0 flex-1">
                                        <div className="flex items-center gap-1.5 text-xs font-semibold">
                                          <span className="shrink-0 rounded bg-amber-500/15 px-1.5 py-0.5 text-[9px] font-semibold text-amber-700 dark:text-amber-300">
                                            {grp.wiki_name}
                                          </span>
                                          <span className="truncate">{hit.title}</span>
                                        </div>
                                        {hit.description && (
                                          <div className="truncate text-[11px] opacity-75">
                                            {hit.description}
                                          </div>
                                        )}
                                        <div className="truncate text-[10px] opacity-55">{hit.rel_path}</div>
                                      </div>
                                      <ExternalLink className="h-3 w-3 shrink-0 opacity-45" />
                                    </button>
                                  ))}
                                </div>
                              )}
                              {grp.content_hits.length > 0 && (
                                <div className="space-y-1">
                                  {grp.content_hits.map((hit, idx) => (
                                    <button
                                      key={`${grp.wiki_id}:hit:${hit.rel_path}-${hit.line_start}-${idx}`}
                                      type="button"
                                      onClick={() => onOpenCrossWikiLink?.(grp.wiki_id, hit.rel_path)}
                                      className="block w-full rounded-lg border p-2 text-left transition-colors hover:border-amber-500/60"
                                      style={{
                                        backgroundColor: 'var(--wd-surface)',
                                        borderColor: 'var(--wd-border)',
                                      }}
                                    >
                                      <div className="mb-1 flex items-center justify-between gap-2 text-[11px]">
                                        <span className="flex min-w-0 items-center gap-1.5 font-semibold text-amber-700 dark:text-amber-300">
                                          <span className="shrink-0 rounded bg-amber-500/15 px-1.5 py-0.5 text-[9px]">
                                            {grp.wiki_name}
                                          </span>
                                          <span className="truncate">
                                            {hit.title}
                                            {hit.heading ? ` · ${hit.heading}` : ''}
                                          </span>
                                        </span>
                                        <span className="shrink-0 font-mono text-[10px] opacity-50">
                                          {hit.rel_path}:{hit.line_start}
                                        </span>
                                      </div>
                                      <div className="line-clamp-2 text-[11px] opacity-80 leading-relaxed">
                                        {hit.snippet}
                                      </div>
                                    </button>
                                  ))}
                                </div>
                              )}
                            </div>
                          ))}
                        </div>
                      )}
                    </section>
                    )
                  })()}
                </div>

                {modalLayout.useTouchFab && modalTouchSelection && !mobileHistoryOpen && (
                  <div
                    ref={modalSelectionBarRef}
                    className="pointer-events-none absolute inset-x-3 bottom-3 z-20 flex justify-end"
                  >
                    <div
                      onPointerDown={() => {
                        modalPopupInteractingRef.current = true
                        modalTapSelectionRef.current = { text: modalTouchSelection, ts: Date.now() }
                      }}
                      onPointerCancel={() => {
                        modalPopupInteractingRef.current = false
                        modalTapSelectionRef.current = null
                      }}
                      onMouseDown={(e) => {
                        e.preventDefault()
                        modalPopupInteractingRef.current = true
                      }}
                      className="pointer-events-auto flex max-w-full select-none items-center gap-1 rounded-full p-1 shadow-xl"
                      style={{ backgroundColor: '#D97706' }}
                    >
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation()
                          const activeQuote = resolveTapSelectionQuote({
                            liveSelection: modalTouchSelection,
                            saved: modalTapSelectionRef.current,
                            nowMs: Date.now(),
                          })
                          handleApplyModalSelectionQuote(activeQuote)
                        }}
                        className="flex min-w-0 items-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-semibold text-white transition-transform active:scale-95"
                      >
                        <Sparkles className="h-3.5 w-3.5 shrink-0" />
                        <span className="truncate">
                          {formatModalSelectionActionLabel(modalTouchSelection)}
                        </span>
                      </button>
                      <button
                        type="button"
                        aria-label="取消引用选中"
                        onClick={(e) => {
                          e.stopPropagation()
                          handleDismissModalSelection()
                        }}
                        className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-white/85 hover:bg-black/15 hover:text-white"
                      >
                        <X className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                )}
                </div>

                {/* Single Unified Bottom Composer Dock */}
                <div
                  className="shrink-0 border-t p-2.5 space-y-1.5"
                  style={{
                    backgroundColor: 'var(--wd-surface-soft)',
                    borderColor: 'var(--wd-border)',
                    paddingBottom: isMobileSheet ? 'max(10px, env(safe-area-inset-bottom, 10px))' : undefined,
                  }}
                >
                  {pendingQuote && (
                    <div
                      className="flex items-start justify-between gap-2 rounded-lg border px-2.5 py-1 text-[11px]"
                      style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                    >
                      <span className="line-clamp-2 opacity-80">引用：{pendingQuote}</span>
                      <button type="button" onClick={onClearQuote} className="opacity-60 hover:opacity-100">
                        <X className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  )}
                  <div
                    className="flex items-end gap-2 rounded-xl border p-2"
                    style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                  >
                    <textarea
                      ref={composerInputRef}
                      rows={!isMobileSheet ? 2 : 1}
                      enterKeyHint="send"
                      value={composerInput}
                      onChange={(e) => {
                        setComposerInput(e.target.value)
                        if (!hasSessionView) {
                          setHitsExpandedOverride(null)
                        }
                        syncTextareaHeight(e.currentTarget, composerMinHeight, composerMaxHeight)
                      }}
                      onCompositionEnd={(e) => {
                        syncTextareaHeight(e.currentTarget, composerMinHeight, composerMaxHeight)
                      }}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                          e.preventDefault()
                          handleComposerSubmit()
                        }
                      }}
                      placeholder={
                        hasSessionView
                          ? composerMode === 'research'
                            ? modalLayout.showKeyboardHints
                              ? '继续外网深挖追问（异步执行，可按 Esc 回正文阅读）…'
                              : '继续外网深挖追问（后台执行，可先回正文阅读）…'
                            : modalLayout.showKeyboardHints
                              ? '顺着结论继续追问…（Enter 发送 · Esc 收起保活）'
                              : '顺着结论继续追问…'
                          : scopeType === 'wiki'
                            ? modalLayout.showKeyboardHints
                              ? `问 AI 或检索「${wikiName}」…（打字直跳 · Enter 快整合）`
                              : `问 AI 或检索「${wikiName}」…`
                            : scopeType === 'filing'
                              ? `围绕当前财报${filingContext?.pageNumber ? ` p.${filingContext.pageNumber}` : ''}向 AI 提问…`
                              : scopeType === 'research'
                                ? '围绕当前投研报告与双库/一手原件深度追问…'
                                : `围绕当前稿件向 AI 提问或对照「${wikiName}」…`
                      }
                      className="min-h-[28px] flex-1 resize-none overflow-hidden bg-transparent text-[16px] md:text-xs outline-none leading-relaxed"
                    />
                    {searchLoading && !hasSessionView && (
                      <Loader2 className="mb-2 h-4 w-4 shrink-0 animate-spin opacity-60" />
                    )}
                    <button
                      type="button"
                      disabled={!composerInput.trim()}
                      onClick={handleComposerSubmit}
                      aria-label={
                        composerMode === 'research'
                          ? '深挖'
                          : !hasSessionView && scopeType === 'wiki'
                            ? '整合'
                            : '发送'
                      }
                      className="shrink-0 rounded-lg p-2 text-white disabled:opacity-40"
                      style={{ backgroundColor: composerMode === 'research' ? '#0284c7' : 'var(--wd-accent)' }}
                    >
                      <Send className="h-3.5 w-3.5" />
                    </button>
                  </div>
                  <div className="flex items-center justify-between gap-2 px-1 text-[10px] opacity-55">
                    <span className="truncate">
                      夜间定时任务将自动提炼有价值洞见（无需每次手动归档）
                    </span>
                    {activeThread && completedTurnCount > 0 && (
                      <button
                        type="button"
                        onClick={() => onOpenWritebackThread(activeThread)}
                        className="shrink-0 hover:opacity-100 underline"
                      >
                        立即存一条
                      </button>
                    )}
                  </div>
                </div>
              </div>
            </div>
          </div>

          {!modalLayout.useTouchFab && modalDesktopPopup && (
            <div
              ref={modalSelectionBarRef}
              onPointerDown={() => {
                modalPopupInteractingRef.current = true
              }}
              onMouseDown={(e) => {
                e.preventDefault()
                modalPopupInteractingRef.current = true
              }}
              className="fixed z-[60] flex -translate-x-1/2 -translate-y-full select-none items-center gap-1 rounded-full border px-2 py-1 shadow-xl"
              style={{
                left: modalDesktopPopup.x,
                top: modalDesktopPopup.y,
                backgroundColor: 'var(--wd-surface)',
                borderColor: 'var(--wd-border)',
              }}
            >
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation()
                  handleApplyModalSelectionQuote(modalDesktopPopup.text)
                }}
                className="flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-semibold text-white"
                style={{ backgroundColor: 'var(--wd-accent)' }}
              >
                <Sparkles className="h-3 w-3" />
                引用追问
              </button>
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation()
                  modalPopupInteractingRef.current = false
                  void handleCopyModalSelection()
                }}
                className="flex items-center gap-1 rounded-full px-2 py-1 text-xs hover:bg-black/5"
                style={{ color: 'var(--wd-ink)' }}
              >
                {modalCopied ? <Check className="h-3 w-3 text-emerald-500" /> : <Copy className="h-3 w-3" />}
                {modalCopied ? '已复制' : '复制'}
              </button>
            </div>
          )}
        </div>
      )}

      {/* Docked WeChat-style Background Pill (Desktop) */}
      {!modalLayout.useTouchFab && !isOpen && bgSummary.visible && (
        <div className="fixed right-5 bottom-5 z-40 flex flex-col items-end gap-2">
          {multiListOpen && runningBadgeItems.length > 1 && (
            <div
              className="w-64 rounded-xl border p-2 shadow-xl space-y-1 text-xs"
              style={{
                backgroundColor: 'var(--wd-surface)',
                borderColor: 'var(--wd-border)',
              }}
            >
              {runningBadgeItems.map((item) => (
                <button
                  key={item.messageId}
                  type="button"
                  onClick={() => {
                    onSelectThread(item.threadId)
                    setMultiListOpen(false)
                    onChangeModalMode('maximized')
                  }}
                  className="flex w-full items-center justify-between gap-2 rounded-lg px-2 py-1.5 text-left hover:bg-black/5"
                >
                  <span className="truncate">{item.title}</span>
                  <span className="shrink-0 font-mono text-[10px] opacity-65">
                    {item.stage === 'queued' ? '排队' : `${item.elapsedSec}s`}
                  </span>
                </button>
              ))}
            </div>
          )}

          <button
            type="button"
            onClick={() => {
              if (runningBadgeItems.length > 1) {
                setMultiListOpen((v) => !v)
                return
              }
              if (hasReturnAnchor && onReturnToQaAnchor) {
                onReturnToQaAnchor()
                return
              }
              if (bgSummary.targetThreadId) {
                onSelectThread(bgSummary.targetThreadId)
              }
              onChangeModalMode('maximized')
            }}
            className="flex items-center gap-2 rounded-full border px-3.5 py-2 text-xs font-semibold shadow-xl backdrop-blur-md transition-transform hover:-translate-y-0.5"
            style={{
              backgroundColor: 'var(--wd-surface)',
              borderColor:
                bgSummary.level === 'done'
                  ? 'rgba(16, 185, 129, 0.7)'
                  : bgSummary.level === 'running'
                    ? 'rgba(245, 158, 11, 0.7)'
                    : 'var(--wd-accent)',
            }}
          >
            <span
              className={`h-2.5 w-2.5 rounded-full ${
                bgSummary.level === 'done'
                  ? 'bg-emerald-500'
                  : bgSummary.level === 'running'
                    ? 'animate-pulse bg-amber-500'
                    : 'bg-sky-500'
              }`}
            />
            <span className="max-w-[240px] truncate">{bgSummary.label}</span>
          </button>
        </div>
      )}

      {/* Mobile / Touch Unified Floating Action Button */}
      {modalLayout.useTouchFab && (!isOpen || Boolean(coarseSelection)) && (
        <div
          className="fixed right-4 z-30 flex flex-col items-end gap-2"
          style={{ bottom: 'max(18px, calc(env(safe-area-inset-bottom, 0px) + 14px))' }}
        >
          {multiListOpen && fabState.hasMultiTasks && runningBadgeItems.length > 1 && (
            <div
              className="w-64 max-w-[calc(100vw-32px)] rounded-xl border p-2 shadow-xl space-y-1 text-xs"
              style={{
                backgroundColor: 'var(--wd-surface)',
                borderColor: 'var(--wd-border)',
              }}
            >
              {runningBadgeItems.map((item) => (
                <button
                  key={item.messageId}
                  type="button"
                  onClick={() => {
                    onSelectThread(item.threadId)
                    setMultiListOpen(false)
                    onChangeModalMode('maximized')
                  }}
                  className="flex w-full items-center justify-between gap-2 rounded-lg px-2 py-2 text-left hover:bg-black/5"
                >
                  <span className="truncate">{item.title}</span>
                  <span className="shrink-0 font-mono text-[10px] opacity-65">
                    {item.stage === 'queued' ? '排队' : `${item.elapsedSec}s`}
                  </span>
                </button>
              ))}
            </div>
          )}

          <button
            type="button"
            onPointerDown={() => {
              if (coarseSelection) {
                tapSelectionRef.current = { text: coarseSelection, ts: Date.now() }
              } else {
                tapSelectionRef.current = null
              }
            }}
            onMouseDown={(e) => {
              if (coarseSelection) e.preventDefault()
            }}
            onClick={() => {
              const saved =
                tapSelectionRef.current && Date.now() - tapSelectionRef.current.ts <= 600
                  ? tapSelectionRef.current.text
                  : ''
              tapSelectionRef.current = null
              const activeQuote = coarseSelection || saved
              if (activeQuote) {
                setMultiListOpen(false)
                onAskSelectionFromFab(activeQuote)
              } else if (fabState.hasMultiTasks) {
                setMultiListOpen((v) => !v)
              } else if (hasReturnAnchor && onReturnToQaAnchor) {
                onReturnToQaAnchor()
              } else if (bgSummary.visible && bgSummary.targetThreadId) {
                onSelectThread(bgSummary.targetThreadId)
                onChangeModalMode('maximized')
              } else {
                onChangeModalMode('maximized')
              }
            }}
            className="flex items-center gap-1.5 rounded-full px-4 py-2.5 text-xs font-semibold text-white shadow-xl transition-transform active:scale-95"
            style={{
              backgroundColor:
                fabState.tone === 'selection'
                  ? '#D97706'
                  : fabState.tone === 'done'
                    ? '#059669'
                    : 'var(--wd-accent)',
            }}
          >
            {fabState.showSpinner ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : fabState.showDot ? (
              <span
                className={`h-2 w-2 rounded-full ${
                  fabState.tone === 'done' ? 'bg-emerald-200' : 'bg-sky-200'
                }`}
              />
            ) : (
              <Sparkles className="h-4 w-4" />
            )}
            <span>{fabState.label}</span>
          </button>
        </div>
      )}
    </>
  )
}
