import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react'
import { Loader2, X } from 'lucide-react'
import { api } from './api/client'
import { AuthGuardModal } from './components/AuthGuardModal'
import { DeskHomeView } from './components/DeskHomeView'
import { DeskTopBar } from './components/DeskTopBar'
import { EdgeSwipeBackIndicator } from './components/EdgeSwipeBackIndicator'
import { InboxView } from './components/InboxView'
import { PageView } from './components/PageView'
import { ResearchFlowCard } from './components/ResearchFlowCard'
import { ResearchReportView } from './components/ResearchReportView'
import { UnifiedDeskModal } from './components/UnifiedDeskModal'
import { VicWorkbenchView } from './components/VicWorkbenchView'
import { WikiCardStreamView } from './components/WikiCardStreamView'
import { WikiSidebar } from './components/WikiSidebar'
import type { WritebackInboxDocInfo } from './components/WritebackModal'
import { initPwaAutoUpdate } from './utils/pwaUpdate'
import { DEFAULT_INBOX_STATUS_FILTER } from './utils/inboxBatch'
import {
  formatIngestSuccessToast,
  pickPrimaryIngestedPath,
  resolveDefaultIngestWikiId,
  shouldAutoExecuteInboxIngest,
} from './utils/inboxIngest'
import { isEntryPagePath } from './utils/wikiActivity'
import { mergeUpdatedInboxDoc } from './utils/knowledgeLoop'
import { useEdgeSwipeBack } from './utils/useEdgeSwipeBack'
import { shouldShowOnboarding } from './utils/onboarding'
import {
  resolveAiDeskContext,
  resolveAiDeskPresentation,
  resolveCmdJAction,
} from './utils/aiDeskLayout'

const FilingViewer = lazy(() =>
  import('./components/FilingViewer').then((m) => ({ default: m.FilingViewer }))
)
const InboxIngestModal = lazy(() =>
  import('./components/InboxIngestModal').then((m) => ({ default: m.InboxIngestModal }))
)
const SettingsModal = lazy(() =>
  import('./components/SettingsModal').then((m) => ({ default: m.SettingsModal }))
)
const OnboardingModal = lazy(() =>
  import('./components/OnboardingModal').then((m) => ({ default: m.OnboardingModal }))
)
const TrackedCompaniesModal = lazy(() =>
  import('./components/TrackedCompaniesModal').then((m) => ({ default: m.TrackedCompaniesModal }))
)
const WritebackModal = lazy(() =>
  import('./components/WritebackModal').then((m) => ({ default: m.WritebackModal }))
)
import type {
  ActiveQATask,
  AgentAuthStatus,
  AppConfig,
  ArchiveRunReports,
  DeskRadarResponse,
  EarningsReminderItem,
  FilingAnnotation,
  FilingCatalogCompany,
  FilingMaterialItem,
  FilingMetaResponse,
  FilingPrefs,
  InboxDoc,
  InboxChannel,
  InboxChannelCounts,
  InboxReviewStatus,
  InboxStatusCounts,
  PageMaterialsResponse,
  QACitation,
  QAMessage,
  QAThread,
  ReaderTheme,
  RecentResearchItem,
  ResearchDraftPlan,
  ResearchRunRecord,
  UnifiedModalMode,
  VicCatalogItem,
  VicOpportunityItem,
  WikiActivityResponse,
  WikiPageData,
  WikiPinnedItem,
  WikiProfile,
  WikiTreeNode,
  WritebackIntent,
  WritebackRun,
} from './types'

const DEFAULT_FILING_PREFS: FilingPrefs = {
  scan_mode: 'sliding_window',
  auto_prepass: true,
  lookahead_pages: 5,
  include_core_sections: true,
  concurrency: 4,
  max_annotations_per_page: 4,
  min_page_chars: 60,
  default_categories: ['corroborate', 'falsify', 'drift', 'risk'],
}

interface NavEntry {
  wikiId: string
  path: string
}

