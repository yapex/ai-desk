import assert from 'node:assert/strict'
import test from 'node:test'
import {
  attachEdgeSwipeToDocument,
  createEdgeSwipeRecognizer,
  type EdgeSwipeTarget,
  type EdgeSwipeVisualState,
} from '../src/utils/edgeSwipeBackCore.ts'

function makeTarget(label = '返回上一页', onRun = () => {}): EdgeSwipeTarget {
  return { label, run: onRun }
}

test('commits on full drag past commitDistancePx', () => {
  const rec = createEdgeSwipeRecognizer()
  const target = makeTarget('返回收件箱')

  rec.onStart({
    clientX: 18,
    clientY: 300,
    timestamp: 1000,
    touchCount: 1,
    originX: 0,
    blocked: false,
    hasHorizontalScroll: false,
    hasSelection: false,
    target,
  })

  const move1 = rec.onMove({ clientX: 40, clientY: 302, timestamp: 1080, touchCount: 1 })
  assert.equal(move1.preventDefault, true)
  assert.equal(move1.visual.active, true)
  assert.equal(move1.visual.ready, false)
  assert.equal(move1.visual.label, '返回收件箱')

  const move2 = rec.onMove({ clientX: 100, clientY: 305, timestamp: 1200, touchCount: 1 })
  assert.equal(move2.visual.ready, true)
  assert.equal(move2.visual.progress, 1)

  const end = rec.onEnd({ timestamp: 1450 })
  assert.equal(end.committed, true)
  assert.equal(end.target, target)
  assert.equal(end.visual.active, false)
})

test('commits on fast flick above velocity threshold', () => {
  const rec = createEdgeSwipeRecognizer()
  const target = makeTarget('返回实体页')

  rec.onStart({
    clientX: 20,
    clientY: 200,
    timestamp: 1000,
    touchCount: 1,
    originX: 0,
    blocked: false,
    hasHorizontalScroll: false,
    hasSelection: false,
    target,
  })

  const move = rec.onMove({ clientX: 68, clientY: 204, timestamp: 1060, touchCount: 1 })
  assert.equal(move.preventDefault, true)
  assert.equal(move.visual.ready, false)

  const end = rec.onEnd({ timestamp: 1080 })
  assert.equal(end.committed, true)
  assert.equal(end.target, target)
})

test('does not commit on short slow drag', () => {
  const rec = createEdgeSwipeRecognizer()
  rec.onStart({
    clientX: 12,
    clientY: 250,
    timestamp: 1000,
    touchCount: 1,
    originX: 0,
    blocked: false,
    hasHorizontalScroll: false,
    hasSelection: false,
    target: makeTarget(),
  })

  rec.onMove({ clientX: 48, clientY: 252, timestamp: 1300, touchCount: 1 })
  const end = rec.onEnd({ timestamp: 1400 })
  assert.equal(end.committed, false)
  assert.equal(end.target, null)
})

test('ignores touch starting outside left-edge zone', () => {
  const rec = createEdgeSwipeRecognizer()
  rec.onStart({
    clientX: 90,
    clientY: 250,
    timestamp: 1000,
    touchCount: 1,
    originX: 0,
    blocked: false,
    hasHorizontalScroll: false,
    hasSelection: false,
    target: makeTarget(),
  })

  const move = rec.onMove({ clientX: 200, clientY: 250, timestamp: 1100, touchCount: 1 })
  assert.equal(move.preventDefault, false)
  assert.equal(move.visual.active, false)
  assert.equal(rec.onEnd({ timestamp: 1150 }).committed, false)
})

test('respects originX offset when sidebar is open', () => {
  const rec = createEdgeSwipeRecognizer()

  rec.onStart({
    clientX: 20,
    clientY: 250,
    timestamp: 1000,
    touchCount: 1,
    originX: 280,
    blocked: false,
    hasHorizontalScroll: false,
    hasSelection: false,
    target: makeTarget(),
  })
  assert.equal(rec.onMove({ clientX: 140, clientY: 250, timestamp: 1100, touchCount: 1 }).visual.active, false)
  rec.onEnd({ timestamp: 1120 })

  const target = makeTarget('返回上一页')
  rec.onStart({
    clientX: 296,
    clientY: 250,
    timestamp: 2000,
    touchCount: 1,
    originX: 280,
    blocked: false,
    hasHorizontalScroll: false,
    hasSelection: false,
    target,
  })
  const move = rec.onMove({ clientX: 390, clientY: 252, timestamp: 2120, touchCount: 1 })
  assert.equal(move.visual.active, true)
  assert.equal(move.visual.originX, 280)
  assert.equal(rec.onEnd({ timestamp: 2200 }).committed, true)
})

