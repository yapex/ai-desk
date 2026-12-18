import { useCallback, useEffect, useState } from 'react'
import { Sparkles } from 'lucide-react'
import { api } from './api/client'
import { AiDeskDrawer } from './components/AiDeskDrawer'
import { InboxView } from './components/InboxView'
import { PageView } from './components/PageView'
import { SearchModal } from './components/SearchModal'
import { SettingsModal } from './components/SettingsModal'
import { WikiSidebar } from './components/WikiSidebar'
import type {
  AppConfig,
  InboxDoc,
  QAThread,
  ReaderTheme,
  WikiPageData,
  WikiPinnedItem,
  WikiProfile,
  WikiTreeNode,
} from './types'

interface NavEntry {
  wikiId: string
  path: string
}

export default function App() {
  const [config, setConfig] = useState<AppConfig | null>(null)
  const [wikis, setWikis] = useState<WikiProfile[]>([])
  const [activeWikiId, setActiveWikiId] = useState<string>('')
  const [activeTab, setActiveTab] = useState<'wiki' | 'inbox'>('wiki')

  const [tree, setTree] = useState<WikiTreeNode[]>([])
  const [pinnedPages, setPinnedPages] = useState<WikiPinnedItem[]>([])
  const [totalPages, setTotalPages] = useState(0)
  const [loadingTree, setLoadingTree] = useState(false)

  const [currentPath, setCurrentPath] = useState<string>('')
  const [pageData, setPageData] = useState<WikiPageData | null>(null)
  const [pageLoading, setPageLoading] = useState(false)
  const [pageError, setPageError] = useState<string | null>(null)

  const [navHistory, setNavHistory] = useState<NavEntry[]>([])
  const [navIndex, setNavIndex] = useState(-1)

  const [inboxDocs, setInboxDocs] = useState<InboxDoc[]>([])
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
  const [settingsTab, setSettingsTab] = useState<'backends' | 'routing' | 'wikis'>('backends')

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

  const loadInboxList = useCallback(async (q = '') => {
    try {
      const res = await api.listInboxDocs(q, 20)
      setInboxDocs(res.documents || [])
    } catch {
      // ignore initial inbox errors
    }
  }, [])

  const loadThreads = useCallback(
    async (scopeType: 'wiki' | 'inbox', scopeId: string) => {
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
    setActiveWikiId(wikiId)
    setActiveThread(null)
    setPendingQuote('')
    await loadWikiTreeAndEntry(wikiId)
    if (window.innerWidth < 1024) setSidebarOpen(false)
  }

  const handleSelectTab = async (tab: 'wiki' | 'inbox') => {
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
    } else if (activeWikiId) {
      await loadThreads('wiki', activeWikiId)
    }
  }

  const handleSelectPage = async (path: string, anchor?: string) => {
    setActiveTab('wiki')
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

  const handleDeleteThread = async (threadId: string) => {
    await api.deleteQAThread(threadId)
    if (activeThread?.id === threadId) setActiveThread(null)
    const scopeId = activeTab === 'wiki' ? activeWikiId : activeInboxDoc?.doc_id || ''
    await loadThreads(activeTab, scopeId)
  }

  const handleThreadUpdated = async (threadId: string) => {
    const scopeId = activeTab === 'wiki' ? activeWikiId : activeInboxDoc?.doc_id || ''
    const [full] = await Promise.all([
      api.getQAThread(threadId),
      loadThreads(activeTab, scopeId),
    ])
    setActiveThread(full)
  }

  const activeWiki = wikis.find((w) => w.id === activeWikiId)
  const qaProfId = config?.task_routes?.qa || config?.default_profile_id
  const qaProf = config?.llm_profiles?.find((p) => p.id === qaProfId) || config?.llm_profiles?.[0]
  const activeBackendLabel = qaProf ? `${qaProf.name}` : '未配置后端'

  const pageThreads = threads.filter((t) => t.page_path === currentPath)

  const scopeId = activeTab === 'wiki' ? activeWikiId : activeInboxDoc?.doc_id || ''
  const scopeLabel =
    activeTab === 'wiki'
      ? activeWiki?.name || '知识库'
      : activeInboxDoc?.title || '报告收件箱'

  return (
    <div className="relative flex h-full w-full overflow-hidden">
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
              inboxCount={inboxDocs.length}
              loadingTree={loadingTree}
              onSelectWiki={(id) => void handleSelectWiki(id)}
              onSelectTab={(t) => void handleSelectTab(t)}
              onSelectPage={(p) => void handleSelectPage(p)}
              onOpenSearch={() => {
                setSearchInitialQ('')
                setSearchOpen(true)
              }}
              onRefreshTree={() => void loadWikiTreeAndEntry(activeWikiId, currentPath, true)}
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
          />
        ) : (
          <InboxView
            docs={inboxDocs}
            activeDoc={activeInboxDoc}
            prefs={
              config?.reader_prefs || {
                theme: 'warm',
                font_size: 17,
                font_family: 'sans',
                line_height: 1.8,
              }
            }
            aiOpen={aiOpen}
            onRefreshList={loadInboxList}
            onSelectDoc={(id) => void openInboxDoc(id)}
            onCloseDoc={() => {
              setActiveInboxDoc(null)
              setThreads([])
              setActiveThread(null)
              window.history.replaceState(null, '', '/')
            }}
            onToggleSidebar={() => setSidebarOpen((v) => !v)}
            onToggleAi={() => setAiOpen((v) => !v)}
            onAskSelection={handleAskSelection}
            onSelectionChangeCoarse={setCoarseSelection}
          />
        )}
      </main>

      {/* Right AI Desk Drawer */}
      {aiOpen && (
        <div className="fixed inset-y-0 right-0 z-40 w-full max-w-[410px] shadow-2xl lg:static lg:z-auto lg:shadow-none">
          <AiDeskDrawer
            open={aiOpen}
            scopeType={activeTab}
            scopeId={scopeId}
            scopeLabel={scopeLabel}
            currentPagePath={activeTab === 'wiki' ? currentPath : activeInboxDoc?.doc_id || ''}
            currentPageTitle={pageData?.title || activeInboxDoc?.title || ''}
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
            onClose={() => setAiOpen(false)}
            focusTrigger={focusAiCounter}
          />
        </div>
      )}

      {/* Floating Ask AI FAB (iPad touch quote capture + quick open) */}
      {(!aiOpen || coarseSelection) && (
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
    </div>
  )
}
