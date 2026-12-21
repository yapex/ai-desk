import assert from 'node:assert/strict'
import test from 'node:test'
import {
  formatCoarseSelectionFabLabel,
  formatResearchStatusLabel,
  getInitialAiDeskOpen,
  resolveActiveBackgroundSummary,
  resolveAiDeskContext,
  resolveAiDeskPresentation,
} from '../src/utils/aiDeskLayout.ts'
import { sanitizeTaskRoutes } from '../src/utils/settingsProfiles.ts'
import type { DraftProfile } from '../src/utils/settingsProfiles.ts'

test('getInitialAiDeskOpen defaults to closed so reading canvas stays full-width', () => {
  assert.equal(getInitialAiDeskOpen(1920), false)
  assert.equal(getInitialAiDeskOpen(1440), false)
  assert.equal(getInitialAiDeskOpen(1280), false)
  assert.equal(getInitialAiDeskOpen(1024), false)
  assert.equal(getInitialAiDeskOpen(390), false)
})

test('resolveAiDeskContext supports wiki, inbox doc, and filing scopes', () => {
  const wikiCtx = resolveAiDeskContext({
    activeTab: 'wiki',
    activeWikiId: 'yapex_ob',
    activeWikiName: 'Yapex OB',
    currentPath: 'entities/腾讯控股.md',
    pageTitle: '腾讯控股',
    activeInboxDoc: null,
    activeFiling: null,
    filingPageNumber: 0,
  })
  assert.equal(wikiCtx.available, true)
  assert.equal(wikiCtx.scopeType, 'wiki')
  assert.equal(wikiCtx.scopeId, 'yapex_ob')
  assert.equal(wikiCtx.scopeLabel, 'Yapex OB')
  assert.equal(wikiCtx.currentPagePath, 'entities/腾讯控股.md')
  assert.equal(wikiCtx.threadListPagePath, undefined)
  assert.equal(wikiCtx.wikiIdForCrossCheck, undefined)

  const inboxDocCtx = resolveAiDeskContext({
    activeTab: 'inbox',
    activeWikiId: 'yapex_ob',
    activeWikiName: 'Yapex OB',
    currentPath: 'entities/腾讯控股.md',
    pageTitle: '腾讯控股',
    activeInboxDoc: { doc_id: 'doc-123', title: '研报快照' },
    activeFiling: null,
    filingPageNumber: 0,
  })
  assert.equal(inboxDocCtx.available, true)
  assert.equal(inboxDocCtx.scopeType, 'inbox')
  assert.equal(inboxDocCtx.scopeId, 'doc-123')
  assert.equal(inboxDocCtx.currentPagePath, 'doc-123')
  assert.equal(inboxDocCtx.wikiIdForCrossCheck, 'yapex_ob')

  const inboxListCtx = resolveAiDeskContext({
    activeTab: 'inbox',
    activeWikiId: 'yapex_ob',
    activeWikiName: 'Yapex OB',
    currentPath: '',
    activeInboxDoc: null,
    activeFiling: null,
    filingPageNumber: 0,
  })
  assert.equal(inboxListCtx.available, false)
  assert.equal(inboxListCtx.scopeId, '')

  const filingPdfCtx = resolveAiDeskContext({
    activeTab: 'filings',
    activeWikiId: 'yapex_ob',
    currentPath: '',
    activeInboxDoc: null,
    activeFiling: {
      material: { rel_path: 'hk00700/2026_h1.pdf', name: '腾讯 2026 H1' },
      entityPath: 'entities/腾讯控股.md',
      entityTitle: '腾讯控股',
    },
    filingPageNumber: 12,
  })
  assert.equal(filingPdfCtx.available, true)
  assert.equal(filingPdfCtx.scopeType, 'filing')
  assert.equal(filingPdfCtx.scopeId, 'yapex_ob')
  assert.equal(filingPdfCtx.currentPagePath, 'hk00700/2026_h1.pdf')
  assert.equal(filingPdfCtx.threadListPagePath, 'hk00700/2026_h1.pdf')
  assert.deepEqual(filingPdfCtx.filingContext, {
    filingPath: 'hk00700/2026_h1.pdf',
    pageNumber: 12,
    entityPath: 'entities/腾讯控股.md',
    title: '腾讯 2026 H1',
  })

  const filingEmptyCtx = resolveAiDeskContext({
    activeTab: 'filings',
    activeWikiId: 'yapex_ob',
    currentPath: '',
    activeInboxDoc: null,
    activeFiling: null,
    filingPageNumber: 0,
  })
  assert.equal(filingEmptyCtx.available, false)
})

test('resolveAiDeskPresentation uses unified modal instead of docked-desktop sidebar', () => {
  assert.deepEqual(
    resolveAiDeskPresentation({
      available: true,
      aiOpen: true,
      viewportWidth: 1440,
      coarseSelection: '',
    }),
    {
      renderDrawer: true,
      drawerMode: 'modal',
      showMobileFab: false,
      swipeClosesAiDrawer: false,
    }
  )

  assert.deepEqual(
    resolveAiDeskPresentation({
      available: true,
      aiOpen: false,
      viewportWidth: 1024,
      coarseSelection: '',
    }),
    {
      renderDrawer: false,
      drawerMode: 'hidden',
      showMobileFab: false,
      swipeClosesAiDrawer: false,
    }
  )

  assert.deepEqual(
    resolveAiDeskPresentation({
      available: true,
      aiOpen: false,
      viewportWidth: 390,
      coarseSelection: '',
    }),
    {
      renderDrawer: false,
      drawerMode: 'hidden',
      showMobileFab: true,
      swipeClosesAiDrawer: false,
    }
  )

  assert.deepEqual(
    resolveAiDeskPresentation({
      available: true,
      aiOpen: true,
      viewportWidth: 768,
      coarseSelection: '',
    }),
    {
      renderDrawer: true,
      drawerMode: 'modal',
      showMobileFab: false,
      swipeClosesAiDrawer: true,
    }
  )

  assert.equal(
    resolveAiDeskPresentation({
      available: true,
      aiOpen: true,
      viewportWidth: 390,
      coarseSelection: '重点',
    }).showMobileFab,
    true
  )
})

