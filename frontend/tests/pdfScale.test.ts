import assert from 'node:assert/strict'
import test from 'node:test'
import { computePdfFitWidthScale, computeSafeCanvasDpr } from '../src/utils/pdfScale.ts'

test('computePdfFitWidthScale fits phone, tablet, desktop, wide screens, and landscape PDFs', () => {
  // Phone 375px with ~16px margins against A4 595pt
  assert.equal(computePdfFitWidthScale(359, 595), 0.603)
  // iPad 768px with ~28px margins against A4 595pt
  assert.equal(computePdfFitWidthScale(740, 595), 1.244)
  // Desktop 1280px with ~28px margins against A4 595pt
  assert.equal(computePdfFitWidthScale(1252, 595), 2.104)
  // 4K ultra-wide clamps at 3.0x max
  assert.equal(computePdfFitWidthScale(2560, 595), 3)
  // Landscape wide PDF (842pt) on narrow phone clamps cleanly above 0.4
  assert.equal(computePdfFitWidthScale(359, 842), 0.426)
  // Tiny viewport clamps at 0.4x min
  assert.equal(computePdfFitWidthScale(120, 842), 0.4)
  // Invalid inputs fall back to 1
  assert.equal(computePdfFitWidthScale(0, 595), 1)
  assert.equal(computePdfFitWidthScale(800, -1), 1)
  assert.equal(computePdfFitWidthScale(Number.NaN, 595), 1)
})

test('computeSafeCanvasDpr caps Retina DPR and guards Safari canvas pixel budget', () => {
  // Normal size @2x stays crisp at 2.0
  assert.equal(computeSafeCanvasDpr(800, 1100, 2), 2)
  // High DPR capped at 2.2
  assert.equal(computeSafeCanvasDpr(600, 850, 3), 2.2)
  // Huge 3.0x zoomed viewport (1785 x 2526 = 4.5M px) scales DPR down under 12M px
  const safeDpr = computeSafeCanvasDpr(1785, 2526, 2)
  assert.ok(safeDpr < 2)
  assert.ok(1785 * safeDpr * (2526 * safeDpr) <= 12_000_001)
  // Extreme fallback still stays >= 0.5
  assert.ok(computeSafeCanvasDpr(10000, 10000, 2) >= 0.5)
})
