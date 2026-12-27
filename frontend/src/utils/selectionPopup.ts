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
