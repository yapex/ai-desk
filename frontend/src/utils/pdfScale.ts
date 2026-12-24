/**
 * Pure scale and DPR helpers for responsive PDF fit-to-width rendering.
 */

export function computePdfFitWidthScale(
  containerInnerWidth: number,
  pageWidthAtScale1: number,
  opts?: { min?: number; max?: number }
): number {
  const min = opts?.min ?? 0.4
  const max = opts?.max ?? 3.0
  if (
    !Number.isFinite(containerInnerWidth) ||
    !Number.isFinite(pageWidthAtScale1) ||
    containerInnerWidth <= 0 ||
    pageWidthAtScale1 <= 0
  ) {
    return 1
  }
  const raw = containerInnerWidth / pageWidthAtScale1
  const clamped = Math.min(max, Math.max(min, raw))
  return Math.round(clamped * 1000) / 1000
}

export function computeSafeCanvasDpr(
  viewportWidth: number,
  viewportHeight: number,
  devicePixelRatio = 1,
  maxPixels = 12_000_000
): number {
  const baseDpr = Number.isFinite(devicePixelRatio) && devicePixelRatio > 0 ? devicePixelRatio : 1
  const target = Math.min(baseDpr, 2.2)
  if (
    !Number.isFinite(viewportWidth) ||
    !Number.isFinite(viewportHeight) ||
    viewportWidth <= 0 ||
    viewportHeight <= 0 ||
    !Number.isFinite(maxPixels) ||
    maxPixels <= 0
  ) {
    return target
  }
  const area = viewportWidth * viewportHeight
  const maxAllowedDpr = Math.sqrt(maxPixels / area)
  return Math.max(0.5, Math.min(target, maxAllowedDpr))
}
