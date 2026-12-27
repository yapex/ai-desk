import { useEffect, useRef, useState } from 'react'
import {
  ArrowLeft,
  ArrowRight,
  Check,
  Copy,
  FileSpreadsheet,
  FolderOpen,
  LayoutGrid,
  Link2,
  ListTree,
  Loader2,
  MessageSquare,
  MessageSquarePlus,
  PanelLeft,
  Send,
  ShieldAlert,
  Sparkles,
  Sun,
  Moon,
  BookOpenText,
  ThumbsUp,
} from 'lucide-react'
import { api } from '../api/client'
import type {
  FilingMaterialItem,
  KnowledgeCardNote,
  PageMaterialsResponse,
  QAThread,
  ReaderPrefs,
  ReaderTheme,
  WikiActivityResponse,
  WikiPageData,
} from '../types'
import { MarkdownArticle } from './MarkdownArticle'
import { WikiActivityDashboard } from './WikiActivityDashboard'
import { isEntryPagePath } from '../utils/wikiActivity'
import { isEventInsideElement, shouldDismissSelectionPopup } from '../utils/selectionPopup'
import { formatStaleBadge, formatTrustTierBadge } from '../utils/okfMetadata'

interface PageViewProps {
  page: WikiPageData | null
  loading: boolean
  error: string | null
  pageThreads: QAThread[]
  materials?: PageMaterialsResponse | null
  activity?: WikiActivityResponse | null
  activityLoading?: boolean
  onRefreshActivity?: () => void
  canGoBack: boolean
  canGoForward: boolean
  prefs: ReaderPrefs
  aiOpen: boolean
  bgTaskStatus?: 'idle' | 'running' | 'done'
  onGoBack: () => void
  onGoForward: () => void
  onToggleSidebar: () => void
  onToggleAi: () => void
  onChangeTheme: (theme: ReaderTheme) => void
  onNavigatePage: (relPath: string, anchor?: string) => void
  onSearchTag: (tag: string) => void
  onMissingWikilink: (rawTarget: string) => void
  onAskSelection: (quote: string) => void
  onSelectionChangeCoarse: (quote: string) => void
  onOpenThread: (threadId: string) => void
  onOpenFiling?: (item: FilingMaterialItem) => void
  onOpenFilingLink?: (relPath: string) => void
  onOpenCrossWikiLink?: (wikiId: string, relPath: string, anchor?: string) => void
  wikiId?: string
  onSwitchToCardView?: () => void
  onRefreshPage?: () => void
  onNotify?: (msg: string) => void
}

const CROSS_LINK_KIND_LABELS: Record<'explicit_backlink' | 'same_entity' | 'related_research', string> = {
  explicit_backlink: '显式反链',
  same_entity: '同名对照',
  related_research: '关联复盘',
}

const THEME_LABELS: { id: ReaderTheme; label: string }[] = [
  { id: 'warm', label: '暖纸' },
  { id: 'clean', label: '纯白' },
  { id: 'dark', label: '深夜' },
]

