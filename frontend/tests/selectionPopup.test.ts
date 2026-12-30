import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

import {
  formatModalSelectionActionLabel,
  isEditableSelectionNode,
  isEventInsideElement,
  normalizeSelectionQuote,
  resolveTapSelectionQuote,
  shouldDismissSelectionPopup,
} from '../src/utils/selectionPopup.ts'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const componentsDir = path.resolve(__dirname, '../src/components')

test('shouldDismissSelectionPopup suppresses collapse dismissal while interacting with popup', () => {
  assert.equal(
    shouldDismissSelectionPopup({ isCollapsed: true, isInteractingWithPopup: true }),
    false
  )
  assert.equal(
    shouldDismissSelectionPopup({ isCollapsed: true, isInteractingWithPopup: false }),
    true
  )
  assert.equal(
    shouldDismissSelectionPopup({ isCollapsed: false, isInteractingWithPopup: false }),
    false
  )
  assert.equal(
    shouldDismissSelectionPopup({ isCollapsed: false, isInteractingWithPopup: true }),
    false
  )
})

test('isEventInsideElement detects nodes inside container and handles null safely', () => {
  const insideNode = { id: 'child' }
  const outsideNode = { id: 'outside' }
  const container = {
    contains: (node: unknown) => node === insideNode,
  }
  assert.equal(isEventInsideElement(container, insideNode), true)
  assert.equal(isEventInsideElement(container, outsideNode), false)
  assert.equal(isEventInsideElement(container, null), false)
  assert.equal(isEventInsideElement(null, insideNode), false)
})

