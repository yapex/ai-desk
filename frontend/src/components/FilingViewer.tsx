import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import * as pdfjsLib from 'pdfjs-dist'
import {
  AlertTriangle,
  ArrowLeft,
  BookOpen,
  CheckCircle2,
  Eye,
  EyeOff,
  FileSpreadsheet,
  Layers,
  Loader2,
  MessageSquarePlus,
  PanelLeft,
  Play,
  RotateCcw,
  Settings2,
  Sparkles,
  Square,
  Trash2,
  X,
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

pdfjsLib.GlobalWorkerOptions.workerSrc = new URL(
  'pdfjs-dist/build/pdf.worker.min.mjs',
  import.meta.url
).toString()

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
}

const CAT_META: Record<
  FilingAnnotationCategory,
  { label: string; bg: string; border: string; badgeBg: string; badgeText: string }
> = {
  corroborate: {
    label: '印证',
    bg: 'rgba(16, 185, 129, 0.24)',
    border: 'rgba(16, 185, 129, 0.85)',
    badgeBg: 'rgba(16, 185, 129, 0.16)',
    badgeText: '#047857',
  },
  falsify: {
    label: '证伪',
    bg: 'rgba(244, 63, 94, 0.24)',
    border: 'rgba(244, 63, 94, 0.85)',
    badgeBg: 'rgba(244, 63, 94, 0.16)',
    badgeText: '#be123c',
  },
  drift: {
    label: '口径漂移',
    bg: 'rgba(245, 158, 11, 0.26)',
    border: 'rgba(245, 158, 11, 0.85)',
    badgeBg: 'rgba(245, 158, 11, 0.18)',
    badgeText: '#b45309',
  },
  risk: {
    label: '风险提示',
    bg: 'rgba(139, 92, 246, 0.24)',
    border: 'rgba(139, 92, 246, 0.85)',
    badgeBg: 'rgba(139, 92, 246, 0.16)',
    badgeText: '#6d28d9',
  },
}

const SOURCE_LABELS: Record<string, string> = {
  pre_pass: '滑窗预标',
  on_demand: '按需划重点',
  full_scan: '全篇扫描',
}

interface PdfPageCanvasProps {
  pdf: any
  pageNumber: number
  scale: number
  annotations: FilingAnnotation[]
  showHighlights: boolean
  selectedAnnId: string | null
  onSelectAnn: (ann: FilingAnnotation, anchorRect: DOMRect | null) => void
  onVisibleRatio: (pageNumber: number, ratio: number) => void
  onTextSelected: (quote: string, pageNumber: number, rect: DOMRect | null) => void
}

