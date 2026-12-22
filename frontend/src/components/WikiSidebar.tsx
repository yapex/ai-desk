import { useMemo, useState } from 'react'
import {
  BookOpen,
  ChevronDown,
  ChevronRight,
  Database,
  FileSpreadsheet,
  FileText,
  Folder,
  FolderOpen,
  History,
  Inbox,
  Pin,
  Plus,
  RefreshCw,
  Search,
  Settings,
  X,
} from 'lucide-react'
import type {
  FilingCatalogCompany,
  FilingMaterialItem,
  WikiPinnedItem,
  WikiProfile,
  WikiTreeNode,
} from '../types'

interface WikiSidebarProps {
  wikis: WikiProfile[]
  activeWikiId: string
  activeTab: 'wiki' | 'inbox' | 'filings'
  tree: WikiTreeNode[]
  pinnedPages: WikiPinnedItem[]
  totalPages: number
  currentPath: string
  inboxCount: number
  inboxPendingCount?: number
  loadingTree: boolean
  filingCatalog: FilingCatalogCompany[]
  loadingFilings: boolean
  activeFilingPath?: string
  onSelectWiki: (wikiId: string) => void
  onSelectTab: (tab: 'wiki' | 'inbox' | 'filings') => void
  onSelectPage: (path: string) => void
  onSelectFiling: (item: FilingMaterialItem) => void
  onOpenSearch: () => void
  onRefreshTree: () => void
  onOpenWritebackHistory: () => void
  onOpenSettings: (initialTab?: 'backends' | 'routing' | 'filings' | 'wikis') => void
  onGoHome?: () => void
  onCloseMobile?: () => void
}

function filterTreeNodes(nodes: WikiTreeNode[], q: string): WikiTreeNode[] {
  const lower = q.trim().toLowerCase()
  if (!lower) return nodes
  const out: WikiTreeNode[] = []
  for (const node of nodes) {
    if (node.kind === 'file') {
      const hay = `${node.title || ''} ${node.name} ${node.path}`.toLowerCase()
      if (hay.includes(lower)) out.push(node)
    } else if (node.children) {
      const filteredChildren = filterTreeNodes(node.children, lower)
      if (filteredChildren.length > 0) {
        out.push({ ...node, children: filteredChildren })
      }
    }
  }
  return out
}

function TreeNodeRow({
  node,
  depth,
  currentPath,
  expandedDirs,
  isFiltering,
  onToggleDir,
  onSelectPage,
}: {
  node: WikiTreeNode
  depth: number
  currentPath: string
  expandedDirs: Set<string>
  isFiltering: boolean
  onToggleDir: (path: string) => void
  onSelectPage: (path: string) => void
}) {
  if (node.kind === 'dir') {
    const open = isFiltering || expandedDirs.has(node.path)
    return (
      <div>
        <button
          type="button"
          onClick={() => onToggleDir(node.path)}
          className="flex w-full items-center gap-1.5 rounded-lg px-2 py-1.5 text-left text-[13px] font-medium transition-colors hover:bg-black/5 dark:hover:bg-white/5"
          style={{ paddingLeft: `${8 + depth * 12}px`, color: 'var(--wd-ink)' }}
        >
          {open ? (
            <ChevronDown className="h-3.5 w-3.5 shrink-0 opacity-60" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5 shrink-0 opacity-60" />
          )}
          {open ? (
            <FolderOpen className="h-3.5 w-3.5 shrink-0 text-amber-600/80" />
          ) : (
            <Folder className="h-3.5 w-3.5 shrink-0 text-amber-600/70" />
          )}
          <span className="truncate flex-1">{node.name}</span>
          {typeof node.count === 'number' && (
            <span className="text-[11px] opacity-45 tabular-nums">{node.count}</span>
          )}
        </button>
        {open && node.children && (
          <div>
            {node.children.map((child) => (
              <TreeNodeRow
                key={child.path}
                node={child}
                depth={depth + 1}
                currentPath={currentPath}
                expandedDirs={expandedDirs}
                isFiltering={isFiltering}
                onToggleDir={onToggleDir}
                onSelectPage={onSelectPage}
              />
            ))}
          </div>
        )}
      </div>
    )
  }

  const active = node.path === currentPath
  return (
    <button
      type="button"
      onClick={() => onSelectPage(node.path)}
      title={node.path}
      className={`flex w-full items-center gap-1.5 rounded-lg px-2 py-1.5 text-left text-[13px] transition-colors ${
        active ? 'font-semibold' : 'hover:bg-black/5 dark:hover:bg-white/5'
      }`}
      style={{
        paddingLeft: `${12 + depth * 12}px`,
        backgroundColor: active ? 'var(--wd-accent-soft)' : undefined,
        color: active ? 'var(--wd-accent)' : node.is_archived ? 'var(--wd-faint)' : 'var(--wd-ink)',
      }}
    >
      <FileText className="h-3.5 w-3.5 shrink-0 opacity-60" />
      <span className="truncate flex-1">{node.title || node.name}</span>
    </button>
  )
}

