export function shouldDismissSelectionPopup(opts: {
  isCollapsed: boolean
  isInteractingWithPopup: boolean
}): boolean {
  if (opts.isInteractingWithPopup) return false
  return opts.isCollapsed
}

export function isEventInsideElement<T>(
  container: { contains: (node: T) => boolean } | null | undefined,
  target: unknown
): boolean {
  if (!container || !target) return false
  try {
    return Boolean(container.contains(target as T))
  } catch {
    return false
  }
}

export interface SelectionNodeLike {
  nodeType?: number
  tagName?: string
  isContentEditable?: boolean
  parentElement?: SelectionNodeLike | null
  closest?: (selector: string) => unknown
}

export function normalizeSelectionQuote(
  rawText: string,
  opts?: { minLength?: number; maxLength?: number }
): string {
  const minLength = opts?.minLength ?? 2
  const maxLength = opts?.maxLength ?? 1200
  const trimmed = rawText.trim()
  if (trimmed.length < minLength) return ''
  return trimmed.slice(0, maxLength)
}

export function isEditableSelectionNode(
  node: SelectionNodeLike | null | undefined
): boolean {
  if (!node) return false
  const el = node.nodeType === 3 || !node.tagName ? node.parentElement : node
  if (!el) return false
  const tag = el.tagName?.toUpperCase()
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true
  if (el.isContentEditable) return true
  return Boolean(
    el.closest?.('input, textarea, select, [contenteditable=""], [contenteditable="true"]')
  )
}

export function resolveTapSelectionQuote(opts: {
  liveSelection: string
  saved: { text: string; ts: number } | null
  nowMs: number
  maxAgeMs?: number
}): string {
  const live = normalizeSelectionQuote(opts.liveSelection)
  if (live) return live
  if (!opts.saved) return ''
  const maxAgeMs = opts.maxAgeMs ?? 800
  const age = opts.nowMs - opts.saved.ts
  if (age >= 0 && age <= maxAgeMs) {
    return normalizeSelectionQuote(opts.saved.text)
  }
  return ''
}

export function formatModalSelectionActionLabel(quote: string): string {
  if (!quote) return '引用选中追问'
  return `引用选中追问 (${quote.length}字)`
}
