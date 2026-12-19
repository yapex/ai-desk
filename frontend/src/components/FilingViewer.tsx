import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Eye,
  EyeOff,
  FileSpreadsheet,
  Layers,
  Loader2,
  PanelLeft,
  Play,
  RotateCcw,
  Settings2,
  Sparkles,
  Square,
  ZoomIn,
  ZoomOut,
} from 'lucide-react'
import { api } from '../api/client'
import type {
  FilingAnnotation,
  FilingAnnotationCategory,
  FilingMaterialItem,
  FilingMetaResponse,
  FilingPageScanRecord,
  FilingPrefs,
  FilingScanJob,
  FilingScanSummary,
  ReaderPrefs,
} from '../types'
import {
  ImmersiveInlineQAOverlays,
  ImmersiveQATopPill,
  useImmersiveInlineQA,
  type WritebackSeedPayload,
} from './ImmersiveInlineQA'
import { MarkdownArticle } from './MarkdownArticle'
import { FilingAnnotationPopover } from './filing/FilingAnnotationPopover'
import { FilingScanOverviewModal } from './filing/FilingScanOverviewModal'
import { PdfPageCanvas, pdfjsLib } from './filing/PdfPageCanvas'

interface FilingViewerProps {
  wikiId: string
  entityPath: string
  entityTitle: string
  material: FilingMaterialItem
  meta: FilingMetaResponse | null
  loadingMeta: boolean
  prefs: ReaderPrefs
  filingPrefs: FilingPrefs
  activeQaBackendLabel: string
  onBackToEntity: () => void
  onToggleSidebar: () => void
  onJumpToWikiPage: (relPath: string) => void
  onResolveWikilink: (rawTarget: string) => void
  onOpenWriteback: (seed: WritebackSeedPayload) => void
  onOpenFilingSettings: () => void
  onOpenRoutingSettings: () => void
  onRegisterSwipeDocument?: (doc: Document) => () => void
}

