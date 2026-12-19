export interface EdgeSwipeTarget {
  label: string
  run: () => void
}

export interface EdgeSwipeVisualState {
  active: boolean
  dx: number
  progress: number
  ready: boolean
  label: string
  originX: number
}

export interface EdgeSwipeConfig {
  edgeWidthPx?: number
  lockDistancePx?: number
  horizontalRatio?: number
  verticalCancelPx?: number
  commitDistancePx?: number
  minFlickDistancePx?: number
  minFlickVelocity?: number
}

export interface ResolvedEdgeSwipeConfig {
  edgeWidthPx: number
  lockDistancePx: number
  horizontalRatio: number
  verticalCancelPx: number
  commitDistancePx: number
  minFlickDistancePx: number
  minFlickVelocity: number
}

export const DEFAULT_EDGE_SWIPE_CONFIG: ResolvedEdgeSwipeConfig = {
  edgeWidthPx: 44,
  lockDistancePx: 12,
  horizontalRatio: 1.45,
  verticalCancelPx: 10,
  commitDistancePx: 76,
  minFlickDistancePx: 42,
  minFlickVelocity: 0.42,
}

export const IDLE_EDGE_SWIPE_VISUAL: EdgeSwipeVisualState = {
  active: false,
  dx: 0,
  progress: 0,
  ready: false,
  label: '',
  originX: 0,
}

export interface EdgeSwipeStartInput {
  clientX: number
  clientY: number
  timestamp: number
  touchCount: number
  originX: number
  indicatorOriginX?: number
  blocked: boolean
  hasHorizontalScroll: boolean
  hasSelection: boolean
  target: EdgeSwipeTarget | null
}

export interface EdgeSwipeMoveInput {
  clientX: number
  clientY: number
  timestamp: number
  touchCount: number
}

export interface EdgeSwipeEndInput {
  timestamp: number
}

export function createEdgeSwipeRecognizer(config?: EdgeSwipeConfig) {
  const cfg: ResolvedEdgeSwipeConfig = {
    ...DEFAULT_EDGE_SWIPE_CONFIG,
    ...config,
  }

  let phase: 'idle' | 'pending' | 'tracking' | 'cancelled' = 'idle'
  let startX = 0
  let startY = 0
  let startTime = 0
  let lastDx = 0
  let indicatorOriginX = 0
  let activeTarget: EdgeSwipeTarget | null = null

  const reset = () => {
    phase = 'idle'
    startX = 0
    startY = 0
    startTime = 0
    lastDx = 0
    indicatorOriginX = 0
    activeTarget = null
  }

  const onStart = (input: EdgeSwipeStartInput): EdgeSwipeVisualState => {
    if (
      input.touchCount !== 1 ||
      input.blocked ||
      input.hasHorizontalScroll ||
      input.hasSelection ||
      !input.target
    ) {
      reset()
      return IDLE_EDGE_SWIPE_VISUAL
    }
    const localX = input.clientX - input.originX
    if (localX < 0 || localX > cfg.edgeWidthPx) {
      reset()
      return IDLE_EDGE_SWIPE_VISUAL
    }
    phase = 'pending'
    startX = input.clientX
    startY = input.clientY
    startTime = input.timestamp
    lastDx = 0
    indicatorOriginX = input.indicatorOriginX ?? input.originX
    activeTarget = input.target
    return IDLE_EDGE_SWIPE_VISUAL
  }

  const onMove = (
    input: EdgeSwipeMoveInput
  ): { preventDefault: boolean; visual: EdgeSwipeVisualState } => {
    if (phase === 'idle' || phase === 'cancelled') {
      return { preventDefault: false, visual: IDLE_EDGE_SWIPE_VISUAL }
    }
    if (input.touchCount !== 1 || !activeTarget) {
      phase = 'cancelled'
      return { preventDefault: false, visual: IDLE_EDGE_SWIPE_VISUAL }
    }

    const dx = input.clientX - startX
    const dy = input.clientY - startY

    if (phase === 'pending') {
      if (
        (Math.abs(dy) >= cfg.verticalCancelPx && Math.abs(dy) >= Math.abs(dx) * 0.9) ||
        dx < -8
      ) {
        phase = 'cancelled'
        return { preventDefault: false, visual: IDLE_EDGE_SWIPE_VISUAL }
      }
      if (dx >= cfg.lockDistancePx && dx > Math.abs(dy) * cfg.horizontalRatio) {
        phase = 'tracking'
      } else {
        return { preventDefault: false, visual: IDLE_EDGE_SWIPE_VISUAL }
      }
    }

    const clampedDx = Math.max(0, dx)
    lastDx = clampedDx
    const progress = Math.min(1, clampedDx / cfg.commitDistancePx)
    const ready = clampedDx >= cfg.commitDistancePx
    return {
      preventDefault: true,
      visual: {
        active: true,
        dx: clampedDx,
        progress,
        ready,
        label: activeTarget.label,
        originX: indicatorOriginX,
      },
    }
  }

  const onEnd = (
    input: EdgeSwipeEndInput
  ): { committed: boolean; target: EdgeSwipeTarget | null; visual: EdgeSwipeVisualState } => {
    if (phase !== 'tracking' || !activeTarget) {
      reset()
      return { committed: false, target: null, visual: IDLE_EDGE_SWIPE_VISUAL }
    }
    const elapsed = Math.max(1, input.timestamp - startTime)
    const velocity = lastDx / elapsed
    const committed =
      lastDx >= cfg.commitDistancePx ||
      (lastDx >= cfg.minFlickDistancePx && velocity >= cfg.minFlickVelocity)
    const chosen = committed ? activeTarget : null
    reset()
    return {
      committed,
      target: chosen,
      visual: IDLE_EDGE_SWIPE_VISUAL,
    }
  }

  const onCancel = (): EdgeSwipeVisualState => {
    reset()
    return IDLE_EDGE_SWIPE_VISUAL
  }

  const getState = () => ({
    phase,
    lastDx,
    activeLabel: activeTarget?.label ?? '',
  })

  return { onStart, onMove, onEnd, onCancel, getState }
}

