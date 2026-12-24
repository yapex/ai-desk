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
  Maximize2,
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
  DeferredFilingSection,
  FilingAnnotation,
  FilingAnnotationCategory,
  FilingMaterialItem,
  FilingMetaResponse,
  FilingPageScanRecord,
  FilingPrefs,
  FilingQueueProgress,
  FilingScanJob,
  FilingScanSummary,
  ReaderPrefs,
} from '../types'
import { MarkdownArticle } from './MarkdownArticle'
import { computePdfFitWidthScale } from '../utils/pdfScale'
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
  aiOpen: boolean
  bgTaskStatus?: 'idle' | 'running' | 'done'
  onBackToEntity: () => void
  onToggleSidebar: () => void
  onToggleAi: () => void
  onJumpToWikiPage: (relPath: string) => void
  onAskSelection: (quote: string, pageNumber: number) => void
  onAskAnnotation: (ann: FilingAnnotation) => void
  onPageChange?: (pageNumber: number) => void
  onSelectionChangeCoarse?: (quote: string, pageNumber: number) => void
  onOpenFilingSettings: () => void
  onMarkdownReady?: (relPath: string) => void
  onRegisterSwipeDocument?: (doc: Document) => () => void
}

const DEFERRED_SECTION_LINE_RE =
  /^<!--\s*section-deferred:\s*id="([^"]+)"\s+pages="([^"]+)"\s+title="([^"]*)"\s+tier="([ABC])"\s*-->\s*$/gm

type MarkdownSegment =
  | { kind: 'md'; content: string }
  | { kind: 'deferred'; section: DeferredFilingSection }

