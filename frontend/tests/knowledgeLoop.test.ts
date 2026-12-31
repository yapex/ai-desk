import assert from 'node:assert/strict'
import test from 'node:test'

import {
  classifyInboxChannel,
  computeClusterSummary,
  filterAndSortCards,
  filterInboxDocsByChannel,
  formatCardKindBadge,
  formatLoopJobLabel,
  formatNoveltyBadge,
  formatRecommendedActionLabel,
  mergeUpdatedInboxDoc,
} from '../src/utils/knowledgeLoop.ts'
import type { InboxDoc, KnowledgeCardItemData } from '../src/types/index.ts'

function makeDoc(overrides: Partial<InboxDoc>): InboxDoc {
  return {
    doc_id: 'doc1',
    title: '默认标题',
    format: 'markdown',
    source_key: null,
    source_hint: null,
    thread_id: null,
    thread_link: null,
    question_count: 0,
    pinned: false,
    byte_size: 100,
    created_at: 1,
    updated_at: 1,
    last_opened_at: 1,
    last_asked_at: null,
    last_interacted_at: 1,
    backend: 't3',
    backend_meta: null,
    review_status: 'pending',
    ingested_wiki_id: '',
    ingested_run_id: '',
    ingested_paths: [],
    ingested_at: null,
    ingest_meta: null,
    url_path: '/d/doc1',
    raw_url: '/d/doc1/raw',
    ...overrides,
  }
}

const SAMPLE_CARDS: KnowledgeCardItemData[] = [
  {
    wiki_id: 'yapex_ob',
    wiki_name: '投研主库',
    is_linked: false,
    rel_path: 'concepts/护城河.md',
    title: '护城河',
    kind: 'concept',
    page_type: 'concept',
    is_unclassified: false,
    updated: '2026-12-01',
    created: '2026-08-01',
    summary: '结构性竞争优势保护长期超额回报',
    tags: ['moat'],
    topic_cluster: '护城河与竞争壁垒',
    verdict: 'useful',
    manual_use_count: 2,
    rag_hit_count: 3,
    backlink_count: 4,
    outlet_score: 16,
    applicable_targets: ['腾讯控股'],
    last_sprouted_at: '',
    last_used_at: '2026-12-20',
    open_note_count: 0,
  },
  {
    wiki_id: 'yapex_ob',
    wiki_name: '投研主库',
    is_linked: false,
    rel_path: 'raw/ideas/未分类/规模经济.md',
    title: '规模经济是局部的',
    kind: 'unmined_spark',
    page_type: 'daily',
    is_unclassified: true,
    updated: '2026-09-01',
    created: '2026-09-01',
    summary: '密度胜过全国摊大饼',
    tags: [],
    topic_cluster: '商业模式与规模效应',
    verdict: 'normal',
    manual_use_count: 0,
    rag_hit_count: 0,
    backlink_count: 0,
    outlet_score: 0,
    applicable_targets: [],
    last_sprouted_at: '',
    last_used_at: '',
    open_note_count: 1,
  },
  {
    wiki_id: 'yapex_ob',
    wiki_name: '投研主库',
    is_linked: false,
    rel_path: 'raw/ideas/未分类/废弃卡.md',
    title: '废弃卡',
    kind: 'unmined_spark',
    page_type: 'daily',
    is_unclassified: true,
    updated: '2026-05-01',
    created: '2026-05-01',
    summary: '不要再推送',
    tags: [],
    topic_cluster: '商业模式与规模效应',
    verdict: 'dismissed',
    manual_use_count: 0,
    rag_hit_count: 0,
    backlink_count: 0,
    outlet_score: 0,
    applicable_targets: [],
    last_sprouted_at: '',
    last_used_at: '',
    open_note_count: 0,
  },
]

test('classifyInboxChannel recognizes explicit loop_channel and fallback hints', () => {
  assert.equal(classifyInboxChannel(makeDoc({ ingest_meta: { loop_channel: 'primary_watch' } })), 'primary_watch')
  assert.equal(classifyInboxChannel(makeDoc({ source_hint: '一手信息追踪' })), 'primary_watch')
  assert.equal(classifyInboxChannel(makeDoc({ title: '[一手追踪] 腾讯控股（00700.HK）· 2026-12-31' })), 'primary_watch')
  assert.equal(classifyInboxChannel(makeDoc({ ingest_meta: { loop_channel: 'sprout' } })), 'sprout')
  assert.equal(classifyInboxChannel(makeDoc({ source_hint: '聚类催熟' })), 'mature')
  assert.equal(classifyInboxChannel(makeDoc({ source_hint: '夜间自动沉淀' })), 'curate')
  assert.equal(classifyInboxChannel(makeDoc({ title: '🔴 [冲突裁决] 腾讯 vs 新证据' })), 'conflict')
  assert.equal(classifyInboxChannel(makeDoc({ title: '外部公众号文章' })), 'external')
})

