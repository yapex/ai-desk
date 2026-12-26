import assert from 'node:assert/strict'
import test from 'node:test'

import {
  filterActivityItems,
  formatActionBadge,
  groupActivityByDate,
  isEntryPagePath,
  sliceVisibleActivityItems,
} from '../src/utils/wikiActivity.ts'
import type { WikiActivityItem } from '../src/types/index.ts'

const SAMPLE_ITEMS: WikiActivityItem[] = [
  {
    rel_path: 'entities/腾讯控股.md',
    title: '腾讯控股',
    page_type: 'entity',
    folder: 'entities',
    date: '2026-12-25',
    action: 'update',
    is_raw: false,
    source: 'log',
  },
  {
    rel_path: 'raw/ideas/笔记1.md',
    title: '笔记1',
    page_type: 'daily',
    folder: 'raw/ideas',
    date: '2026-12-25',
    action: 'create',
    is_raw: true,
    source: 'log',
  },
  {
    rel_path: 'research/携程结构.md',
    title: '携程结构',
    page_type: 'research',
    folder: 'research',
    date: '2026-12-23',
    action: 'create',
    is_raw: false,
    source: 'git',
  },
]

test('isEntryPagePath normalizes leading ./ and casing', () => {
  assert.equal(isEntryPagePath('index.md', 'index.md'), true)
  assert.equal(isEntryPagePath('./INDEX.md', 'index.md'), true)
  assert.equal(isEntryPagePath('index.md'), true)
  assert.equal(isEntryPagePath('wiki/research/index.md', 'index.md'), false)
  assert.equal(isEntryPagePath('entities/腾讯控股.md', 'index.md'), false)
  assert.equal(isEntryPagePath('home.md', './HOME.md'), true)
})

test('filterActivityItems filters live vs all items cleanly', () => {
  assert.equal(filterActivityItems(SAMPLE_ITEMS, 'all').length, 3)
  const live = filterActivityItems(SAMPLE_ITEMS, 'live')
  assert.deepEqual(
    live.map((x) => x.rel_path),
    ['entities/腾讯控股.md', 'research/携程结构.md']
  )
})

test('groupActivityByDate groups items by date descending preserving order', () => {
  const groups = groupActivityByDate([SAMPLE_ITEMS[2], SAMPLE_ITEMS[0], SAMPLE_ITEMS[1]])
  assert.deepEqual(
    groups.map((g) => g.date),
    ['2026-12-25', '2026-12-23']
  )
  assert.deepEqual(
    groups[0].items.map((x) => x.rel_path),
    ['entities/腾讯控股.md', 'raw/ideas/笔记1.md']
  )
  assert.deepEqual(
    groups[1].items.map((x) => x.rel_path),
    ['research/携程结构.md']
  )
})

test('sliceVisibleActivityItems collapses beyond limit and computes hiddenCount', () => {
  const collapsed = sliceVisibleActivityItems(SAMPLE_ITEMS, false, 2)
  assert.equal(collapsed.visible.length, 2)
  assert.equal(collapsed.hiddenCount, 1)

  const expanded = sliceVisibleActivityItems(SAMPLE_ITEMS, true, 2)
  assert.equal(expanded.visible.length, 3)
  assert.equal(expanded.hiddenCount, 0)
})

test('formatActionBadge maps create and update actions to Chinese labels', () => {
  assert.equal(formatActionBadge('create').label, '新增')
  assert.equal(formatActionBadge('update').label, '更新')
})