function splitDeferredSegments(mdText: string): MarkdownSegment[] {
  if (!mdText || !mdText.includes('section-deferred:')) {
    return [{ kind: 'md', content: mdText }]
  }
  const out: MarkdownSegment[] = []
  let cursor = 0
  DEFERRED_SECTION_LINE_RE.lastIndex = 0
  let match: RegExpExecArray | null
  while ((match = DEFERRED_SECTION_LINE_RE.exec(mdText)) !== null) {
    const before = mdText.slice(cursor, match.index).trim()
    if (before) out.push({ kind: 'md', content: before })
    out.push({
      kind: 'deferred',
      section: {
        id: match[1],
        pages: match[2],
        title: match[3],
        tier: match[4],
      },
    })
    cursor = match.index + match[0].length
  }
  const tail = mdText.slice(cursor).trim()
  if (tail) out.push({ kind: 'md', content: tail })
  return out.length > 0 ? out : [{ kind: 'md', content: mdText }]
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
  aiOpen,
  bgTaskStatus = 'idle',
  onBackToEntity,
  onToggleSidebar,
  onToggleAi,
  onJumpToWikiPage,
  onAskSelection,
  onAskAnnotation,
  onPageChange,
  onSelectionChangeCoarse,
  onOpenFilingSettings,
  onMarkdownReady,
  onRegisterSwipeDocument,
}: FilingViewerProps) {
  const [pdfDoc, setPdfDoc] = useState<any>(null)
  const [pdfError, setPdfError] = useState<string | null>(null)
  const [pdfLoading, setPdfLoading] = useState(false)

  const [viewMode, setViewMode] = useState<'markdown' | 'pdf'>('markdown')
  const [mdMeta, setMdMeta] = useState<{
    source: string
    effective_tier?: string | null
    cached?: boolean
    page_count: number
    deferred_count?: number
  } | null>(null)
  const [convertingSectionId, setConvertingSectionId] = useState<string | null>(null)
  const [queueProgress, setQueueProgress] = useState<FilingQueueProgress | null>(null)

  const [textContent, setTextContent] = useState<string>('')
  const [loadingText, setLoadingText] = useState(false)

  const [zoomMode, setZoomMode] = useState<'fit-width' | 'manual'>('fit-width')
  const [basePageSize, setBasePageSize] = useState<{ width: number; height: number }>({
    width: 595,
    height: 842,
  })
  const [scale, setScale] = useState(() =>
    typeof window !== 'undefined' && window.innerWidth < 768 ? 0.65 : 1.25
  )
  const [currentPage, setCurrentPage] = useState(1)
  const [pageInput, setPageInput] = useState('1')
  const [sectionsOpen, setSectionsOpen] = useState(false)
  const [showHighlights, setShowHighlights] = useState(true)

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

  const visibleRatiosRef = useRef<Record<number, number>>({})
  const scrollContainerRef = useRef<HTMLDivElement>(null)
  const mdArticleRef = useRef<HTMLDivElement>(null)
  const prepassDebounceRef = useRef<number | null>(null)
  const iframeRef = useRef<HTMLIFrameElement>(null)
  const iframeCleanupRef = useRef<(() => void) | null>(null)
  const pdfTaskRef = useRef<any>(null)
  const pdfLoadedPathRef = useRef<string | null>(null)
  const mdReqSeqRef = useRef(0)
  const mdLoadedPathRef = useRef<string | null>(null)
  const onMarkdownReadyRef = useRef(onMarkdownReady)
  onMarkdownReadyRef.current = onMarkdownReady
  const onSelectionChangeCoarseRef = useRef(onSelectionChangeCoarse)
  onSelectionChangeCoarseRef.current = onSelectionChangeCoarse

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

  useEffect(() => {
    onPageChange?.(material.kind === 'pdf' && viewMode === 'pdf' ? currentPage : 0)
  }, [material.kind, viewMode, currentPage, onPageChange])

  const refreshAnnotations = useCallback(async () => {
    if (!wikiId || material.kind !== 'pdf') return null
    try {
      const res = await api.getFilingAnnotations(wikiId, material.rel_path, entityPath)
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

  const loadFilingMarkdown = useCallback(
    async (force: boolean, options?: { silent?: boolean }) => {
      const seq = ++mdReqSeqRef.current
      const silent = Boolean(options?.silent)
      if (!silent) {
        setPdfError(null)
        setLoadingText(true)
      }
      try {
        const res = await api.getFilingMarkdown(material.rel_path, force, !force)
        if (mdReqSeqRef.current !== seq) return
        setTextContent(res.content || '')
        setMdMeta({
          source: res.source,
          effective_tier: res.effective_tier,
          cached: res.cached,
          page_count: res.page_count,
          deferred_count: res.deferred_sections?.length ?? 0,
        })
        setQueueProgress(res.queue_progress ?? null)
        mdLoadedPathRef.current = material.rel_path
        if (res.md_path) {
          onMarkdownReadyRef.current?.(material.rel_path)
        }
      } catch (err) {
        if (mdReqSeqRef.current !== seq) return
        if (!silent) {
          setPdfError(err instanceof Error ? err.message : 'Markdown 加载失败')
        }
      } finally {
        if (mdReqSeqRef.current === seq && !silent) {
          setLoadingText(false)
        }
      }
    },
    [material.rel_path]
  )

  const handleConvertDeferredSection = useCallback(
    async (section: DeferredFilingSection) => {
      if (convertingSectionId) return
      setConvertingSectionId(section.id)
      setPdfError(null)
      try {
        const res = await api.convertFilingSection({
          path: material.rel_path,
          section_id: section.id,
          page_range: section.pages,
        })
        setTextContent(res.content || '')
        setMdMeta({
          source: res.source,
          effective_tier: res.effective_tier,
          cached: res.cached,
          page_count: res.page_count,
          deferred_count: res.deferred_sections?.length ?? 0,
        })
        if (res.md_path) {
          onMarkdownReadyRef.current?.(material.rel_path)
        }
      } catch (err) {
        setPdfError(err instanceof Error ? err.message : '章节按需转换失败')
      } finally {
        setConvertingSectionId(null)
      }
    },
    [convertingSectionId, material.rel_path]
  )

  const mdSegments = useMemo(() => splitDeferredSegments(textContent), [textContent])

  // Reset document content/readers only when the filing path itself changes (not when entityPath resolves later).
  useEffect(() => {
    if (pdfTaskRef.current) {
      void pdfTaskRef.current.destroy()
      pdfTaskRef.current = null
    }
    pdfLoadedPathRef.current = null
    mdLoadedPathRef.current = null
    mdReqSeqRef.current += 1
    setPdfDoc(null)
    setPdfLoading(false)
    setPdfError(null)
    setTextContent('')
    setMdMeta(null)
    setQueueProgress(null)
    setViewMode('markdown')
    setZoomMode('fit-width')
    setBasePageSize({ width: 595, height: 842 })
    setCurrentPage(1)
    setPageInput('1')
    setSelectionPopup(null)
    onSelectionChangeCoarseRef.current?.('', 0)
    visibleRatiosRef.current = {}
    iframeCleanupRef.current?.()
    iframeCleanupRef.current = null
  }, [material.rel_path])

  // Reset wiki-linked annotation state when either filing path or resolved entity changes.
  useEffect(() => {
    setAnnotations([])
    setPageScans([])
    setInflightPages([])
    setScanSummary(null)
    setScanJob(null)
    setAnnotateErr(null)
    setActivePopover(null)
  }, [material.rel_path, entityPath])

  useEffect(() => {
    return () => {
      if (pdfTaskRef.current) {
        void pdfTaskRef.current.destroy()
        pdfTaskRef.current = null
      }
      pdfLoadedPathRef.current = null
      mdReqSeqRef.current += 1
    }
  }, [])

  // Effect A: Markdown & plain-text loader (does not touch pdf.js lifecycle).
  useEffect(() => {
    if (material.kind === 'pdf') {
      if (viewMode === 'markdown' && mdLoadedPathRef.current !== material.rel_path) {
        void loadFilingMarkdown(false)
      }
      return
    }
    if (material.kind === 'transcript' || material.ext === '.md' || material.ext === '.txt') {
      let cancelled = false
      setPdfError(null)
      setLoadingText(true)
      api
        .getFilingText(material.rel_path)
        .then((res) => {
          if (!cancelled) setTextContent(res.content || '')
        })
        .catch((err) => {
          if (!cancelled) setPdfError(err instanceof Error ? err.message : '文本加载失败')
        })
        .finally(() => {
          if (!cancelled) setLoadingText(false)
        })
      return () => {
        cancelled = true
      }
    }
  }, [material.rel_path, material.kind, material.ext, viewMode, loadFilingMarkdown])

  // Effect B: Lazy PDF.js loader — intentionally omits pdfDoc from deps and only destroys on path change/unmount.
  useEffect(() => {
    if (material.kind !== 'pdf' || viewMode !== 'pdf') return
    if (pdfLoadedPathRef.current === material.rel_path) return
    pdfLoadedPathRef.current = material.rel_path
    setPdfError(null)
    setPdfLoading(true)
    const task = pdfjsLib.getDocument({
      url: api.getFilingFileUrl(material.rel_path),
      cMapUrl: '/pdfjs/cmaps/',
      cMapPacked: true,
      standardFontDataUrl: '/pdfjs/standard_fonts/',
      iccUrl: '/pdfjs/iccs/',
      wasmUrl: '/pdfjs/wasm/',
    })
    pdfTaskRef.current = task
    task.promise
      .then(async (doc: any) => {
        if (pdfTaskRef.current !== task) return
        try {
          const p1 = await doc.getPage(1)
          const baseVp = p1.getViewport({ scale: 1 })
          if (pdfTaskRef.current === task && baseVp?.width > 0 && baseVp?.height > 0) {
            setBasePageSize({ width: baseVp.width, height: baseVp.height })
          }
        } catch {
          // keep default A4 page size if page 1 probe fails
        }
        if (pdfTaskRef.current === task) {
          setPdfDoc(doc)
          setPdfLoading(false)
        }
      })
      .catch((err: unknown) => {
        if (pdfTaskRef.current === task) {
          pdfTaskRef.current = null
          pdfLoadedPathRef.current = null
          setPdfError(err instanceof Error ? err.message : 'PDF 加载失败')
          setPdfLoading(false)
        }
      })
  }, [material.rel_path, material.kind, viewMode])

  // Auto fit-to-width observer: tracks container resizes, sidebar toggles, and orientation changes.
  useEffect(() => {
    if (material.kind !== 'pdf' || viewMode !== 'pdf' || zoomMode !== 'fit-width') return
    const el = scrollContainerRef.current
    if (!el) return

    const recompute = () => {
      const cs = window.getComputedStyle(el)
      const padL = parseFloat(cs.paddingLeft) || 0
      const padR = parseFloat(cs.paddingRight) || 0
      const availW = el.clientWidth - padL - padR - 4
      if (availW <= 0) return
      const next = computePdfFitWidthScale(availW, basePageSize.width, { min: 0.4, max: 3.0 })
      setScale((prev) => (Math.abs(prev - next) >= 0.005 ? next : prev))
    }

    recompute()
    if (typeof ResizeObserver === 'undefined') {
      window.addEventListener('resize', recompute)
      return () => window.removeEventListener('resize', recompute)
    }
    const ro = new ResizeObserver(recompute)
    ro.observe(el)
    return () => ro.disconnect()
  }, [material.kind, viewMode, zoomMode, basePageSize.width])

  useEffect(() => {
    if (material.kind !== 'pdf' || viewMode !== 'pdf' || !wikiId) return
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
    viewMode,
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
      viewMode !== 'pdf' ||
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
    viewMode,
    material.rel_path,
    wikiId,
    entityPath,
    filingPrefs.auto_prepass,
    filingPrefs.scan_mode,
    filingPrefs.lookahead_pages,
  ])

  const isScanning = inflightPages.length > 0 || Boolean(scanJob?.running)
  useEffect(() => {
    if (material.kind !== 'pdf' || viewMode !== 'pdf' || !isScanning) return
    const timer = window.setInterval(() => {
      void refreshAnnotations()
    }, 1500)
    return () => window.clearInterval(timer)
  }, [material.kind, viewMode, isScanning, refreshAnnotations])

  // Poll silently while the current PDF is being prioritized/converted in the background queue.
  useEffect(() => {
    if (material.kind !== 'pdf' || viewMode !== 'markdown' || !queueProgress?.pending) return
    const timer = window.setInterval(() => {
      void loadFilingMarkdown(false, { silent: true })
    }, 2500)
    return () => window.clearInterval(timer)
  }, [material.kind, viewMode, queueProgress?.pending, loadFilingMarkdown])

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
      onSelectionChangeCoarseRef.current?.(quote, pg)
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

  const clearSelectionUi = useCallback(() => {
    setSelectionPopup(null)
    onSelectionChangeCoarseRef.current?.('', 0)
  }, [])

  const isMarkdownOrTextMode =
    (material.kind === 'pdf' && viewMode === 'markdown') ||
    material.kind === 'transcript' ||
    material.ext === '.md' ||
    material.ext === '.txt'

  useEffect(() => {
    clearSelectionUi()
  }, [viewMode, clearSelectionUi])

  useEffect(() => {
    const onSelectionChange = () => {
      const isCoarse = window.matchMedia('(pointer: coarse), (any-pointer: coarse)').matches
      const sel = window.getSelection()
      if (!sel || sel.isCollapsed || sel.rangeCount === 0) {
        clearSelectionUi()
        return
      }
      const range = sel.getRangeAt(0)
      const text = sel.toString().trim()
      if (text.length < 2) {
        clearSelectionUi()
        return
      }
      if (!isCoarse) return

      const node = range.commonAncestorContainer
      const elem = node.nodeType === Node.ELEMENT_NODE ? (node as Element) : node.parentElement
      if (material.kind === 'pdf' && viewMode === 'pdf') {
        const scroller = scrollContainerRef.current
        if (!scroller || !scroller.contains(node)) return
        const pageEl = elem?.closest?.('[id^="pdf-page-"]')
        const match = pageEl?.id?.match(/^pdf-page-(\d+)$/)
        const pg = match ? parseInt(match[1], 10) : currentPage
        onSelectionChangeCoarseRef.current?.(text.slice(0, 1200), pg)
        return
      }

      if (isMarkdownOrTextMode) {
        const container = mdArticleRef.current
        if (!container || !container.contains(node)) return
        onSelectionChangeCoarseRef.current?.(text.slice(0, 1200), 0)
      }
    }
    document.addEventListener('selectionchange', onSelectionChange)
    return () => document.removeEventListener('selectionchange', onSelectionChange)
  }, [material.kind, viewMode, isMarkdownOrTextMode, currentPage, clearSelectionUi])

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
      onSelectionChangeCoarseRef.current?.('', 0)
      iframeCleanupRef.current?.()
      iframeCleanupRef.current = null
    }
  }, [])

  const bindIframeSelection = () => {
    iframeCleanupRef.current?.()
    iframeCleanupRef.current = null
    const iframeEl = iframeRef.current
    const doc = iframeEl?.contentDocument
    if (!iframeEl || !doc) return
    const check = () => {
      const sel = doc.getSelection()
      const isCoarse = window.matchMedia('(pointer: coarse), (any-pointer: coarse)').matches
      if (!sel || sel.isCollapsed || sel.rangeCount === 0) {
        setSelectionPopup(null)
        onSelectionChangeCoarseRef.current?.('', 0)
        return
      }
      const text = sel.toString().trim()
      if (text.length < 2) {
        setSelectionPopup(null)
        onSelectionChangeCoarseRef.current?.('', 0)
        return
      }
      const clipped = text.slice(0, 1200)
      if (isCoarse) {
        onSelectionChangeCoarseRef.current?.(clipped, 0)
        setSelectionPopup(null)
        return
      }
      const rangeRect = sel.getRangeAt(0).getBoundingClientRect()
      if (rangeRect.width > 0 || rangeRect.height > 0) {
        const frameRect = iframeEl.getBoundingClientRect()
        setSelectionPopup({
          quote: clipped,
          pageNumber: 0,
          x: Math.min(
            window.innerWidth - 110,
            Math.max(90, frameRect.left + rangeRect.left + rangeRect.width / 2)
          ),
          y: Math.max(62, frameRect.top + rangeRect.top - 10),
        })
      }
    }
    const handleSelChange = () => {
      if (window.matchMedia('(pointer: coarse), (any-pointer: coarse)').matches) {
        check()
      } else {
        const sel = doc.getSelection()
        if (!sel || sel.isCollapsed || sel.rangeCount === 0 || sel.toString().trim().length < 2) {
          clearSelectionUi()
        }
      }
    }
    doc.addEventListener('mouseup', check)
    doc.addEventListener('touchend', check)
    doc.addEventListener('selectionchange', handleSelChange)
    const detachSwipe = onRegisterSwipeDocument?.(doc)
    iframeCleanupRef.current = () => {
      doc.removeEventListener('mouseup', check)
      doc.removeEventListener('touchend', check)
      doc.removeEventListener('selectionchange', handleSelChange)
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
    setActivePopover(null)
    setOverviewOpen(false)
    onAskAnnotation(ann)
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
            <div
              className="flex items-center rounded-lg border p-0.5 text-xs"
              style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
            >
              <button
                type="button"
                onClick={() => setViewMode('markdown')}
                className={`rounded-md px-2 py-0.5 font-medium transition-colors ${
                  viewMode === 'markdown' ? 'bg-amber-600 text-white' : 'opacity-70 hover:opacity-100'
                }`}
              >
                Markdown 精读
              </button>
              <button
                type="button"
                onClick={() => {
                  setZoomMode('fit-width')
                  setViewMode('pdf')
                }}
                className={`rounded-md px-2 py-0.5 font-medium transition-colors ${
                  viewMode === 'pdf' ? 'bg-amber-600 text-white' : 'opacity-70 hover:opacity-100'
                }`}
              >
                原版 PDF
              </button>
            </div>
          )}

          {material.kind === 'pdf' && viewMode === 'markdown' && (
            <>
              {mdMeta && (
                <span
                  className="hidden sm:inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] opacity-75"
                  style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                  title={mdMeta.page_count ? `共 ${mdMeta.page_count} 页` : undefined}
                >
                  {mdMeta.source === 'sibling_md'
                    ? 'MD 精读 · 已缓存'
                    : mdMeta.source === 'mineru'
                      ? `MinerU ${mdMeta.effective_tier || 'auto'}`
                      : mdMeta.source === 'mineru_section'
                        ? `MinerU · 已补全章节`
                        : mdMeta.source === 'queued_priority'
                          ? '优先插队转换中'
                          : mdMeta.source === 'sibling_txt'
                            ? '存量 TXT 降级'
                            : 'PyMuPDF 降级'}
                </span>
              )}
              {mdMeta && (mdMeta.deferred_count ?? 0) > 0 && (
                <span
                  className="hidden sm:inline-flex items-center rounded-full border border-amber-300/70 bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-800"
                  title="常规陈述/治理章节已默认折叠，阅读到时点击按钮按需转换"
                >
                  含 {mdMeta.deferred_count} 节按需章节
                </span>
              )}
              <button
                type="button"
                disabled={loadingText}
                onClick={() => void loadFilingMarkdown(true)}
                className="flex items-center gap-1 rounded-lg border px-2 py-1 text-xs hover:bg-black/5 disabled:opacity-50"
                style={{ borderColor: 'var(--wd-border)' }}
                title="调用 mineru_service 强制重新转换并更新本地 .md"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                <span className="hidden md:inline">重新转换</span>
              </button>
            </>
          )}

          {material.kind === 'pdf' && viewMode === 'pdf' && (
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
                className="flex items-center rounded-lg border"
                style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
              >
                <button
                  type="button"
                  onClick={() => {
                    setZoomMode('manual')
                    setScale((s) => Math.max(0.4, +(s - 0.15).toFixed(2)))
                  }}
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
                  onClick={() => {
                    setZoomMode('manual')
                    setScale((s) => Math.min(3.0, +(s + 0.15).toFixed(2)))
                  }}
                  className="p-1.5 hover:bg-black/5"
                  title="放大"
                >
                  <ZoomIn className="h-3.5 w-3.5" />
                </button>
                <button
                  type="button"
                  onClick={() => setZoomMode('fit-width')}
                  className={`flex items-center gap-1 border-l px-2 py-1 text-[11px] font-medium transition-colors ${
                    zoomMode === 'fit-width'
                      ? 'bg-amber-500/15 text-amber-800 dark:text-amber-300'
                      : 'opacity-70 hover:bg-black/5 hover:opacity-100'
                  }`}
                  style={{ borderColor: 'var(--wd-border)' }}
                  title="自动撑满可视区域宽度"
                >
                  <Maximize2 className="h-3 w-3" />
                  <span className="hidden sm:inline">适宽</span>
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

      {material.kind === 'pdf' && viewMode === 'pdf' && (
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
        className={`flex-1 ${
          material.kind === 'pdf' && viewMode === 'pdf'
            ? 'overflow-auto px-1.5 py-2 sm:px-3 sm:py-3'
            : 'overflow-y-auto px-3 py-4 sm:px-6'
        }`}
        style={{ backgroundColor: 'var(--wd-bg)' }}
      >
        {pdfError && (
          <div className="mx-auto max-w-xl rounded-xl border border-red-300 bg-red-50/80 p-4 text-xs text-red-700">
            {pdfError}
          </div>
        )}

        {material.kind === 'pdf' && viewMode === 'pdf' && (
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
                  defaultPageSize={basePageSize}
                  annotations={annotationsByPage[pg] || []}
                  showHighlights={showHighlights}
                  selectedAnnId={activePopover?.ann.id || null}
                  onSelectAnn={openAnnotationPopover}
                  onVisibleRatio={handleVisibleRatio}
                  onTextSelected={handlePdfTextSelected}
                  onSelectionCleared={clearSelectionUi}
                />
              ))}
          </>
        )}

        {((material.kind === 'pdf' && viewMode === 'markdown') ||
          material.kind === 'transcript' ||
          material.ext === '.md' ||
          material.ext === '.txt') && (
          <div
            ref={mdArticleRef}
            className="mx-auto max-w-[820px] rounded-2xl border px-5 py-6 shadow-xs sm:px-10 sm:py-9"
            style={{
              backgroundColor: 'var(--wd-surface)',
              borderColor: 'var(--wd-border)',
              ['--wd-font-size' as string]: `${prefs.font_size}px`,
              ['--wd-line-height' as string]: String(prefs.line_height),
            }}
            onMouseUp={() => {
              const sel = window.getSelection()
              if (!sel || sel.isCollapsed || sel.rangeCount === 0) {
                setSelectionPopup(null)
                return
              }
              const txt = sel.toString().trim()
              if (txt.length < 2) {
                setSelectionPopup(null)
                return
              }
              const rect = sel.getRangeAt(0).getBoundingClientRect()
              handlePdfTextSelected(txt.slice(0, 1200), 0, rect)
            }}
          >
            {material.kind === 'pdf' && viewMode === 'markdown' && queueProgress?.pending && (
              <div className="mb-4 flex items-center gap-2 rounded-xl border border-amber-300/80 bg-amber-50/90 px-3.5 py-2.5 text-xs text-amber-900">
                <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-amber-600" />
                <div className="min-w-0 flex-1">
                  <div className="font-semibold tabular-nums">
                    已插队至最高优先级转换中：已完成 {queueProgress.done_pages} / {queueProgress.total_pages} 页
                  </div>
                  <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-amber-200/80">
                    <div
                      className="h-full rounded-full bg-amber-600 transition-all"
                      style={{
                        width: `${Math.min(
                          100,
                          Math.round(
                            (queueProgress.done_pages / Math.max(1, queueProgress.total_pages)) * 100
                          )
                        )}%`,
                      }}
                    />
                  </div>
                  <div className="mt-1 text-[11px] opacity-80">
                    每完成一段会自动刷新并写入本地 `.md`，无需等待整本转换完成。
                  </div>
                </div>
              </div>
            )}
            {loadingText ? (
              <div className="flex items-center justify-center gap-2 py-12 text-xs opacity-60">
                <Loader2 className="h-4 w-4 animate-spin" />
                {material.kind === 'pdf' ? '正在读取/转换 Markdown 财报...' : '正在加载文本...'}
              </div>
            ) : (
              <div className="space-y-4">
                {mdSegments.map((seg, idx) =>
                  seg.kind === 'md' ? (
                    <MarkdownArticle
                      key={`md-${idx}`}
                      markdown={seg.content}
                      className={prefs.font_family === 'serif' ? 'font-serif' : ''}
                      onNavigateWikilink={(p) => onJumpToWikiPage(p)}
                      onMissingWikilink={() => {}}
                    />
                  ) : (
                    <div
                      key={`def-${seg.section.id}-${idx}`}
                      className="my-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-dashed px-4 py-3 text-xs"
                      style={{
                        borderColor: 'var(--wd-border)',
                        backgroundColor: 'var(--wd-surface-soft)',
                      }}
                    >
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2 font-semibold">
                          <span>{seg.section.title || '常规章节'}</span>
                          <span className="rounded bg-black/5 px-1.5 py-0.5 font-mono text-[11px] font-normal opacity-75">
                            p.{seg.section.pages}
                          </span>
                          <span className="rounded-full bg-amber-500/15 px-2 py-0.5 text-[10px] font-medium text-amber-800">
                            {seg.section.tier === 'C' ? '常规陈述 · 未预转' : `Tier ${seg.section.tier} · 待补全`}
                          </span>
                        </div>
                        <p className="mt-1 text-[11px] opacity-65">
                          已优先转换高价值核心章节；如当前需要精读此部分，可点击右侧按钮原地转换并永久缓存。
                        </p>
                      </div>
                      <button
                        type="button"
                        disabled={Boolean(convertingSectionId)}
                        onClick={() => void handleConvertDeferredSection(seg.section)}
                        className="inline-flex shrink-0 items-center gap-1.5 rounded-lg px-3 py-1.5 font-semibold text-white disabled:opacity-50"
                        style={{ backgroundColor: '#D97706' }}
                      >
                        {convertingSectionId === seg.section.id ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <Sparkles className="h-3.5 w-3.5" />
                        )}
                        <span>
                          {convertingSectionId === seg.section.id ? '转换中...' : '按需转换本章节'}
                        </span>
                      </button>
                    </div>
                  )
                )}
              </div>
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
            onClick={(e) => {
              e.stopPropagation()
              const { quote, pageNumber } = selectionPopup
              setSelectionPopup(null)
              window.getSelection()?.removeAllRanges()
              try {
                iframeRef.current?.contentDocument?.getSelection()?.removeAllRanges()
              } catch {
                // ignore
              }
              onAskSelection(quote, pageNumber)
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
    </div>
  )
}