test('formatCoarseSelectionFabLabel includes page number only for filing PDF pages', () => {
  assert.equal(formatCoarseSelectionFabLabel('', 'wiki'), '问库 / 检索')
  assert.equal(formatCoarseSelectionFabLabel('营收增长', 'wiki'), '引用选中提问 (4字)')
  assert.equal(formatCoarseSelectionFabLabel('营收增长', 'inbox'), '引用选中提问 (4字)')
  assert.equal(formatCoarseSelectionFabLabel('营收增长', 'filing', 12), '引用选中提问 (4字 · p.12)')
  assert.equal(formatCoarseSelectionFabLabel('营收增长', 'filing', 0), '引用选中提问 (4字)')
})

test('formatResearchStatusLabel reflects real GD stages and slow warning', () => {
  const q = formatResearchStatusLabel(
    { stage: 'queued', queue_waiting: 1, active_slots: 2, total_slots: 2 },
    14
  )
  assert.match(q.headline, /排队中/)
  assert.match(q.detail, /2\/2/)
  assert.match(q.detail, /14s/)
  assert.equal(q.canCancel, true)

  const prep = formatResearchStatusLabel({ stage: 'preparing' }, 6)
  assert.match(prep.headline, /打包/)
  assert.equal(prep.canCancel, false)

  const runFast = formatResearchStatusLabel({ stage: 'running', model: 'Neon' }, 48)
  assert.match(runFast.headline, /Neon/)
  assert.match(runFast.detail, /48s/)
  assert.equal(runFast.isSlow, false)

  const runSlow = formatResearchStatusLabel({ stage: 'running', model: 'Neon' }, 168)
  assert.equal(runSlow.isSlow, true)
  assert.match(runSlow.slowHint, /确认卡/)

  const err = formatResearchStatusLabel({ stage: 'failed', error: '超时' }, 190)
  assert.match(err.headline, /失败/)

  const cancel = formatResearchStatusLabel({ stage: 'cancelled' }, 20)
  assert.match(cancel.headline, /已取消/)
})

test('resolveActiveBackgroundSummary handles running, unread done, multiple, and idle', () => {
  assert.equal(resolveActiveBackgroundSummary([], null, []).visible, false)

  const singleRun = resolveActiveBackgroundSummary(
    [
      {
        messageId: 'm1',
        threadId: 't1',
        title: '巴菲特苹果操作复现',
        stage: 'running',
        elapsedSec: 48,
      },
    ],
    null,
    []
  )
  assert.equal(singleRun.visible, true)
  assert.equal(singleRun.level, 'running')
  assert.match(singleRun.label, /巴菲特苹果操作复现/)
  assert.match(singleRun.label, /48s/)

  const multiRun = resolveActiveBackgroundSummary(
    [
      { messageId: 'm1', threadId: 't1', title: '任务A', stage: 'running', elapsedSec: 12 },
      { messageId: 'm2', threadId: 't2', title: '任务B', stage: 'queued', elapsedSec: 5 },
    ],
    null,
    []
  )
  assert.equal(multiRun.level, 'running')
  assert.match(multiRun.label, /2 个研究任务/)

  const unreadDone = resolveActiveBackgroundSummary([], null, [{ threadId: 't9', title: '苹果查证' }])
  assert.equal(unreadDone.level, 'done')
  assert.match(unreadDone.label, /已完成/)

  const minimizedIdle = resolveActiveBackgroundSummary([], { threadId: 't3', title: '腾讯资本开支' }, [])
  assert.equal(minimizedIdle.visible, true)
  assert.equal(minimizedIdle.level, 'idle')
  assert.match(minimizedIdle.label, /腾讯资本开支/)
})

test('sanitizeTaskRoutes preserves valid 5-slot routes and clears unknown ids', () => {
  const profiles: DraftProfile[] = [
    {
      id: 'builtin-magpie-flash',
      name: 'Flash',
      protocol: 'openai_compatible',
      template_id: 'magpie',
      provider: '',
      model: 'hy4-flash',
      base_url: 'http://127.0.0.1:3425/v1',
      has_api_key: false,
      api_key_masked: '',
      requires_api_key: false,
      t3_options: {},
      api_key_input: '',
      clear_api_key: false,
    },
    {
      id: 'builtin-gemini-dock',
      name: 'GDock',
      protocol: 'gemini_dock',
      template_id: 'gemini_dock',
      provider: 'gemini_dock',
      model: 'gemini-app-current',
      base_url: '',
      has_api_key: false,
      api_key_masked: '',
      requires_api_key: false,
      t3_options: {},
      api_key_input: '',
      clear_api_key: false,
    },
  ]

  assert.deepEqual(
    sanitizeTaskRoutes(
      {
        overview: 'builtin-magpie-flash',
        qa: 'missing-id',
        research: 'builtin-gemini-dock',
        writeback: 'ghost',
        annotate: 'builtin-magpie-flash',
      },
      profiles
    ),
    {
      overview: 'builtin-magpie-flash',
      qa: null,
      research: 'builtin-gemini-dock',
      writeback: null,
      annotate: 'builtin-magpie-flash',
    }
  )
})