export function WikiSidebar({
  wikis,
  activeWikiId,
  activeTab,
  tree,
  pinnedPages,
  totalPages,
  currentPath,
  inboxCount,
  inboxPendingCount,
  loadingTree,
  filingCatalog,
  loadingFilings,
  activeFilingPath,
  onSelectWiki,
  onSelectTab,
  onSelectPage,
  onSelectFiling,
  onOpenSearch,
  onRefreshTree,
  onOpenWritebackHistory,
  onOpenSettings,
  onGoHome,
  onCloseMobile,
}: WikiSidebarProps) {
  const [filterText, setFilterText] = useState('')
  const [filingFilter, setFilingFilter] = useState('')
  const [expandedCompany, setExpandedCompany] = useState<string | null>(null)
  const [manualExpanded, setManualExpanded] = useState<Set<string>>(
    () => new Set(['entities', 'research', 'concepts', 'wiki', 'wiki/research', 'wiki/concepts'])
  )

  const expandedDirs = useMemo(() => {
    const next = new Set(manualExpanded)
    if (currentPath) {
      const parts = currentPath.split('/')
      for (let i = 1; i < parts.length; i++) {
        next.add(parts.slice(0, i).join('/'))
      }
    }
    return next
  }, [manualExpanded, currentPath])

  const filteredTree = useMemo(
    () => filterTreeNodes(tree, filterText),
    [tree, filterText]
  )

  const toggleDir = (dirPath: string) => {
    setManualExpanded((prev) => {
      const next = new Set(prev)
      if (next.has(dirPath)) next.delete(dirPath)
      else next.add(dirPath)
      return next
    })
  }

  const activeWiki = wikis.find((w) => w.id === activeWikiId)

  return (
    <aside
      className="flex h-full flex-col border-r select-none"
      style={{
        backgroundColor: 'var(--wd-sidebar)',
        borderColor: 'var(--wd-border)',
      }}
    >
      {/* Top Brand + Wiki Switcher */}
      <div className="border-b p-3" style={{ borderColor: 'var(--wd-border)' }}>
        <div className="mb-2.5 flex items-center justify-between gap-2">
          <button
            type="button"
            onClick={onGoHome}
            title="返回 AI Desk 搜索首页"
            className="flex items-center gap-2 text-left hover:opacity-85"
          >
            <img src="/icon.svg" alt="" className="h-6 w-6 rounded-md" />
            <div>
              <div className="text-sm font-bold tracking-tight leading-none">AI Desk</div>
              <div className="text-[10px] opacity-55 mt-0.5">{onGoHome ? '← 返回首页' : 'AI 案头'}</div>
            </div>
          </button>
          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={onOpenWritebackHistory}
              title="沉淀写回记录 · Diff/Lint 审计与 Git 回滚"
              className="rounded-lg p-1.5 opacity-75 hover:bg-black/5 hover:opacity-100"
            >
              <History className="h-4 w-4" />
            </button>
            <button
              type="button"
              onClick={() => onOpenSettings('backends')}
              title="设置（后端路由 / Wiki 挂载）"
              className="rounded-lg p-1.5 opacity-75 hover:bg-black/5 hover:opacity-100"
            >
              <Settings className="h-4 w-4" />
            </button>
            {onCloseMobile && (
              <button
                type="button"
                onClick={onCloseMobile}
                className="rounded-lg p-1.5 opacity-75 hover:bg-black/5 lg:hidden"
                aria-label="关闭侧栏"
              >
                <X className="h-4 w-4" />
              </button>
            )}
          </div>
        </div>

        {/* Mode Tabs: Wiki vs Inbox vs Filings */}
        <div
          className="grid grid-cols-3 gap-1 rounded-xl p-1 text-xs font-medium"
          style={{ backgroundColor: 'rgba(128, 128, 128, 0.1)' }}
        >
          <button
            type="button"
            onClick={() => onSelectTab('wiki')}
            className="flex items-center justify-center gap-1 rounded-lg py-1.5 transition-all"
            style={
              activeTab === 'wiki'
                ? { backgroundColor: 'var(--wd-surface)', color: 'var(--wd-accent)', boxShadow: '0 1px 2px rgba(0,0,0,0.06)' }
                : { color: 'var(--wd-muted)' }
            }
          >
            <BookOpen className="h-3.5 w-3.5" />
            知识库
          </button>
          <button
            type="button"
            onClick={() => onSelectTab('inbox')}
            title={
              inboxPendingCount !== undefined
                ? `待审 ${inboxPendingCount} / 共 ${inboxCount}`
                : undefined
            }
            className="flex items-center justify-center gap-1 rounded-lg py-1.5 transition-all"
            style={
              activeTab === 'inbox'
                ? { backgroundColor: 'var(--wd-surface)', color: 'var(--wd-accent)', boxShadow: '0 1px 2px rgba(0,0,0,0.06)' }
                : { color: 'var(--wd-muted)' }
            }
          >
            <Inbox className="h-3.5 w-3.5" />
            收件箱
            {(inboxPendingCount ?? inboxCount) > 0 && (
              <span
                className={`rounded-full px-1 text-[10px] ${
                  (inboxPendingCount ?? 0) > 0
                    ? 'bg-amber-500/20 text-amber-700 font-semibold'
                    : 'opacity-75 bg-black/5'
                }`}
              >
                {inboxPendingCount !== undefined && inboxPendingCount > 0
                  ? inboxPendingCount
                  : inboxCount}
              </span>
            )}
          </button>
          <button
            type="button"
            onClick={() => onSelectTab('filings')}
            className="flex items-center justify-center gap-1 rounded-lg py-1.5 transition-all"
            style={
              activeTab === 'filings'
                ? { backgroundColor: 'var(--wd-surface)', color: 'var(--wd-accent)', boxShadow: '0 1px 2px rgba(0,0,0,0.06)' }
                : { color: 'var(--wd-muted)' }
            }
          >
            <FileSpreadsheet className="h-3.5 w-3.5" />
            财报
          </button>
        </div>
      </div>

      {activeTab === 'wiki' ? (
        <>
          {/* Wiki Switcher + Search Trigger */}
          <div className="space-y-2 border-b p-3" style={{ borderColor: 'var(--wd-border)' }}>
            <div className="flex items-center gap-1.5">
              <div className="relative flex-1">
                <Database className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 opacity-55" />
                <select
                  value={activeWikiId}
                  onChange={(e) => onSelectWiki(e.target.value)}
                  className="w-full appearance-none rounded-lg border py-1.5 pr-7 pl-8 text-xs font-semibold outline-none"
                  style={{
                    backgroundColor: 'var(--wd-surface)',
                    borderColor: 'var(--wd-border)',
                    color: 'var(--wd-ink)',
                  }}
                >
                  {wikis.map((w) => (
                    <option key={w.id} value={w.id}>
                      {w.name}
                    </option>
                  ))}
                </select>
                <ChevronDown className="pointer-events-none absolute top-1/2 right-2 h-3.5 w-3.5 -translate-y-1/2 opacity-55" />
              </div>
              <button
                type="button"
                onClick={() => onOpenSettings('wikis')}
                title="管理 / 挂载更多本地 Wiki"
                className="rounded-lg border p-1.5 hover:bg-black/5"
                style={{
                  backgroundColor: 'var(--wd-surface)',
                  borderColor: 'var(--wd-border)',
                }}
              >
                <Plus className="h-3.5 w-3.5" />
              </button>
            </div>

            <button
              type="button"
              onClick={onOpenSearch}
              className="flex w-full items-center justify-between rounded-lg border px-2.5 py-1.5 text-xs transition-colors hover:border-blue-400/60"
              style={{
                backgroundColor: 'var(--wd-surface)',
                borderColor: 'var(--wd-border)',
                color: 'var(--wd-muted)',
              }}
            >
              <span className="flex items-center gap-1.5">
                <Search className="h-3.5 w-3.5" />
                {activeWiki?.has_zg_index ? '问知识库 / 检索...' : '问知识库 / 全文...'}
              </span>
              <kbd className="rounded px-1.5 py-0.5 text-[10px] font-mono opacity-65 bg-black/5">
                ⌘K
              </kbd>
            </button>
          </div>

          {/* Tree Scroll Area */}
          <div className="flex-1 overflow-y-auto px-2 py-2.5 space-y-3">
            {pinnedPages.length > 0 && !filterText.trim() && (
              <div>
                <div className="mb-1 flex items-center justify-between px-2 text-[11px] font-semibold uppercase tracking-wider opacity-55">
                  <span className="flex items-center gap-1">
                    <Pin className="h-3 w-3" /> 快捷入口
                  </span>
                </div>
                <div className="space-y-0.5">
                  {pinnedPages.map((p) => {
                    const active = p.path === currentPath
                    return (
                      <button
                        key={p.path}
                        type="button"
                        onClick={() => onSelectPage(p.path)}
                        className="flex w-full items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-left text-[13px] transition-colors hover:bg-black/5"
                        style={
                          active
                            ? { backgroundColor: 'var(--wd-accent-soft)', color: 'var(--wd-accent)', fontWeight: 600 }
                            : { color: 'var(--wd-ink)' }
                        }
                      >
                        <FileText className="h-3.5 w-3.5 shrink-0 opacity-65" />
                        <span className="truncate">{p.title || p.path}</span>
                      </button>
                    )
                  })}
                </div>
              </div>
            )}

            <div>
              <div className="mb-1.5 flex items-center justify-between gap-1 px-2">
                <span className="text-[11px] font-semibold uppercase tracking-wider opacity-55">
                  目录 · {totalPages} 页
                </span>
                <button
                  type="button"
                  onClick={onRefreshTree}
                  title="刷新本地目录索引"
                  className="rounded p-1 opacity-60 hover:bg-black/5 hover:opacity-100"
                >
                  <RefreshCw className={`h-3 w-3 ${loadingTree ? 'animate-spin' : ''}`} />
                </button>
              </div>
              <div className="px-1.5 mb-2">
                <input
                  type="text"
                  value={filterText}
                  onChange={(e) => setFilterText(e.target.value)}
                  placeholder="过滤文件名 / 标题..."
                  className="w-full rounded-md border px-2 py-1 text-xs outline-none"
                  style={{
                    backgroundColor: 'var(--wd-surface)',
                    borderColor: 'var(--wd-border)',
                    color: 'var(--wd-ink)',
                  }}
                />
              </div>
              <div className="space-y-0.5">
                {filteredTree.map((node) => (
                  <TreeNodeRow
                    key={node.path}
                    node={node}
                    depth={0}
                    currentPath={currentPath}
                    expandedDirs={expandedDirs}
                    isFiltering={Boolean(filterText.trim())}
                    onToggleDir={toggleDir}
                    onSelectPage={onSelectPage}
                  />
                ))}
                {filteredTree.length === 0 && (
                  <div className="px-3 py-4 text-center text-xs opacity-50">
                    无匹配页面
                  </div>
                )}
              </div>
            </div>
          </div>
        </>
      ) : activeTab === 'filings' ? (
        <div className="flex min-h-0 flex-1 flex-col">
          <div className="border-b p-3" style={{ borderColor: 'var(--wd-border)' }}>
            <input
              type="text"
              value={filingFilter}
              onChange={(e) => setFilingFilter(e.target.value)}
              placeholder="筛选代码 / 公司名 (如 hk00700 / 腾讯)..."
              className="w-full rounded-lg border px-2.5 py-1.5 text-xs outline-none"
              style={{
                backgroundColor: 'var(--wd-surface)',
                borderColor: 'var(--wd-border)',
                color: 'var(--wd-ink)',
              }}
            />
          </div>
          <div className="flex-1 overflow-y-auto p-2 space-y-1">
            {loadingFilings && (
              <div className="py-8 text-center text-xs opacity-55">正在扫描 ir-materials...</div>
            )}
            {filingCatalog
              .filter((c) => {
                const q = filingFilter.trim().toLowerCase()
                if (!q) return true
                return c.code.toLowerCase().includes(q) || c.label.toLowerCase().includes(q)
              })
              .map((comp) => {
                const isOpen = Boolean(filingFilter.trim()) || expandedCompany === comp.code
                return (
                  <div key={comp.code}>
                    <button
                      type="button"
                      onClick={() => setExpandedCompany(isOpen ? null : comp.code)}
                      className="flex w-full items-center justify-between gap-1.5 rounded-lg px-2 py-1.5 text-left text-xs font-semibold hover:bg-black/5"
                    >
                      <span className="flex items-center gap-1.5 truncate">
                        {isOpen ? <ChevronDown className="h-3.5 w-3.5 shrink-0 opacity-60" /> : <ChevronRight className="h-3.5 w-3.5 shrink-0 opacity-60" />}
                        <span className="truncate">{comp.label !== comp.code ? `${comp.label} (${comp.code})` : comp.code}</span>
                      </span>
                      <span className="shrink-0 text-[10px] opacity-55 tabular-nums">
                        {comp.pdf_count} PDF
                      </span>
                    </button>
                    {isOpen && (
                      <div className="mt-0.5 space-y-0.5 pl-4">
                        {comp.files.map((f) => {
                          const active = f.rel_path === activeFilingPath
                          return (
                            <button
                              key={f.rel_path}
                              type="button"
                              onClick={() => onSelectFiling(f)}
                              className="flex w-full items-center justify-between gap-1.5 rounded-lg px-2 py-1 text-left text-[12px] hover:bg-black/5"
                              style={
                                active
                                  ? { backgroundColor: 'var(--wd-accent-soft)', color: 'var(--wd-accent)', fontWeight: 600 }
                                  : { color: 'var(--wd-ink)' }
                              }
                            >
                              <span className="truncate">{f.name}</span>
                              <span className="shrink-0 text-[10px] opacity-45 uppercase">
                                {f.kind === 'pdf' && f.has_markdown ? 'PDF·MD' : f.kind}
                              </span>
                            </button>
                          )
                        })}
                      </div>
                    )}
                  </div>
                )
              })}
          </div>
        </div>
      ) : (
        <div className="flex flex-1 flex-col justify-between p-4 text-xs" style={{ color: 'var(--wd-muted)' }}>
          <div className="space-y-2.5 leading-relaxed">
            <div className="font-semibold text-sm" style={{ color: 'var(--wd-ink)' }}>
              临时报告收件箱
            </div>
            <p>
              完全兼容原 <code className="px-1 rounded bg-black/5">ask-ai-inline</code> 提交协议（
              <code className="px-1 rounded bg-black/5">POST /api/docs</code> 与{' '}
              <code className="px-1 rounded bg-black/5">/d/&lt;id&gt;</code>）。
            </p>
            <p>
              可在右侧列表直接导入 HTML / Markdown 报告精读并划词提问，原磁盘文件保持只读。
            </p>
          </div>
          <button
            type="button"
            onClick={() => onSelectTab('wiki')}
            className="rounded-lg border px-3 py-2 text-xs font-medium hover:bg-black/5"
            style={{ borderColor: 'var(--wd-border)', color: 'var(--wd-ink)' }}
          >
            ← 返回知识库浏览
          </button>
        </div>
      )}
    </aside>
  )
}