test('all four selection popups prevent default on mousedown so clicks survive selectionchange', () => {
  const checks: { file: string; marker: string }[] = [
    { file: 'PageView.tsx', marker: '{desktopPopup && (' },
    { file: 'InboxView.tsx', marker: '{activeDoc && selectionPopup && (' },
    { file: 'FilingViewer.tsx', marker: '{selectionPopup && (' },
    { file: 'ResearchReportView.tsx', marker: '{selectionText && (' },
  ]

  for (const { file, marker } of checks) {
    const src = fs.readFileSync(path.join(componentsDir, file), 'utf-8')
    const idx = src.indexOf(marker)
    assert.notEqual(idx, -1, `${file} missing popup marker: ${marker}`)
    const snippet = src.slice(idx, idx + 450)
    assert.match(
      snippet,
      /onMouseDown=\{\(e\)\s*=>\s*\{?[\s\S]*?e\.preventDefault\(\)/,
      `${file} selection popup must call e.preventDefault() in onMouseDown`
    )
  }
})

test('normalizeSelectionQuote trims, drops short selections, and caps length', () => {
  assert.equal(normalizeSelectionQuote('   '), '')
  assert.equal(normalizeSelectionQuote('a'), '')
  assert.equal(normalizeSelectionQuote(' 营收 '), '营收')
  assert.equal(normalizeSelectionQuote('甲'.repeat(1300)).length, 1200)
})

test('isEditableSelectionNode detects editable controls and text nodes inside them', () => {
  assert.equal(isEditableSelectionNode(null), false)
  assert.equal(isEditableSelectionNode(undefined), false)
  assert.equal(
    isEditableSelectionNode({
      nodeType: 3,
      parentElement: {
        nodeType: 1,
        tagName: 'P',
        isContentEditable: false,
        closest: () => null,
      },
    }),
    false
  )
  assert.equal(isEditableSelectionNode({ nodeType: 1, tagName: 'INPUT' }), true)
  assert.equal(isEditableSelectionNode({ nodeType: 1, tagName: 'textarea' }), true)
  assert.equal(isEditableSelectionNode({ nodeType: 1, tagName: 'SELECT' }), true)
  assert.equal(
    isEditableSelectionNode({ nodeType: 1, tagName: 'DIV', isContentEditable: true }),
    true
  )
  assert.equal(
    isEditableSelectionNode({
      nodeType: 3,
      parentElement: {
        nodeType: 1,
        tagName: 'SPAN',
        closest: (selector: string) => (selector.includes('textarea') ? {} : null),
      },
    }),
    true
  )
})

test('resolveTapSelectionQuote prefers live selection and falls back within window', () => {
  assert.equal(
    resolveTapSelectionQuote({
      liveSelection: ' 现金流折现 ',
      saved: { text: '旧选区', ts: 1000 },
      nowMs: 1200,
    }),
    '现金流折现'
  )
  assert.equal(
    resolveTapSelectionQuote({
      liveSelection: '',
      saved: { text: '毛利率提升', ts: 1000 },
      nowMs: 1800,
    }),
    '毛利率提升'
  )
  assert.equal(
    resolveTapSelectionQuote({
      liveSelection: '',
      saved: { text: '毛利率提升', ts: 1000 },
      nowMs: 1801,
    }),
    ''
  )
  assert.equal(
    resolveTapSelectionQuote({
      liveSelection: '',
      saved: { text: '毛利率提升', ts: 2000 },
      nowMs: 1999,
    }),
    ''
  )
})

test('formatModalSelectionActionLabel formats empty and non-empty quote labels', () => {
  assert.equal(formatModalSelectionActionLabel(''), '引用选中追问')
  assert.equal(formatModalSelectionActionLabel('毛利率'), '引用选中追问 (3字)')
})

test('UnifiedDeskModal in-modal selection bars guard mousedown, touch collapse, and sync focus', () => {
  const src = fs.readFileSync(path.join(componentsDir, 'UnifiedDeskModal.tsx'), 'utf-8')

  const touchMarker = '{modalLayout.useTouchFab && modalTouchSelection && !mobileHistoryOpen && ('
  const touchIdx = src.indexOf(touchMarker)
  assert.notEqual(touchIdx, -1, 'UnifiedDeskModal missing modalTouchSelection bar marker')
  const touchSnippet = src.slice(touchIdx, touchIdx + 900)
  assert.match(
    touchSnippet,
    /onPointerDown=\{\(\)\s*=>\s*\{[\s\S]*?modalPopupInteractingRef\.current\s*=\s*true/,
    'modalTouchSelection bar must set modalPopupInteractingRef.current = true on pointerdown'
  )
  assert.match(
    touchSnippet,
    /onMouseDown=\{\(e\)\s*=>\s*\{?[\s\S]*?e\.preventDefault\(\)/,
    'modalTouchSelection bar must call e.preventDefault() in onMouseDown'
  )

  const desktopMarker = '{!modalLayout.useTouchFab && modalDesktopPopup && ('
  const desktopIdx = src.indexOf(desktopMarker)
  assert.notEqual(desktopIdx, -1, 'UnifiedDeskModal missing modalDesktopPopup marker')
  const desktopSnippet = src.slice(desktopIdx, desktopIdx + 600)
  assert.match(
    desktopSnippet,
    /onMouseDown=\{\(e\)\s*=>\s*\{?[\s\S]*?e\.preventDefault\(\)/,
    'modalDesktopPopup must call e.preventDefault() in onMouseDown'
  )

  const applyMarker = 'const handleApplyModalSelectionQuote'
  const applyIdx = src.indexOf(applyMarker)
  assert.notEqual(applyIdx, -1, 'UnifiedDeskModal missing handleApplyModalSelectionQuote')
  const applySnippet = src.slice(applyIdx, applyIdx + 550)
  assert.match(
    applySnippet,
    /composerInputRef\.current\?\.focus\(\)/,
    'handleApplyModalSelectionQuote must call composerInputRef.current?.focus() synchronously'
  )
  assert.doesNotMatch(
    applySnippet,
    /setTimeout\([\s\S]*composerInputRef\.current\?\.focus\(\)/,
    'handleApplyModalSelectionQuote must not defer focus() inside setTimeout'
  )
})