test('cancels permanently on vertical scroll intent', () => {
  const rec = createEdgeSwipeRecognizer()
  rec.onStart({
    clientX: 15,
    clientY: 200,
    timestamp: 1000,
    touchCount: 1,
    originX: 0,
    blocked: false,
    hasHorizontalScroll: false,
    hasSelection: false,
    target: makeTarget(),
  })

  const vMove = rec.onMove({ clientX: 23, clientY: 222, timestamp: 1050, touchCount: 1 })
  assert.equal(vMove.preventDefault, false)
  assert.equal(vMove.visual.active, false)

  const laterRight = rec.onMove({ clientX: 135, clientY: 224, timestamp: 1150, touchCount: 1 })
  assert.equal(laterRight.preventDefault, false)
  assert.equal(laterRight.visual.active, false)
  assert.equal(rec.onEnd({ timestamp: 1200 }).committed, false)
})

test('suppresses gesture when blocked, horizontally scrolled, text selected, or multi-touch', () => {
  const cases = [
    { blocked: true, hasHorizontalScroll: false, hasSelection: false, touchCount: 1 },
    { blocked: false, hasHorizontalScroll: true, hasSelection: false, touchCount: 1 },
    { blocked: false, hasHorizontalScroll: false, hasSelection: true, touchCount: 1 },
    { blocked: false, hasHorizontalScroll: false, hasSelection: false, touchCount: 2 },
  ]
  for (const flags of cases) {
    const rec = createEdgeSwipeRecognizer()
    rec.onStart({
      clientX: 12,
      clientY: 200,
      timestamp: 1000,
      originX: 0,
      target: makeTarget(),
      ...flags,
    })
    const m = rec.onMove({ clientX: 120, clientY: 200, timestamp: 1080, touchCount: flags.touchCount })
    assert.equal(m.visual.active, false)
    assert.equal(rec.onEnd({ timestamp: 1100 }).committed, false)
  }

  // Pinch-zoom mid-gesture also cancels
  const rec = createEdgeSwipeRecognizer()
  rec.onStart({
    clientX: 12,
    clientY: 200,
    timestamp: 1000,
    touchCount: 1,
    originX: 0,
    blocked: false,
    hasHorizontalScroll: false,
    hasSelection: false,
    target: makeTarget(),
  })
  assert.equal(rec.onMove({ clientX: 50, clientY: 200, timestamp: 1050, touchCount: 1 }).visual.active, true)
  assert.equal(rec.onMove({ clientX: 80, clientY: 200, timestamp: 1090, touchCount: 2 }).visual.active, false)
  assert.equal(rec.onEnd({ timestamp: 1120 }).committed, false)
})

test('attachEdgeSwipeToDocument handles full lifecycle, modal suppression, and cleanup', () => {
  type Listener = (e: any) => void
  const listeners = new Map<string, Set<Listener>>()
  let modalOpen = false

  const fakeDoc = {
    addEventListener(type: string, fn: Listener) {
      if (!listeners.has(type)) listeners.set(type, new Set())
      listeners.get(type)!.add(fn)
    },
    removeEventListener(type: string, fn: Listener) {
      listeners.get(type)?.delete(fn)
    },
    querySelector(sel: string) {
      if (sel === '[data-wd-modal="true"]' && modalOpen) return {}
      return null
    },
    getSelection() {
      return { isCollapsed: true, toString: () => '' }
    },
  } as unknown as Document

  const emit = (type: string, event: any) => {
    for (const fn of listeners.get(type) ?? []) fn(event)
  }

  let runCount = 0
  const visuals: EdgeSwipeVisualState[] = []
  const detach = attachEdgeSwipeToDocument(fakeDoc, {
    getTarget: () => ({ label: '返回收件箱', run: () => { runCount += 1 } }),
    getOriginX: () => 0,
    getIndicatorOriginX: () => 280,
    modalCheckDoc: fakeDoc,
    onVisualChange: (v) => visuals.push(v),
  })

  // Suppressed while modal is open
  modalOpen = true
  emit('touchstart', {
    touches: [{ clientX: 16, clientY: 300 }],
    timeStamp: 100,
    target: null,
  })
  let preventedModal = false
  emit('touchmove', {
    touches: [{ clientX: 110, clientY: 302 }],
    timeStamp: 180,
    cancelable: true,
    preventDefault: () => { preventedModal = true },
  })
  emit('touchend', { timeStamp: 210 })
  assert.equal(preventedModal, false)
  assert.equal(runCount, 0)

  // Works cleanly once modal closes
  modalOpen = false
  emit('touchstart', {
    touches: [{ clientX: 16, clientY: 300 }],
    timeStamp: 500,
    target: null,
  })
  let prevented = false
  emit('touchmove', {
    touches: [{ clientX: 112, clientY: 304 }],
    timeStamp: 590,
    cancelable: true,
    preventDefault: () => { prevented = true },
  })
  emit('touchend', { timeStamp: 640 })
  assert.equal(prevented, true)
  assert.equal(runCount, 1)
  assert.equal(visuals.some((v) => v.active && v.originX === 280 && v.label === '返回收件箱'), true)
  assert.equal(visuals.at(-1)?.active, false)

  // Cleanup detaches all listeners
  detach()
  for (const set of listeners.values()) {
    assert.equal(set.size, 0)
  }
})