export default function App() {
  const [config, setConfig] = useState<AppConfig | null>(null)
  const [wikis, setWikis] = useState<WikiProfile[]>([])
  const [activeWikiId, setActiveWikiId] = useState<string>('')
  const [activeTab, setActiveTab] = useState<'home' | 'wiki' | 'inbox' | 'filings' | 'research' | 'vic' | 'flow'>('home')
  const [radar, setRadar] = useState<DeskRadarResponse | null>(null)
  const [radarLoading, setRadarLoading] = useState(false)
  const [authStatus, setAuthStatus] = useState<AgentAuthStatus | null>(null)
  const [authModalOpen, setAuthModalOpen] = useState(false)
  const [submittingIntent, setSubmittingIntent] = useState(false)
  const [flowState, setFlowState] = useState<{
    query: string
    reason: string
    plan: ResearchDraftPlan
    activeRun: ResearchRunRecord | null
    starting: boolean
    error: string | null
  } | null>(null)
  const pendingFallbackRetryRef = useRef<{ steps: string[]; engine: 'hybrid' | 'geminidock' | 'pi' } | null>(null)
  const [vicInitialIdeaId, setVicInitialIdeaId] = useState<string | null>(null)
  const [archiveReports, setArchiveReports] = useState<ArchiveRunReports | null>(null)
  const [archiveLoading, setArchiveLoading] = useState(false)
  const [archiveError, setArchiveError] = useState<string | null>(null)

  const [tree, setTree] = useState<WikiTreeNode[]>([])
  const [pinnedPages, setPinnedPages] = useState<WikiPinnedItem[]>([])
  const [totalPages, setTotalPages] = useState(0)
  const [loadingTree, setLoadingTree] = useState(false)

  const [currentPath, setCurrentPath] = useState<string>('')
  const [pageData, setPageData] = useState<WikiPageData | null>(null)
  const [pageMaterials, setPageMaterials] = useState<PageMaterialsResponse | null>(null)
  const [pageActivity, setPageActivity] = useState<WikiActivityResponse | null>(null)
  const [activityLoading, setActivityLoading] = useState(false)
  const [pageLoading, setPageLoading] = useState(false)
  const [pageError, setPageError] = useState<string | null>(null)

  const [filingCatalog, setFilingCatalog] = useState<FilingCatalogCompany[]>([])
  const [loadingFilings, setLoadingFilings] = useState(false)
  const [activeFiling, setActiveFiling] = useState<{
    material: FilingMaterialItem
    entityPath: string
    entityTitle: string
  } | null>(null)
  const [filingMeta, setFilingMeta] = useState<FilingMetaResponse | null>(null)
  const [loadingFilingMeta, setLoadingFilingMeta] = useState(false)
  const [filingPageNumber, setFilingPageNumber] = useState(0)

  const [writebackOpen, setWritebackOpen] = useState(false)
  const [writebackMode, setWritebackMode] = useState<'create' | 'history'>('create')
  const [writebackInitialRunId, setWritebackInitialRunId] = useState<string | null>(null)
  const [writebackInboxDoc, setWritebackInboxDoc] = useState<WritebackInboxDocInfo | null>(null)
  const [writebackSeed, setWritebackSeed] = useState<{
    content: string
    quote: string
    citations: QACitation[]
    threadId: string
    messageId: string
    isWholeThread?: boolean
    defaultIntent?: WritebackIntent
    threadMessageCount?: number
  } | null>(null)
  const [inboxIngestOpen, setInboxIngestOpen] = useState(false)
  const [inboxIngestDoc, setInboxIngestDoc] = useState<WritebackInboxDocInfo | null>(null)

  const [navState, setNavState] = useState<{ entries: NavEntry[]; index: number }>({
    entries: [],
    index: -1,
  })
  const navStateRef = useRef<{ entries: NavEntry[]; index: number }>({ entries: [], index: -1 })
  navStateRef.current = navState
  const activeWikiIdRef = useRef<string>('')
  activeWikiIdRef.current = activeWikiId
  const mainRef = useRef<HTMLElement>(null)
  const pageReqSeqRef = useRef(0)
  const activityReqSeqRef = useRef(0)
  const filingReqSeqRef = useRef(0)

  const [inboxDocs, setInboxDocs] = useState<InboxDoc[]>([])
  const [inboxCounts, setInboxCounts] = useState<InboxStatusCounts>({
    all: 0,
    pending: 0,
    ingested: 0,
    rejected: 0,
  })
  const [inboxChannelCounts, setInboxChannelCounts] = useState<InboxChannelCounts>({
    all: 0,
    sprout: 0,
    mature: 0,
    curate: 0,
    conflict: 0,
    external: 0,
  })
  const [inboxChannelFilter, setInboxChannelFilter] = useState<'all' | InboxChannel>('all')
  const [wikiViewMode, setWikiViewMode] = useState<'directory' | 'cards'>('directory')
  const [inboxStatusFilter, setInboxStatusFilter] = useState<'all' | InboxReviewStatus>(
    DEFAULT_INBOX_STATUS_FILTER
  )
  const [activeInboxDoc, setActiveInboxDoc] = useState<InboxDoc | null>(null)
  const [ingestingDocId, setIngestingDocId] = useState<string | null>(null)

  const [threads, setThreads] = useState<QAThread[]>([])
  const [activeThread, setActiveThread] = useState<QAThread | null>(null)
  const [activeTasks, setActiveTasks] = useState<ActiveQATask[]>([])
  const [bgTaskStatus, setBgTaskStatus] = useState<'idle' | 'running' | 'done'>('idle')

  const [sidebarOpen, setSidebarOpen] = useState(false)
  const [modalMode, setModalMode] = useState<UnifiedModalMode>('closed')
  const aiOpen = modalMode === 'maximized'
  const [qaReturnAnchor, setQaReturnAnchor] = useState<{
    threadId: string
    threadTitle: string
    wikiId: string
    pagePath: string
    jumpedTarget: string
    hops: number
  } | null>(null)
  const [pendingQuote, setPendingQuote] = useState('')
  const [pendingQuestion, setPendingQuestion] = useState('')
  const [pendingAutoSubmit, setPendingAutoSubmit] = useState(false)
  const [coarseSelection, setCoarseSelection] = useState('')

  const [searchInitialQ, setSearchInitialQ] = useState('')
  const [searchTriggerCounter, setSearchTriggerCounter] = useState(0)
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [settingsTab, setSettingsTab] = useState<'backends' | 'routing' | 'filings' | 'wikis' | 'agent' | 'extensions'>('backends')
  const [onboardingDismissed, setOnboardingDismissed] = useState(false)
  const [onboardingForceOpen, setOnboardingForceOpen] = useState(false)
  const [trackedModalOpen, setTrackedModalOpen] = useState(false)
  const [publishingRun, setPublishingRun] = useState(false)
  const [updateNotice, setUpdateNotice] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [infoToast, setInfoToast] = useState<{
    text: string
    actionLabel?: string
    onAction?: () => void
    secondaryActionLabel?: string
    onSecondaryAction?: () => void
  } | null>(null)
  const [inboxError, setInboxError] = useState<string | null>(null)
  const errorTimerRef = useRef<number | null>(null)
  const infoTimerRef = useRef<number | null>(null)
  const cmdJStateRef = useRef<{
    modalMode: UnifiedModalMode
    hasActiveThread: boolean
    latestThreadId: string | null
    returnAnchorThreadId: string | null
    selectThread: (threadId: string | null) => Promise<void>
    returnToAnchor: () => Promise<void>
  }>({
    modalMode: 'closed',
    hasActiveThread: false,
    latestThreadId: null,
    returnAnchorThreadId: null,
    selectThread: async () => {},
    returnToAnchor: async () => {},
  })

  useEffect(() => {
    if (aiOpen && activeThread && qaReturnAnchor?.threadId === activeThread.id) {
      setQaReturnAnchor(null)
    }
  }, [aiOpen, activeThread, qaReturnAnchor?.threadId])

  const openUnifiedModalWithQuery = useCallback((q = '') => {
    setSearchInitialQ(q)
    setSearchTriggerCounter((c) => c + 1)
    setModalMode('maximized')
  }, [])

  const notifyToast = useCallback(
    (
      text: string,
      actionLabel?: string,
      onAction?: () => void,
      secondaryActionLabel?: string,
      onSecondaryAction?: () => void,
      durationMs = 5000
    ) => {
      setInfoToast({
        text,
        actionLabel,
        onAction,
        secondaryActionLabel,
        onSecondaryAction,
      })
      if (infoTimerRef.current !== null) {
        window.clearTimeout(infoTimerRef.current)
      }
      infoTimerRef.current = window.setTimeout(() => {
        setInfoToast(null)
        infoTimerRef.current = null
      }, durationMs)
    },
    []
  )

  const reportError = useCallback((prefix: string, err: unknown) => {
    console.warn(prefix, err)
    const detail = err instanceof Error ? err.message : '请稍后重试'
    setActionError(`${prefix}：${detail}`)
    if (errorTimerRef.current !== null) {
      window.clearTimeout(errorTimerRef.current)
    }
    errorTimerRef.current = window.setTimeout(() => {
      setActionError(null)
      errorTimerRef.current = null
    }, 4500)
  }, [])

  useEffect(() => {
    return () => {
      if (errorTimerRef.current !== null) {
        window.clearTimeout(errorTimerRef.current)
      }
      if (infoTimerRef.current !== null) {
        window.clearTimeout(infoTimerRef.current)
      }
    }
  }, [])

  useEffect(() => initPwaAutoUpdate(setUpdateNotice), [])

  // Apply theme to <html>
  const theme = config?.reader_prefs?.theme || 'warm'
  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme)
    document.documentElement.classList.toggle('dark', theme === 'dark')
    const meta = document.querySelector('meta[name="theme-color"]')
    if (meta) {
      meta.setAttribute(
        'content',
        theme === 'dark' ? '#141413' : theme === 'clean' ? '#F8FAFC' : '#FAF7F2'
      )
    }
  }, [theme])

  // Global Cmd+K / Ctrl+K for unified omnibox, Cmd+J / Ctrl+J to toggle active conversation
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        openUnifiedModalWithQuery('')
      } else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'j') {
        e.preventDefault()
        const cur = cmdJStateRef.current
        const isCurrentlyOpen = cur.modalMode === 'maximized'
        const action = resolveCmdJAction({
          modalMode: cur.modalMode,
          hasActiveThread: cur.hasActiveThread,
          latestThreadId: cur.latestThreadId,
          returnAnchorThreadId: cur.returnAnchorThreadId,
        })
        if (!isCurrentlyOpen && cur.returnAnchorThreadId && action.resumeThreadId === cur.returnAnchorThreadId) {
          void cur.returnToAnchor()
          return
        }
        setModalMode(action.nextModalMode)
        if (action.resumeThreadId) {
          void cur.selectThread(action.resumeThreadId)
        }
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [openUnifiedModalWithQuery])

  const loadInboxList = useCallback(
    async (
      q = '',
      status: 'all' | InboxReviewStatus = inboxStatusFilter,
      channel: 'all' | InboxChannel = inboxChannelFilter
    ) => {
      try {
        const res = await api.listInboxDocsByChannel({
          q,
          limit: 50,
          status,
          channel,
        })
        setInboxDocs(res.documents || [])
        if (res.counts) setInboxCounts(res.counts)
        if (res.channel_counts) setInboxChannelCounts(res.channel_counts)
        setInboxError(null)
      } catch (err) {
        console.warn('加载收件箱列表失败', err)
        setInboxError(err instanceof Error ? err.message : '加载收件箱列表失败')
      }
    },
    [inboxStatusFilter, inboxChannelFilter]
  )

  const loadThreads = useCallback(
    async (scopeType: 'wiki' | 'inbox' | 'filing' | 'research', scopeId: string, pagePath?: string) => {
      if (!scopeId) {
        setThreads([])
        return
      }
      try {
        const res = await api.listQAThreads(scopeType, scopeId, pagePath)
        setThreads(res.threads || [])
      } catch (err) {
        console.warn('加载问答会话列表失败', err)
        setThreads([])
      }
    },
    []
  )

  const loadFilingCatalog = useCallback(async () => {
    setLoadingFilings(true)
    try {
      const res = await api.getFilingsCatalog()
      setFilingCatalog(res.companies || [])
    } catch (err) {
      setFilingCatalog([])
      reportError('加载财报目录失败', err)
    } finally {
      setLoadingFilings(false)
    }
  }, [reportError])

  const handleFilingMarkdownReady = useCallback((relPath: string) => {
    setFilingCatalog((prev) => {
      let changed = false
      const next = prev.map((comp) => {
        let compChanged = false
        const files = comp.files.map((f) => {
          if (f.rel_path === relPath && !f.has_markdown) {
            changed = true
            compChanged = true
            return { ...f, has_markdown: true }
          }
          return f
        })
        return compChanged ? { ...comp, files } : comp
      })
      return changed ? next : prev
    })
    setPageMaterials((prev) => {
      if (!prev) return prev
      let changed = false
      const materials = prev.materials.map((m) => {
        if (m.rel_path === relPath && !m.has_markdown) {
          changed = true
          return { ...m, has_markdown: true }
        }
        return m
      })
      return changed ? { ...prev, materials } : prev
    })
    setActiveFiling((prev) => {
      if (!prev || prev.material.rel_path !== relPath || prev.material.has_markdown) {
        return prev
      }
      return { ...prev, material: { ...prev.material, has_markdown: true } }
    })
  }, [])

  const loadWikiActivity = useCallback(async (wikiId: string, refresh = false) => {
    if (!wikiId) return
    const actSeq = ++activityReqSeqRef.current
    setActivityLoading(true)
    try {
      const act = await api.getWikiActivity(wikiId, 14, refresh)
      if (actSeq === activityReqSeqRef.current) {
        setPageActivity(act)
      }
    } catch (err) {
      console.warn('加载知识库产出动态失败', err)
      if (actSeq === activityReqSeqRef.current) {
        setPageActivity(null)
      }
    } finally {
      if (actSeq === activityReqSeqRef.current) {
        setActivityLoading(false)
      }
    }
  }, [])

  const openWikiPage = useCallback(
    async (
      wikiId: string,
      path: string,
      options?: { pushHistory?: boolean; anchor?: string; syncUrl?: boolean }
    ) => {
      if (!wikiId) return
      const reqSeq = ++pageReqSeqRef.current
      setPageLoading(true)
      setPageError(null)
      try {
        const data = await api.getWikiPage(wikiId, path)
        if (reqSeq !== pageReqSeqRef.current) return
        setPageData(data)
        setCurrentPath(data.rel_path)
        setPageMaterials(null)
        const entryHint =
          wikis.find((w) => w.id === wikiId)?.entry_page || 'index.md'
        if (data.is_entry_page || isEntryPagePath(data.rel_path, entryHint)) {
          setPageActivity(null)
          void loadWikiActivity(wikiId, false)
        } else {
          activityReqSeqRef.current += 1
          setPageActivity(null)
          setActivityLoading(false)
        }
        void api
          .getPageMaterials(wikiId, data.rel_path)
          .then((m) => {
            if (reqSeq === pageReqSeqRef.current) setPageMaterials(m)
          })
          .catch((err) => {
            console.warn('加载关联财报材料失败', err)
            if (reqSeq === pageReqSeqRef.current) setPageMaterials(null)
          })

        if (options?.pushHistory !== false) {
          setNavState((prev) => {
            const clipped = prev.entries.slice(0, prev.index + 1)
            const last = clipped[clipped.length - 1]
            if (last && last.wikiId === wikiId && last.path === data.rel_path) {
              return { entries: clipped, index: clipped.length - 1 }
            }
            const nextEntries = [...clipped, { wikiId, path: data.rel_path }]
            return { entries: nextEntries, index: nextEntries.length - 1 }
          })
        }

        if (options?.syncUrl !== false) {
          const url = `/?wiki=${encodeURIComponent(wikiId)}&path=${encodeURIComponent(data.rel_path)}`
          window.history.replaceState(null, '', url)
        }

        if (options?.anchor) {
          window.setTimeout(() => {
            if (reqSeq !== pageReqSeqRef.current) return
            document
              .getElementById(options.anchor!)
              ?.scrollIntoView({ behavior: 'smooth', block: 'start' })
          }, 80)
        }
      } catch (err) {
        if (reqSeq !== pageReqSeqRef.current) return
        setPageError(err instanceof Error ? err.message : '加载页面失败')
      } finally {
        if (reqSeq === pageReqSeqRef.current) {
          setPageLoading(false)
        }
      }
    },
    [wikis, loadWikiActivity]
  )

  const loadWikiTreeAndEntry = useCallback(
    async (
      wikiId: string,
      explicitPath?: string,
      forceRefresh = false,
      pushHistory = true,
      anchor?: string,
      syncUrl = true
    ) => {
      setLoadingTree(true)
      try {
        const res = await api.getWikiTree(wikiId, forceRefresh)
        setTree(res.tree || [])
        setPinnedPages(res.pinned_pages || [])
        setTotalPages(res.total_pages || 0)
        const targetPath = explicitPath || res.wiki.entry_page || 'index.md'
        await openWikiPage(wikiId, targetPath, { pushHistory, anchor, syncUrl })
        await loadThreads('wiki', wikiId)
      } catch (err) {
        setPageError(err instanceof Error ? err.message : '加载知识库目录失败')
        reportError('加载知识库失败', err)
      } finally {
        setLoadingTree(false)
      }
    },
    [openWikiPage, loadThreads, reportError]
  )

  const openInboxDoc = useCallback(
    async (docId: string) => {
      try {
        const doc = await api.getInboxDoc(docId, true, true)
        setActiveInboxDoc(doc)
        setActiveTab('inbox')
        setPendingQuote('')
        setPendingQuestion('')
        setCoarseSelection('')
        window.history.replaceState(null, '', `/d/${encodeURIComponent(doc.doc_id)}`)
        await loadThreads('inbox', doc.doc_id)
        setActiveThread(null)
      } catch (err) {
        reportError('打开收件箱稿件失败', err)
      }
    },
    [loadThreads, reportError]
  )

  const reloadWikis = useCallback(async () => {
    const wRes = await api.listWikis()
    const list = wRes.wikis || []
    setWikis(list)
    if (list.length > 0 && !list.some((w) => w.id === activeWikiId)) {
      const firstId = list[0].id
      setActiveWikiId(firstId)
      await loadWikiTreeAndEntry(firstId)
    }
  }, [activeWikiId, loadWikiTreeAndEntry])

  const loadRadar = useCallback(async () => {
    setRadarLoading(true)
    try {
      const res = await api.getDeskRadar()
      setRadar(res)
      if (res.auth_status) setAuthStatus(res.auth_status)
    } catch (err) {
      console.warn('加载 AI Desk 雷达失败', err)
    } finally {
      setRadarLoading(false)
    }
  }, [])

  const openWaitingRun = useCallback((r: ResearchRunRecord) => {
    setSidebarOpen(false)
    setFlowState({
      query: r.user_prompt || `研究 ${r.company_name}`,
      reason:
        r.status === 'waiting_human'
          ? r.current_step === 'waiting_human:data_quality_gate'
            ? 'Wave 0 数据体检闸门已拦截（0 Token），请先查看缺口/异常明细并决定重抽、放行或归档。'
            : 'Wave 1 排雷闸门已拦截，等待你确认是否继续并发跑 3R + 拆解或终止归档。'
          : '任务正在后台执行中，可实时查看进度或停止。',
      plan: {
        symbol: r.symbol,
        canonical_code: r.canonical_code,
        company_name: r.company_name,
        period: r.period,
        intent_kind: (r.intent_kind === 'precise' || r.intent_kind === 'vic' ? r.intent_kind : 'broad'),
        selected_steps: r.steps,
        available_steps: [],
        recommended_engine: r.engine === 'pi_fastpath' ? 'pi' : r.engine,
        engine_note: '',
      },
      activeRun: r,
      starting: false,
      error: null,
    })
    setActiveTab('flow')
  }, [])

  const openRecentResearch = useCallback(async (item: RecentResearchItem) => {
    setSidebarOpen(false)
    if (item.source === 'local' && (item.status === 'running' || item.status === 'waiting_human')) {
      try {
        const res = await api.getResearchRun(item.run_id)
        openWaitingRun(res.run)
        return
      } catch (err) {
        reportError('加载任务失败', err)
      }
    }
    setActiveTab('research')
    setActiveThread(null)
    setPendingQuote('')
    setPendingQuestion('')
    setPendingAutoSubmit(false)
    setCoarseSelection('')
    setArchiveLoading(true)
    setArchiveError(null)
    void loadThreads('research', item.run_id)
    try {
      const data =
        item.source === 'local'
          ? await api.getResearchRunReports(item.run_id)
          : await api.getArchiveReports(item.run_id)
      setArchiveReports(data)
    } catch (err) {
      setArchiveReports(null)
      setArchiveError(err instanceof Error ? err.message : '加载投研报告失败')
    } finally {
      setArchiveLoading(false)
    }
  }, [reportError])

  const submitNaturalLanguage = useCallback(
    async (
      text: string,
      extraCompany?: { symbol?: string; name?: string; period?: string; from_vic?: boolean }
    ): Promise<boolean> => {
      const q = text.trim()
      if (!q && !extraCompany) return false
      setSubmittingIntent(true)
      try {
        const res = await api.classifyDeskIntent({
          text: q,
          wiki_id: activeWikiId,
          extra_company: extraCompany,
        })
        if (res.kind !== 'general_qa' && res.draft_plan) {
          setFlowState({
            query: q || `分析 ${res.draft_plan.company_name}`,
            reason: res.reason,
            plan: res.draft_plan,
            activeRun: null,
            starting: false,
            error: null,
          })
          setActiveTab('flow')
          setSidebarOpen(false)
          return true
        }
      } catch {
        // Fallback to direct Q&A overlay if intent service errors
      } finally {
        setSubmittingIntent(false)
      }
      setActiveThread(null)
      setPendingQuote('')
      setPendingQuestion(q)
      setPendingAutoSubmit(Boolean(q))
      setModalMode('maximized')
      return true
    },
    [activeWikiId]
  )

  const handleConfirmStartResearch = useCallback(
    async (steps: string[], engine: 'hybrid' | 'geminidock' | 'pi', allowFallback = false) => {
      if (!flowState) return
      setFlowState((prev) => (prev ? { ...prev, starting: true, error: null } : prev))
      try {
        const res = await api.startResearchRun({
          symbol: flowState.plan.symbol,
          company_name: flowState.plan.company_name,
          period: flowState.plan.period,
          user_prompt: flowState.query,
          intent_kind: flowState.plan.intent_kind,
          steps,
          engine,
          allow_fallback: allowFallback,
        })
        setFlowState((prev) => (prev ? { ...prev, starting: false, activeRun: res.run } : prev))
        void loadRadar()
      } catch (err) {
        const msg = err instanceof Error ? err.message : '启动投研任务失败'
        if (msg.includes('授权') || msg.includes('过期') || msg.includes('失效')) {
          pendingFallbackRetryRef.current = { steps, engine }
          setAuthModalOpen(true)
          void api.getAgentAuthStatus().then(setAuthStatus).catch(() => {})
        }
        setFlowState((prev) => (prev ? { ...prev, starting: false, error: msg } : prev))
      }
    },
    [flowState, loadRadar]
  )

  const handleHomeSubmit = useCallback(
    (text: string): Promise<boolean> => submitNaturalLanguage(text),
    [submitNaturalLanguage]
  )

  const handleConvertVicItem = useCallback(
    (item: VicCatalogItem | VicOpportunityItem) => {
      const label = item.company_cn || item.name || item.ticker
      void submitNaturalLanguage(`将 VIC 挖宝选出的 ${label} 转入正式投研`, {
        symbol: item.workup_symbol || item.ticker,
        name: label,
        from_vic: true,
      })
    },
    [submitNaturalLanguage]
  )

  const handleLaunchEarningsUpdate = useCallback(
    (item: EarningsReminderItem) => {
      void submitNaturalLanguage(`拆解 ${item.name} ${item.period} 财报`, {
        symbol: item.ticker,
        name: item.name,
        period: item.period,
      })
    },
    [submitNaturalLanguage]
  )

  // Initial Bootstrap
  useEffect(() => {
    let mounted = true
    const init = async () => {
      try {
        const [cfg, wRes] = await Promise.all([api.getConfig(), api.listWikis()])
        if (!mounted) return
        setConfig(cfg)
        const list = wRes.wikis || []
        setWikis(list)
        void loadInboxList()
        void loadRadar()
        void api
          .listActiveQA()
          .then((res) => {
            if (mounted && res.tasks) setActiveTasks(res.tasks)
          })
          .catch(() => {})

        const pathname = window.location.pathname
        const dMatch = pathname.match(/^\/d\/([a-z0-9_-]+)/i)
        if (dMatch) {
          if (list[0]) setActiveWikiId(list[0].id)
          await openInboxDoc(dMatch[1])
          return
        }

        const params = new URLSearchParams(window.location.search)
        const qWiki = params.get('wiki')
        const qPath = params.get('path') || undefined
        const chosen =
          (qWiki && list.find((w) => w.id === qWiki)?.id) || list[0]?.id || ''
        if (chosen) {
          setActiveWikiId(chosen)
          const hasExplicitRoute = Boolean(qWiki || qPath)
          if (hasExplicitRoute) {
            setActiveTab('wiki')
            if (window.innerWidth >= 1024) setSidebarOpen(true)
          }
          await loadWikiTreeAndEntry(chosen, qPath, false, hasExplicitRoute, undefined, hasExplicitRoute)
        }
      } catch (err) {
        if (mounted) {
          setPageError(err instanceof Error ? err.message : '初始化失败')
        }
      }
    }
    void init()
    return () => {
      mounted = false
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const handleSelectWiki = async (wikiId: string) => {
    setActiveTab('wiki')
    setActiveInboxDoc(null)
    setActiveFiling(null)
    setActiveWikiId(wikiId)
    setActiveThread(null)
    setPendingQuote('')
    setPendingQuestion('')
    setCoarseSelection('')
    await loadWikiTreeAndEntry(wikiId)
    if (window.innerWidth < 1024) setSidebarOpen(false)
  }

  const handleSelectTab = async (tab: 'wiki' | 'inbox' | 'filings') => {
    setActiveTab(tab)
    setPendingQuote('')
    setPendingQuestion('')
    setCoarseSelection('')
    setActiveThread(null)
    if (tab === 'inbox') {
      await loadInboxList()
      if (activeInboxDoc) {
        await loadThreads('inbox', activeInboxDoc.doc_id)
      } else {
        setThreads([])
      }
    } else if (tab === 'filings') {
      if (filingCatalog.length === 0) {
        void loadFilingCatalog()
      }
      if (activeFiling && activeWikiId) {
        await loadThreads('filing', activeWikiId, activeFiling.material.rel_path)
      } else {
        setThreads([])
      }
    } else if (activeWikiId) {
      await loadThreads('wiki', activeWikiId)
    }
  }

  const openFilingMaterial = async (
    item: FilingMaterialItem,
    entityPathOverride?: string,
    entityTitleOverride?: string
  ) => {
    const reqSeq = ++filingReqSeqRef.current
    const ePath = entityPathOverride ?? (activeTab === 'wiki' ? currentPath : '')
    const eTitle = entityTitleOverride ?? (activeTab === 'wiki' ? pageData?.title || '' : '')
    setActiveFiling({ material: item, entityPath: ePath, entityTitle: eTitle })
    setActiveTab('filings')
    setFilingPageNumber(0)
    setFilingMeta(null)
    setLoadingFilingMeta(true)
    setActiveThread(null)
    setPendingQuote('')
    setPendingQuestion('')
    setCoarseSelection('')
    if (activeWikiId) {
      void loadThreads('filing', activeWikiId, item.rel_path)
    }
    if (window.innerWidth < 1024) setSidebarOpen(false)
    try {
      const m = await api.getFilingMeta(item.rel_path, activeWikiId)
      if (reqSeq !== filingReqSeqRef.current) return
      setFilingMeta(m)
      if (!ePath && m.matched_entity_path) {
        setActiveFiling((prev) =>
          prev && prev.material.rel_path === item.rel_path
            ? {
                ...prev,
                entityPath: m.matched_entity_path || '',
                entityTitle: m.matched_entity_title || prev.entityTitle,
              }
            : prev
        )
      }
    } catch (err) {
      if (reqSeq !== filingReqSeqRef.current) return
      setFilingMeta(null)
      reportError('解析财报元数据失败（仍可阅读原文）', err)
    } finally {
      if (reqSeq === filingReqSeqRef.current) {
        setLoadingFilingMeta(false)
      }
    }
  }

  const handleSelectPage = async (path: string, anchor?: string, opts?: { fromQaJump?: boolean }) => {
    setActiveTab('wiki')
    setActiveFiling(null)
    setPendingQuestion('')
    setCoarseSelection('')
    if (!opts?.fromQaJump && !aiOpen) {
      setQaReturnAnchor((prev) => (prev ? { ...prev, hops: prev.hops + 1 } : null))
    }
    await openWikiPage(activeWikiId, path, { pushHistory: true, anchor })
    if (window.innerWidth < 1024) setSidebarOpen(false)
  }

  const handleGoBack = () => {
    const curNav = navStateRef.current
    if (curNav.index <= 0) return
    const nextIndex = curNav.index - 1
    const target = curNav.entries[nextIndex]
    const nextState = { ...curNav, index: nextIndex }
    navStateRef.current = nextState
    setNavState(nextState)
    if (!aiOpen) {
      setQaReturnAnchor((prev) => (prev ? { ...prev, hops: prev.hops + 1 } : null))
    }
    if (target.wikiId !== activeWikiIdRef.current) {
      activeWikiIdRef.current = target.wikiId
      setActiveWikiId(target.wikiId)
      void loadWikiTreeAndEntry(target.wikiId, target.path, false, false)
    } else {
      void openWikiPage(target.wikiId, target.path, { pushHistory: false })
    }
  }

  const handleGoForward = () => {
    const curNav = navStateRef.current
    if (curNav.index >= curNav.entries.length - 1) return
    const nextIndex = curNav.index + 1
    const target = curNav.entries[nextIndex]
    const nextState = { ...curNav, index: nextIndex }
    navStateRef.current = nextState
    setNavState(nextState)
    if (!aiOpen) {
      setQaReturnAnchor((prev) => (prev ? { ...prev, hops: prev.hops + 1 } : null))
    }
    if (target.wikiId !== activeWikiIdRef.current) {
      activeWikiIdRef.current = target.wikiId
      setActiveWikiId(target.wikiId)
      void loadWikiTreeAndEntry(target.wikiId, target.path, false, false)
    } else {
      void openWikiPage(target.wikiId, target.path, { pushHistory: false })
    }
  }

  const handleCloseInboxDoc = () => {
    setActiveInboxDoc(null)
    setThreads([])
    setActiveThread(null)
    setPendingQuote('')
    setPendingQuestion('')
    setCoarseSelection('')
    window.history.replaceState(null, '', '/')
  }

  const handleBackFromFiling = () => {
    if (!activeFiling) return
    const targetEnt = activeFiling.entityPath
    setActiveFiling(null)
    setActiveTab('wiki')
    setFilingPageNumber(0)
    setPendingQuote('')
    setPendingQuestion('')
    setCoarseSelection('')
    if (activeWikiId) void loadThreads('wiki', activeWikiId)
    if (targetEnt) void handleSelectPage(targetEnt)
  }

  const recordQaJumpAnchor = (targetLabel: string) => {
    if (!activeThread) return
    setQaReturnAnchor({
      threadId: activeThread.id,
      threadTitle: activeThread.title || '当前问答',
      wikiId: activeWikiId,
      pagePath: currentPath,
      jumpedTarget: targetLabel,
      hops: 1,
    })
  }

  const handleReturnToQaAnchor = async () => {
    const anchor = qaReturnAnchor
    if (!anchor) return
    setQaReturnAnchor(null)
    if (activeTab !== 'wiki') {
      setActiveTab('wiki')
      setActiveFiling(null)
      setActiveInboxDoc(null)
    }
    if (anchor.wikiId && activeWikiId !== anchor.wikiId) {
      setActiveWikiId(anchor.wikiId)
      await loadWikiTreeAndEntry(anchor.wikiId, anchor.pagePath || undefined, false, false)
    }
    try {
      const full = await api.getQAThread(anchor.threadId)
      setActiveThread(full)
      setModalMode('maximized')
    } catch (err) {
      setActiveThread(null)
      setModalMode('maximized')
      reportError('恢复问答会话失败', err)
    }
  }

  const handleNavigateFromDesk = async (relPath: string) => {
    const label = relPath.split('/').pop()?.replace(/\.md$/i, '') || relPath
    recordQaJumpAnchor(label)
    const hasSession = Boolean(activeThread || activeTasks.length > 0)
    setModalMode(hasSession ? 'minimized' : 'closed')
    await handleSelectPage(relPath, undefined, { fromQaJump: true })
  }

  const handleResolveAiLink = async (rawTarget: string) => {
    if (!activeWikiId) return
    const [base, anc] = rawTarget.split('#')
    try {
      const res = await api.resolveWikilink(activeWikiId, base, currentPath)
      if (res.exists && res.resolved_path) {
        const label = base.split('/').pop()?.replace(/\.md$/i, '') || base
        recordQaJumpAnchor(label)
        const hasSession = Boolean(activeThread || activeTasks.length > 0)
        setModalMode(hasSession ? 'minimized' : 'closed')
        await handleSelectPage(res.resolved_path, anc, { fromQaJump: true })
        return
      }
    } catch {
      // fall through to non-destructive toast
    }
    notifyToast(`未找到可阅读的 Wiki 页面：${base}`)
  }

  const buildFilingMaterialItem = (relPath: string): FilingMaterialItem | null => {
    const clean = (relPath || '').replace(/^filing:/i, '').split('#')[0].trim()
    if (!clean) return null
    const parts = clean.split('/')
    const code = parts[0] || ''
    const fileName = parts[parts.length - 1] || clean
    const dotIdx = fileName.lastIndexOf('.')
    const ext = dotIdx >= 0 ? fileName.slice(dotIdx).toLowerCase() : ''
    const title = dotIdx >= 0 ? fileName.slice(0, dotIdx) : fileName
    const kind: FilingMaterialItem['kind'] =
      ext === '.pdf'
        ? 'pdf'
        : clean.toLowerCase().includes('/transcripts/') || clean.toLowerCase().includes('transcript')
          ? 'transcript'
          : 'report'
    return {
      rel_path: clean,
      name: fileName,
      title,
      code,
      kind,
      ext,
      size_bytes: 0,
      mtime: 0,
    }
  }

  const handleOpenFilingFromDesk = async (relPath: string) => {
    const item = buildFilingMaterialItem(relPath)
    if (!item) return
    recordQaJumpAnchor(item.title)
    const hasSession = Boolean(activeThread || activeTasks.length > 0)
    setModalMode(hasSession ? 'minimized' : 'closed')
    await openFilingMaterial(
      item,
      activeTab === 'wiki' ? currentPath : '',
      activeTab === 'wiki' ? pageData?.title || '' : ''
    )
  }

  const handleOpenFilingFromPage = async (relPath: string) => {
    const item = buildFilingMaterialItem(relPath)
    if (!item) return
    await openFilingMaterial(
      item,
      activeTab === 'wiki' ? currentPath : '',
      activeTab === 'wiki' ? pageData?.title || '' : ''
    )
  }

  const handleOpenCrossWikiLink = async (
    targetWikiId: string,
    relPath: string,
    anchor?: string,
    fromDesk = false
  ) => {
    const cleanWid = (targetWikiId || '').trim()
    const cleanRel = (relPath || '').trim()
    if (!cleanWid || !cleanRel) return
    if (cleanWid === activeWikiId) {
      if (fromDesk) {
        await handleNavigateFromDesk(cleanRel)
      } else {
        await handleSelectPage(cleanRel, anchor)
      }
      return
    }
    const targetWiki = wikis.find((w) => w.id === cleanWid)
    if (!targetWiki) {
      notifyToast(`未挂载目标知识库：${cleanWid}`)
      return
    }
    if (fromDesk) {
      recordQaJumpAnchor(cleanRel.split('/').pop() || cleanRel)
      const hasSession = Boolean(activeThread || activeTasks.length > 0)
      setModalMode(hasSession ? 'minimized' : 'closed')
    }
    setActiveTab('wiki')
    setActiveInboxDoc(null)
    setActiveFiling(null)
    setActiveWikiId(cleanWid)
    await loadWikiTreeAndEntry(cleanWid, cleanRel, false, true, anchor)
    notifyToast(`已切换到「${targetWiki.name}」`, '返回原页', handleGoBack)
  }

  const handleChangeTheme = async (nextTheme: ReaderTheme) => {
    if (!config) return
    const nextPrefs = { ...config.reader_prefs, theme: nextTheme }
    setConfig({ ...config, reader_prefs: nextPrefs })
    try {
      const updated = await api.updateSettings({ reader_prefs: { theme: nextTheme } })
      setConfig(updated)
    } catch (err) {
      reportError('保存主题设置失败', err)
    }
  }

  const handleAskSelection = (quote: string) => {
    setPendingQuote(quote)
    setCoarseSelection('')
    setModalMode('maximized')
  }

  const handleSelectThread = async (threadId: string | null) => {
    if (!threadId) {
      setActiveThread(null)
      return
    }
    try {
      const full = await api.getQAThread(threadId)
      setActiveThread(full)
      setModalMode('maximized')
    } catch (err) {
      setActiveThread(null)
      reportError('加载对话详情失败', err)
    }
  }

  cmdJStateRef.current = {
    modalMode,
    hasActiveThread: Boolean(activeThread),
    latestThreadId: threads[0]?.id ?? null,
    returnAnchorThreadId: qaReturnAnchor?.threadId ?? null,
    selectThread: handleSelectThread,
    returnToAnchor: handleReturnToQaAnchor,
  }

  const activeWiki = wikis.find((w) => w.id === activeWikiId)
  const activeLinkedWikis = (activeWiki?.linked_wiki_ids || [])
    .map((id) => wikis.find((w) => w.id === id))
    .filter((w): w is WikiProfile => Boolean(w && w.id !== activeWikiId))
    .map((w) => ({ id: w.id, name: w.name }))

  const pageThreads = threads.filter((t) => t.page_path === currentPath)

  const aiDeskCtx = resolveAiDeskContext({
    activeTab,
    activeWikiId,
    activeWikiName: activeWiki?.name,
    currentPath,
    pageTitle: pageData?.title,
    activeInboxDoc,
    activeFiling,
    filingPageNumber,
    activeResearchRun: archiveReports
      ? {
          run_id: archiveReports.run_id,
          company_name: archiveReports.company_name,
          period: archiveReports.period,
        }
      : null,
  })

  const handleDeleteThread = async (threadId: string) => {
    try {
      await api.deleteQAThread(threadId)
      if (activeThread?.id === threadId) setActiveThread(null)
      if (qaReturnAnchor?.threadId === threadId) setQaReturnAnchor(null)
      await loadThreads(aiDeskCtx.scopeType, aiDeskCtx.scopeId, aiDeskCtx.threadListPagePath)
    } catch (err) {
      reportError('删除对话失败', err)
    }
  }

  const handleThreadUpdated = useCallback(
    async (threadId: string) => {
      const [full] = await Promise.all([
        api.getQAThread(threadId),
        loadThreads(aiDeskCtx.scopeType, aiDeskCtx.scopeId, aiDeskCtx.threadListPagePath),
      ])
      setActiveThread(full)
      if (aiDeskCtx.scopeType === 'inbox') {
        void loadInboxList('', inboxStatusFilter)
      }
    },
    [
      aiDeskCtx.scopeType,
      aiDeskCtx.scopeId,
      aiDeskCtx.threadListPagePath,
      loadThreads,
      loadInboxList,
      inboxStatusFilter,
    ]
  )

  const handleOpenWritebackFromMessage = (msg: QAMessage) => {
    const msgs = activeThread?.messages || []
    const idx = msgs.findIndex((m) => m.id === msg.id)
    let matchedQuote = ''
    if (idx > 0) {
      for (let i = idx - 1; i >= 0; i--) {
        if (msgs[i].role === 'user') {
          matchedQuote = msgs[i].quote || ''
          break
        }
      }
    }
    setWritebackInboxDoc(null)
    setWritebackInitialRunId(null)
    setWritebackSeed({
      content: msg.content,
      quote: matchedQuote,
      citations: msg.citations || [],
      threadId: msg.thread_id || activeThread?.id || '',
      messageId: msg.id,
      isWholeThread: false,
      defaultIntent: 'raw',
    })
    setWritebackMode('create')
    setWritebackOpen(true)
  }

  const handleOpenWritebackFromThread = (thread: QAThread) => {
    const doneTurns =
      thread.messages?.filter((m) => m.role === 'assistant' && m.status === 'done').length ||
      thread.message_count ||
      0
    setWritebackInboxDoc(null)
    setWritebackInitialRunId(null)
    setWritebackSeed({
      content: '',
      quote: '',
      citations: [],
      threadId: thread.id,
      messageId: '',
      isWholeThread: true,
      defaultIntent: 'new_topic',
      threadMessageCount: doneTurns,
    })
    setWritebackMode('create')
    setWritebackOpen(true)
  }

  const handleQuickSaveThread = async (thread: QAThread) => {
    if (!activeWikiId) return null
    try {
      const res = await api.quickSaveThreadWriteback({
        wiki_id: activeWikiId,
        thread_id: thread.id,
        intent: 'new_topic',
        page_type: 'research',
      })
      const run = res.run
      const targetPaths = run.target_paths || []
      const targetPath =
        targetPaths.find(
          (p) => p.endsWith('.md') && !p.endsWith('log.md') && !p.endsWith('index.md')
        ) || targetPaths[0] || ''
      const chartCount = targetPaths.filter((p) => /\.html?$/i.test(p)).length
      const hasTranscript = targetPaths.some((p) => p.includes('-对话实录.md'))
      const extras: string[] = []
      if (hasTranscript) extras.push('含对话实录')
      if (chartCount > 0) extras.push(`${chartCount} 张交互图表`)
      const extraLabel = extras.length > 0 ? `（${extras.join(' · ')}）` : ''
      const title = res.draft?.title || run.title || thread.title
      await loadWikiTreeAndEntry(activeWikiId, currentPath, true)
      notifyToast(
        `已完整保存整场对话${extraLabel}：《${title}》`,
        targetPath ? '打开笔记' : undefined,
        targetPath ? () => void handleNavigateFromDesk(targetPath) : undefined
      )
      return { run, targetPath, title }
    } catch (err) {
      reportError('一键保存整场对话失败', err)
      return null
    }
  }

  const handleQuickRevertRun = async (runId: string) => {
    try {
      const updated = await api.revertWritebackRun(runId)
      await handleWikiMutated(updated.wiki_id)
      await handleInboxReverted()
      notifyToast('已通过 git revert 撤销入库')
    } catch (err) {
      reportError('Git 回滚失败', err)
    }
  }

  const notifyIngestSuccess = (run: WritebackRun, fallbackTitle: string) => {
    const text = formatIngestSuccessToast(run, fallbackTitle)
    const primaryPath = pickPrimaryIngestedPath(run.target_paths)
    const primaryAction = run.lint_report?.regressed
      ? { label: '查看报告', handler: () => handleOpenIngestReport(run.id) }
      : primaryPath
        ? {
            label: '去查看 ↗',
            handler: () => void handleNavigateFromWriteback(run.wiki_id, primaryPath),
          }
        : { label: '查看报告', handler: () => handleOpenIngestReport(run.id) }
    const canRevert = Boolean(run.commit_after)
    notifyToast(
      text,
      primaryAction.label,
      primaryAction.handler,
      canRevert ? '撤销回滚' : undefined,
      canRevert ? () => void handleQuickRevertRun(run.id) : undefined,
      7000
    )
  }

  const handleApproveInboxIngest = (
    doc: InboxDoc,
    hasQANotes: boolean,
    options?: { forceModal?: boolean }
  ) => {
    const openModal = () => {
      setInboxIngestDoc({
        docId: doc.doc_id,
        title: doc.title,
        format: doc.format,
        sourceHint: doc.source_hint,
        hasQANotes,
      })
      setInboxIngestOpen(true)
    }

    if (options?.forceModal) {
      openModal()
      return
    }

    if (ingestingDocId) return
    const wikiId = resolveDefaultIngestWikiId(wikis, activeWikiId)
    setIngestingDocId(doc.doc_id)

    void (async () => {
      try {
        const plan = await api.planInboxIngest(doc.doc_id, {
          wiki_id: wikiId || undefined,
          include_qa_notes: hasQANotes,
        })
        if (!shouldAutoExecuteInboxIngest(plan)) {
          openModal()
          return
        }
        const res = await api.executeInboxIngest(doc.doc_id, {
          wiki_id: plan.wiki_id || wikiId || undefined,
          include_qa_notes: hasQANotes,
        })
        await handleInboxIngested(res.doc)
        await handleWikiMutated(res.run.wiki_id)
        notifyIngestSuccess(res.run, doc.title)
      } catch (err) {
        reportError('合规入库失败', err)
      } finally {
        setIngestingDocId(null)
      }
    })()
  }

  const handleOpenFullWritebackEditor = async (info: WritebackInboxDocInfo) => {
    let contentText = info.title || ''
    try {
      const full = await api.getInboxDoc(info.docId, false, true)
      contentText = full.markdown_content || full.context_text || full.title || contentText
    } catch {
      // fallback to title
    }
    setWritebackSeed({
      content: contentText,
      quote: '',
      citations: [],
      threadId: '',
      messageId: '',
    })
    setWritebackInboxDoc(info)
    setWritebackInitialRunId(null)
    setWritebackMode('create')
    setWritebackOpen(true)
  }

  const handleOpenIngestReport = (runId: string) => {
    setWritebackInboxDoc(null)
    setWritebackSeed(null)
    setWritebackInitialRunId(runId)
    setWritebackMode('history')
    setWritebackOpen(true)
  }

  const handleReviewStatusChange = async (docId: string, status: InboxReviewStatus) => {
    try {
      const updated = await api.updateInboxDoc(docId, { review_status: status })
      setActiveInboxDoc((prev) => mergeUpdatedInboxDoc(prev, updated))
      await loadInboxList('', inboxStatusFilter)
    } catch (err) {
      reportError('更新稿件审阅状态失败', err)
    }
  }

  const handleInboxIngested = async (updatedDoc: InboxDoc) => {
    setActiveInboxDoc((prev) => mergeUpdatedInboxDoc(prev, updatedDoc))
    await loadInboxList('', inboxStatusFilter)
  }

  const handleInboxReverted = async () => {
    if (activeInboxDoc) {
      try {
        const fresh = await api.getInboxDoc(activeInboxDoc.doc_id, false, true)
        setActiveInboxDoc(fresh)
      } catch (err) {
        reportError('刷新稿件状态失败', err)
      }
    }
    await loadInboxList('', inboxStatusFilter)
  }

  const handleWikiMutated = async (mutatedWikiId: string) => {
    if (mutatedWikiId === activeWikiId) {
      try {
        const res = await api.getWikiTree(activeWikiId, true)
        setTree(res.tree || [])
        setPinnedPages(res.pinned_pages || [])
        setTotalPages(res.total_pages || 0)
        if (currentPath) {
          try {
            const pg = await api.getWikiPage(activeWikiId, currentPath)
            setPageData(pg)
            if (pg.is_entry_page || isEntryPagePath(pg.rel_path, res.wiki.entry_page || 'index.md')) {
              void loadWikiActivity(activeWikiId, true)
            }
          } catch {
            // Page might have been reverted and deleted; navigate back to entry page
            await openWikiPage(activeWikiId, res.wiki.entry_page || 'index.md')
          }
        }
      } catch (err) {
        reportError('刷新知识库目录失败', err)
      }
    }
  }

  const handleNavigateFromWriteback = async (targetWikiId: string, relPath: string) => {
    setActiveTab('wiki')
    setActiveFiling(null)
    if (targetWikiId !== activeWikiId) {
      setActiveWikiId(targetWikiId)
      await loadWikiTreeAndEntry(targetWikiId, relPath, true)
    } else {
      await openWikiPage(targetWikiId, relPath, { pushHistory: true })
    }
  }

  const { gesture: swipeGesture, registerIframeDocument } = useEdgeSwipeBack({
    getMainOriginX: () => mainRef.current?.getBoundingClientRect().left ?? 0,
    getTarget: () => {
      if (sidebarOpen && window.innerWidth < 1024) return null
      const aiPresentation = resolveAiDeskPresentation({
        available: aiDeskCtx.available,
        aiOpen,
        viewportWidth: window.innerWidth,
        coarseSelection,
        isCoarsePointer:
          typeof window !== 'undefined' &&
          typeof window.matchMedia === 'function' &&
          window.matchMedia('(pointer: coarse), (any-pointer: coarse)').matches,
      })
      if (aiPresentation.swipeClosesAiDrawer) {
        return { label: '返回正文', run: () => setModalMode('minimized') }
      }
      if (activeTab === 'inbox') {
        if (activeInboxDoc) {
          return { label: '返回收件箱', run: handleCloseInboxDoc }
        }
        if (!sidebarOpen && window.innerWidth < 1024) {
          return { label: '打开目录', run: () => setSidebarOpen(true) }
        }
        return null
      }
      if (activeTab === 'filings') {
        if (activeFiling) {
          if (activeFiling.entityPath) {
            return {
              label: activeFiling.entityTitle
                ? `返回 ${activeFiling.entityTitle}`
                : '返回实体页',
              run: handleBackFromFiling,
            }
          }
          return {
            label: '返回财报列表',
            run: () => {
              setActiveFiling(null)
              if (window.innerWidth < 1024) setSidebarOpen(true)
            },
          }
        }
        if (!sidebarOpen && window.innerWidth < 1024) {
          return { label: '打开目录', run: () => setSidebarOpen(true) }
        }
        return null
      }
      if (navState.index > 0) {
        return { label: '返回上一页', run: handleGoBack }
      }
      if (!sidebarOpen && window.innerWidth < 1024) {
        return { label: '打开目录', run: () => setSidebarOpen(true) }
      }
      if (currentPath && activeWiki?.entry_page && currentPath !== activeWiki.entry_page) {
        return {
          label: '返回首页',
          run: () => void handleSelectPage(activeWiki.entry_page),
        }
      }
      if (!sidebarOpen) {
        return { label: '打开目录', run: () => setSidebarOpen(true) }
      }
      return null
    },
  })

  const handleGoHome = () => {
    setActiveTab('home')
    setSidebarOpen(false)
    void loadRadar()
    window.history.replaceState(null, '', '/')
  }

  const handleOpenWikiWorkspace = () => {
    setActiveTab('wiki')
    if (window.innerWidth >= 1024) setSidebarOpen(true)
    if (activeWikiId) void loadThreads('wiki', activeWikiId)
  }

  const handleOpenInboxWorkspace = () => {
    void handleSelectTab('inbox')
    setSidebarOpen(false)
  }

  const handleOpenFilingsWorkspace = () => {
    void handleSelectTab('filings')
    if (window.innerWidth >= 1024) setSidebarOpen(true)
  }

  const showTopBar =
    activeTab === 'home' ||
    activeTab === 'wiki' ||
    activeTab === 'inbox' ||
    activeTab === 'filings'

  return (
    <div className="relative flex h-full w-full flex-col overflow-hidden">
      <EdgeSwipeBackIndicator gesture={swipeGesture} />
      {updateNotice && (
        <div
          className="pointer-events-none fixed inset-x-0 z-50 flex justify-center px-4"
          style={{ top: 'max(14px, env(safe-area-inset-top, 14px))' }}
        >
          <div className="rounded-full bg-stone-900/90 px-4 py-1.5 text-xs font-medium text-stone-100 shadow-lg backdrop-blur-md">
            {updateNotice}
          </div>
        </div>
      )}
      {actionError && (
        <div
          role="alert"
          className="fixed inset-x-0 z-[70] flex justify-center px-4 pointer-events-none"
          style={{
            top: updateNotice
              ? 'max(52px, calc(env(safe-area-inset-top, 14px) + 38px))'
              : 'max(14px, env(safe-area-inset-top, 14px))',
          }}
        >
          <div className="pointer-events-auto flex max-w-lg items-center gap-2 rounded-full border border-rose-300 bg-rose-50/95 px-4 py-1.5 text-xs font-medium text-rose-800 shadow-lg backdrop-blur-md">
            <span className="truncate">{actionError}</span>
            <button
              type="button"
              onClick={() => setActionError(null)}
              className="rounded-full p-0.5 hover:bg-rose-200/60"
              aria-label="关闭错误提示"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      )}
      {infoToast && (
        <div
          className="fixed inset-x-0 z-[72] flex justify-center px-4 pointer-events-none"
          style={{
            top: updateNotice || actionError
              ? 'max(54px, calc(env(safe-area-inset-top, 14px) + 40px))'
              : 'max(14px, env(safe-area-inset-top, 14px))',
          }}
        >
          <div
            className="pointer-events-auto flex max-w-lg items-center gap-2.5 rounded-full border px-4 py-1.5 text-xs font-medium shadow-xl backdrop-blur-md"
            style={{
              backgroundColor: 'var(--wd-surface)',
              borderColor: 'var(--wd-accent)',
              color: 'var(--wd-ink)',
            }}
          >
            <span className="truncate">{infoToast.text}</span>
            {infoToast.actionLabel && infoToast.onAction && (
              <button
                type="button"
                onClick={() => {
                  infoToast.onAction?.()
                  setInfoToast(null)
                }}
                className="shrink-0 rounded-full px-2.5 py-0.5 text-[11px] font-semibold text-white"
                style={{ backgroundColor: 'var(--wd-accent)' }}
              >
                {infoToast.actionLabel}
              </button>
            )}
            {infoToast.secondaryActionLabel && infoToast.onSecondaryAction && (
              <button
                type="button"
                onClick={() => {
                  infoToast.onSecondaryAction?.()
                  setInfoToast(null)
                }}
                className="shrink-0 rounded-full border border-rose-300 bg-rose-50/90 px-2.5 py-0.5 text-[11px] font-semibold text-rose-700 hover:bg-rose-100"
              >
                {infoToast.secondaryActionLabel}
              </button>
            )}
            <button
              type="button"
              onClick={() => setInfoToast(null)}
              className="rounded-full p-0.5 opacity-60 hover:opacity-100"
              aria-label="关闭提示"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      )}
      {showTopBar && (
        <DeskTopBar
          activeTab={activeTab}
          inboxPendingCount={inboxCounts.pending}
          authStatus={authStatus}
          onGoHome={handleGoHome}
          onOpenWikiTab={handleOpenWikiWorkspace}
          onOpenInboxTab={handleOpenInboxWorkspace}
          onOpenFilingsTab={handleOpenFilingsWorkspace}
          onOpenWritebackHistory={() => {
            setWritebackInboxDoc(null)
            setWritebackInitialRunId(null)
            setWritebackSeed(null)
            setWritebackMode('history')
            setWritebackOpen(true)
          }}
          onOpenAuthModal={() => setAuthModalOpen(true)}
          onOpenSettings={() => {
            setSettingsTab('backends')
            setSettingsOpen(true)
          }}
        />
      )}
      <div className="relative flex min-h-0 flex-1 overflow-hidden">
      {/* Desktop Collapsible Sidebar / Mobile Overlay Drawer */}
      {sidebarOpen && activeTab !== 'home' && activeTab !== 'vic' && activeTab !== 'research' && activeTab !== 'flow' && (
        <>
          <div
            className="fixed inset-0 z-30 bg-black/35 lg:hidden"
            onClick={() => setSidebarOpen(false)}
          />
          <div className="fixed inset-y-0 left-0 z-40 w-[280px] lg:static lg:z-auto shrink-0">
            <WikiSidebar
              wikis={wikis}
              activeWikiId={activeWikiId}
              activeTab={
                activeTab === 'inbox' || activeTab === 'filings' ? activeTab : 'wiki'
              }
              tree={tree}
              pinnedPages={pinnedPages}
              totalPages={totalPages}
              currentPath={currentPath}
              loadingTree={loadingTree}
              filingCatalog={filingCatalog}
              loadingFilings={loadingFilings}
              activeFilingPath={activeFiling?.material.rel_path}
              onSelectWiki={(id) => void handleSelectWiki(id)}
              onSelectTab={(t) => void handleSelectTab(t)}
              onSelectPage={(p) => void handleSelectPage(p)}
              onSelectFiling={(mat) => void openFilingMaterial(mat, '', '')}
              onOpenSearch={() => openUnifiedModalWithQuery('')}
              onRefreshTree={() => void loadWikiTreeAndEntry(activeWikiId, currentPath, true)}
              onOpenSettings={(tab) => {
                setSettingsTab(tab || 'backends')
                setSettingsOpen(true)
              }}
              onCloseMobile={() => setSidebarOpen(false)}
              wikiViewMode={wikiViewMode}
              onChangeWikiViewMode={(mode) => {
                setWikiViewMode(mode)
                setSidebarOpen(false)
              }}
            />
          </div>
        </>
      )}

      {/* Main Content Pane */}
      <main ref={mainRef} className="flex min-w-0 flex-1 flex-col">
        {!aiOpen && qaReturnAnchor && (
          <div
            className="flex shrink-0 items-center justify-between gap-2 border-b px-3 py-1.5 text-xs"
            style={{
              backgroundColor: 'var(--wd-accent-soft)',
              borderColor: 'var(--wd-accent)',
              color: 'var(--wd-ink)',
            }}
          >
            <div className="flex min-w-0 items-center gap-2">
              {bgTaskStatus === 'running' ? (
                <span className="h-2 w-2 shrink-0 animate-pulse rounded-full bg-amber-500" />
              ) : bgTaskStatus === 'done' ? (
                <span className="h-2 w-2 shrink-0 rounded-full bg-emerald-500" />
              ) : null}
              <span className="truncate font-medium">
                ↩ 来自问答「{qaReturnAnchor.threadTitle}」
              </span>
              <span
                className="shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-semibold"
                style={{
                  borderColor: 'var(--wd-border)',
                  backgroundColor: 'var(--wd-surface)',
                  color: 'var(--wd-muted)',
                }}
              >
                已查阅 {qaReturnAnchor.hops} 页
              </span>
            </div>
            <div className="flex shrink-0 items-center gap-1.5">
              <button
                type="button"
                onClick={() => void handleReturnToQaAnchor()}
                className="inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[11px] font-semibold text-white"
                style={{ backgroundColor: 'var(--wd-accent)' }}
              >
                <span>回到问答</span>
                <kbd className="hidden sm:inline rounded bg-white/20 px-1 py-0.5 font-mono text-[9px]">
                  ⌘J
                </kbd>
              </button>
              <button
                type="button"
                aria-label="关闭返回提示"
                onClick={() => setQaReturnAnchor(null)}
                className="rounded-full p-1 opacity-65 hover:bg-black/5 hover:opacity-100"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        )}
        {activeTab === 'home' ? (
          <DeskHomeView
            radar={radar}
            radarLoading={radarLoading}
            submittingIntent={submittingIntent}
            wikiNames={wikis.map((w) => w.name)}
            needsOnboarding={Boolean(config?.needs_onboarding)}
            onOpenOnboarding={() => {
              setOnboardingDismissed(false)
              setOnboardingForceOpen(true)
            }}
            onManageTracked={() => setTrackedModalOpen(true)}
            onSubmitNaturalLanguage={handleHomeSubmit}
            onOpenRecentResearch={(item) => void openRecentResearch(item)}
            onOpenWaitingRun={(run) => {
              void api
                .getResearchRun(run.id)
                .then((res) => openWaitingRun(res.run))
                .catch(() => openWaitingRun(run))
            }}
            onOpenVicWorkbench={(ideaId) => {
              setVicInitialIdeaId(ideaId || null)
              setSidebarOpen(false)
              setActiveTab('vic')
            }}
            onConvertVicItem={handleConvertVicItem}
            onLaunchEarningsUpdate={handleLaunchEarningsUpdate}
            activeWikiId={activeWikiId || 'yapex_ob'}
            onOpenInboxTab={() => void handleSelectTab('inbox')}
            onOpenLoopCard={(card) => {
              if (card.wiki_id && card.wiki_id !== activeWikiId) {
                void handleOpenCrossWikiLink(card.wiki_id, card.rel_path, undefined, false)
              } else {
                setActiveTab('wiki')
                setWikiViewMode('directory')
                void handleSelectPage(card.rel_path)
              }
            }}
            onOpenStalePage={(sp) => {
              if (sp.wiki_id && sp.wiki_id !== activeWikiId) {
                void handleOpenCrossWikiLink(sp.wiki_id, sp.rel_path, undefined, false)
              } else {
                setActiveTab('wiki')
                setWikiViewMode('directory')
                void handleSelectPage(sp.rel_path)
              }
            }}
          />
        ) : activeTab === 'flow' && flowState ? (
          <ResearchFlowCard
            query={flowState.query}
            reason={flowState.reason}
            plan={flowState.plan}
            activeRun={flowState.activeRun}
            starting={flowState.starting}
            error={flowState.error}
            onCancelCard={() => {
              setFlowState(null)
              setActiveTab('home')
              void loadRadar()
            }}
            onConfirmStart={(steps, engine) => void handleConfirmStartResearch(steps, engine, false)}
            onOpenExistingReport={(hint) => {
              void openRecentResearch({
                id: hint.run_id,
                source: hint.source,
                run_id: hint.run_id,
                symbol: flowState.plan.symbol,
                company_dir: flowState.plan.canonical_code,
                company_name: flowState.plan.company_name,
                period: hint.period,
                as_of: hint.as_of,
                engine: hint.engine || 'hybrid',
                model: hint.engine || 'hybrid',
                status: hint.source === 'local' ? 'done' : 'archived',
                l0_passed: hint.l0_passed,
                created_at: hint.as_of,
                updated_at: hint.as_of,
                archive_dir: '',
              })
            }}
            onRunUpdated={(run) => {
              setFlowState((prev) => (prev ? { ...prev, activeRun: run } : prev))
              if (
                run.status === 'done' ||
                run.status === 'done_gated' ||
                run.status === 'error' ||
                run.status === 'cancelled'
              ) {
                void loadRadar()
              }
            }}
            onOpenReports={(run) => {
              void openRecentResearch({
                id: run.id,
                source: 'local',
                run_id: run.id,
                symbol: run.symbol,
                company_dir: run.canonical_code,
                company_name: run.company_name,
                period: run.period,
                as_of: (run.updated_at || '').slice(0, 10),
                engine: run.engine,
                model: run.engine,
                status: 'done',
                l0_passed: typeof run.l0_summary?.all_passed === 'boolean' ? run.l0_summary.all_passed : null,
                created_at: run.created_at,
                updated_at: run.updated_at,
                archive_dir: run.archive_dir,
              })
            }}
          />
        ) : activeTab === 'vic' ? (
          <VicWorkbenchView
            initialIdeaId={vicInitialIdeaId}
            onClearInitialIdeaId={() => setVicInitialIdeaId(null)}
            prefs={
              config?.reader_prefs || {
                theme: 'warm',
                font_size: 17,
                font_family: 'sans',
                line_height: 1.8,
              }
            }
            onBack={() => {
              setActiveTab('home')
              void loadRadar()
            }}
            onConvertToResearch={handleConvertVicItem}
            onOpenAi={(q) => {
              setPendingQuote('')
              setPendingQuestion(q || '')
              setModalMode('maximized')
            }}
            onDataChanged={() => void loadRadar()}
          />
        ) : activeTab === 'research' ? (
          <ResearchReportView
            data={archiveReports}
            loading={archiveLoading}
            error={archiveError}
            prefs={
              config?.reader_prefs || {
                theme: 'warm',
                font_size: 17,
                font_family: 'sans',
                line_height: 1.8,
              }
            }
            onBack={() => {
              setActiveTab('home')
              void loadRadar()
            }}
            onOpenAi={(quote, q) => {
              if (quote) setPendingQuote(quote)
              if (q) setPendingQuestion(q)
              setModalMode('maximized')
            }}
            publishing={publishingRun}
            onPublish={(runId) => {
              setPublishingRun(true)
              void api
                .publishResearchRun(runId, { wiki_id: activeWikiId })
                .then((res) => {
                  const firstId = res.runs?.[0]?.id
                  notifyToast(
                    `已合规归档 ${res.runs?.length || 0} 份正式报告到知识库`,
                    firstId ? '查看 Diff/回滚' : undefined,
                    firstId ? () => handleOpenIngestReport(firstId) : undefined
                  )
                  void loadRadar()
                  if (activeWikiId) void handleWikiMutated(activeWikiId)
                })
                .catch((err) => reportError('验收归档失败', err))
                .finally(() => setPublishingRun(false))
            }}
          />
        ) : activeTab === 'wiki' ? (
          wikiViewMode === 'cards' ? (
            <WikiCardStreamView
              wikiId={activeWikiId}
              onSwitchToDirectory={() => setWikiViewMode('directory')}
              onOpenPage={(wid, rp) => {
                if (wid !== activeWikiId) {
                  void handleOpenCrossWikiLink(wid, rp, undefined, false)
                } else {
                  setWikiViewMode('directory')
                  void handleSelectPage(rp)
                }
              }}
              onContinueChat={(card) => {
                setPendingQuote(card.summary)
                setPendingQuestion(`围绕卡片「${card.title}」（${card.rel_path}），接着往下深挖：适用边界、反例与可验证问题是什么？`)
                setModalMode('maximized')
              }}
              onNotify={(msg) => notifyToast(msg)}
            />
          ) : (
          <PageView
            page={pageData}
            loading={pageLoading}
            error={pageError}
            pageThreads={pageThreads}
            materials={pageMaterials}
            activity={pageActivity}
            activityLoading={activityLoading}
            onRefreshActivity={() => {
              if (activeWikiId) void loadWikiActivity(activeWikiId, true)
            }}
            canGoBack={navState.index > 0}
            canGoForward={navState.index < navState.entries.length - 1}
            prefs={
              config?.reader_prefs || {
                theme: 'warm',
                font_size: 17,
                font_family: 'sans',
                line_height: 1.8,
              }
            }
            aiOpen={aiOpen}
            bgTaskStatus={bgTaskStatus}
            onGoBack={handleGoBack}
            onGoForward={handleGoForward}
            onToggleSidebar={() => setSidebarOpen((v) => !v)}
            onToggleAi={() =>
              setModalMode((prev) => (prev === 'maximized' ? 'minimized' : 'maximized'))
            }
            onChangeTheme={(t) => void handleChangeTheme(t)}
            onNavigatePage={(p, anc) => void handleSelectPage(p, anc)}
            onSearchTag={(tag) => openUnifiedModalWithQuery(`tag:${tag}`)}
            onMissingWikilink={(raw) => openUnifiedModalWithQuery(raw)}
            onAskSelection={handleAskSelection}
            onSelectionChangeCoarse={setCoarseSelection}
            onOpenThread={(tid) => void handleSelectThread(tid)}
            onOpenFiling={(mat) => void openFilingMaterial(mat)}
            onOpenFilingLink={(rel) => void handleOpenFilingFromPage(rel)}
            onOpenCrossWikiLink={(wid, rel, anc) => void handleOpenCrossWikiLink(wid, rel, anc, false)}
            wikiId={activeWikiId}
            onSwitchToCardView={() => setWikiViewMode('cards')}
            onRefreshPage={() => {
              if (pageData?.rel_path) void handleSelectPage(pageData.rel_path)
            }}
            onNotify={(msg) => notifyToast(msg)}
          />
          )
        ) : activeTab === 'filings' ? (
          activeFiling ? (
            <Suspense
              fallback={
                <div className="flex h-full items-center justify-center gap-2 text-xs opacity-65">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  正在加载财报阅读器...
                </div>
              }
            >
              <FilingViewer
                wikiId={activeWikiId}
                entityPath={activeFiling.entityPath}
                entityTitle={activeFiling.entityTitle}
                material={activeFiling.material}
                meta={filingMeta}
                loadingMeta={loadingFilingMeta}
                prefs={
                  config?.reader_prefs || {
                    theme: 'warm',
                    font_size: 17,
                    font_family: 'sans',
                    line_height: 1.8,
                  }
                }
                filingPrefs={config?.filing_prefs || DEFAULT_FILING_PREFS}
                aiOpen={aiOpen}
                bgTaskStatus={bgTaskStatus}
                onBackToEntity={handleBackFromFiling}
                onToggleSidebar={() => setSidebarOpen((v) => !v)}
                onToggleAi={() =>
                  setModalMode((prev) => (prev === 'maximized' ? 'minimized' : 'maximized'))
                }
                onJumpToWikiPage={(relPath) => void handleSelectPage(relPath)}
                onAskSelection={(quote, pg) => {
                  setFilingPageNumber(pg)
                  handleAskSelection(quote)
                }}
                onAskAnnotation={(ann: FilingAnnotation) => {
                  setFilingPageNumber(ann.page_number)
                  setPendingQuote(ann.quote)
                  setPendingQuestion(
                    `结合 AI 划线判断（「${ann.reason}」），进一步核实这条披露对投资判断的影响。`
                  )
                  setCoarseSelection('')
                  setModalMode('maximized')
                }}
                onPageChange={setFilingPageNumber}
                onSelectionChangeCoarse={(quote, pg) => {
                  setFilingPageNumber(pg)
                  setCoarseSelection(quote)
                }}
                onOpenFilingSettings={() => {
                  setSettingsTab('filings')
                  setSettingsOpen(true)
                }}
                onMarkdownReady={handleFilingMarkdownReady}
                onRegisterSwipeDocument={registerIframeDocument}
              />
            </Suspense>
          ) : (
            <div className="flex h-full flex-col items-center justify-center p-6 text-center space-y-3">
              <div className="text-sm font-bold">原始财报与电话会精读台（Phase 3）</div>
              <div className="max-w-md text-xs opacity-65 leading-relaxed">
                在左侧「财报」标签选择公司与 PDF / 纪要，或在任意公司实体页（如腾讯控股、贵州茅台）顶部点击「原始财报与纪要」直达打开。
              </div>
              <button
                type="button"
                onClick={() => setSidebarOpen(true)}
                className="rounded-lg px-3.5 py-2 text-xs font-semibold text-white lg:hidden"
                style={{ backgroundColor: 'var(--wd-accent)' }}
              >
                打开左侧财报目录
              </button>
            </div>
          )
        ) : (
          <InboxView
            docs={inboxDocs}
            counts={inboxCounts}
            channelCounts={inboxChannelCounts}
            channelFilter={inboxChannelFilter}
            statusFilter={inboxStatusFilter}
            activeDoc={activeInboxDoc}
            activeWikiId={activeWikiId}
            wikis={wikis}
            ingestingDocId={ingestingDocId}
            listError={inboxError}
            prefs={
              config?.reader_prefs || {
                theme: 'warm',
                font_size: 17,
                font_family: 'sans',
                line_height: 1.8,
              }
            }
            aiOpen={aiOpen}
            bgTaskStatus={bgTaskStatus}
            qaThreadCount={threads.length}
            onChangeStatusFilter={(st) => setInboxStatusFilter(st)}
            onChangeChannelFilter={(ch) => setInboxChannelFilter(ch)}
            onRefreshList={loadInboxList}
            onSelectDoc={(id) => void openInboxDoc(id)}
            onActiveDocUpdated={(doc) => {
              setActiveInboxDoc((prev) => mergeUpdatedInboxDoc(prev, doc))
              setInboxDocs((prev) =>
                prev.map((item) => (item.doc_id === doc.doc_id ? { ...item, ...doc } : item))
              )
            }}
            onCloseDoc={handleCloseInboxDoc}
            onToggleSidebar={() => setSidebarOpen((v) => !v)}
            onToggleAi={() =>
              setModalMode((prev) => (prev === 'maximized' ? 'minimized' : 'maximized'))
            }
            onOpenAi={() => {
              setModalMode('maximized')
            }}
            onAskSelection={handleAskSelection}
            onSelectionChangeCoarse={setCoarseSelection}
            onReviewStatusChange={handleReviewStatusChange}
            onApproveIngest={handleApproveInboxIngest}
            onOpenIngestReport={handleOpenIngestReport}
            onJumpToWikiPage={(wid, rel) => void handleNavigateFromWriteback(wid, rel)}
            onWikiMutated={handleWikiMutated}
            onNotifyToast={notifyToast}
            onRegisterSwipeDocument={registerIframeDocument}
          />
        )}
      </main>
      </div>

      {/* Unified Persistent Omnibox Modal (Google AI Overview × WeChat Floating Dock) */}
      <UnifiedDeskModal
        modalMode={modalMode}
        onChangeModalMode={setModalMode}
        hasReturnAnchor={Boolean(qaReturnAnchor)}
        onReturnToQaAnchor={() => void handleReturnToQaAnchor()}
        config={config}
        scopeType={aiDeskCtx.scopeType}
        scopeId={aiDeskCtx.scopeId}
        wikiId={activeWikiId}
        wikiName={activeWiki?.name || activeWikiId}
        hasZgIndex={Boolean(activeWiki?.has_zg_index)}
        linkedWikis={activeLinkedWikis}
        scopeLabel={aiDeskCtx.scopeLabel}
        currentPagePath={aiDeskCtx.currentPagePath}
        currentPageTitle={aiDeskCtx.currentPageTitle}
        filingContext={aiDeskCtx.filingContext}
        initialQuery={searchInitialQ}
        initialQueryCounter={searchTriggerCounter}
        pendingQuote={pendingQuote}
        pendingQuestion={pendingQuestion}
        autoSubmitPendingQuestion={pendingAutoSubmit}
        presets={config?.wiki_presets || []}
        activeThread={activeThread}
        threads={threads}
        activeTasks={activeTasks}
        coarseSelection={coarseSelection}
        onClearQuote={() => setPendingQuote('')}
        onClearPendingQuestion={() => {
          setPendingQuestion('')
          setPendingAutoSubmit(false)
        }}
        onSelectThread={(tid) => void handleSelectThread(tid)}
        onDeleteThread={(tid) => void handleDeleteThread(tid)}
        onThreadUpdated={handleThreadUpdated}
        onActiveTasksChange={setActiveTasks}
        onBgStatusChange={setBgTaskStatus}
        onNavigateWikilink={(p) => void handleNavigateFromDesk(p)}
        onResolveWikilink={(raw) => void handleResolveAiLink(raw)}
        onOpenFilingLink={(rel) => void handleOpenFilingFromDesk(rel)}
        onOpenCrossWikiLink={(wid, rel, anc) => void handleOpenCrossWikiLink(wid, rel, anc, true)}
        onOpenWritebackMessage={handleOpenWritebackFromMessage}
        onOpenWritebackThread={handleOpenWritebackFromThread}
        onQuickSaveThread={handleQuickSaveThread}
        onOpenWritebackRun={(runId) => {
          setWritebackInboxDoc(null)
          setWritebackSeed(null)
          setWritebackInitialRunId(runId)
          setWritebackMode('history')
          setWritebackOpen(true)
        }}
        onOpenRoutingSettings={() => {
          setSettingsTab('routing')
          setSettingsOpen(true)
        }}
        onOpenAuthGuard={() => setAuthModalOpen(true)}
        onNotifyToast={notifyToast}
        onAskSelectionFromFab={(overrideQuote) =>
          handleAskSelection(overrideQuote || coarseSelection)
        }
      />

      {/* Lazy-Loaded Modals */}
      <Suspense fallback={null}>
        {settingsOpen && config && (
          <SettingsModal
            config={config}
            wikis={wikis}
            initialTab={settingsTab}
            onClose={() => setSettingsOpen(false)}
            onUpdated={(nextCfg) => {
              setConfig(nextCfg)
              void loadRadar()
            }}
            onWikisUpdated={reloadWikis}
          />
        )}

        {config && (onboardingForceOpen || shouldShowOnboarding(config, onboardingDismissed)) && (
          <OnboardingModal
            config={config}
            onCompleted={(updated) => {
              setConfig(updated)
              setOnboardingForceOpen(false)
              void loadRadar()
              notifyToast('大模型配置完成，开始探索 AI Desk')
            }}
            onDismiss={() => {
              setOnboardingForceOpen(false)
              setOnboardingDismissed(true)
            }}
            onOpenAdvanced={(tab) => {
              setOnboardingForceOpen(false)
              setOnboardingDismissed(true)
              setSettingsTab(tab)
              setSettingsOpen(true)
            }}
          />
        )}

        <TrackedCompaniesModal
          open={trackedModalOpen}
          onClose={() => setTrackedModalOpen(false)}
          onChanged={() => void loadRadar()}
        />

        {inboxIngestOpen && (
          <InboxIngestModal
            open={inboxIngestOpen}
            doc={inboxIngestDoc}
            wikis={wikis}
            defaultWikiId={activeWikiId}
            onClose={() => {
              setInboxIngestOpen(false)
              setInboxIngestDoc(null)
            }}
            onOpenFullEditor={(info) => void handleOpenFullWritebackEditor(info)}
            onOpenHistoryReport={(runId) => handleOpenIngestReport(runId)}
            onNavigatePage={(wid, rel) => void handleNavigateFromWriteback(wid, rel)}
            onWikiMutated={handleWikiMutated}
            onInboxIngested={handleInboxIngested}
            onInboxReverted={handleInboxReverted}
            onIngestSuccess={(run, title) => notifyIngestSuccess(run, title)}
          />
        )}

        {writebackOpen && (
          <WritebackModal
            open={writebackOpen}
            initialMode={writebackMode}
            initialRunId={writebackInitialRunId}
            defaultIntent={writebackSeed?.defaultIntent}
            isWholeThread={Boolean(writebackSeed?.isWholeThread)}
            threadMessageCount={writebackSeed?.threadMessageCount || 0}
            wikis={wikis}
            activeWikiId={activeWikiId}
            tree={tree}
            currentPagePath={
              aiDeskCtx.scopeType === 'filing'
                ? activeFiling?.entityPath || ''
                : aiDeskCtx.scopeType === 'wiki'
                  ? currentPath
                  : ''
            }
            sourceContent={writebackSeed?.content || ''}
            sourceQuote={writebackSeed?.quote || ''}
            sourceCitations={writebackSeed?.citations || []}
            threadId={writebackSeed?.threadId || ''}
            messageId={writebackSeed?.messageId || ''}
            inboxDoc={writebackInboxDoc}
            onClose={() => {
              setWritebackOpen(false)
              setWritebackInboxDoc(null)
              setWritebackInitialRunId(null)
            }}
            onNavigatePage={(wid, rel) => void handleNavigateFromWriteback(wid, rel)}
            onWikiMutated={handleWikiMutated}
            onInboxIngested={handleInboxIngested}
            onInboxReverted={handleInboxReverted}
          />
        )}
        <AuthGuardModal
          open={authModalOpen}
          status={authStatus}
          onClose={() => setAuthModalOpen(false)}
          onStatusUpdated={(next) => setAuthStatus(next)}
          onUseFallbackOnce={() => {
            const retry = pendingFallbackRetryRef.current
            pendingFallbackRetryRef.current = null
            if (retry) {
              void handleConfirmStartResearch(retry.steps, retry.engine, true)
            }
          }}
        />
      </Suspense>
    </div>
  )
}
