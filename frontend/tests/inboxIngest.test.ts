import assert from 'node:assert/strict'
import test from 'node:test'
import {
  formatIngestSuccessToast,
  pickPrimaryIngestedPath,
  resolveDefaultIngestWikiId,
  shouldAutoExecuteInboxIngest,
} from '../src/utils/inboxIngest.ts'

test('shouldAutoExecuteInboxIngest auto-executes single writable doc and keeps modal for multi-item bundles', () => {
  assert.equal(
    shouldAutoExecuteInboxIngest({ items: [{ id: 'single_doc' }], to_write: [{ target_rel_path: 'raw/公众号文章/a.md' }] }),
    true
  )
  assert.equal(
    shouldAutoExecuteInboxIngest({ items: [], to_write: [{ target_rel_path: 'raw/ideas/精读/a.md' }] }),
    true
  )
  assert.equal(
    shouldAutoExecuteInboxIngest({ items: [{ id: 'p1' }, { id: 'p2' }], to_write: [{ target_rel_path: 'a.md' }] }),
    false
  )
  assert.equal(
    shouldAutoExecuteInboxIngest({ items: [{ id: 'single_doc' }], to_write: [] }),
    false
  )
  assert.equal(shouldAutoExecuteInboxIngest(null), false)
})

test('resolveDefaultIngestWikiId prefers yapex_ob, then activeWikiId, then first wiki', () => {
  const wikis = [{ id: 'buffett' }, { id: 'yapex_ob' }]
  assert.equal(resolveDefaultIngestWikiId(wikis, 'buffett'), 'yapex_ob')
  assert.equal(resolveDefaultIngestWikiId([{ id: 'buffett' }, { id: 'other' }], 'other'), 'other')
  assert.equal(resolveDefaultIngestWikiId([{ id: 'buffett' }], 'missing'), 'buffett')
  assert.equal(resolveDefaultIngestWikiId([], 'active'), 'active')
})

test('pickPrimaryIngestedPath skips index, logs, and archived files', () => {
  assert.equal(
    pickPrimaryIngestedPath([
      'index.md',
      'log.md',
      'wiki/log.md',
      'raw/reports/腾讯/_archive/old.md',
      'raw/公众号文章/泡泡玛特.md',
    ]),
    'raw/公众号文章/泡泡玛特.md'
  )
  assert.equal(pickPrimaryIngestedPath(['index.md', 'log.md']), '')
  assert.equal(pickPrimaryIngestedPath([]), '')
})

test('formatIngestSuccessToast formats clean path and warns on lint regression', () => {
  assert.equal(
    formatIngestSuccessToast(
      { target_paths: ['raw/公众号文章/泡泡玛特.md', 'index.md'], lint_report: { regressed: false } },
      '泡泡玛特'
    ),
    '已入库：raw/公众号文章/泡泡玛特.md'
  )
  assert.equal(
    formatIngestSuccessToast(
      { target_paths: ['index.md'], lint_report: { regressed: false } },
      '泡泡玛特'
    ),
    '已入库：泡泡玛特'
  )
  const warnText = formatIngestSuccessToast(
    { target_paths: ['raw/公众号文章/泡泡玛特.md'], lint_report: { regressed: true } },
    '泡泡玛特'
  )
  assert.ok(warnText.includes('⚠️'))
  assert.ok(warnText.includes('raw/公众号文章/泡泡玛特.md'))
})