export function isEditableElement(target: EventTarget | null): boolean {
  let node = target as (Node & { tagName?: string; getAttribute?: (k: string) => string | null; parentElement?: Element | null }) | null
  while (node) {
    const tag = typeof node.tagName === 'string' ? node.tagName.toUpperCase() : ''
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') {
      return true
    }
    if (typeof node.getAttribute === 'function') {
      if (node.getAttribute('contenteditable') === 'true') return true
      if (node.getAttribute('data-no-swipe-back') === 'true') return true
    }
    node = node.parentElement ?? null
  }
  return false
}

export function hasHorizontallyScrolledAncestor(target: EventTarget | null): boolean {
  let node = target as (Node & { scrollWidth?: number; clientWidth?: number; scrollLeft?: number; parentElement?: Element | null }) | null
  while (node) {
    const sw = typeof node.scrollWidth === 'number' ? node.scrollWidth : 0
    const cw = typeof node.clientWidth === 'number' ? node.clientWidth : 0
    const sl = typeof node.scrollLeft === 'number' ? node.scrollLeft : 0
    if (sw > cw + 2 && sl > 1) {
      return true
    }
    node = node.parentElement ?? null
  }
  return false
}

export function hasOpenModal(rootDoc: Document): boolean {
  return Boolean(rootDoc.querySelector('[data-wd-modal="true"]'))
}

function hasActiveTextSelection(doc: Document): boolean {
  try {
    const sel = doc.getSelection?.()
    if (!sel || sel.isCollapsed) return false
    return sel.toString().trim().length > 0
  } catch {
    return false
  }
}

export interface AttachEdgeSwipeOptions {
  getTarget: () => EdgeSwipeTarget | null
  getOriginX: () => number
  getIndicatorOriginX?: () => number
  modalCheckDoc?: Document
  onVisualChange: (visual: EdgeSwipeVisualState) => void
  config?: EdgeSwipeConfig
}

export function attachEdgeSwipeToDocument(
  doc: Document,
  opts: AttachEdgeSwipeOptions
): () => void {
  const recognizer = createEdgeSwipeRecognizer(opts.config)
  let visualActive = false

  const emitVisual = (visual: EdgeSwipeVisualState) => {
    if (visual.active || visualActive) {
      visualActive = visual.active
      opts.onVisualChange(visual)
    }
  }

  const handleTouchStart = (e: Event) => {
    const te = e as TouchEvent
    const touch = te.touches?.[0]
    if (!touch) return
    const checkDoc = opts.modalCheckDoc ?? doc
    const blocked = hasOpenModal(checkDoc) || isEditableElement(te.target)
    const originX = opts.getOriginX()
    const indicatorOriginX = opts.getIndicatorOriginX ? opts.getIndicatorOriginX() : originX
    const visual = recognizer.onStart({
      clientX: touch.clientX,
      clientY: touch.clientY,
      timestamp: typeof te.timeStamp === 'number' && te.timeStamp > 0 ? te.timeStamp : Date.now(),
      touchCount: te.touches.length,
      originX,
      indicatorOriginX,
      blocked,
      hasHorizontalScroll: hasHorizontallyScrolledAncestor(te.target),
      hasSelection: hasActiveTextSelection(doc),
      target: opts.getTarget(),
    })
    emitVisual(visual)
  }

  const handleTouchMove = (e: Event) => {
    const te = e as TouchEvent
    const touch = te.touches?.[0]
    if (!touch) return
    const res = recognizer.onMove({
      clientX: touch.clientX,
      clientY: touch.clientY,
      timestamp: typeof te.timeStamp === 'number' && te.timeStamp > 0 ? te.timeStamp : Date.now(),
      touchCount: te.touches.length,
    })
    if (res.preventDefault && te.cancelable) {
      te.preventDefault()
    }
    emitVisual(res.visual)
  }

  const handleTouchEnd = (e: Event) => {
    const te = e as TouchEvent
    const res = recognizer.onEnd({
      timestamp: typeof te.timeStamp === 'number' && te.timeStamp > 0 ? te.timeStamp : Date.now(),
    })
    emitVisual(res.visual)
    if (res.committed && res.target) {
      res.target.run()
    }
  }

  const handleTouchCancel = () => {
    emitVisual(recognizer.onCancel())
  }

  doc.addEventListener('touchstart', handleTouchStart, { passive: true })
  doc.addEventListener('touchmove', handleTouchMove, { passive: false })
  doc.addEventListener('touchend', handleTouchEnd, { passive: true })
  doc.addEventListener('touchcancel', handleTouchCancel, { passive: true })

  return () => {
    doc.removeEventListener('touchstart', handleTouchStart)
    doc.removeEventListener('touchmove', handleTouchMove)
    doc.removeEventListener('touchend', handleTouchEnd)
    doc.removeEventListener('touchcancel', handleTouchCancel)
    if (visualActive) {
      visualActive = false
      opts.onVisualChange(IDLE_EDGE_SWIPE_VISUAL)
    }
  }
}
