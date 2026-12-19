import assert from 'node:assert/strict'
import test from 'node:test'
import {
  formatCoarseSelectionFabLabel,
  getInitialAiDeskOpen,
  resolveAiDeskContext,
  resolveAiDeskPresentation,
} from '../src/utils/aiDeskLayout.ts'

test('getInitialAiDeskOpen follows desktop >= 1280px default', () => {
  assert.equal(getInitialAiDeskOpen(1440), true)
  assert.equal(getInitialAiDeskOpen(1280), true)
  assert.equal(getInitialAiDeskOpen(1024), false)
  assert.equal(getInitialAiDeskOpen(768), false)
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

  const filingMdCtx = resolveAiDeskContext({
    activeTab: 'filings',
    activeWikiId: 'yapex_ob',
    currentPath: '',
    activeInboxDoc: null,
    activeFiling: {
      material: { rel_path: 'hk00700/2026_h1.pdf', name: '腾讯 2026 H1' },
      entityPath: '',
      entityTitle: '',
    },
    filingPageNumber: 0,
  })
  assert.equal(filingMdCtx.available, true)
  assert.equal(filingMdCtx.filingContext?.pageNumber, undefined)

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

test('resolveAiDeskPresentation separates desktop docked drawer from mobile overlay and FAB', () => {
  assert.deepEqual(
    resolveAiDeskPresentation({
      available: true,
      aiOpen: true,
      viewportWidth: 1440,
      coarseSelection: '',
    }),
    {
      renderDrawer: true,
      drawerMode: 'docked-desktop',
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
      drawerMode: 'overlay-mobile',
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

  assert.deepEqual(
    resolveAiDeskPresentation({
      available: false,
      aiOpen: true,
      viewportWidth: 390,
      coarseSelection: '重点',
    }),
    {
      renderDrawer: false,
      drawerMode: 'hidden',
      showMobileFab: false,
      swipeClosesAiDrawer: false,
    }
  )
})

test('formatCoarseSelectionFabLabel includes page number only for filing PDF pages', () => {
  assert.equal(formatCoarseSelectionFabLabel('', 'wiki'), '问 AI')
  assert.equal(formatCoarseSelectionFabLabel('营收增长', 'wiki'), '引用选中提问 (4字)')
  assert.equal(formatCoarseSelectionFabLabel('营收增长', 'inbox'), '引用选中提问 (4字)')
  assert.equal(formatCoarseSelectionFabLabel('营收增长', 'filing', 12), '引用选中提问 (4字 · p.12)')
  assert.equal(formatCoarseSelectionFabLabel('营收增长', 'filing', 0), '引用选中提问 (4字)')
})