test('filterInboxDocsByChannel filters accurately', () => {
  const docs = [
    makeDoc({ doc_id: 'a', ingest_meta: { loop_channel: 'sprout' } }),
    makeDoc({ doc_id: 'b', source_hint: '夜间自动沉淀' }),
    makeDoc({ doc_id: 'c', title: '普通文章' }),
    makeDoc({ doc_id: 'p', ingest_meta: { loop_channel: 'primary_watch' } }),
  ]
  assert.equal(filterInboxDocsByChannel(docs, 'all').length, 4)
  assert.deepEqual(filterInboxDocsByChannel(docs, 'primary_watch').map((d) => d.doc_id), ['p'])
  assert.deepEqual(filterInboxDocsByChannel(docs, 'sprout').map((d) => d.doc_id), ['a'])
  assert.deepEqual(filterInboxDocsByChannel(docs, 'curate').map((d) => d.doc_id), ['b'])
  assert.deepEqual(filterInboxDocsByChannel(docs, 'external').map((d) => d.doc_id), ['c'])
})

test('format badges and labels return concise Chinese descriptions', () => {
  assert.match(formatNoveltyBadge('incremental').label, /新增量/)
  assert.match(formatNoveltyBadge('duplicate').label, /已有/)
  assert.match(formatNoveltyBadge('conflict').label, /冲突/)
  assert.match(formatCardKindBadge('entity_verdict').label, /判定/)
  assert.match(formatCardKindBadge('unmined_spark').label, /碎片/)
  assert.match(formatRecommendedActionLabel('merge_live'), /并入/)
  assert.match(formatLoopJobLabel('daily_sprout'), /发芽/)
  assert.match(formatLoopJobLabel('cluster_mature'), /催熟/)
  assert.match(formatLoopJobLabel('conflict_scan'), /冲突/)
  assert.match(formatLoopJobLabel('primary_watch'), /一手信息追踪/)
})

test('filterAndSortCards and computeClusterSummary exclude dismissed when active', () => {
  const active = filterAndSortCards(SAMPLE_CARDS, { verdict: 'active', sort: 'outlet' })
  assert.deepEqual(active.map((c) => c.title), ['护城河', '规模经济是局部的'])

  const dormant = filterAndSortCards(SAMPLE_CARDS, { verdict: 'active', sort: 'dormant' })
  assert.equal(dormant[0].title, '规模经济是局部的')

  const unclass = filterAndSortCards(SAMPLE_CARDS, { verdict: 'active', kind: 'unclassified' })
  assert.deepEqual(unclass.map((c) => c.title), ['规模经济是局部的'])

  const byQ = filterAndSortCards(SAMPLE_CARDS, { verdict: 'all', q: '腾讯' })
  assert.deepEqual(byQ.map((c) => c.title), ['护城河'])

  const summary = computeClusterSummary(SAMPLE_CARDS)
  assert.deepEqual(summary, [
    { name: '商业模式与规模效应', count: 1 },
    { name: '护城河与竞争壁垒', count: 1 },
  ])
})

test('mergeUpdatedInboxDoc preserves loaded body on metadata-only updates', () => {
  const loaded = makeDoc({
    doc_id: 'doc-1',
    updated_at: 100,
    markdown_content: '# 原文标题\n\n这是完整正文内容。',
    context_text: '这是完整上下文文本。',
    ingest_meta: { source_url: 'https://example.com' },
  })
  const triagePatch = makeDoc({
    doc_id: 'doc-1',
    updated_at: 200,
    ingest_meta: {
      source_url: 'https://example.com',
      triage: { novelty: 'incremental', topic_cluster: '护城河与竞争壁垒' },
    },
  })

  const merged = mergeUpdatedInboxDoc(loaded, triagePatch)
  assert.ok(merged)
  assert.equal(merged.updated_at, 200)
  assert.deepEqual(merged.ingest_meta, triagePatch.ingest_meta)
  assert.equal(merged.markdown_content, '# 原文标题\n\n这是完整正文内容。')
  assert.equal(merged.context_text, '这是完整上下文文本。')
})

test('mergeUpdatedInboxDoc preserves loaded body when patch fields are explicitly null', () => {
  const loaded = makeDoc({
    doc_id: 'doc-1',
    markdown_content: '正文保留',
    context_text: '上下文保留',
  })
  const nullPatch = makeDoc({
    doc_id: 'doc-1',
    updated_at: 300,
    markdown_content: null,
  })
  const merged = mergeUpdatedInboxDoc(loaded, nullPatch)
  assert.ok(merged)
  assert.equal(merged.updated_at, 300)
  assert.equal(merged.markdown_content, '正文保留')
  assert.equal(merged.context_text, '上下文保留')
})

test('mergeUpdatedInboxDoc replaces body when patch includes a non-null string', () => {
  const loaded = makeDoc({
    doc_id: 'doc-1',
    markdown_content: '旧正文',
    context_text: '旧上下文',
  })
  const fullUpdate = makeDoc({
    doc_id: 'doc-1',
    markdown_content: '整理后的新正文',
    context_text: '整理后的新上下文',
  })
  const merged = mergeUpdatedInboxDoc(loaded, fullUpdate)
  assert.ok(merged)
  assert.equal(merged.markdown_content, '整理后的新正文')
  assert.equal(merged.context_text, '整理后的新上下文')
})

test('mergeUpdatedInboxDoc ignores stale updates when closed or switched to another doc', () => {
  const other = makeDoc({
    doc_id: 'doc-2',
    markdown_content: '另一篇正文',
  })
  const stalePatch = makeDoc({
    doc_id: 'doc-1',
    updated_at: 999,
  })
  assert.equal(mergeUpdatedInboxDoc(null, stalePatch), null)
  assert.equal(mergeUpdatedInboxDoc(other, stalePatch), other)
})
