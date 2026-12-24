import assert from 'node:assert/strict'
import test from 'node:test'
import {
  DEFAULT_INBOX_STATUS_FILTER,
  formatBatchActionResult,
  invertVisibleSelection,
  pruneSelectedIds,
  summarizeBatchSelection,
  toggleDocSelection,
  toggleSelectAllVisible,
} from '../src/utils/inboxBatch.ts'

const DOCS = [
  { doc_id: 'd1', review_status: 'pending' as const, pinned: false, question_count: 0 },
  { doc_id: 'd2', review_status: 'pending' as const, pinned: true, question_count: 2 },
  { doc_id: 'd3', review_status: 'rejected' as const, pinned: false, question_count: 0 },
  { doc_id: 'd4', review_status: 'ingested' as const, pinned: true, question_count: 1 },
]

test('pruneSelectedIds removes hidden ids, dedupes, and preserves visible order', () => {
  const visibleIds = ['d1', 'd2', 'd3']
  assert.deepEqual(pruneSelectedIds(['d4', 'd3', 'd1', 'd3', 'ghost'], visibleIds), ['d1', 'd3'])
  assert.deepEqual(pruneSelectedIds([], visibleIds), [])
  assert.deepEqual(pruneSelectedIds(['d1'], []), [])
})

test('toggleDocSelection supports single click, shift range select/deselect, and stale anchor fallback', () => {
  const visibleIds = ['d1', 'd2', 'd3', 'd4']

  // Single click toggle on / off
  assert.deepEqual(toggleDocSelection([], 'd2', visibleIds, null, false), {
    selectedIds: ['d2'],
    anchorId: 'd2',
  })
  assert.deepEqual(toggleDocSelection(['d2', 'd3'], 'd2', visibleIds, 'd2', false), {
    selectedIds: ['d3'],
    anchorId: 'd2',
  })

  // Shift+click when target is NOT selected -> select entire inclusive range
  assert.deepEqual(toggleDocSelection(['d1'], 'd3', visibleIds, 'd1', true), {
    selectedIds: ['d1', 'd2', 'd3'],
    anchorId: 'd1',
  })
  // Reverse direction Shift+click
  assert.deepEqual(toggleDocSelection(['d4'], 'd2', visibleIds, 'd4', true), {
    selectedIds: ['d2', 'd3', 'd4'],
    anchorId: 'd4',
  })

  // Shift+click when target IS already selected -> deselect entire inclusive range
  assert.deepEqual(toggleDocSelection(['d1', 'd2', 'd3', 'd4'], 'd3', visibleIds, 'd1', true), {
    selectedIds: ['d4'],
    anchorId: 'd1',
  })

  // Anchor not in visible list -> falls back to single toggle
  assert.deepEqual(toggleDocSelection(['d1'], 'd3', visibleIds, 'gone', true), {
    selectedIds: ['d1', 'd3'],
    anchorId: 'd3',
  })
})

test('toggleSelectAllVisible and invertVisibleSelection handle empty, partial, and full states', () => {
  assert.deepEqual(toggleSelectAllVisible([], []), [])
  assert.deepEqual(toggleSelectAllVisible([], ['d1', 'd2', 'd3']), ['d1', 'd2', 'd3'])
  assert.deepEqual(toggleSelectAllVisible(['d1'], ['d1', 'd2', 'd3']), ['d1', 'd2', 'd3'])
  assert.deepEqual(toggleSelectAllVisible(['d1', 'd2', 'd3'], ['d1', 'd2', 'd3']), [])

  assert.deepEqual(invertVisibleSelection(['d1', 'd3'], ['d1', 'd2', 'd3', 'd4']), ['d2', 'd4'])
  assert.deepEqual(invertVisibleSelection([], ['d1', 'd2']), ['d1', 'd2'])
  assert.deepEqual(invertVisibleSelection(['d1', 'd2'], ['d1', 'd2']), [])
})

test('summarizeBatchSelection partitions statuses, pin states, ingest eligibility, and QA notes', () => {
  const empty = summarizeBatchSelection(DOCS, [])
  assert.equal(empty.total, 0)
  assert.equal(empty.allVisibleSelected, false)
  assert.equal(empty.someVisibleSelected, false)
  assert.equal(empty.hasQaNotes, false)

  const partial = summarizeBatchSelection(DOCS, ['d1', 'd2', 'd3', 'd4', 'ghost'])
  assert.equal(partial.total, 4)
  assert.deepEqual(partial.pendingIds, ['d1', 'd2'])
  assert.deepEqual(partial.rejectedIds, ['d3'])
  assert.deepEqual(partial.ingestedIds, ['d4'])
  assert.deepEqual(partial.eligibleIngestIds, ['d1', 'd2', 'd3'])
  assert.deepEqual(partial.pinnedIds, ['d2', 'd4'])
  assert.deepEqual(partial.unpinnedIds, ['d1', 'd3'])
  assert.equal(partial.allVisibleSelected, true)
  assert.equal(partial.someVisibleSelected, false)
  assert.equal(partial.hasQaNotes, true)

  const some = summarizeBatchSelection(DOCS, ['d1', 'd3'])
  assert.equal(some.total, 2)
  assert.equal(some.allVisibleSelected, false)
  assert.equal(some.someVisibleSelected, true)
  assert.equal(some.hasQaNotes, false)
})

test('formatBatchActionResult formats messages with skipped and failed counts', () => {
  assert.equal(
    formatBatchActionResult({ action: 'delete', succeeded: 3, skipped: 0, failed: 0 }),
    '已删除 3 篇稿件'
  )
  assert.equal(
    formatBatchActionResult({ action: 'pin', succeeded: 2, skipped: 1, failed: 0 }),
    '已置顶 2 篇稿件（跳过 1 篇）'
  )
  assert.equal(
    formatBatchActionResult({ action: 'unpin', succeeded: 1, skipped: 0, failed: 1 }),
    '已取消置顶 1 篇稿件（失败 1 篇）'
  )
  assert.equal(
    formatBatchActionResult({
      action: 'set_status',
      review_status: 'rejected',
      succeeded: 2,
      skipped: 1,
      failed: 1,
    }),
    '已标记暂不入库 2 篇稿件（跳过 1 篇，失败 1 篇）'
  )
  assert.equal(
    formatBatchActionResult({
      action: 'set_status',
      review_status: 'pending',
      succeeded: 2,
      skipped: 0,
      failed: 0,
    }),
    '已恢复待审 2 篇稿件'
  )
  assert.equal(
    formatBatchActionResult({ action: 'ingest', succeeded: 2, skipped: 1, failed: 1 }),
    '已入库 2 篇稿件（跳过 1 篇，失败 1 篇）'
  )
})

test('DEFAULT_INBOX_STATUS_FILTER defaults to pending instead of all', () => {
  assert.equal(DEFAULT_INBOX_STATUS_FILTER, 'pending')
})