function PdfPageCanvas({
  pdf,
  pageNumber,
  scale,
  annotations,
  showHighlights,
  selectedAnnId,
  onSelectAnn,
  onVisibleRatio,
  onTextSelected,
}: PdfPageCanvasProps) {
  const wrapperRef = useRef<HTMLDivElement>(null)
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const textLayerRef = useRef<HTMLDivElement>(null)
  const [inView, setInView] = useState(pageNumber <= 3)
  const [dims, setDims] = useState<{ w: number; h: number }>({
    w: Math.round(595 * scale),
    h: Math.round(842 * scale),
  })

  useEffect(() => {
    const el = wrapperRef.current
    if (!el) return
    const io = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            setInView(true)
            onVisibleRatio(pageNumber, entry.intersectionRatio)
          } else {
            onVisibleRatio(pageNumber, 0)
          }
        }
      },
      { rootMargin: '650px 0px', threshold: [0, 0.15, 0.45, 0.75] }
    )
    io.observe(el)
    return () => io.disconnect()
  }, [pageNumber, onVisibleRatio])

  useEffect(() => {
    if (!inView || !pdf) return
    let cancelled = false
    let renderTask: any = null
    let textLayerInstance: any = null

    const run = async () => {
      try {
        const page = await pdf.getPage(pageNumber)
        if (cancelled) return
        const viewport = page.getViewport({ scale })
        setDims({ w: viewport.width, h: viewport.height })

        const canvas = canvasRef.current
        if (!canvas) return
        const dpr = Math.min(window.devicePixelRatio || 1, 2.2)
        canvas.width = Math.floor(viewport.width * dpr)
        canvas.height = Math.floor(viewport.height * dpr)
        canvas.style.width = `${viewport.width}px`
        canvas.style.height = `${viewport.height}px`

        const ctx = canvas.getContext('2d')
        if (!ctx) return
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
        renderTask = page.render({ canvasContext: ctx, viewport })
        await renderTask.promise
        if (cancelled) return

        const textDiv = textLayerRef.current
        if (textDiv) {
          textDiv.innerHTML = ''
          textDiv.style.width = `${viewport.width}px`
          textDiv.style.height = `${viewport.height}px`
          textDiv.style.setProperty('--scale-factor', String(scale))
          const textContent = await page.getTextContent()
          if (cancelled) return
          const TextLayerCtor = (pdfjsLib as any).TextLayer
          if (TextLayerCtor) {
            textLayerInstance = new TextLayerCtor({
              textContentSource: textContent,
              container: textDiv,
              viewport,
            })
            await textLayerInstance.render()
          }
        }
      } catch {
        // ignore cancelled render
      }
    }

    void run()
    return () => {
      cancelled = true
      try {
        renderTask?.cancel?.()
      } catch {
        // ignore
      }
      try {
        textLayerInstance?.cancel?.()
      } catch {
        // ignore
      }
    }
  }, [inView, pdf, pageNumber, scale])

  const handleMouseUp = () => {
    const sel = window.getSelection()
    if (!sel || sel.isCollapsed || sel.rangeCount === 0) return
    const wrapper = wrapperRef.current
    if (!wrapper) return
    const range = sel.getRangeAt(0)
    if (!wrapper.contains(range.commonAncestorContainer)) return
    const text = sel.toString().trim()
    if (text.length < 2) return
    onTextSelected(text.slice(0, 1200), pageNumber, range.getBoundingClientRect())
  }

  const unmatchedAnns = showHighlights
    ? annotations.filter((a) => !(a.locator?.rects && a.locator.rects.length > 0))
    : []

  return (
    <div
      id={`pdf-page-${pageNumber}`}
      ref={wrapperRef}
      onMouseUp={handleMouseUp}
      className="relative mx-auto mb-5 overflow-hidden rounded-lg border bg-white shadow-sm"
      style={{
        width: dims.w,
        height: dims.h,
        borderColor: 'var(--wd-border)',
      }}
    >
      <canvas ref={canvasRef} className="block" />
      {/* AI Highlights Overlay */}
      {showHighlights &&
        annotations.map((ann) => {
          const styleMeta = CAT_META[ann.category] || CAT_META.corroborate
          const rects = ann.locator?.rects || []
          const isSel = selectedAnnId === ann.id
          return rects.map((r, idx) => (
            <button
              key={`${ann.id}-${idx}`}
              type="button"
              onClick={(e) => {
                e.stopPropagation()
                onSelectAnn(ann, e.currentTarget.getBoundingClientRect())
              }}
              title={`${styleMeta.label}：${ann.reason}`}
              className="absolute z-[3] cursor-pointer rounded-[2px] transition-all"
              style={{
                left: `${r.x * 100}%`,
                top: `${r.y * 100}%`,
                width: `${r.w * 100}%`,
                height: `${r.h * 100}%`,
                backgroundColor: styleMeta.bg,
                outline: isSel ? `2px solid ${styleMeta.border}` : `1px solid ${styleMeta.border}`,
              }}
            />
          ))
        })}
      {/* PDF.js Selectable TextLayer */}
      <div ref={textLayerRef} className="pdf-text-layer" />
      {unmatchedAnns.length > 0 && (
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation()
            onSelectAnn(unmatchedAnns[0], e.currentTarget.getBoundingClientRect())
          }}
          className="absolute left-2 bottom-1.5 z-[4] flex items-center gap-1 rounded-full bg-amber-600/90 px-2 py-0.5 text-[10px] font-semibold text-white shadow"
        >
          <Sparkles className="h-2.5 w-2.5" />
          本页 {unmatchedAnns.length} 处整页批注
        </button>
      )}
      <div className="pointer-events-none absolute right-2 bottom-1.5 z-[4] rounded bg-black/45 px-1.5 py-0.5 text-[10px] font-mono text-white">
        {pageNumber}
      </div>
    </div>
  )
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

  // Load PDF or text file when material changes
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

  // Initial pre-pass or auto full scan when PDF opens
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

  // Mode A: Sliding-window lookahead (default +5 pages) when turning pages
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

  // Poll annotations & job progress while background scan is running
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

  // Mode B: On-demand annotation of current page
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
    } catch {
      // ignore
    }
  }

  const handleDeleteAnnotation = async (annId: string) => {
    try {
      await api.deleteFilingAnnotation(annId)
      setAnnotations((prev) => prev.filter((a) => a.id !== annId))
      setActivePopover((prev) => (prev?.ann.id === annId ? null : prev))
    } catch {
      // ignore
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

  const bindIframeSelection = () => {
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

  return (
    <div
      className="flex h-full min-w-0 flex-1 flex-col"
      onClick={() => {
        if (activePopover) setActivePopover(null)
      }}
    >
      {/* Top Toolbar */}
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
              {/* Page Jumper */}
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

              {/* Zoom */}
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

              {/* Core Sections / TOC Menu */}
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

              {/* Mode B: On-demand current page */}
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

              {/* Toggle highlight visibility */}
              <button
                type="button"
                onClick={() => setShowHighlights((v) => !v)}
                title={showHighlights ? '隐藏 AI 划线层' : '显示 AI 划线层'}
                className="rounded-lg border p-1.5 hover:bg-black/5"
                style={{ borderColor: 'var(--wd-border)' }}
              >
                {showHighlights ? <Eye className="h-3.5 w-3.5" /> : <EyeOff className="h-3.5 w-3.5" />}
              </button>

              {/* Coverage & Overview Modal Trigger */}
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

              {/* Settings shortcut */}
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

          {/* ask-ai-inline Style Top-Right Q&A Pill */}
          <ImmersiveQATopPill qa={qa} />
        </div>
      </header>

      {/* Compact Single-Line Coverage & Pre-Pass Control Bar (PDF only) */}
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

      {/* 100% Full-Width Immersive Document Viewport (Zero Right Sidebar!) */}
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

      {/* Desktop Selection Capsule -> Opens ask-ai-inline Ask Modal */}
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

      {/* Anchored Floating Highlight Popover Card (No Permanent Right Sidebar!) */}
      {activePopover && (
        <div
          onClick={(e) => e.stopPropagation()}
          className="fixed z-40 w-[min(360px,calc(100vw-24px))] rounded-2xl border p-3.5 shadow-2xl space-y-2.5"
          style={{
            ...(typeof window !== 'undefined' && window.innerWidth < 640
              ? { left: 12, bottom: 72 }
              : { left: activePopover.x, top: activePopover.y }),
            backgroundColor: 'var(--wd-surface)',
            borderColor: 'var(--wd-border)',
          }}
        >
          {(() => {
            const ann = activePopover.ann
            const metaStyle = CAT_META[ann.category] || CAT_META.corroborate
            return (
              <>
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5">
                    <span
                      className="rounded-full px-2 py-0.5 text-[10px] font-bold"
                      style={{ backgroundColor: metaStyle.badgeBg, color: metaStyle.badgeText }}
                    >
                      {metaStyle.label}
                    </span>
                    <span className="font-mono text-[11px] font-semibold opacity-70">
                      p.{ann.page_number}
                    </span>
                    <span className="text-[10px] opacity-50">
                      {SOURCE_LABELS[ann.source_mode] || ann.source_mode}
                    </span>
                  </div>
                  <div className="flex items-center gap-1">
                    <button
                      type="button"
                      onClick={() => void handleDeleteAnnotation(ann.id)}
                      title="删除这条 AI 划线"
                      className="rounded p-1 opacity-55 hover:bg-red-500/10 hover:text-red-600 hover:opacity-100"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => setActivePopover(null)}
                      className="rounded p-1 opacity-60 hover:bg-black/5"
                    >
                      <X className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>

                <div
                  className="rounded-lg border-l-2 px-2.5 py-1.5 text-[11px] italic opacity-90 max-h-24 overflow-y-auto"
                  style={{
                    backgroundColor: 'var(--wd-surface-soft)',
                    borderColor: metaStyle.border,
                  }}
                >
                  “{ann.quote}”
                </div>

                <div className="text-xs leading-relaxed">{ann.reason}</div>

                {ann.echoes_wiki_paths.length > 0 && (
                  <div className="flex flex-wrap gap-1">
                    {ann.echoes_wiki_paths.map((wp) => (
                      <button
                        key={wp}
                        type="button"
                        onClick={() => {
                          setActivePopover(null)
                          onJumpToWikiPage(wp)
                        }}
                        className="flex items-center gap-1 rounded-md border px-2 py-0.5 text-[10px] font-semibold hover:underline"
                        style={{
                          backgroundColor: 'var(--wd-surface-soft)',
                          borderColor: 'var(--wd-border)',
                          color: 'var(--wd-accent)',
                        }}
                      >
                        <BookOpen className="h-2.5 w-2.5" />
                        回跳 [[{wp.replace(/\.md$/, '').split('/').pop()}]]
                      </button>
                    ))}
                  </div>
                )}

                <div
                  className="flex items-center justify-end gap-2 border-t pt-2"
                  style={{ borderColor: 'var(--wd-border)' }}
                >
                  <button
                    type="button"
                    onClick={() => {
                      setActivePopover(null)
                      qa.openComposer({
                        quote: ann.quote,
                        pageNumber: ann.page_number,
                        questionSeed: `结合 AI 划线判断（「${ann.reason}」），进一步核实这条披露对投资判断的影响。`,
                      })
                    }}
                    className="flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-semibold text-white"
                    style={{ backgroundColor: 'var(--wd-accent)' }}
                  >
                    <MessageSquarePlus className="h-3.5 w-3.5" />
                    沉浸追问此重点
                  </button>
                </div>
              </>
            )
          })()}
        </div>
      )}

      {/* On-Demand Full-Document Coverage Heatmap & Highlights Overview Modal */}
      {overviewOpen && material.kind === 'pdf' && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-3 sm:p-5 backdrop-blur-xs"
          onClick={() => setOverviewOpen(false)}
        >
          <div
            className="flex max-h-[90vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl border shadow-2xl"
            style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
            onClick={(e) => e.stopPropagation()}
          >
            {/* Modal Header */}
            <div
              className="flex flex-wrap items-center justify-between gap-2 border-b px-4 py-3"
              style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
            >
              <div>
                <div className="text-sm font-bold">
                  全篇划线覆盖验收 & 重点总览 · {material.name}
                </div>
                <div className="mt-0.5 text-[11px] opacity-65">
                  已扫 {donePages}/{pageCount} 页 ({coveragePct}%) · 命中重点 {scanSummary?.ok_pages || 0} 页 · 空白跳过{' '}
                  {scanSummary?.empty_pages || 0} 页 · 失败 {errorPages} 页 · 待扫{' '}
                  {scanSummary?.pending_pages ?? Math.max(0, pageCount - donePages)} 页
                  {activeModelLabel ? ` · 模型：${activeModelLabel}` : ''}
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                {isScanning ? (
                  <button
                    type="button"
                    onClick={() => void handleCancelScan()}
                    className="flex items-center gap-1 rounded-lg bg-red-500 px-3 py-1 text-xs font-semibold text-white"
                  >
                    <Square className="h-3.5 w-3.5" />
                    停止扫描
                  </button>
                ) : (
                  <>
                    <button
                      type="button"
                      onClick={() => void handleStartFullScan({ force: false })}
                      className="flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-semibold text-white"
                      style={{ backgroundColor: 'var(--wd-accent)' }}
                    >
                      <Play className="h-3.5 w-3.5" />
                      补全未扫页
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleStartFullScan({ force: true })}
                      className="flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium hover:bg-black/5"
                      style={{ borderColor: 'var(--wd-border)' }}
                    >
                      <RotateCcw className="h-3.5 w-3.5" />
                      重扫全篇
                    </button>
                    {errorPages > 0 && (
                      <button
                        type="button"
                        onClick={() => void handleStartFullScan({ retryFailedOnly: true })}
                        className="flex items-center gap-1 rounded-lg bg-red-500 px-2.5 py-1 text-xs font-semibold text-white"
                      >
                        重试失败 ({errorPages})
                      </button>
                    )}
                  </>
                )}
                <button
                  type="button"
                  onClick={() => {
                    setOverviewOpen(false)
                    onOpenFilingSettings()
                  }}
                  className="rounded-lg border p-1.5 hover:bg-black/5"
                  style={{ borderColor: 'var(--wd-border)' }}
                  title="划线配置"
                >
                  <Settings2 className="h-3.5 w-3.5" />
                </button>
                <button
                  type="button"
                  onClick={() => setOverviewOpen(false)}
                  className="rounded-lg p-1.5 opacity-60 hover:bg-black/5"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
            </div>

            <div className="flex-1 overflow-y-auto p-4 space-y-4" style={{ backgroundColor: 'var(--wd-bg)' }}>
              {/* Visual Page Coverage Heatmap */}
              <div
                className="rounded-xl border p-3 space-y-2"
                style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
              >
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                  <span className="font-bold">逐页覆盖热力图（点击页码直跳）</span>
                  <div className="flex flex-wrap items-center gap-3 text-[11px] opacity-75">
                    <span className="flex items-center gap-1">
                      <span className="inline-block h-2.5 w-2.5 rounded-xs bg-emerald-500" />
                      有重点 ({scanSummary?.ok_pages || 0})
                    </span>
                    <span className="flex items-center gap-1">
                      <span className="inline-block h-2.5 w-2.5 rounded-xs bg-slate-300 dark:bg-slate-600" />
                      已扫无重点 ({scanSummary?.empty_pages || 0})
                    </span>
                    <span className="flex items-center gap-1">
                      <span className="inline-block h-2.5 w-2.5 rounded-xs bg-amber-400" />
                      进行中 ({inflightPages.length})
                    </span>
                    <span className="flex items-center gap-1">
                      <span className="inline-block h-2.5 w-2.5 rounded-xs bg-red-500" />
                      失败 ({errorPages})
                    </span>
                  </div>
                </div>

                <div className="flex flex-wrap gap-1">
                  {Array.from({ length: pageCount }, (_, i) => i + 1).map((pg) => {
                    const rec = scanByPage[pg]
                    const isRun = inflightPages.includes(pg)
                    let bg = 'rgba(128,128,128,0.1)'
                    let text = 'var(--wd-muted)'
                    let title = `第 ${pg} 页 · 未扫描`
                    if (isRun) {
                      bg = 'rgba(245, 158, 11, 0.35)'
                      text = '#b45309'
                      title = `第 ${pg} 页 · 正在划线...`
                    } else if (rec?.status === 'ok') {
                      bg = 'rgba(16, 185, 129, 0.28)'
                      text = '#047857'
                      title = `第 ${pg} 页 · 命中 ${rec.annotation_count} 处重点`
                    } else if (rec?.status === 'empty') {
                      bg = 'rgba(148, 163, 184, 0.28)'
                      text = 'var(--wd-muted)'
                      title = `第 ${pg} 页 · 已扫无重点 / 封面目录`
                    } else if (rec?.status === 'error') {
                      bg = 'rgba(244, 63, 94, 0.3)'
                      text = '#be123c'
                      title = `第 ${pg} 页 · 失败：${rec.error_msg || '未知错误'}`
                    }
                    const isCur = pg === currentPage
                    return (
                      <button
                        key={pg}
                        type="button"
                        title={title}
                        onClick={() => {
                          setOverviewOpen(false)
                          scrollToPage(pg)
                        }}
                        className="h-6 min-w-[26px] rounded px-1 font-mono text-[10px] font-semibold transition-transform hover:scale-105"
                        style={{
                          backgroundColor: bg,
                          color: text,
                          outline: isCur ? '2px solid var(--wd-accent)' : undefined,
                        }}
                      >
                        {pg}
                      </button>
                    )
                  })}
                </div>
              </div>

              {/* Filter & Annotations List */}
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap gap-1">
                  {(['all', 'corroborate', 'falsify', 'drift', 'risk'] as const).map((cat) => (
                    <button
                      key={cat}
                      type="button"
                      onClick={() => setFilterCategory(cat)}
                      className="rounded-lg border px-2.5 py-1 text-xs font-medium"
                      style={
                        filterCategory === cat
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
                      {cat === 'all' ? '全部' : CAT_META[cat].label}
                    </button>
                  ))}
                </div>
                <div className="flex items-center gap-2 text-xs">
                  <button
                    type="button"
                    onClick={() => setScopeFilter('all')}
                    className={`rounded px-2 py-0.5 ${scopeFilter === 'all' ? 'font-bold underline' : 'opacity-60'}`}
                  >
                    全文档 ({annotations.length})
                  </button>
                  <button
                    type="button"
                    onClick={() => setScopeFilter('page')}
                    className={`rounded px-2 py-0.5 ${scopeFilter === 'page' ? 'font-bold underline' : 'opacity-60'}`}
                  >
                    仅当前第 {currentPage} 页
                  </button>
                </div>
              </div>

              {filteredCards.length === 0 ? (
                <div
                  className="rounded-xl border border-dashed py-10 text-center text-xs opacity-60"
                  style={{ borderColor: 'var(--wd-border)' }}
                >
                  当前筛选条件下暂无 AI 划线卡片。可点击上方「补全未扫页」对全文档进行一次性完整验收划线。
                </div>
              ) : (
                <div className="grid gap-2.5 sm:grid-cols-2">
                  {filteredCards.map((ann) => {
                    const metaStyle = CAT_META[ann.category] || CAT_META.corroborate
                    return (
                      <div
                        key={ann.id}
                        className="flex flex-col justify-between rounded-xl border p-3 space-y-2"
                        style={{
                          backgroundColor: 'var(--wd-surface)',
                          borderColor: 'var(--wd-border)',
                        }}
                      >
                        <div className="space-y-2">
                          <div className="flex items-center justify-between gap-2">
                            <div className="flex items-center gap-1.5">
                              <span
                                className="rounded-full px-2 py-0.5 text-[10px] font-bold"
                                style={{
                                  backgroundColor: metaStyle.badgeBg,
                                  color: metaStyle.badgeText,
                                }}
                              >
                                {metaStyle.label}
                              </span>
                              <button
                                type="button"
                                onClick={() => {
                                  setOverviewOpen(false)
                                  scrollToPage(ann.page_number)
                                }}
                                className="font-mono text-[11px] font-semibold hover:underline"
                                style={{ color: 'var(--wd-accent)' }}
                              >
                                跳至 p.{ann.page_number} ↗
                              </button>
                              <span className="text-[10px] opacity-45">
                                {SOURCE_LABELS[ann.source_mode] || ann.source_mode}
                              </span>
                            </div>
                            <button
                              type="button"
                              onClick={() => void handleDeleteAnnotation(ann.id)}
                              className="rounded p-1 opacity-45 hover:bg-red-500/10 hover:text-red-600 hover:opacity-100"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          </div>

                          <div
                            className="rounded-lg border-l-2 px-2.5 py-1.5 text-[11px] italic opacity-85 line-clamp-3"
                            style={{
                              backgroundColor: 'var(--wd-surface-soft)',
                              borderColor: metaStyle.border,
                            }}
                          >
                            “{ann.quote}”
                          </div>

                          <div className="text-xs leading-relaxed">{ann.reason}</div>
                        </div>

                        <div className="space-y-2 pt-1">
                          {ann.echoes_wiki_paths.length > 0 && (
                            <div className="flex flex-wrap gap-1">
                              {ann.echoes_wiki_paths.map((wp) => (
                                <button
                                  key={wp}
                                  type="button"
                                  onClick={() => {
                                    setOverviewOpen(false)
                                    onJumpToWikiPage(wp)
                                  }}
                                  className="flex items-center gap-1 rounded-md border px-2 py-0.5 text-[10px] font-semibold hover:underline"
                                  style={{
                                    backgroundColor: 'var(--wd-surface-soft)',
                                    borderColor: 'var(--wd-border)',
                                    color: 'var(--wd-accent)',
                                  }}
                                >
                                  <BookOpen className="h-2.5 w-2.5" />
                                  [[{wp.replace(/\.md$/, '').split('/').pop()}]]
                                </button>
                              ))}
                            </div>
                          )}
                          <div
                            className="flex justify-end border-t pt-1.5"
                            style={{ borderColor: 'var(--wd-border)' }}
                          >
                            <button
                              type="button"
                              onClick={() => {
                                setOverviewOpen(false)
                                qa.openComposer({
                                  quote: ann.quote,
                                  pageNumber: ann.page_number,
                                  questionSeed: `结合 AI 划线（「${ann.reason}」），分析第 ${ann.page_number} 页这条披露的含义。`,
                                })
                              }}
                              className="flex items-center gap-1 text-[11px] font-semibold hover:underline"
                              style={{ color: 'var(--wd-accent)' }}
                            >
                              <MessageSquarePlus className="h-3 w-3" />
                              沉浸追问并沉淀 Wiki
                            </button>
                          </div>
                        </div>
                      </div>
                    )
                  })}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* ask-ai-inline Immersive Floating Orb, Dropdown, Ask Modal, Reader Modal & Toast */}
      <ImmersiveInlineQAOverlays qa={qa} />
    </div>
  )
}
