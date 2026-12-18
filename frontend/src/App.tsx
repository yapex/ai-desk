import { useCallback, useEffect, useState } from 'react'
import { Sparkles } from 'lucide-react'
import { api } from './api/client'
import { AiDeskDrawer } from './components/AiDeskDrawer'
import { FilingViewer } from './components/FilingViewer'
import { InboxView } from './components/InboxView'
import { PageView } from './components/PageView'
import { SearchModal } from './components/SearchModal'
import { SettingsModal } from './components/SettingsModal'
import { WikiSidebar } from './components/WikiSidebar'
import { WritebackModal, type WritebackInboxDocInfo } from './components/WritebackModal'
import { initPwaAutoUpdate } from './utils/pwaUpdate'
import type {
  AppConfig,
  FilingCatalogCompany,
  FilingMaterialItem,
  FilingMetaResponse,
  FilingPrefs,
  InboxDoc,
  InboxReviewStatus,
  InboxStatusCounts,
  PageMaterialsResponse,
  QACitation,
  QAMessage,
  QAThread,
  ReaderTheme,
  WikiPageData,
  WikiPinnedItem,
  WikiProfile,
  WikiTreeNode,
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
  const [activeTab, setActiveTab] = useState<'wiki' | 'inbox' | 'filings'>('wiki')

  const [tree, setTree] = useState<WikiTreeNode[]>([])
  const [pinnedPages, setPinnedPages] = useState<WikiPinnedItem[]>([])
  const [totalPages, setTotalPages] = useState(0)
  const [loadingTree, setLoadingTree] = useState(false)

  const [currentPath, setCurrentPath] = useState<string>('')
  const [pageData, setPageData] = useState<WikiPageData | null>(null)
  const [pageMaterials, setPageMaterials] = useState<PageMaterialsResponse | null>(null)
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
  } | null>(null)

  const [navHistory, setNavHistory] = useState<NavEntry[]>([])
  const [navIndex, setNavIndex] = useState(-1)

  const [inboxDocs, setInboxDocs] = useState<InboxDoc[]>([])
  const [inboxCounts, setInboxCounts] = useState<InboxStatusCounts>({
    all: 0,
    pending: 0,
    ingested: 0,
    rejected: 0,
  })
  const [inboxStatusFilter, setInboxStatusFilter] = useState<'all' | InboxReviewStatus>('all')
  const [activeInboxDoc, setActiveInboxDoc] = useState<InboxDoc | null>(null)

  const [threads, setThreads] = useState<QAThread[]>([])
  const [activeThread, setActiveThread] = useState<QAThread | null>(null)

  const [sidebarOpen, setSidebarOpen] = useState(() =>
    typeof window !== 'undefined' ? window.innerWidth >= 1024 : true
  )
  const [aiOpen, setAiOpen] = useState(() =>
    typeof window !== 'undefined' ? window.innerWidth >= 1280 : false
  )
  const [pendingQuote, setPendingQuote] = useState('')
  const [coarseSelection, setCoarseSelection] = useState('')
  const [focusAiCounter, setFocusAiCounter] = useState(0)

  const [searchOpen, setSearchOpen] = useState(false)
  const [searchInitialQ, setSearchInitialQ] = useState('')
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [settingsTab, setSettingsTab] = useState<'backends' | 'routing' | 'filings' | 'wikis'>('backends')
  const [updateNotice, setUpdateNotice] = useState<string | null>(null)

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

  // Global Cmd+K / Ctrl+K shortcut for search
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setSearchInitialQ('')
        setSearchOpen(true)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  const loadInboxList = useCallback(
    async (q = '', status: 'all' | InboxReviewStatus = inboxStatusFilter) => {
      try {
        const res = await api.listInboxDocs(q, 50, status)
        setInboxDocs(res.documents || [])
        if (res.counts) setInboxCounts(res.counts)
      } catch {
        // ignore initial inbox errors
      }
    },
    [inboxStatusFilter]
  )

  const loadThreads = useCallback(
    async (scopeType: 'wiki' | 'inbox' | 'filing', scopeId: string) => {
      if (!scopeId) {
        setThreads([])
        return
      }
      try {
        const res = await api.listQAThreads(scopeType, scopeId)
        setThreads(res.threads || [])
      } catch {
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
    } catch {
      setFilingCatalog([])
    } finally {
      setLoadingFilings(false)
    }
  }, [])

  const openWikiPage = useCallback(
    async (
      wikiId: string,
      path: string,
      options?: { pushHistory?: boolean; anchor?: string }
    ) => {
      if (!wikiId) return
      setPageLoading(true)
      setPageError(null)
      try {
        const data = await api.getWikiPage(wikiId, path)
        setPageData(data)
        setCurrentPath(data.rel_path)
        setPageMaterials(null)
        void api
          .getPageMaterials(wikiId, data.rel_path)
          .then((m) => setPageMaterials(m))
          .catch(() => setPageMaterials(null))

        if (options?.pushHistory !== false) {
          setNavHistory((prev) => {
            const clipped = prev.slice(0, navIndex + 1)
            const last = clipped[clipped.length - 1]
            if (last && last.wikiId === wikiId && last.path === data.rel_path) {
              return clipped
            }
            const next = [...clipped, { wikiId, path: data.rel_path }]
            setNavIndex(next.length - 1)
            return next
          })
        }

        const url = `/?wiki=${encodeURIComponent(wikiId)}&path=${encodeURIComponent(data.rel_path)}`
        window.history.replaceState(null, '', url)

        if (options?.anchor) {
          window.setTimeout(() => {
            document
              .getElementById(options.anchor!)
              ?.scrollIntoView({ behavior: 'smooth', block: 'start' })
          }, 80)
        }
      } catch (err) {
        setPageError(err instanceof Error ? err.message : '加载页面失败')
      } finally {
        setPageLoading(false)
      }
    },
    [navIndex]
  )

  const loadWikiTreeAndEntry = useCallback(
    async (wikiId: string, explicitPath?: string, forceRefresh = false) => {
      setLoadingTree(true)
      try {
        const res = await api.getWikiTree(wikiId, forceRefresh)
        setTree(res.tree || [])
        setPinnedPages(res.pinned_pages || [])
        setTotalPages(res.total_pages || 0)
        const targetPath = explicitPath || res.wiki.entry_page || 'index.md'
        await openWikiPage(wikiId, targetPath)
        await loadThreads('wiki', wikiId)
      } finally {
        setLoadingTree(false)
      }
    },
    [openWikiPage, loadThreads]
  )

  const openInboxDoc = useCallback(
    async (docId: string) => {
      try {
        const doc = await api.getInboxDoc(docId, true, true)
        setActiveInboxDoc(doc)
        setActiveTab('inbox')
        window.history.replaceState(null, '', `/d/${encodeURIComponent(doc.doc_id)}`)
        await loadThreads('inbox', doc.doc_id)
        setActiveThread(null)
      } catch {
        // fallback to list
      }
    },
    [loadThreads]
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
          await loadWikiTreeAndEntry(chosen, qPath)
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
    await loadWikiTreeAndEntry(wikiId)
    if (window.innerWidth < 1024) setSidebarOpen(false)
  }

  const handleSelectTab = async (tab: 'wiki' | 'inbox' | 'filings') => {
    setActiveTab(tab)
    setPendingQuote('')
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
        await loadThreads('filing', activeWikiId)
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
    const ePath = entityPathOverride ?? (activeTab === 'wiki' ? currentPath : '')
    const eTitle = entityTitleOverride ?? (activeTab === 'wiki' ? pageData?.title || '' : '')
    setActiveFiling({ material: item, entityPath: ePath, entityTitle: eTitle })
    setActiveTab('filings')
    setFilingMeta(null)
    setLoadingFilingMeta(true)
    setActiveThread(null)
    setPendingQuote('')
    setCoarseSelection('')
    if (activeWikiId) {
      void loadThreads('filing', activeWikiId)
    }
    if (window.innerWidth < 1024) setSidebarOpen(false)
    try {
      const m = await api.getFilingMeta(item.rel_path, activeWikiId)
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
    } catch {
      setFilingMeta(null)
    } finally {
      setLoadingFilingMeta(false)
    }
  }

  const handleSelectPage = async (path: string, anchor?: string) => {
    setActiveTab('wiki')
    setActiveFiling(null)
    setCoarseSelection('')
    await openWikiPage(activeWikiId, path, { pushHistory: true, anchor })
    if (window.innerWidth < 1024) setSidebarOpen(false)
  }

  const handleGoBack = () => {
    if (navIndex <= 0) return
    const target = navHistory[navIndex - 1]
    setNavIndex(navIndex - 1)
    if (target.wikiId !== activeWikiId) {
      setActiveWikiId(target.wikiId)
      void loadWikiTreeAndEntry(target.wikiId, target.path)
    } else {
      void openWikiPage(target.wikiId, target.path, { pushHistory: false })
    }
  }

  const handleGoForward = () => {
    if (navIndex >= navHistory.length - 1) return
    const target = navHistory[navIndex + 1]
    setNavIndex(navIndex + 1)
    if (target.wikiId !== activeWikiId) {
      setActiveWikiId(target.wikiId)
      void loadWikiTreeAndEntry(target.wikiId, target.path)
    } else {
      void openWikiPage(target.wikiId, target.path, { pushHistory: false })
    }
  }

  const handleResolveAiLink = async (rawTarget: string) => {
    if (!activeWikiId) return
    const [base, anc] = rawTarget.split('#')
    try {
      const res = await api.resolveWikilink(activeWikiId, base, currentPath)
      if (res.exists && res.resolved_path) {
        await handleSelectPage(res.resolved_path, anc)
        return
      }
    } catch {
      // fall through to search modal
    }
    setSearchInitialQ(base)
    setSearchOpen(true)
  }

  const handleChangeTheme = async (nextTheme: ReaderTheme) => {
    if (!config) return
    const nextPrefs = { ...config.reader_prefs, theme: nextTheme }
    setConfig({ ...config, reader_prefs: nextPrefs })
    try {
      const updated = await api.updateSettings({ reader_prefs: { theme: nextTheme } })
      setConfig(updated)
    } catch {
      // ignore transient error
    }
  }

  const handleAskSelection = (quote: string) => {
    setPendingQuote(quote)
    setCoarseSelection('')
    setAiOpen(true)
    setFocusAiCounter((c) => c + 1)
  }

  const handleSelectThread = async (threadId: string | null) => {
    if (!threadId) {
      setActiveThread(null)
      return
    }
    try {
      const full = await api.getQAThread(threadId)
      setActiveThread(full)
      setAiOpen(true)
    } catch {
      setActiveThread(null)
    }
  }

  const qaScopeType: 'wiki' | 'inbox' | 'filing' =
    activeTab === 'filings' && activeFiling
      ? 'filing'
      : activeTab === 'inbox'
        ? 'inbox'
        : 'wiki'

  const handleDeleteThread = async (threadId: string) => {
    await api.deleteQAThread(threadId)
    if (activeThread?.id === threadId) setActiveThread(null)
    const scopeId = qaScopeType === 'inbox' ? activeInboxDoc?.doc_id || '' : activeWikiId
    await loadThreads(qaScopeType, scopeId)
  }

  const handleThreadUpdated = async (threadId: string) => {
    const scopeId = qaScopeType === 'inbox' ? activeInboxDoc?.doc_id || '' : activeWikiId
    const [full] = await Promise.all([
      api.getQAThread(threadId),
      loadThreads(qaScopeType, scopeId),
    ])
    setActiveThread(full)
  }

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
    })
    setWritebackMode('create')
    setWritebackOpen(true)
  }

  const handleApproveInboxIngest = (doc: InboxDoc, hasQANotes: boolean) => {
    setWritebackSeed({
      content: doc.markdown_content || doc.context_text || doc.title || '',
      quote: '',
      citations: [],
      threadId: '',
      messageId: '',
    })
    setWritebackInboxDoc({
      docId: doc.doc_id,
      title: doc.title,
      format: doc.format,
      sourceHint: doc.source_hint,
      hasQANotes,
    })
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
    const updated = await api.updateInboxDoc(docId, { review_status: status })
    setActiveInboxDoc((prev) =>
      prev && prev.doc_id === docId ? { ...prev, ...updated } : prev
    )
    await loadInboxList('', inboxStatusFilter)
  }

  const handleInboxIngested = async (updatedDoc: InboxDoc) => {
    setActiveInboxDoc((prev) =>
      prev && prev.doc_id === updatedDoc.doc_id ? { ...prev, ...updatedDoc } : prev
    )
    await loadInboxList('', inboxStatusFilter)
  }

  const handleInboxReverted = async () => {
    if (activeInboxDoc) {
      try {
        const fresh = await api.getInboxDoc(activeInboxDoc.doc_id, false, true)
        setActiveInboxDoc(fresh)
      } catch {
        // ignore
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
          } catch {
            // Page might have been reverted and deleted; navigate back to entry page
            await openWikiPage(activeWikiId, res.wiki.entry_page || 'index.md')
          }
        }
      } catch {
        // ignore refresh errors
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

  const activeWiki = wikis.find((w) => w.id === activeWikiId)
  const qaProfId = config?.task_routes?.qa || config?.default_profile_id
  const qaProf = config?.llm_profiles?.find((p) => p.id === qaProfId) || config?.llm_profiles?.[0]
  const activeBackendLabel = qaProf ? `${qaProf.name}` : '未配置后端'

  const pageThreads = threads.filter((t) => t.page_path === currentPath)

  const scopeId = qaScopeType === 'inbox' ? activeInboxDoc?.doc_id || '' : activeWikiId
  const scopeLabel =
    qaScopeType === 'filing'
      ? activeFiling?.material.name || '原始财报'
      : qaScopeType === 'wiki'
        ? activeWiki?.name || '知识库'
        : activeInboxDoc?.title || '报告收件箱'

  return (
    <div className="relative flex h-full w-full overflow-hidden">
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
      {/* Desktop Collapsible Sidebar / Mobile Overlay Drawer */}
      {sidebarOpen && (
        <>
          <div
            className="fixed inset-0 z-30 bg-black/35 lg:hidden"
            onClick={() => setSidebarOpen(false)}
          />
          <div className="fixed inset-y-0 left-0 z-40 w-[280px] lg:static lg:z-auto shrink-0">
            <WikiSidebar
              wikis={wikis}
              activeWikiId={activeWikiId}
              activeTab={activeTab}
              tree={tree}
              pinnedPages={pinnedPages}
              totalPages={totalPages}
              currentPath={currentPath}
              inboxCount={inboxCounts.all || inboxDocs.length}
              inboxPendingCount={inboxCounts.pending}
              loadingTree={loadingTree}
              filingCatalog={filingCatalog}
              loadingFilings={loadingFilings}
              activeFilingPath={activeFiling?.material.rel_path}
              onSelectWiki={(id) => void handleSelectWiki(id)}
              onSelectTab={(t) => void handleSelectTab(t)}
              onSelectPage={(p) => void handleSelectPage(p)}
              onSelectFiling={(mat) => void openFilingMaterial(mat, '', '')}
              onOpenSearch={() => {
                setSearchInitialQ('')
                setSearchOpen(true)
              }}
              onRefreshTree={() => void loadWikiTreeAndEntry(activeWikiId, currentPath, true)}
              onOpenWritebackHistory={() => {
                setWritebackInboxDoc(null)
                setWritebackInitialRunId(null)
                setWritebackSeed(null)
                setWritebackMode('history')
                setWritebackOpen(true)
              }}
              onOpenSettings={(tab) => {
                setSettingsTab(tab || 'backends')
                setSettingsOpen(true)
              }}
              onCloseMobile={() => setSidebarOpen(false)}
            />
          </div>
        </>
      )}

      {/* Main Content Pane */}
      <main className="flex min-w-0 flex-1 flex-col">
        {activeTab === 'wiki' ? (
          <PageView
            page={pageData}
            loading={pageLoading}
            error={pageError}
            pageThreads={pageThreads}
            materials={pageMaterials}
            canGoBack={navIndex > 0}
            canGoForward={navIndex < navHistory.length - 1}
            prefs={
              config?.reader_prefs || {
                theme: 'warm',
                font_size: 17,
                font_family: 'sans',
                line_height: 1.8,
              }
            }
            aiOpen={aiOpen}
            onGoBack={handleGoBack}
            onGoForward={handleGoForward}
            onToggleSidebar={() => setSidebarOpen((v) => !v)}
            onToggleAi={() => setAiOpen((v) => !v)}
            onChangeTheme={(t) => void handleChangeTheme(t)}
            onNavigatePage={(p, anc) => void handleSelectPage(p, anc)}
            onSearchTag={(tag) => {
              setSearchInitialQ(`tag:${tag}`)
              setSearchOpen(true)
            }}
            onMissingWikilink={(raw) => {
              setSearchInitialQ(raw)
              setSearchOpen(true)
            }}
            onAskSelection={handleAskSelection}
            onSelectionChangeCoarse={setCoarseSelection}
            onOpenThread={(tid) => void handleSelectThread(tid)}
            onOpenFiling={(mat) => void openFilingMaterial(mat)}
          />
        ) : activeTab === 'filings' ? (
          activeFiling ? (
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
              activeQaBackendLabel={activeBackendLabel}
              onBackToEntity={() => {
                const targetEnt = activeFiling.entityPath
                setActiveFiling(null)
                setActiveTab('wiki')
                if (activeWikiId) void loadThreads('wiki', activeWikiId)
                if (targetEnt) void handleSelectPage(targetEnt)
              }}
              onToggleSidebar={() => setSidebarOpen((v) => !v)}
              onJumpToWikiPage={(relPath) => void handleSelectPage(relPath)}
              onResolveWikilink={(raw) => void handleResolveAiLink(raw)}
              onOpenWriteback={(seed) => {
                setWritebackInboxDoc(null)
                setWritebackInitialRunId(null)
                setWritebackSeed(seed)
                setWritebackMode('create')
                setWritebackOpen(true)
              }}
              onOpenFilingSettings={() => {
                setSettingsTab('filings')
                setSettingsOpen(true)
              }}
              onOpenRoutingSettings={() => {
                setSettingsTab('routing')
                setSettingsOpen(true)
              }}
            />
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
            statusFilter={inboxStatusFilter}
            activeDoc={activeInboxDoc}
            activeWikiId={activeWikiId}
            wikis={wikis}
            prefs={
              config?.reader_prefs || {
                theme: 'warm',
                font_size: 17,
                font_family: 'sans',
                line_height: 1.8,
              }
            }
            activeQaBackendLabel={activeBackendLabel}
            onChangeStatusFilter={(st) => setInboxStatusFilter(st)}
            onRefreshList={loadInboxList}
            onSelectDoc={(id) => void openInboxDoc(id)}
            onCloseDoc={() => {
              setActiveInboxDoc(null)
              setThreads([])
              setActiveThread(null)
              window.history.replaceState(null, '', '/')
            }}
            onToggleSidebar={() => setSidebarOpen((v) => !v)}
            onReviewStatusChange={handleReviewStatusChange}
            onApproveIngest={handleApproveInboxIngest}
            onOpenIngestReport={handleOpenIngestReport}
            onJumpToWikiPage={(wid, rel) => void handleNavigateFromWriteback(wid, rel)}
            onResolveWikilink={(raw) => void handleResolveAiLink(raw)}
            onOpenWritebackFromAnswer={(seed) => {
              setWritebackInboxDoc(null)
              setWritebackInitialRunId(null)
              setWritebackSeed(seed)
              setWritebackMode('create')
              setWritebackOpen(true)
            }}
            onOpenRoutingSettings={() => {
              setSettingsTab('routing')
              setSettingsOpen(true)
            }}
            onQuestionCompleted={() => {
              void loadInboxList('', inboxStatusFilter)
            }}
          />
        )}
      </main>

      {/* Right AI Desk Drawer (hidden during immersive PDF & Inbox reading) */}
      {aiOpen && qaScopeType !== 'filing' && qaScopeType !== 'inbox' && (
        <div className="fixed inset-y-0 right-0 z-40 w-full max-w-[410px] shadow-2xl lg:static lg:z-auto lg:shadow-none">
          <AiDeskDrawer
            open={aiOpen}
            scopeType={qaScopeType}
            scopeId={scopeId}
            scopeLabel={scopeLabel}
            currentPagePath={currentPath}
            currentPageTitle={pageData?.title || ''}
            pendingQuote={pendingQuote}
            presets={config?.wiki_presets || []}
            activeThread={activeThread}
            threads={threads}
            activeBackendLabel={activeBackendLabel}
            onClearQuote={() => setPendingQuote('')}
            onSelectThread={(tid) => void handleSelectThread(tid)}
            onDeleteThread={(tid) => void handleDeleteThread(tid)}
            onThreadUpdated={handleThreadUpdated}
            onNavigateWikilink={(p) => void handleSelectPage(p)}
            onResolveWikilink={(raw) => void handleResolveAiLink(raw)}
            onOpenWriteback={handleOpenWritebackFromMessage}
            onClose={() => setAiOpen(false)}
            focusTrigger={focusAiCounter}
          />
        </div>
      )}

      {/* Floating Ask AI FAB (Wiki tab only; PDF & Inbox own ask-ai-inline FABs) */}
      {qaScopeType === 'wiki' && (!aiOpen || coarseSelection) && (
        <button
          type="button"
          onClick={() => {
            if (coarseSelection) {
              handleAskSelection(coarseSelection)
            } else {
              setAiOpen(true)
              setFocusAiCounter((c) => c + 1)
            }
          }}
          className="fixed right-4 bottom-5 z-30 flex items-center gap-1.5 rounded-full px-4 py-2.5 text-xs font-semibold text-white shadow-xl transition-transform active:scale-95 lg:hidden"
          style={{
            backgroundColor: coarseSelection ? '#D97706' : 'var(--wd-accent)',
          }}
        >
          <Sparkles className="h-4 w-4" />
          {coarseSelection
            ? `引用选中提问 (${coarseSelection.length}字)`
            : '问 AI'}
        </button>
      )}

      {/* Search Modal */}
      {searchOpen && activeWikiId && (
        <SearchModal
          wikiId={activeWikiId}
          wikiName={activeWiki?.name || activeWikiId}
          hasZgIndex={Boolean(activeWiki?.has_zg_index)}
          initialQuery={searchInitialQ}
          onClose={() => setSearchOpen(false)}
          onSelectPage={(p) => void handleSelectPage(p)}
        />
      )}

      {/* Settings Modal */}
      {settingsOpen && config && (
        <SettingsModal
          config={config}
          wikis={wikis}
          initialTab={settingsTab}
          onClose={() => setSettingsOpen(false)}
          onUpdated={setConfig}
          onWikisUpdated={reloadWikis}
        />
      )}

      {/* Phase 2 Writeback, Inbox Ingest & Git Revert Modal */}
      {writebackOpen && (
        <WritebackModal
          open={writebackOpen}
          initialMode={writebackMode}
          initialRunId={writebackInitialRunId}
          wikis={wikis}
          activeWikiId={activeWikiId}
          tree={tree}
          currentPagePath={
            qaScopeType === 'filing'
              ? activeFiling?.entityPath || ''
              : qaScopeType === 'wiki'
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
    </div>
  )
}
