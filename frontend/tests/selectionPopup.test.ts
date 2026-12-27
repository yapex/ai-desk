import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

import {
  isEventInsideElement,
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