export function PageView({
  page,
  loading,
  error,
  pageThreads,
  materials,
  activity,
  activityLoading = false,
  onRefreshActivity,
  canGoBack,
  canGoForward,
  prefs,
  aiOpen,
  bgTaskStatus = 'idle',
  onGoBack,
  onGoForward,
  onToggleSidebar,
  onToggleAi,
  onChangeTheme,
  onNavigatePage,
  onSearchTag,
  onMissingWikilink,
  onAskSelection,
  onSelectionChangeCoarse,
  onOpenThread,
  onOpenFiling,
  onOpenFilingLink,
  onOpenCrossWikiLink,
  wikiId = '',
  onSwitchToCardView,
  onRefreshPage,
  onNotify,
}: PageViewProps) {
  const articleRef = useRef<HTMLDivElement>(null)
  const scrollRef = useRef<HTMLDivElement>(null)
  const desktopPopupRef = useRef<HTMLDivElement>(null)
  const popupInteractingRef = useRef(false)
  const [tocOpen, setTocOpen] = useState(false)
  const [sourcesOpen, setSourcesOpen] = useState(false)
  const [materialsOpen, setMaterialsOpen] = useState(false)
  const [loopNoteOpen, setLoopNoteOpen] = useState(false)
  const [loopNoteInput, setLoopNoteInput] = useState('')
  const [loopNotes, setLoopNotes] = useState<KnowledgeCardNote[]>([])
  const [loopBusy, setLoopBusy] = useState('')
  const [loopCounter, setLoopCounter] = useState<string | null>(null)
  const [metaEditOpen, setMetaEditOpen] = useState(false)
  const [metaDescInput, setMetaDescInput] = useState('')
  const [metaStaleInput, setMetaStaleInput] = useState('')
  const [metaBusy, setMetaBusy] = useState('')
  const [desktopPopup, setDesktopPopup] = useState<{
    text: string
    x: number
    y: number
  } | null>(null)
  const [copied, setCopied] = useState(false)

  // Scroll to top when switching pages unless anchored
  useEffect(() => {
    popupInteractingRef.current = false
    setDesktopPopup(null)
    setTocOpen(false)
    setSourcesOpen(false)
    setMaterialsOpen(false)
    setLoopNoteOpen(false)
    setLoopCounter(null)
    setLoopNotes([])
    setMetaEditOpen(false)
    setMetaDescInput(page?.description || '')
    setMetaStaleInput((page?.stale_after || '').slice(0, 10))
    scrollRef.current?.scrollTo({ top: 0 })
  }, [page?.rel_path])

  // Selection watcher (desktop popup + coarse touch quote capture)
  useEffect(() => {
    const isCoarse = () =>
      typeof window !== 'undefined' &&
      window.matchMedia('(pointer: coarse), (any-pointer: coarse)').matches

    const inspectSelection = (showDesktopPopup: boolean) => {
      const container = articleRef.current
      if (!container) return
      const sel = window.getSelection()
      if (!sel || sel.isCollapsed || sel.rangeCount === 0) {
        setDesktopPopup(null)
        onSelectionChangeCoarse('')
        return
      }
      const range = sel.getRangeAt(0)
      if (!container.contains(range.commonAncestorContainer)) {
        return
      }
      const text = sel.toString().trim()
      if (text.length < 2) {
        setDesktopPopup(null)
        onSelectionChangeCoarse('')
        return
      }
      if (isCoarse()) {
        setDesktopPopup(null)
        onSelectionChangeCoarse(text.slice(0, 1200))
      } else if (showDesktopPopup) {
        const rect = range.getBoundingClientRect()
        if (rect.width > 0 || rect.height > 0) {
          setDesktopPopup({
            text: text.slice(0, 1200),
            x: Math.min(window.innerWidth - 110, Math.max(90, rect.left + rect.width / 2)),
            y: Math.max(62, rect.top - 10),
          })
        }
      }
    }

    const onMouseUp = (e: MouseEvent) => {
      if (isEventInsideElement(desktopPopupRef.current, e.target)) {
        window.setTimeout(() => {
          popupInteractingRef.current = false
        }, 0)
        return
      }
      popupInteractingRef.current = false
      inspectSelection(true)
    }
    const onSelectionChange = () => {
      if (isCoarse()) {
        inspectSelection(false)
      } else {
        const sel = window.getSelection()
        if (
          shouldDismissSelectionPopup({
            isCollapsed: !sel || sel.isCollapsed,
            isInteractingWithPopup: popupInteractingRef.current,
          })
        ) {
          setDesktopPopup(null)
        }
      }
    }

    document.addEventListener('mouseup', onMouseUp)
    document.addEventListener('selectionchange', onSelectionChange)
    return () => {
      document.removeEventListener('mouseup', onMouseUp)
      document.removeEventListener('selectionchange', onSelectionChange)
    }
  }, [onSelectionChangeCoarse])

  const handleCopySelection = async () => {
    if (!desktopPopup?.text) return
    try {
      await navigator.clipboard.writeText(desktopPopup.text)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1200)
    } catch {
      // ignore clipboard errors
    }
  }

  const nextTheme = () => {
    const idx = THEME_LABELS.findIndex((t) => t.id === prefs.theme)
    const next = THEME_LABELS[(idx + 1) % THEME_LABELS.length]
    onChangeTheme(next.id)
  }

  return (
    <div className="flex h-full min-w-0 flex-1 flex-col">
      {/* Sticky Top Header */}
      <header
        className="flex h-12 shrink-0 items-center justify-between gap-2 border-b px-3 lg:px-5"
        style={{
          backgroundColor: 'var(--wd-surface-soft)',
          borderColor: 'var(--wd-border)',
        }}
      >
        <div className="flex min-w-0 items-center gap-1.5">
          <button
            type="button"
            onClick={onToggleSidebar}
            title="打开/收起左侧目录"
            className="rounded-lg p-1.5 hover:bg-black/5"
          >
            <PanelLeft className="h-4 w-4" />
          </button>
          <button
            type="button"
            disabled={!canGoBack}
            onClick={onGoBack}
            title="后退"
            className="rounded-lg p-1.5 hover:bg-black/5 disabled:opacity-30"
          >
            <ArrowLeft className="h-4 w-4" />
          </button>
          <button
            type="button"
            disabled={!canGoForward}
            onClick={onGoForward}
            title="前进"
            className="rounded-lg p-1.5 hover:bg-black/5 disabled:opacity-30"
          >
            <ArrowRight className="h-4 w-4" />
          </button>
          <span className="truncate text-xs opacity-65 ml-1">
            {page ? page.rel_path : '加载中...'}
          </span>
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          {onSwitchToCardView && (
            <button
              type="button"
              onClick={onSwitchToCardView}
              title="切换至主题卡片网"
              className="flex items-center gap-1 rounded-lg border px-2 py-1 text-xs font-medium hover:bg-black/5"
              style={{ borderColor: 'var(--wd-border)' }}
            >
              <LayoutGrid className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">卡片网</span>
            </button>
          )}
          {page && page.headings.length > 0 && (
            <div className="relative">
              <button
                type="button"
                onClick={() => setTocOpen((v) => !v)}
                className="flex items-center gap-1 rounded-lg border px-2 py-1 text-xs font-medium hover:bg-black/5"
                style={{ borderColor: 'var(--wd-border)' }}
              >
                <ListTree className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">大纲</span>
              </button>
              {tocOpen && (
                <div
                  className="absolute right-0 mt-1.5 w-64 max-h-80 overflow-y-auto rounded-xl border p-2 shadow-xl z-30"
                  style={{
                    backgroundColor: 'var(--wd-surface)',
                    borderColor: 'var(--wd-border)',
                  }}
                >
                  <div className="px-2 py-1 text-[11px] font-semibold opacity-55">本页大纲</div>
                  {page.headings.map((h) => (
                    <button
                      key={h.id}
                      type="button"
                      onClick={() => {
                        setTocOpen(false)
                        document.getElementById(h.id)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
                      }}
                      className="block w-full truncate rounded-lg px-2 py-1 text-left text-xs hover:bg-black/5"
                      style={{ paddingLeft: `${8 + (h.level - 1) * 10}px` }}
                    >
                      {h.text}
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}

          <button
            type="button"
            onClick={nextTheme}
            title="切换主题（暖纸 / 纯白 / 深夜）"
            className="flex items-center gap-1 rounded-lg border px-2 py-1 text-xs font-medium hover:bg-black/5"
            style={{ borderColor: 'var(--wd-border)' }}
          >
            {prefs.theme === 'dark' ? (
              <Moon className="h-3.5 w-3.5" />
            ) : prefs.theme === 'clean' ? (
              <Sun className="h-3.5 w-3.5" />
            ) : (
              <BookOpenText className="h-3.5 w-3.5" />
            )}
            <span className="hidden sm:inline">
              {THEME_LABELS.find((t) => t.id === prefs.theme)?.label}
            </span>
          </button>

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
        </div>
      </header>

      {/* Scrollable Reading Sheet */}
      <div ref={scrollRef} className="flex-1 overflow-y-auto px-3 py-4 sm:px-6 sm:py-7">
        <div className="mx-auto max-w-[820px]">
          {loading && !page && (
            <div className="py-20 text-center text-sm opacity-55">正在载入笔记...</div>
          )}

          {error && (
            <div className="rounded-xl border border-red-300 bg-red-50/70 p-4 text-sm text-red-700">
              {error}
            </div>
          )}

          {page && (
            <article
              className="rounded-2xl border px-5 py-6 sm:px-10 sm:py-9 shadow-xs"
              style={{
                backgroundColor: 'var(--wd-surface)',
                borderColor: 'var(--wd-border)',
              }}
            >
              {/* Frontmatter Strip */}
              <div
                className="mb-6 border-b pb-4"
                style={{ borderColor: 'var(--wd-border)' }}
              >
                <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
                  <div className="flex flex-wrap items-center gap-1.5">
                    {page.page_type && (
                      <span
                        className="rounded-full px-2.5 py-0.5 text-[11px] font-bold tracking-wide uppercase"
                        style={{
                          backgroundColor: 'var(--wd-accent-soft)',
                          color: 'var(--wd-accent)',
                        }}
                      >
                        {page.page_type}
                      </span>
                    )}
                    {page.is_archived && (
                      <span className="rounded-full bg-amber-500/15 px-2.5 py-0.5 text-[11px] font-semibold text-amber-700 dark:text-amber-300">
                        归档快照
                      </span>
                    )}
                    {(() => {
                      const tb = formatTrustTierBadge(page)
                      if (!tb) return null
                      return (
                        <span
                          className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${tb.className}`}
                          title={tb.title}
                        >
                          {tb.label}
                        </span>
                      )
                    })()}
                    {(() => {
                      const sb = formatStaleBadge(page)
                      if (!sb) return null
                      return (
                        <span
                          className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${sb.className}`}
                          title={sb.title}
                        >
                          {sb.label}
                        </span>
                      )
                    })()}
                    {page.updated && (
                      <span className="text-xs opacity-60 ml-1">更新：{page.updated}</span>
                    )}
                    {page.created && page.created !== page.updated && (
                      <span className="text-xs opacity-50">· 建于 {page.created}</span>
                    )}
                  </div>
                  {wikiId && !page.is_archived && (
                    <div className="flex shrink-0 items-center gap-1.5">
                      {page.trust_tier !== 'human-reviewed' && (
                        <button
                          type="button"
                          disabled={metaBusy === 'verify'}
                          onClick={async () => {
                            setMetaBusy('verify')
                            try {
                              await api.updateWikiPageMetadata(wikiId, {
                                path: page.rel_path,
                                verify: true,
                              })
                              onRefreshPage?.()
                              onNotify?.('已标记为人工已核')
                            } catch (err) {
                              onNotify?.(err instanceof Error ? err.message : '标记已核失败')
                            } finally {
                              setMetaBusy('')
                            }
                          }}
                          className="rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-2 py-0.5 text-[11px] font-semibold text-emerald-700 hover:bg-emerald-500/20 disabled:opacity-50 dark:text-emerald-300"
                        >
                          {metaBusy === 'verify' ? '核验中…' : '✓ 标记已核'}
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => {
                          setMetaDescInput(page.description || '')
                          setMetaStaleInput((page.stale_after || '').slice(0, 10))
                          setMetaEditOpen((v) => !v)
                        }}
                        className="rounded-lg border px-2 py-0.5 text-[11px] font-medium opacity-75 hover:opacity-100 hover:bg-black/5"
                        style={{ borderColor: 'var(--wd-border)' }}
                      >
                        复审/摘要
                      </button>
                    </div>
                  )}
                </div>

                {page.description && !metaEditOpen && (
                  <p className="mb-2 text-xs leading-relaxed opacity-75">{page.description}</p>
                )}

                {metaEditOpen && wikiId && !page.is_archived && (
                  <div
                    className="mb-3 flex flex-wrap items-center gap-2 rounded-xl border p-2.5 text-xs"
                    style={{
                      backgroundColor: 'var(--wd-surface-soft)',
                      borderColor: 'var(--wd-border)',
                    }}
                  >
                    <input
                      type="text"
                      value={metaDescInput}
                      onChange={(e) => setMetaDescInput(e.target.value)}
                      placeholder="一句话摘要（用于索引、检索与卡片展示）"
                      className="min-w-[200px] flex-1 rounded-lg border px-2.5 py-1 text-xs outline-none"
                      style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                    />
                    <label className="flex items-center gap-1 text-[11px] opacity-80">
                      <span>复审日</span>
                      <input
                        type="date"
                        value={metaStaleInput}
                        onChange={(e) => setMetaStaleInput(e.target.value)}
                        className="rounded-lg border px-2 py-1 text-[11px] outline-none"
                        style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                      />
                    </label>
                    {metaStaleInput && (
                      <button
                        type="button"
                        onClick={() => setMetaStaleInput('')}
                        className="text-[11px] opacity-65 hover:opacity-100 underline"
                      >
                        清除日期
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={metaBusy === 'save'}
                      onClick={async () => {
                        setMetaBusy('save')
                        try {
                          await api.updateWikiPageMetadata(wikiId, {
                            path: page.rel_path,
                            description: metaDescInput.trim(),
                            ...(metaStaleInput
                              ? { stale_after: metaStaleInput }
                              : { clear_stale_after: true }),
                          })
                          setMetaEditOpen(false)
                          onRefreshPage?.()
                          onNotify?.('已更新摘要与复审元数据')
                        } catch (err) {
                          onNotify?.(err instanceof Error ? err.message : '保存元数据失败')
                        } finally {
                          setMetaBusy('')
                        }
                      }}
                      className="rounded-lg px-2.5 py-1 text-[11px] font-semibold text-white disabled:opacity-50"
                      style={{ backgroundColor: 'var(--wd-accent)' }}
                    >
                      {metaBusy === 'save' ? '保存中…' : '保存'}
                    </button>
                    <button
                      type="button"
                      onClick={() => setMetaEditOpen(false)}
                      className="rounded-lg px-2 py-1 text-[11px] opacity-65 hover:opacity-100"
                    >
                      取消
                    </button>
                  </div>
                )}

                {page.tags.length > 0 && (
                  <div className="flex flex-wrap gap-1.5 mt-2">
                    {page.tags.map((tag) => (
                      <button
                        key={tag}
                        type="button"
                        onClick={() => onSearchTag(tag)}
                        className="rounded-md px-2 py-0.5 text-[11px] transition-colors hover:opacity-80"
                        style={{
                          backgroundColor: 'var(--wd-surface-soft)',
                          border: '1px solid var(--wd-border)',
                          color: 'var(--wd-muted)',
                        }}
                      >
                        #{tag}
                      </button>
                    ))}
                  </div>
                )}

                {page.related_to.length > 0 && (
                  <div className="mt-2.5 flex flex-wrap items-center gap-1.5 text-xs">
                    <span className="opacity-55">关联：</span>
                    {page.related_to.map((rel) => (
                      <button
                        key={rel.name}
                        type="button"
                        onClick={() => {
                          if (rel.resolved_path) onNavigatePage(rel.resolved_path)
                          else onMissingWikilink(rel.name)
                        }}
                        className="rounded-md px-2 py-0.5 text-xs font-medium hover:underline"
                        style={{
                          backgroundColor: 'var(--wd-accent-soft)',
                          color: rel.resolved_path ? 'var(--wd-accent)' : 'var(--wd-muted)',
                        }}
                      >
                        [[{rel.name}]]
                      </button>
                    ))}
                  </div>
                )}

                {page.sources.length > 0 && (
                  <div className="mt-2.5 text-xs">
                    <button
                      type="button"
                      onClick={() => setSourcesOpen((v) => !v)}
                      className="opacity-65 hover:opacity-100 underline decoration-dotted"
                    >
                      {sourcesOpen ? '收起' : '查看'}出处索引（{page.sources.length} 条）
                    </button>
                    {sourcesOpen && (
                      <ul className="mt-1.5 space-y-1 pl-4 list-disc opacity-75 break-all">
                        {page.sources.map((src, i) => (
                          <li key={i}>{src}</li>
                        ))}
                      </ul>
                    )}
                  </div>
                )}

                {materials && materials.materials.length > 0 && onOpenFiling && (
                  <div className="mt-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        onClick={() => setMaterialsOpen((v) => !v)}
                        className="flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-semibold transition-colors hover:border-amber-500"
                        style={{
                          backgroundColor: 'var(--wd-accent-soft)',
                          borderColor: 'var(--wd-border)',
                          color: 'var(--wd-accent)',
                        }}
                      >
                        <FolderOpen className="h-3.5 w-3.5" />
                        <span>
                          原始财报与纪要（{materials.matched_codes.join(', ')} · {materials.materials.length} 份）
                        </span>
                      </button>
                      {materials.materials.slice(0, 2).map((mat) => (
                        <button
                          key={mat.rel_path}
                          type="button"
                          onClick={() => onOpenFiling(mat)}
                          className="flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium hover:border-blue-400"
                          style={{
                            backgroundColor: 'var(--wd-surface-soft)',
                            borderColor: 'var(--wd-border)',
                          }}
                        >
                          <FileSpreadsheet className="h-3 w-3 text-amber-600" />
                          <span className="max-w-[180px] truncate">{mat.name}</span>
                        </button>
                      ))}
                    </div>
                    {materialsOpen && (
                      <div
                        className="mt-2 max-h-64 overflow-y-auto rounded-xl border p-2 space-y-1"
                        style={{
                          backgroundColor: 'var(--wd-surface-soft)',
                          borderColor: 'var(--wd-border)',
                        }}
                      >
                        {materials.materials.map((mat) => (
                          <button
                            key={mat.rel_path}
                            type="button"
                            onClick={() => onOpenFiling(mat)}
                            className="flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs hover:bg-black/5"
                          >
                            <span className="truncate font-medium">{mat.name}</span>
                            <span className="shrink-0 rounded px-1.5 py-0.5 text-[10px] font-semibold bg-black/5">
                              {mat.kind === 'pdf'
                                ? mat.has_markdown
                                  ? 'PDF · 已转MD'
                                  : 'PDF 原件'
                                : mat.kind === 'transcript'
                                  ? '电话会'
                                  : '拆解/HTML'}
                            </span>
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                )}

                {page.cross_wiki_links && page.cross_wiki_links.length > 0 && onOpenCrossWikiLink && (
                  <div className="mt-3 flex flex-wrap items-center gap-1.5 text-xs">
                    <span className="inline-flex items-center gap-1 rounded-full bg-amber-500/15 px-2.5 py-0.5 text-[11px] font-semibold text-amber-700 dark:text-amber-300">
                      <span>🔗 参考库对照（{page.cross_wiki_links.length}）</span>
                    </span>
                    {page.cross_wiki_links.slice(0, 3).map((item) => (
                      <button
                        key={`top:${item.wiki_id}:${item.rel_path}`}
                        type="button"
                        onClick={() => onOpenCrossWikiLink(item.wiki_id, item.rel_path)}
                        className="inline-flex max-w-[240px] items-center gap-1 rounded-full border border-amber-500/45 bg-amber-500/5 px-2.5 py-0.5 text-[11px] font-medium text-amber-800 hover:bg-amber-500/15 dark:text-amber-200"
                        title={`${item.wiki_name} · ${CROSS_LINK_KIND_LABELS[item.match_kind]} · ${item.rel_path}`}
                      >
                        <span className="truncate">{item.title}</span>
                      </button>
                    ))}
                    {page.cross_wiki_links.length > 3 && (
                      <button
                        type="button"
                        onClick={() =>
                          document
                            .getElementById('cross-wiki-links')
                            ?.scrollIntoView({ behavior: 'smooth', block: 'start' })
                        }
                        className="text-[11px] font-medium text-amber-700 underline decoration-dotted hover:opacity-80 dark:text-amber-300"
                      >
                        查看全部
                      </button>
                    )}
                  </div>
                )}
              </div>

              {/* Native Activity Dashboard on Wiki Entry Pages */}
              {(page.is_entry_page || isEntryPagePath(page.rel_path)) && onRefreshActivity && (
                <WikiActivityDashboard
                  activity={activity ?? null}
                  loading={activityLoading}
                  onRefresh={onRefreshActivity}
                  onNavigatePage={(relPath) => onNavigatePage(relPath)}
                />
              )}

              {/* Main Rendered Markdown */}
              <div
                ref={articleRef}
                style={
                  {
                    '--wd-font-size': `${prefs.font_size}px`,
                    '--wd-line-height': String(prefs.line_height),
                  } as React.CSSProperties
                }
              >
                <MarkdownArticle
                  markdown={page.processed_markdown}
                  className={prefs.font_family === 'serif' ? 'font-serif' : ''}
                  onNavigateWikilink={(relPath, anchor) => onNavigatePage(relPath, anchor)}
                  onMissingWikilink={onMissingWikilink}
                  onOpenFilingLink={onOpenFilingLink}
                  onOpenCrossWikiLink={onOpenCrossWikiLink}
                />
              </div>

              {/* Footer: Loop Action Strip + Backlinks + Page Q&A Threads */}
              <div
                className="mt-10 border-t pt-6 space-y-6"
                style={{ borderColor: 'var(--wd-border)' }}
              >
                {wikiId && page && (
                  <section
                    className="rounded-xl border p-3 space-y-2"
                    style={{
                      backgroundColor: 'var(--wd-surface-soft)',
                      borderColor: 'var(--wd-border)',
                    }}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                      <span className="font-semibold opacity-75">思考回路</span>
                      <div className="flex flex-wrap items-center gap-1.5">
                        <button
                          type="button"
                          disabled={loopBusy === 'useful'}
                          onClick={async () => {
                            setLoopBusy('useful')
                            try {
                              await api.patchWikiCardState(wikiId, {
                                rel_path: page.rel_path,
                                verdict: 'useful',
                              })
                              onNotify?.('已标为有用，后续优先唤醒')
                            } finally {
                              setLoopBusy('')
                            }
                          }}
                          className="inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] hover:bg-black/5"
                          style={{ borderColor: 'var(--wd-border)' }}
                        >
                          <ThumbsUp className="h-3 w-3" />
                          有用
                        </button>
                        <button
                          type="button"
                          disabled={loopBusy === 'used'}
                          onClick={async () => {
                            setLoopBusy('used')
                            try {
                              await api.patchWikiCardState(wikiId, {
                                rel_path: page.rel_path,
                                increment_manual_use: true,
                              })
                              onNotify?.('已记录一次实战调用（出口密度 +3）')
                            } finally {
                              setLoopBusy('')
                            }
                          }}
                          className="inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] hover:bg-black/5"
                          style={{ borderColor: 'var(--wd-border)' }}
                        >
                          <Check className="h-3 w-3" />
                          用过
                        </button>
                        <button
                          type="button"
                          onClick={async () => {
                            const next = !loopNoteOpen
                            setLoopNoteOpen(next)
                            if (next) {
                              const res = await api.listWikiCardNotes(wikiId, page.rel_path)
                              setLoopNotes(res.notes || [])
                            }
                          }}
                          className="inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] hover:bg-black/5"
                          style={{ borderColor: 'var(--wd-border)' }}
                        >
                          <MessageSquarePlus className="h-3 w-3" />
                          补一句
                        </button>
                        <button
                          type="button"
                          disabled={loopBusy === 'counter'}
                          onClick={async () => {
                            setLoopBusy('counter')
                            try {
                              const res = await api.runCounterArgument({
                                scope_type: 'wiki',
                                wiki_id: wikiId,
                                target_id: page.rel_path,
                              })
                              setLoopCounter(res.note.content)
                              setLoopNotes((prev) => [res.note, ...prev])
                              setLoopNoteOpen(true)
                            } finally {
                              setLoopBusy('')
                            }
                          }}
                          className="inline-flex items-center gap-1 rounded-lg border border-amber-500/40 bg-amber-500/10 px-2 py-1 text-[11px] text-amber-800 hover:bg-amber-500/20 dark:text-amber-300"
                        >
                          {loopBusy === 'counter' ? (
                            <Loader2 className="h-3 w-3 animate-spin" />
                          ) : (
                            <ShieldAlert className="h-3 w-3" />
                          )}
                          找反例
                        </button>
                        <button
                          type="button"
                          onClick={onToggleAi}
                          className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[11px] font-semibold"
                          style={{
                            backgroundColor: 'var(--wd-accent-soft)',
                            color: 'var(--wd-accent)',
                          }}
                        >
                          <Sparkles className="h-3 w-3" />
                          接着聊
                        </button>
                      </div>
                    </div>
                    {loopCounter && (
                      <div className="rounded-lg border border-amber-400/40 bg-amber-50/70 p-2.5 text-xs whitespace-pre-wrap leading-relaxed dark:bg-amber-950/30">
                        {loopCounter}
                      </div>
                    )}
                    {loopNoteOpen && (
                      <div className="space-y-1.5">
                        <div className="flex gap-1.5">
                          <input
                            type="text"
                            value={loopNoteInput}
                            onChange={(e) => setLoopNoteInput(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key === 'Enter' && !e.nativeEvent.isComposing && loopNoteInput.trim()) {
                                const content = loopNoteInput.trim()
                                void api
                                  .addWikiCardNote(wikiId, { rel_path: page.rel_path, note_kind: 'append', content })
                                  .then((res) => {
                                    setLoopNotes((prev) => [res.note, ...prev])
                                    setLoopNoteInput('')
                                    onNotify?.('已保存批注')
                                  })
                              }
                            }}
                            placeholder="补一句此刻的判断或边界修正（存侧车，可送回收件箱）…"
                            className="flex-1 rounded-lg border px-2.5 py-1 text-xs outline-none"
                            style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                          />
                          <button
                            type="button"
                            disabled={!loopNoteInput.trim()}
                            onClick={async () => {
                              const content = loopNoteInput.trim()
                              if (!content) return
                              const res = await api.addWikiCardNote(wikiId, {
                                rel_path: page.rel_path,
                                note_kind: 'append',
                                content,
                              })
                              setLoopNotes((prev) => [res.note, ...prev])
                              setLoopNoteInput('')
                              onNotify?.('已保存批注')
                            }}
                            className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-semibold text-white disabled:opacity-45"
                            style={{ backgroundColor: 'var(--wd-accent)' }}
                          >
                            <Send className="h-3 w-3" />
                            保存
                          </button>
                        </div>
                        {loopNotes.length > 0 && (
                          <div className="space-y-1">
                            {loopNotes.some((n) => n.status === 'open') && (
                              <div className="flex justify-end">
                                <button
                                  type="button"
                                  onClick={async () => {
                                    const res = await api.promoteWikiCardNotes(wikiId, page.rel_path)
                                    setLoopNotes((prev) => prev.map((n) => (n.status === 'open' ? { ...n, status: 'merged' } : n)))
                                    onNotify?.(`已将 ${res.promoted_count} 条批注送回收件箱`)
                                  }}
                                  className="text-[11px] font-semibold underline"
                                  style={{ color: 'var(--wd-accent)' }}
                                >
                                  将未合并批注送回收件箱升格
                                </button>
                              </div>
                            )}
                            {loopNotes.slice(0, 5).map((n) => (
                              <div
                                key={n.id}
                                className="rounded-lg border px-2.5 py-1.5 text-[11px] leading-relaxed"
                                style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                              >
                                <span className="font-semibold opacity-65 mr-1">
                                  {n.note_kind === 'counter' ? '⚡ 反例' : '💬 批注'} · {n.status === 'merged' ? '已送回' : '待合并'}：
                                </span>
                                {n.content}
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    )}
                  </section>
                )}
                <section>
                  <h3 className="mb-3 flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider opacity-65">
                    <Link2 className="h-3.5 w-3.5" />
                    反向链接（{page.backlinks.length}）
                  </h3>
                  {page.backlinks.length === 0 ? (
                    <div className="text-xs opacity-50">暂无其他页面链向此处</div>
                  ) : (
                    <div className="grid gap-2 sm:grid-cols-2">
                      {page.backlinks.map((bl) => (
                        <button
                          key={bl.source_path}
                          type="button"
                          onClick={() => onNavigatePage(bl.source_path)}
                          className="rounded-xl border p-3 text-left transition-colors hover:border-blue-400/50"
                          style={{
                            backgroundColor: 'var(--wd-surface-soft)',
                            borderColor: 'var(--wd-border)',
                          }}
                        >
                          <div className="flex items-center justify-between gap-2 mb-1">
                            <span
                              className="truncate text-xs font-semibold"
                              style={{ color: 'var(--wd-accent)' }}
                            >
                              {bl.source_title}
                            </span>
                            {bl.source_type && (
                              <span className="shrink-0 text-[10px] opacity-55">
                                {bl.source_type}
                              </span>
                            )}
                          </div>
                          <div className="line-clamp-2 text-[11px] opacity-70 leading-relaxed">
                            {bl.snippet}
                          </div>
                        </button>
                      ))}
                    </div>
                  )}
                </section>

                {page.cross_wiki_links && page.cross_wiki_links.length > 0 && onOpenCrossWikiLink && (
                  <section id="cross-wiki-links">
                    <h3 className="mb-3 flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-amber-700 dark:text-amber-300">
                      <span>🔗 跨库关联（{page.cross_wiki_links.length}）</span>
                    </h3>
                    <div className="grid gap-2 sm:grid-cols-2">
                      {page.cross_wiki_links.map((item) => (
                        <button
                          key={`foot:${item.wiki_id}:${item.rel_path}`}
                          type="button"
                          onClick={() => onOpenCrossWikiLink(item.wiki_id, item.rel_path)}
                          className="rounded-xl border border-amber-500/35 bg-amber-500/5 p-3 text-left transition-colors hover:border-amber-500/70"
                        >
                          <div className="mb-1 flex flex-wrap items-center justify-between gap-1.5">
                            <span className="truncate text-xs font-semibold text-amber-800 dark:text-amber-200">
                              {item.title}
                            </span>
                            <span className="flex shrink-0 items-center gap-1 text-[10px]">
                              <span className="rounded bg-amber-500/15 px-1.5 py-0.5 font-medium text-amber-700 dark:text-amber-300">
                                {item.wiki_name}
                              </span>
                              <span className="opacity-60">
                                {CROSS_LINK_KIND_LABELS[item.match_kind]}
                              </span>
                            </span>
                          </div>
                          {item.snippet && (
                            <div className="line-clamp-2 text-[11px] opacity-75 leading-relaxed">
                              {item.snippet}
                            </div>
                          )}
                        </button>
                      ))}
                    </div>
                  </section>
                )}

                {pageThreads.length > 0 && (
                  <section>
                    <h3 className="mb-2.5 flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider opacity-65">
                      <MessageSquare className="h-3.5 w-3.5" />
                      本页伴读记录（{pageThreads.length}）
                    </h3>
                    <div className="space-y-1.5">
                      {pageThreads.map((t) => (
                        <button
                          key={t.id}
                          type="button"
                          onClick={() => onOpenThread(t.id)}
                          className="flex w-full items-center justify-between rounded-xl border px-3 py-2 text-left text-xs hover:border-blue-400/50"
                          style={{
                            backgroundColor: 'var(--wd-surface-soft)',
                            borderColor: 'var(--wd-border)',
                          }}
                        >
                          <span className="truncate font-medium">{t.title}</span>
                          <span className="shrink-0 opacity-50 ml-2">
                            {t.message_count || 0} 条消息
                          </span>
                        </button>
                      ))}
                    </div>
                  </section>
                )}
              </div>
            </article>
          )}
        </div>
      </div>

      {/* Desktop Selection Floating Capsule */}
      {desktopPopup && (
        <div
          ref={desktopPopupRef}
          onPointerDown={() => {
            popupInteractingRef.current = true
          }}
          onMouseDown={(e) => {
            e.preventDefault()
            popupInteractingRef.current = true
          }}
          className="fixed z-40 flex -translate-x-1/2 -translate-y-full select-none items-center gap-1 rounded-full border px-2 py-1 shadow-xl"
          style={{
            left: desktopPopup.x,
            top: desktopPopup.y,
            backgroundColor: 'var(--wd-surface)',
            borderColor: 'var(--wd-border)',
          }}
        >
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation()
              popupInteractingRef.current = false
              const q = desktopPopup.text
              setDesktopPopup(null)
              window.getSelection()?.removeAllRanges()
              onAskSelection(q)
            }}
            className="flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-semibold text-white"
            style={{ backgroundColor: 'var(--wd-accent)' }}
          >
            <Sparkles className="h-3 w-3" />
            问 AI
          </button>
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation()
              popupInteractingRef.current = false
              void handleCopySelection()
            }}
            className="flex items-center gap-1 rounded-full px-2 py-1 text-xs hover:bg-black/5"
            style={{ color: 'var(--wd-ink)' }}
          >
            {copied ? <Check className="h-3 w-3 text-emerald-500" /> : <Copy className="h-3 w-3" />}
            {copied ? '已复制' : '复制'}
          </button>
        </div>
      )}
    </div>
  )
}
