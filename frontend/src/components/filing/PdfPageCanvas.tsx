import { useEffect, useRef, useState } from 'react'
import * as pdfjsLib from 'pdfjs-dist'
import { Sparkles } from 'lucide-react'
import type { FilingAnnotation } from '../../types'
import { computeSafeCanvasDpr } from '../../utils/pdfScale'
import { CAT_META } from './constants'

pdfjsLib.GlobalWorkerOptions.workerSrc = new URL(
  'pdfjs-dist/build/pdf.worker.min.mjs',
  import.meta.url
).toString()

export interface PdfPageCanvasProps {
  pdf: any
  pageNumber: number
  scale: number
  defaultPageSize?: { width: number; height: number }
  annotations: FilingAnnotation[]
  showHighlights: boolean
  selectedAnnId: string | null
  onSelectAnn: (ann: FilingAnnotation, anchorRect: DOMRect | null) => void
  onVisibleRatio: (pageNumber: number, ratio: number) => void
  onTextSelected: (quote: string, pageNumber: number, rect: DOMRect | null) => void
  onSelectionCleared?: () => void
}

export function PdfPageCanvas({
  pdf,
  pageNumber,
  scale,
  defaultPageSize,
  annotations,
  showHighlights,
  selectedAnnId,
  onSelectAnn,
  onVisibleRatio,
  onTextSelected,
  onSelectionCleared,
}: PdfPageCanvasProps) {
  const baseW = defaultPageSize?.width || 595
  const baseH = defaultPageSize?.height || 842
  const wrapperRef = useRef<HTMLDivElement>(null)
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const textLayerRef = useRef<HTMLDivElement>(null)
  const [inView, setInView] = useState(pageNumber <= 3)
  const [dims, setDims] = useState<{ w: number; h: number }>({
    w: Math.round(baseW * scale),
    h: Math.round(baseH * scale),
  })

  useEffect(() => {
    if (!inView) {
      setDims({
        w: Math.round(baseW * scale),
        h: Math.round(baseH * scale),
      })
    }
  }, [inView, baseW, baseH, scale])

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
        const dpr = computeSafeCanvasDpr(viewport.width, viewport.height, window.devicePixelRatio || 1)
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
    if (!sel || sel.isCollapsed || sel.rangeCount === 0) {
      onSelectionCleared?.()
      return
    }
    const wrapper = wrapperRef.current
    if (!wrapper) return
    const range = sel.getRangeAt(0)
    if (!wrapper.contains(range.commonAncestorContainer)) return
    const text = sel.toString().trim()
    if (text.length < 2) {
      onSelectionCleared?.()
      return
    }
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

export { pdfjsLib }