export function FilingViewer({
  wikiId,
  entityPath,
  entityTitle,
  material,
  meta,
  loadingMeta,
  prefs,
  filingPrefs,
  activeQaBackendLabel,
  onBackToEntity,
  onToggleSidebar,
  onJumpToWikiPage,
  onResolveWikilink,
  onOpenWriteback,
  onOpenFilingSettings,
  onOpenRoutingSettings,
  onRegisterSwipeDocument,
}: FilingViewerProps) {
  const [pdfDoc, setPdfDoc] = useState<any>(null)
  const [pdfError, setPdfError] = useState<string | null>(null)
  const [pdfLoading, setPdfLoading] = useState(false)

  const [textContent, setTextContent] = useState<string>('')
  const [loadingText, setLoadingText] = useState(false)

  const [scale, setScale] = useState(() =>
    typeof window !== 'undefined' && window.innerWidth < 768 ? 0.85 : 1.15
  )
  const [currentPage, setCurrentPage] = useState(1)
  const [pageInput, setPageInput] = useState('1')
  const [sectionsOpen, setSectionsOpen] = useState(false)
  const [showHighlights, setShowHighlights] = useState(true)

  const [resolvedEntityPath, setResolvedEntityPath] = useState(entityPath)
  const [annotations, setAnnotations] = useState<FilingAnnotation[]>([])
  const [pageScans, setPageScans] = useState<FilingPageScanRecord[]>([])
  const [inflightPages, setInflightPages] = useState<number[]>([])
  const [scanSummary, setScanSummary] = useState<FilingScanSummary | null>(null)
  const [scanJob, setScanJob] = useState<FilingScanJob | null>(null)
  const [activeModelLabel, setActiveModelLabel] = useState('')
  const [activeProtocol, setActiveProtocol] = useState('')

  const [annotatingNow, setAnnotatingNow] = useState(false)
  const [startingFullScan, setStartingFullScan] = useState(false)
  const [annotateErr, setAnnotateErr] = useState<string | null>(null)

  const [overviewOpen, setOverviewOpen] = useState(false)
  const [filterCategory, setFilterCategory] = useState<'all' | FilingAnnotationCategory>('all')
  const [scopeFilter, setScopeFilter] = useState<'all' | 'page'>('all')
  const [activePopover, setActivePopover] = useState<{
    ann: FilingAnnotation
    x: number
    y: number
  } | null>(null)

  const [selectionPopup, setSelectionPopup] = useState<{
    quote: string
    pageNumber: number
    x: number
    y: number
  } | null>(null)
  const [coarseSelection, setCoarseSelection] = useState('')

  const visibleRatiosRef = useRef<Record<number, number>>({})
  const scrollContainerRef = useRef<HTMLDivElement>(null)
  const prepassDebounceRef = useRef<number | null>(null)
  const iframeRef = useRef<HTMLIFrameElement>(null)
  const iframeCleanupRef = useRef<(() => void) | null>(null)

  const pageCount = scanSummary?.total_pages || meta?.page_count || pdfDoc?.numPages || 1

  const scrollToPage = useCallback(
    (pg: number) => {
      const clamped = Math.max(1, Math.min(pageCount, pg))
      setCurrentPage(clamped)
      setPageInput(String(clamped))
      const el = document.getElementById(`pdf-page-${clamped}`)
      el?.scrollIntoView({ behavior: 'smooth', block: 'start' })
    },
    [pageCount]
  )

  const qa = useImmersiveInlineQA({
    scopeType: 'filing',
    scopeId: wikiId,
    filingPath: material.rel_path,
    entityPath: resolvedEntityPath || entityPath,
    currentPage,
    activeBackendLabel: activeQaBackendLabel,
    coarseSelection,
    onClearCoarseSelection: () => setCoarseSelection(''),
    onJumpToPage: scrollToPage,
    onJumpToWikiPage,
    onResolveWikilink,
    onOpenWriteback,
    onOpenModelRouting: onOpenRoutingSettings,
  })

  const refreshAnnotations = useCallback(async () => {
    if (!wikiId || material.kind !== 'pdf') return null
    try {
      const res = await api.getFilingAnnotations(wikiId, material.rel_path, entityPath)
      if (res.resolved_entity_path !== undefined) {
        setResolvedEntityPath(res.resolved_entity_path || entityPath)
      }
      setAnnotations(res.annotations || [])
      setPageScans(res.page_scans || [])
      setInflightPages(res.inflight_pages || [])
      setScanSummary(res.summary || null)
      setScanJob(res.job || null)
      setActiveModelLabel(res.active_model_label || '')
      setActiveProtocol(res.active_protocol || '')
      return res
    } catch {
      return null
    }
  }, [wikiId, material.rel_path, material.kind, entityPath])

  useEffect(() => {
    setPdfDoc(null)
    setPdfError(null)
    setTextContent('')
    setCurrentPage(1)
    setPageInput('1')
    setResolvedEntityPath(entityPath)
    setAnnotations([])
    setPageScans([])
    setInflightPages([])
    setScanSummary(null)
    setScanJob(null)
    setAnnotateErr(null)
    setActivePopover(null)
    setSelectionPopup(null)
    setCoarseSelection('')
    visibleRatiosRef.current = {}
    iframeCleanupRef.current?.()
    iframeCleanupRef.current = null

    if (material.kind === 'pdf') {
      setPdfLoading(true)
      const task = pdfjsLib.getDocument({
        url: api.getFilingFileUrl(material.rel_path),
        cMapUrl: '/pdfjs/cmaps/',
        cMapPacked: true,
        standardFontDataUrl: '/pdfjs/standard_fonts/',
        iccUrl: '/pdfjs/iccs/',
        wasmUrl: '/pdfjs/wasm/',
      })
      let cancelled = false
      task.promise
        .then((doc: any) => {
          if (!cancelled) {
            setPdfDoc(doc)
            setPdfLoading(false)
          }
        })
        .catch((err: unknown) => {
          if (!cancelled) {
            setPdfError(err instanceof Error ? err.message : 'PDF 加载失败')
            setPdfLoading(false)
          }
        })
      return () => {
        cancelled = true
        void task.destroy()
      }
    }

    if (material.kind === 'transcript' || material.ext === '.md' || material.ext === '.txt') {
      setLoadingText(true)
      api
        .getFilingText(material.rel_path)
        .then((res) => setTextContent(res.content || ''))
        .catch((err) => setPdfError(err instanceof Error ? err.message : '文本加载失败'))
        .finally(() => setLoadingText(false))
    }
  }, [material.rel_path, material.kind, material.ext, entityPath])

  useEffect(() => {
    if (material.kind !== 'pdf' || !wikiId) return
    let cancelled = false
    const start = async () => {
      const initial = await refreshAnnotations()
      if (cancelled || !filingPrefs.auto_prepass || filingPrefs.scan_mode === 'manual') return
      try {
        if (filingPrefs.scan_mode === 'full_doc_on_open') {
          const pend = initial?.summary?.pending_pages ?? 1
          if (pend > 0 && !initial?.job?.running) {
            const resp = await api.startFilingFullScan({
              wiki_id: wikiId,
              entity_path: entityPath,
              filing_path: material.rel_path,
              force: false,
              concurrency: filingPrefs.concurrency,
            })
            if (!cancelled) {
              setScanJob(resp.job)
              void refreshAnnotations()
            }
          }
        } else {
          const res = await api.triggerFilingPrepass({
            wiki_id: wikiId,
            entity_path: entityPath,
            filing_path: material.rel_path,
            current_page: 1,
            window_ahead: filingPrefs.lookahead_pages,
            include_core: filingPrefs.include_core_sections,
          })
          if (!cancelled) {
            setInflightPages(res.inflight_pages || [])
          }
        }
      } catch (err) {
        if (!cancelled) {
          setAnnotateErr(err instanceof Error ? err.message : '自动预标启动失败')
        }
      }
    }
    void start()
    return () => {
      cancelled = true
    }
  }, [
    wikiId,
    entityPath,
    material.rel_path,
    material.kind,
    filingPrefs.auto_prepass,
    filingPrefs.scan_mode,
    filingPrefs.lookahead_pages,
    filingPrefs.include_core_sections,
    filingPrefs.concurrency,
    refreshAnnotations,
  ])

  useEffect(() => {
    setPageInput(String(currentPage))
    if (
      material.kind !== 'pdf' ||
      !wikiId ||
      !filingPrefs.auto_prepass ||
      filingPrefs.scan_mode !== 'sliding_window'
    ) {
      return
    }
    if (prepassDebounceRef.current) window.clearTimeout(prepassDebounceRef.current)
    prepassDebounceRef.current = window.setTimeout(() => {
      void api
        .triggerFilingPrepass({
          wiki_id: wikiId,
          entity_path: entityPath,
          filing_path: material.rel_path,
          current_page: currentPage,
          window_ahead: filingPrefs.lookahead_pages,
          include_core: false,
        })
        .then((res) => {
          setInflightPages(res.inflight_pages || [])
        })
        .catch(() => {})
    }, 350)
    return () => {
      if (prepassDebounceRef.current) window.clearTimeout(prepassDebounceRef.current)
    }
  }, [
    currentPage,
    material.kind,
    material.rel_path,
    wikiId,
    entityPath,
    filingPrefs.auto_prepass,
    filingPrefs.scan_mode,
    filingPrefs.lookahead_pages,
  ])

  const isScanning = inflightPages.length > 0 || Boolean(scanJob?.running)
  useEffect(() => {
    if (material.kind !== 'pdf' || !isScanning) return
    const timer = window.setInterval(() => {
      void refreshAnnotations()
    }, 1500)
    return () => window.clearInterval(timer)
  }, [material.kind, isScanning, refreshAnnotations])

  const handleVisibleRatio = useCallback((pg: number, ratio: number) => {
    visibleRatiosRef.current[pg] = ratio
    let bestPg = 1
    let bestRatio = -1
    for (const [k, v] of Object.entries(visibleRatiosRef.current)) {
      if (v > bestRatio) {
        bestRatio = v
        bestPg = Number(k)
      }
    }
    if (bestRatio > 0.05) {
      setCurrentPage(bestPg)
    }
  }, [])

  const handleAnnotateCurrentPage = async () => {
    if (annotatingNow || material.kind !== 'pdf' || !wikiId) return
    setAnnotatingNow(true)
    setAnnotateErr(null)
    try {
      await api.annotateFilingPage({
        wiki_id: wikiId,
        entity_path: entityPath,
        filing_path: material.rel_path,
        page_number: currentPage,
      })
      await refreshAnnotations()
    } catch (err) {
      setAnnotateErr(err instanceof Error ? err.message : '本页 AI 划线失败')
    } finally {
      setAnnotatingNow(false)
    }
  }

  const handleStartFullScan = async (options?: { force?: boolean; retryFailedOnly?: boolean }) => {
    if (startingFullScan || material.kind !== 'pdf' || !wikiId) return
    setStartingFullScan(true)
    setAnnotateErr(null)
    try {
      const resp = await api.startFilingFullScan({
        wiki_id: wikiId,
        entity_path: entityPath,
        filing_path: material.rel_path,
        force: Boolean(options?.force),
        retry_failed_only: Boolean(options?.retryFailedOnly),
        concurrency: filingPrefs.concurrency,
      })
      setScanJob(resp.job)
      await refreshAnnotations()
    } catch (err) {
      setAnnotateErr(err instanceof Error ? err.message : '启动全篇扫描失败')
    } finally {
      setStartingFullScan(false)
    }
  }

  const handleCancelScan = async () => {
    if (material.kind !== 'pdf' || !wikiId) return
    try {
      const resp = await api.cancelFilingScan({
        wiki_id: wikiId,
        entity_path: entityPath,
        filing_path: material.rel_path,
      })
      setScanJob(resp.job)
      await refreshAnnotations()
    } catch (err) {
      setAnnotateErr(err instanceof Error ? err.message : '停止扫描失败')
    }
  }

  const handleDeleteAnnotation = async (annId: string) => {
    try {
      await api.deleteFilingAnnotation(annId)
      setAnnotations((prev) => prev.filter((a) => a.id !== annId))
      setActivePopover((prev) => (prev?.ann.id === annId ? null : prev))
    } catch (err) {
      setAnnotateErr(err instanceof Error ? err.message : '删除划线失败')
    }
  }

  const handlePdfTextSelected = useCallback((quote: string, pg: number, rect: DOMRect | null) => {
    setActivePopover(null)
    const isCoarse =
      typeof window !== 'undefined' &&
      window.matchMedia('(pointer: coarse), (any-pointer: coarse)').matches
    if (isCoarse) {
      setCoarseSelection(quote)
      setSelectionPopup(null)
    } else if (rect && (rect.width > 0 || rect.height > 0)) {
      setSelectionPopup({
        quote,
        pageNumber: pg,
        x: Math.min(window.innerWidth - 110, Math.max(90, rect.left + rect.width / 2)),
        y: Math.max(62, rect.top - 10),
      })
    }
  }, [])

  const openAnnotationPopover = useCallback(
    (ann: FilingAnnotation, rect: DOMRect | null) => {
      setSelectionPopup(null)
      const vw = typeof window !== 'undefined' ? window.innerWidth : 1024
      const vh = typeof window !== 'undefined' ? window.innerHeight : 768
      const cardW = Math.min(360, vw - 24)
      const left = rect
        ? Math.max(12, Math.min(vw - cardW - 12, rect.left + rect.width / 2 - cardW / 2))
        : (vw - cardW) / 2
      const preferBelow = rect ? rect.bottom + 10 : vh / 2
      const top =
        rect && preferBelow + 240 > vh
          ? Math.max(68, rect.top - 220)
          : Math.max(68, preferBelow)
      setActivePopover({ ann, x: left, y: top })
    },
    []
  )

  useEffect(() => {
    return () => {
      iframeCleanupRef.current?.()
      iframeCleanupRef.current = null
    }
  }, [])

  const bindIframeSelection = () => {
    iframeCleanupRef.current?.()
    iframeCleanupRef.current = null
    const doc = iframeRef.current?.contentDocument
    if (!doc) return
    const check = () => {
      const sel = doc.getSelection()
      const text = sel ? sel.toString().trim() : ''
      if (text.length >= 2) {
        setCoarseSelection(text.slice(0, 1200))
      }
    }
    doc.addEventListener('mouseup', check)
    doc.addEventListener('selectionchange', check)
    const detachSwipe = onRegisterSwipeDocument?.(doc)
    iframeCleanupRef.current = () => {
      doc.removeEventListener('mouseup', check)
      doc.removeEventListener('selectionchange', check)
      detachSwipe?.()
    }
  }

  const annotationsByPage = useMemo(() => {
    const map: Record<number, FilingAnnotation[]> = {}
    for (const a of annotations) {
      if (!map[a.page_number]) map[a.page_number] = []
      map[a.page_number].push(a)
    }
    return map
  }, [annotations])

  const scanByPage = useMemo(() => {
    const map: Record<number, FilingPageScanRecord> = {}
    for (const s of pageScans) {
      map[s.page_number] = s
    }
    return map
  }, [pageScans])

  const filteredCards = useMemo(() => {
    return annotations.filter((a) => {
      if (filterCategory !== 'all' && a.category !== filterCategory) return false
      if (scopeFilter === 'page' && a.page_number !== currentPage) return false
      return true
    })
  }, [annotations, filterCategory, scopeFilter, currentPage])

  const donePages = (scanSummary?.ok_pages || 0) + (scanSummary?.empty_pages || 0)
  const errorPages = scanSummary?.error_pages || 0
  const coveragePct = scanSummary?.coverage_pct ?? 0
  const isSlowAgent = activeProtocol === 't3' || activeProtocol === 'gemini_dock'
  const isComplete = pageCount > 0 && donePages >= pageCount && errorPages === 0

  const handleAskFromAnnotation = (ann: FilingAnnotation) => {
    qa.openComposer({
      quote: ann.quote,
      pageNumber: ann.page_number,
      questionSeed: `结合 AI 划线判断（「${ann.reason}」），进一步核实这条披露对投资判断的影响。`,
    })
  }

  return (
    <div
      className="flex h-full min-w-0 flex-1 flex-col"
      onClick={() => {
        if (activePopover) setActivePopover(null)
      }}
    >
      <header
        className="flex flex-wrap items-center justify-between gap-2 border-b px-3 py-2 lg:px-4"
        style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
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
            onClick={onBackToEntity}
            className="flex items-center gap-1 rounded-lg border px-2 py-1 text-xs font-medium hover:bg-black/5"
            style={{ borderColor: 'var(--wd-border)' }}
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            <span>{entityTitle ? `返回 ${entityTitle}` : '返回 Wiki'}</span>
          </button>
          <span
            className="ml-1 max-w-[180px] truncate text-xs font-semibold sm:max-w-[300px]"
            title={material.rel_path}
          >
            {material.name}
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {material.kind === 'pdf' && (
            <>
              <form
                onSubmit={(e) => {
                  e.preventDefault()
                  const num = parseInt(pageInput, 10)
                  if (!Number.isNaN(num)) scrollToPage(num)
                }}
                className="flex items-center gap-1 rounded-lg border px-1.5 py-0.5 text-xs"
                style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
              >
                <input
                  type="text"
                  value={pageInput}
                  onChange={(e) => setPageInput(e.target.value)}
                  className="w-8 bg-transparent text-center font-mono outline-none"
                />
                <span className="opacity-55">/ {pageCount}</span>
              </form>

              <div
                className="hidden sm:flex items-center rounded-lg border"
                style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
              >
                <button
                  type="button"
                  onClick={() => setScale((s) => Math.max(0.6, +(s - 0.15).toFixed(2)))}
                  className="p-1.5 hover:bg-black/5"
                  title="缩小"
                >
                  <ZoomOut className="h-3.5 w-3.5" />
                </button>
                <span className="px-1.5 text-[11px] font-mono tabular-nums">
                  {Math.round(scale * 100)}%
                </span>
                <button
                  type="button"
                  onClick={() => setScale((s) => Math.min(2.2, +(s + 0.15).toFixed(2)))}
                  className="p-1.5 hover:bg-black/5"
                  title="放大"
                >
                  <ZoomIn className="h-3.5 w-3.5" />
                </button>
              </div>

              <div className="relative">
                <button
                  type="button"
                  onClick={() => setSectionsOpen((v) => !v)}
                  className="flex items-center gap-1 rounded-lg border px-2 py-1 text-xs font-medium hover:bg-black/5"
                  style={{ borderColor: 'var(--wd-border)' }}
                >
                  <Layers className="h-3.5 w-3.5" />
                  <span className="hidden md:inline">核心章节</span>
                </button>
                {sectionsOpen && (
                  <div
                    className="absolute right-0 z-30 mt-1.5 max-h-96 w-72 overflow-y-auto rounded-xl border p-2 shadow-xl space-y-2"
                    style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                  >
                    {loadingMeta && (
                      <div className="px-2 py-2 text-xs opacity-60">正在解析目录...</div>
                    )}
                    {meta && meta.core_sections.length > 0 && (
                      <div>
                        <div className="px-2 py-1 text-[11px] font-bold text-amber-700">
                          核心财报章节
                        </div>
                        {meta.core_sections.map((sec) => (
                          <button
                            key={sec.id}
                            type="button"
                            onClick={() => {
                              setSectionsOpen(false)
                              scrollToPage(sec.page)
                            }}
                            className="flex w-full items-center justify-between rounded-lg px-2 py-1.5 text-left text-xs hover:bg-black/5"
                          >
                            <span className="truncate font-medium">{sec.label}</span>
                            <span className="shrink-0 font-mono text-[11px] opacity-60">
                              p.{sec.page}
                            </span>
                          </button>
                        ))}
                      </div>
                    )}
                    {meta && meta.toc.length > 0 && (
                      <div className="border-t pt-1.5" style={{ borderColor: 'var(--wd-border)' }}>
                        <div className="px-2 py-1 text-[11px] font-semibold opacity-55">PDF 目录</div>
                        {meta.toc.slice(0, 60).map((t, idx) => (
                          <button
                            key={idx}
                            type="button"
                            onClick={() => {
                              setSectionsOpen(false)
                              scrollToPage(t.page)
                            }}
                            className="flex w-full items-center justify-between rounded-lg px-2 py-1 text-left text-xs hover:bg-black/5"
                            style={{ paddingLeft: `${8 + (t.level - 1) * 10}px` }}
                          >
                            <span className="truncate">{t.title}</span>
                            <span className="shrink-0 font-mono text-[11px] opacity-55">
                              {t.page}
                            </span>
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>

              <button
                type="button"
                disabled={annotatingNow}
                onClick={() => void handleAnnotateCurrentPage()}
                className="flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-semibold text-white disabled:opacity-50"
                style={{ backgroundColor: '#D97706' }}
                title="强制重新对当前页执行 Wiki 联动划线"
              >
                {annotatingNow ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Sparkles className="h-3.5 w-3.5" />
                )}
                <span>{annotatingNow ? '划线中' : '划本页'}</span>
              </button>

              <button
                type="button"
                onClick={() => setShowHighlights((v) => !v)}
                title={showHighlights ? '隐藏 AI 划线层' : '显示 AI 划线层'}
                className="rounded-lg border p-1.5 hover:bg-black/5"
                style={{ borderColor: 'var(--wd-border)' }}
              >
                {showHighlights ? <Eye className="h-3.5 w-3.5" /> : <EyeOff className="h-3.5 w-3.5" />}
              </button>

              <button
                type="button"
                onClick={() => setOverviewOpen(true)}
                className="flex items-center gap-1 rounded-lg border px-2 py-1 text-xs font-medium hover:bg-black/5"
                style={{ borderColor: 'var(--wd-border)' }}
                title="打开全篇划线总览与页码覆盖热力图"
              >
                <FileSpreadsheet className="h-3.5 w-3.5" />
                <span>总览 ({annotations.length})</span>
              </button>

              <button
                type="button"
                onClick={onOpenFilingSettings}
                title="设置财报划线策略、向后提前页数与专用模型"
                className="rounded-lg border p-1.5 hover:bg-black/5"
                style={{ borderColor: 'var(--wd-border)' }}
              >
                <Settings2 className="h-3.5 w-3.5" />
              </button>
            </>
          )}

          <ImmersiveQATopPill qa={qa} />
        </div>
      </header>

      {material.kind === 'pdf' && (
        <div
          className="flex flex-wrap items-center justify-between gap-2 border-b px-3 py-1.5 text-[11px] lg:px-4"
          style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
        >
          <div className="flex flex-wrap items-center gap-2 min-w-0">
            <button
              type="button"
              onClick={() => setOverviewOpen(true)}
              className="flex items-center gap-2 rounded-full border px-2.5 py-0.5 hover:bg-black/5"
              style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
            >
              {isScanning ? (
                <Loader2 className="h-3 w-3 animate-spin text-amber-600" />
              ) : isComplete ? (
                <CheckCircle2 className="h-3 w-3 text-emerald-600" />
              ) : (
                <Sparkles className="h-3 w-3 text-amber-600" />
              )}
              <span className="font-medium tabular-nums">
                {isScanning
                  ? `划线进行中：已完成 ${donePages}/${pageCount} 页 (${coveragePct}%) · 队列 ${inflightPages.length} 页 · ${annotations.length} 处重点`
                  : `全篇已扫 ${donePages}/${pageCount} 页 (${coveragePct}%) · ${annotations.length} 处重点 · 提前量 +${filingPrefs.lookahead_pages} 页`}
              </span>
            </button>

            <div className="hidden sm:block h-1.5 w-24 overflow-hidden rounded-full bg-black/10">
              <div
                className="h-full rounded-full transition-all"
                style={{
                  width: `${Math.min(100, Math.max(0, coveragePct))}%`,
                  backgroundColor: isComplete ? '#10b981' : '#d97706',
                }}
              />
            </div>

            {errorPages > 0 && (
              <button
                type="button"
                onClick={() => void handleStartFullScan({ retryFailedOnly: true })}
                className="flex items-center gap-1 rounded-full bg-red-500/15 px-2.5 py-0.5 font-semibold text-red-700 hover:bg-red-500/25"
              >
                <AlertTriangle className="h-3 w-3" />
                <span>{errorPages} 页失败 · 点击重试</span>
              </button>
            )}

            {annotateErr && <span className="text-red-600 font-medium">{annotateErr}</span>}
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            {activeModelLabel && (
              <button
                type="button"
                onClick={onOpenFilingSettings}
                className={`hidden md:inline-flex items-center gap-1 rounded-md border px-2 py-0.5 ${
                  isSlowAgent ? 'border-amber-300 bg-amber-50 text-amber-800' : 'opacity-70 hover:opacity-100'
                }`}
                style={isSlowAgent ? undefined : { borderColor: 'var(--wd-border)' }}
                title="点击配置财报划线模型与参数"
              >
                <span>{activeModelLabel}</span>
                {isSlowAgent && <span className="font-semibold">· 建议换极速</span>}
              </button>
            )}

            {isScanning ? (
              <button
                type="button"
                onClick={() => void handleCancelScan()}
                className="flex items-center gap-1 rounded-lg bg-red-500 px-2.5 py-0.5 font-semibold text-white hover:bg-red-600"
              >
                <Square className="h-3 w-3" />
                <span>停止扫描</span>
              </button>
            ) : isComplete ? (
              <button
                type="button"
                disabled={startingFullScan}
                onClick={() => void handleStartFullScan({ force: true })}
                className="flex items-center gap-1 rounded-lg border px-2.5 py-0.5 font-semibold hover:bg-black/5 disabled:opacity-50"
                style={{ borderColor: 'var(--wd-border)' }}
              >
                <RotateCcw className="h-3 w-3" />
                <span>重扫全篇</span>
              </button>
            ) : (
              <button
                type="button"
                disabled={startingFullScan}
                onClick={() => void handleStartFullScan({ force: false })}
                className="flex items-center gap-1 rounded-lg px-2.5 py-0.5 font-semibold text-white disabled:opacity-50"
                style={{ backgroundColor: 'var(--wd-accent)' }}
                title="一键并发扫描并划线整本财报全部页面（测试验收用）"
              >
                <Play className="h-3 w-3" />
                <span>全篇划线（补全全部页）</span>
              </button>
            )}
          </div>
        </div>
      )}

      <div
        ref={scrollContainerRef}
        className="flex-1 overflow-y-auto px-3 py-4 sm:px-6"
        style={{ backgroundColor: 'var(--wd-bg)' }}
      >
        {pdfError && (
          <div className="mx-auto max-w-xl rounded-xl border border-red-300 bg-red-50/80 p-4 text-xs text-red-700">
            {pdfError}
          </div>
        )}

        {material.kind === 'pdf' && (
          <>
            {pdfLoading && (
              <div className="flex items-center justify-center gap-2 py-20 text-xs opacity-60">
                <Loader2 className="h-4 w-4 animate-spin" />
                正在加载原始财报 PDF...
              </div>
            )}
            {pdfDoc &&
              Array.from({ length: pdfDoc.numPages }, (_, i) => i + 1).map((pg) => (
                <PdfPageCanvas
                  key={pg}
                  pdf={pdfDoc}
                  pageNumber={pg}
                  scale={scale}
                  annotations={annotationsByPage[pg] || []}
                  showHighlights={showHighlights}
                  selectedAnnId={activePopover?.ann.id || null}
                  onSelectAnn={openAnnotationPopover}
                  onVisibleRatio={handleVisibleRatio}
                  onTextSelected={handlePdfTextSelected}
                />
              ))}
          </>
        )}

        {(material.kind === 'transcript' || material.ext === '.md' || material.ext === '.txt') && (
          <div
            className="mx-auto max-w-[820px] rounded-2xl border px-5 py-6 shadow-xs sm:px-10 sm:py-9"
            style={{
              backgroundColor: 'var(--wd-surface)',
              borderColor: 'var(--wd-border)',
              ['--wd-font-size' as string]: `${prefs.font_size}px`,
              ['--wd-line-height' as string]: String(prefs.line_height),
            }}
            onMouseUp={() => {
              const sel = window.getSelection()
              if (!sel || sel.isCollapsed || sel.rangeCount === 0) return
              const txt = sel.toString().trim()
              if (txt.length < 2) return
              const rect = sel.getRangeAt(0).getBoundingClientRect()
              handlePdfTextSelected(txt.slice(0, 1200), 1, rect)
            }}
          >
            {loadingText ? (
              <div className="py-12 text-center text-xs opacity-60">正在加载文本...</div>
            ) : (
              <MarkdownArticle
                markdown={textContent}
                className={prefs.font_family === 'serif' ? 'font-serif' : ''}
                onNavigateWikilink={(p) => onJumpToWikiPage(p)}
                onMissingWikilink={() => {}}
              />
            )}
          </div>
        )}

        {material.kind === 'report' && (material.ext === '.html' || material.ext === '.htm') && (
          <iframe
            ref={iframeRef}
            onLoad={bindIframeSelection}
            title={material.name}
            src={api.getFilingFileUrl(material.rel_path)}
            className="h-full w-full rounded-xl border bg-white"
            style={{ borderColor: 'var(--wd-border)' }}
            sandbox="allow-scripts allow-same-origin"
          />
        )}
      </div>

      {selectionPopup && (
        <div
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
            onClick={(e) => {
              e.stopPropagation()
              const { quote, pageNumber } = selectionPopup
              setSelectionPopup(null)
              window.getSelection()?.removeAllRanges()
              qa.openComposer({ quote, pageNumber })
            }}
            className="flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-semibold text-white"
            style={{ backgroundColor: 'var(--wd-accent)' }}
          >
            <Sparkles className="h-3 w-3" />
            结合 Wiki 问 AI
          </button>
        </div>
      )}

      {activePopover && (
        <FilingAnnotationPopover
          ann={activePopover.ann}
          x={activePopover.x}
          y={activePopover.y}
          onClose={() => setActivePopover(null)}
          onDelete={(id) => void handleDeleteAnnotation(id)}
          onJumpToWikiPage={onJumpToWikiPage}
          onAskFromAnnotation={handleAskFromAnnotation}
        />
      )}

      {overviewOpen && material.kind === 'pdf' && (
        <FilingScanOverviewModal
          materialName={material.name}
          pageCount={pageCount}
          currentPage={currentPage}
          donePages={donePages}
          errorPages={errorPages}
          coveragePct={coveragePct}
          isScanning={isScanning}
          scanSummary={scanSummary}
          activeModelLabel={activeModelLabel}
          inflightPages={inflightPages}
          scanByPage={scanByPage}
          annotationsCount={annotations.length}
          filteredCards={filteredCards}
          filterCategory={filterCategory}
          scopeFilter={scopeFilter}
          onClose={() => setOverviewOpen(false)}
          onChangeFilterCategory={setFilterCategory}
          onChangeScopeFilter={setScopeFilter}
          onStartFullScan={(opts) => void handleStartFullScan(opts)}
          onCancelScan={() => void handleCancelScan()}
          onOpenFilingSettings={onOpenFilingSettings}
          onScrollToPage={scrollToPage}
          onDeleteAnnotation={(id) => void handleDeleteAnnotation(id)}
          onJumpToWikiPage={onJumpToWikiPage}
          onAskFromAnnotation={handleAskFromAnnotation}
        />
      )}

      <ImmersiveInlineQAOverlays qa={qa} />
    </div>
  )
}
