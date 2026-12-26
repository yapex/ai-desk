import assert from 'node:assert/strict'
import test from 'node:test'
import {
  formatTrackingStatusBadge,
  parseQuickPriceLines,
  sortTrackingItems,
} from '../src/utils/portfolioTrackerUi.ts'

test('formatTrackingStatusBadge normalizes 5-state and item statuses', () => {
  assert.deepEqual(formatTrackingStatusBadge('triggered'), { label: '触发', tone: 'danger' })
  assert.deepEqual(formatTrackingStatusBadge('watch'), { label: '领先预警', tone: 'warn' })
  assert.deepEqual(formatTrackingStatusBadge('confirmed'), { label: '强确认', tone: 'ok' })
  assert.deepEqual(formatTrackingStatusBadge('expired'), { label: '已过期', tone: 'muted' })
})

test('parseQuickPriceLines parses ASCII and full-width separators and drops invalid tokens', () => {
  const res = parseQuickPriceLines('击球线:375, 公平上限：415; bad_token, 零:-1')
  assert.equal(res.length, 2)
  assert.deepEqual(
    res.map((x) => [x.action, x.threshold]),
    [
      ['击球线', 375],
      ['公平上限', 415],
    ]
  )
})

test('sortTrackingItems puts overdue open items first, then upcoming due, then closed', () => {
  const sorted = sortTrackingItems(
    [
      { id: 'A-3', status: 'done', due: '2026-01-01' },
      { id: 'A-2', status: 'open', due: '2027-02-01' },
      { id: 'A-1', status: 'open', due: '2026-12-01' },
      { id: 'A-4', status: 'open', due: null },
    ],
    '2026-12-26'
  )
  assert.deepEqual(
    sorted.map((x) => x.id),
    ['A-1', 'A-2', 'A-4', 'A-3']
  )
})
