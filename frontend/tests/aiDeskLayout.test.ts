import assert from 'node:assert/strict'
import test from 'node:test'
import {
  computeAutoGrowHeight,
  formatCoarseSelectionFabLabel,
  formatIrDownloadStage,
  formatResearchStatusLabel,
  getInitialAiDeskOpen,
  isAuthExpiredError,
  resolveActiveBackgroundSummary,
  resolveAiDeskContext,
  resolveAiDeskPresentation,
  resolveCmdJAction,
  resolveDeskAutoScrollTarget,
  resolveHomeInputAfterSubmit,
  resolveMobileFabState,
  resolveModalViewportBox,
  resolveQaErrorActions,
  resolveSearchHitsExpanded,
  resolveUnifiedModalLayout,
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
  assert.equal(formatCoarseSelectionFabLabel('', 'wiki'), '问 AI')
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

test('resolveUnifiedModalLayout differentiates phone, iPad landscape, and desktop fullscreen', () => {
  assert.deepEqual(
    resolveUnifiedModalLayout({
      viewportWidth: 390,
      isCoarsePointer: true,
      modalMode: 'maximized',
    }),
    {
      isMobileSheet: true,
      useTouchFab: true,
      showKeyboardHints: false,
      showDesktopHistorySidebar: false,
    }
  )

  assert.deepEqual(
    resolveUnifiedModalLayout({
      viewportWidth: 390,
      isCoarsePointer: true,
      modalMode: 'closed',
    }),
    {
      isMobileSheet: true,
      useTouchFab: true,
      showKeyboardHints: false,
      showDesktopHistorySidebar: false,
    }
  )

  assert.deepEqual(
    resolveUnifiedModalLayout({
      viewportWidth: 1133,
      isCoarsePointer: true,
      modalMode: 'maximized',
    }),
    {
      isMobileSheet: false,
      useTouchFab: true,
      showKeyboardHints: false,
      showDesktopHistorySidebar: true,
    }
  )

  assert.deepEqual(
    resolveUnifiedModalLayout({
      viewportWidth: 1440,
      isCoarsePointer: false,
      modalMode: 'maximized',
    }),
    {
      isMobileSheet: false,
      useTouchFab: false,
      showKeyboardHints: true,
      showDesktopHistorySidebar: true,
    }
  )

  assert.equal(
    resolveUnifiedModalLayout({
      viewportWidth: 1440,
      isCoarsePointer: false,
      modalMode: 'minimized',
    }).showDesktopHistorySidebar,
    false
  )
})

test('resolveAiDeskPresentation treats coarse pointer landscape iPad as touch', () => {
  assert.equal(
    resolveAiDeskPresentation({
      available: true,
      aiOpen: false,
      viewportWidth: 1133,
      coarseSelection: '',
      isCoarsePointer: true,
    }).showMobileFab,
    true
  )
  assert.equal(
    resolveAiDeskPresentation({
      available: true,
      aiOpen: true,
      viewportWidth: 1133,
      coarseSelection: '',
      isCoarsePointer: true,
    }).swipeClosesAiDrawer,
    true
  )
})

test('resolveMobileFabState prioritizes selection, running, done, minimized, and default', () => {
  const idleSummary = {
    visible: false,
    level: 'idle' as const,
    label: '',
    targetThreadId: null,
    count: 0,
  }
  const runningSummary = {
    visible: true,
    level: 'running' as const,
    label: '巴菲特苹果 · 42s',
    targetThreadId: 't1',
    count: 1,
  }
  const doneSummary = {
    visible: true,
    level: 'done' as const,
    label: '苹果查证 · 已完成，点此查看',
    targetThreadId: 't2',
    count: 1,
  }
  const minimizedSummary = {
    visible: true,
    level: 'idle' as const,
    label: '继续对话：腾讯资本开支',
    targetThreadId: 't3',
    count: 0,
  }

  const sel = resolveMobileFabState({
    coarseSelection: '苹果回购',
    scopeType: 'filing',
    filingPageNumber: 12,
    bgSummary: runningSummary,
    runningCount: 2,
    firstRunningElapsedSec: 42,
  })
  assert.equal(sel.tone, 'selection')
  assert.match(sel.label, /4字/)
  assert.match(sel.label, /p\.12/)
  assert.equal(sel.hasMultiTasks, false)

  const singleRun = resolveMobileFabState({
    coarseSelection: '',
    scopeType: 'wiki',
    bgSummary: runningSummary,
    runningCount: 1,
    firstRunningElapsedSec: 42,
  })
  assert.equal(singleRun.tone, 'running')
  assert.equal(singleRun.showSpinner, true)
  assert.equal(singleRun.hasMultiTasks, false)
  assert.match(singleRun.label, /运行中 · 42s/)

  const multiRun = resolveMobileFabState({
    coarseSelection: '',
    scopeType: 'wiki',
    bgSummary: runningSummary,
    runningCount: 2,
    firstRunningElapsedSec: 12,
  })
  assert.equal(multiRun.tone, 'running')
  assert.equal(multiRun.hasMultiTasks, true)
  assert.match(multiRun.label, /2 个研究运行中/)

  const done = resolveMobileFabState({
    coarseSelection: '',
    scopeType: 'wiki',
    bgSummary: doneSummary,
    runningCount: 0,
  })
  assert.equal(done.tone, 'done')
  assert.equal(done.showDot, true)
  assert.match(done.label, /研究已完成/)

  const minimized = resolveMobileFabState({
    coarseSelection: '',
    scopeType: 'wiki',
    bgSummary: minimizedSummary,
    runningCount: 0,
  })
  assert.equal(minimized.tone, 'minimized')
  assert.equal(minimized.showDot, true)
  assert.equal(minimized.label, '继续研究')

  const def = resolveMobileFabState({
    coarseSelection: '',
    scopeType: 'wiki',
    bgSummary: idleSummary,
    runningCount: 0,
  })
  assert.equal(def.tone, 'default')
  assert.equal(def.label, '问 AI')
})

test('resolveDeskAutoScrollTarget keeps first-turn overview at top and scrolls follow-ups to chat end', () => {
  assert.equal(
    resolveDeskAutoScrollTarget({
      isOpen: false,
      isOverviewOnly: true,
      hasMultiTurn: false,
      liveMode: 'overview',
    }),
    'none'
  )

  assert.equal(
    resolveDeskAutoScrollTarget({
      isOpen: true,
      isOverviewOnly: false,
      hasMultiTurn: false,
      liveMode: 'overview',
    }),
    'top'
  )

  assert.equal(
    resolveDeskAutoScrollTarget({
      isOpen: true,
      isOverviewOnly: true,
      hasMultiTurn: false,
      liveMode: null,
    }),
    'top'
  )

  assert.equal(
    resolveDeskAutoScrollTarget({
      isOpen: true,
      isOverviewOnly: false,
      hasMultiTurn: true,
      liveMode: null,
    }),
    'chat-end'
  )

  assert.equal(
    resolveDeskAutoScrollTarget({
      isOpen: true,
      isOverviewOnly: false,
      hasMultiTurn: false,
      liveMode: 'research',
    }),
    'chat-end'
  )

  assert.equal(
    resolveDeskAutoScrollTarget({
      isOpen: true,
      isOverviewOnly: false,
      hasMultiTurn: false,
      liveMode: null,
    }),
    'none'
  )
})

test('resolveSearchHitsExpanded allows manual expand during multi-turn research', () => {
  assert.equal(
    resolveSearchHitsExpanded({
      hasSearchResult: false,
      userOverride: true,
      hasMultiTurn: false,
    }),
    false
  )
  assert.equal(
    resolveSearchHitsExpanded({
      hasSearchResult: true,
      userOverride: null,
      hasMultiTurn: false,
    }),
    true
  )
  assert.equal(
    resolveSearchHitsExpanded({
      hasSearchResult: true,
      userOverride: null,
      hasMultiTurn: true,
    }),
    false
  )
  assert.equal(
    resolveSearchHitsExpanded({
      hasSearchResult: true,
      userOverride: true,
      hasMultiTurn: true,
    }),
    true
  )
  assert.equal(
    resolveSearchHitsExpanded({
      hasSearchResult: true,
      userOverride: false,
      hasMultiTurn: false,
    }),
    false
  )
})

test('resolveCmdJAction always reopens fullscreen and toggles cleanly between maximized and minimized/closed', () => {
  assert.deepEqual(
    resolveCmdJAction({
      modalMode: 'maximized',
      hasActiveThread: false,
      latestThreadId: 't1',
    }),
    { nextModalMode: 'maximized', resumeThreadId: 't1' }
  )

  assert.deepEqual(
    resolveCmdJAction({
      modalMode: 'maximized',
      hasActiveThread: true,
      latestThreadId: 't1',
    }),
    { nextModalMode: 'minimized', resumeThreadId: null }
  )

  assert.deepEqual(
    resolveCmdJAction({
      modalMode: 'maximized',
      hasActiveThread: false,
      latestThreadId: null,
    }),
    { nextModalMode: 'closed', resumeThreadId: null }
  )

  assert.deepEqual(
    resolveCmdJAction({
      modalMode: 'closed',
      hasActiveThread: false,
      latestThreadId: 't1',
    }),
    { nextModalMode: 'maximized', resumeThreadId: 't1' }
  )

  assert.deepEqual(
    resolveCmdJAction({
      modalMode: 'minimized',
      hasActiveThread: true,
      latestThreadId: 't1',
    }),
    { nextModalMode: 'maximized', resumeThreadId: null }
  )

  assert.deepEqual(
    resolveCmdJAction({
      modalMode: 'minimized',
      hasActiveThread: false,
      latestThreadId: 't1',
      returnAnchorThreadId: 't-anchor',
    }),
    { nextModalMode: 'maximized', resumeThreadId: 't-anchor' }
  )
})

test('resolveMobileFabState shows return-to-QA hint when return anchor is active', () => {
  const idleSummary = {
    visible: false,
    level: 'idle' as const,
    label: '',
    targetThreadId: null,
    count: 0,
  }
  const anchored = resolveMobileFabState({
    coarseSelection: '',
    scopeType: 'wiki',
    bgSummary: idleSummary,
    runningCount: 0,
    hasReturnAnchor: true,
  })
  assert.equal(anchored.tone, 'minimized')
  assert.equal(anchored.showDot, true)
  assert.equal(anchored.label, '↩ 回到问答')
})

test('formatIrDownloadStage returns clear headlines for IR async download stages', () => {
  const dl = formatIrDownloadStage('downloading', 12)
  assert.match(dl.headline, /拉取/)
  assert.match(dl.detail, /12s/)

  const idx = formatIrDownloadStage('indexing', 24)
  assert.match(idx.headline, /索引/)

  const done = formatIrDownloadStage('done', 28)
  assert.match(done.headline, /就绪/)

  const err = formatIrDownloadStage('error', 15)
  assert.match(err.headline, /失败/)
})

test('isAuthExpiredError and resolveQaErrorActions distinguish same-route retry, reauth, and switch actions', () => {
  const piAuthMsg = {
    mode: 'qa' as const,
    content: '请求失败：Google AI Ultra 授权已失效',
    meta: { protocol: 'pi', auth_expired: true, error_code: 'pi_auth_expired' },
  }
  assert.equal(isAuthExpiredError(piAuthMsg), true)
  const actionsPiAuth = resolveQaErrorActions(piAuthMsg, {
    hasResearchRoute: true,
    hasPiProfile: true,
  })
  assert.equal(actionsPiAuth[0].kind, 'reauth_pi')
  assert.equal(actionsPiAuth[0].label, '去重新授权 Pi')
  assert.deepEqual(actionsPiAuth[1], {
    kind: 'retry_same_route',
    label: '原路由重试',
    mode: 'qa',
  })
  assert.equal(actionsPiAuth.some((a) => a.kind === 'switch_web_research'), true)
  assert.equal(actionsPiAuth.some((a) => a.kind === 'switch_pi'), false)

  const gdErrMsg = {
    mode: 'research' as const,
    content: '请求失败：GeminiDock 执行失败',
    meta: { protocol: 'gemini_dock', error: 'GeminiDock 执行失败' },
  }
  assert.equal(isAuthExpiredError(gdErrMsg), false)
  const actionsGd = resolveQaErrorActions(gdErrMsg, {
    hasResearchRoute: true,
    hasPiProfile: true,
  })
  assert.deepEqual(actionsGd[0], {
    kind: 'retry_same_route',
    label: '原路由重试',
    mode: 'research',
  })
  assert.equal(actionsGd.some((a) => a.kind === 'switch_pi'), true)
  assert.equal(actionsGd.some((a) => a.kind === 'reauth_pi'), false)

  const piTimeoutMsg = {
    mode: 'qa' as const,
    content: '请求失败：Pi Agent 心跳超时',
    meta: { protocol: 'pi', error: 'Pi Agent 心跳超时' },
  }
  assert.equal(isAuthExpiredError(piTimeoutMsg), false)
  const actionsPiTimeout = resolveQaErrorActions(piTimeoutMsg, {
    hasResearchRoute: true,
    hasPiProfile: true,
  })
  assert.deepEqual(actionsPiTimeout[0], {
    kind: 'retry_same_route',
    label: '原路由重试',
    mode: 'qa',
  })
  assert.equal(actionsPiTimeout.some((a) => a.kind === 'switch_web_research'), true)
  assert.equal(actionsPiTimeout.some((a) => a.kind === 'reauth_pi'), false)
})

test('computeAutoGrowHeight grows within bounds, caps with scroll, and resets when empty', () => {
  assert.deepEqual(
    computeAutoGrowHeight({ scrollHeight: 88, minHeight: 26, maxHeight: 132, isEmpty: true }),
    { height: 26, overflowY: 'hidden' }
  )
  assert.deepEqual(
    computeAutoGrowHeight({ scrollHeight: 0, minHeight: 26, maxHeight: 132 }),
    { height: 26, overflowY: 'hidden' }
  )
  assert.deepEqual(
    computeAutoGrowHeight({ scrollHeight: -10, minHeight: 26, maxHeight: 132 }),
    { height: 26, overflowY: 'hidden' }
  )
  assert.deepEqual(
    computeAutoGrowHeight({ scrollHeight: 78, minHeight: 26, maxHeight: 132 }),
    { height: 78, overflowY: 'hidden' }
  )
  assert.deepEqual(
    computeAutoGrowHeight({ scrollHeight: 132, minHeight: 26, maxHeight: 132 }),
    { height: 132, overflowY: 'hidden' }
  )
  assert.deepEqual(
    computeAutoGrowHeight({ scrollHeight: 210, minHeight: 26, maxHeight: 132 }),
    { height: 132, overflowY: 'auto' }
  )
  assert.deepEqual(
    computeAutoGrowHeight({ scrollHeight: 50, minHeight: 44, maxHeight: 28 }),
    { height: 44, overflowY: 'auto' }
  )
  assert.deepEqual(
    computeAutoGrowHeight({ scrollHeight: 30, minHeight: 44, maxHeight: 28 }),
    { height: 44, overflowY: 'hidden' }
  )
})

test('resolveModalViewportBox anchors fullscreen touch modal to visual viewport', () => {
  const sheetMax = resolveModalViewportBox({
    isMobileSheet: true,
    useTouchFab: true,
    visualViewportHeight: 700,
    visualViewportOffsetTop: 10,
  })
  assert.deepEqual(sheetMax, {
    backdropTopPx: 10,
    backdropHeightPx: 700,
    backdropPaddingTopPx: 0,
    backdropPaddingBottomPx: 0,
    cardHeightPx: 700,
    cardMaxHeightPx: 700,
  })

  // Wide iPad fullscreen with software keyboard open and Safari offsetTop
  const wideKeyboard = resolveModalViewportBox({
    isMobileSheet: false,
    useTouchFab: true,
    visualViewportHeight: 354,
    visualViewportOffsetTop: 18,
  })
  assert.deepEqual(wideKeyboard, {
    backdropTopPx: 18,
    backdropHeightPx: 354,
    backdropPaddingTopPx: 8,
    backdropPaddingBottomPx: 8,
    cardHeightPx: 338,
    cardMaxHeightPx: 338,
  })

  const wideFull = resolveModalViewportBox({
    isMobileSheet: false,
    useTouchFab: true,
    visualViewportHeight: 700,
    visualViewportOffsetTop: 0,
  })
  assert.equal(wideFull.cardHeightPx, 684)
  assert.equal(wideFull.cardMaxHeightPx, 684)

  // Desktop non-touch leaves all inline px overrides null
  assert.deepEqual(
    resolveModalViewportBox({
      isMobileSheet: false,
      useTouchFab: false,
      visualViewportHeight: null,
      visualViewportOffsetTop: 0,
    }),
    {
      backdropTopPx: null,
      backdropHeightPx: null,
      backdropPaddingTopPx: null,
      backdropPaddingBottomPx: null,
      cardHeightPx: null,
      cardMaxHeightPx: null,
    }
  )
})

test('resolveHomeInputAfterSubmit clears submitted query and preserves failed or newly edited drafts', () => {
  // Normal submit (Enter or button click) that opens floating modal clears the home input
  assert.equal(
    resolveHomeInputAfterSubmit('巴菲特怎么看苹果回购？', '巴菲特怎么看苹果回购？', true),
    ''
  )

  // Trims surrounding whitespace when matching the submitted query
  assert.equal(
    resolveHomeInputAfterSubmit('  帮我查下茅台分红率  \n', '帮我查下茅台分红率', true),
    ''
  )

  // Preserves input if submission failed or was rejected so user does not lose text
  assert.equal(
    resolveHomeInputAfterSubmit('未成功发送的任务描述', '未成功发送的任务描述', false),
    '未成功发送的任务描述'
  )

  // Preserves a newly typed draft if the user edited the input while intent routing was in flight
  assert.equal(
    resolveHomeInputAfterSubmit('改问另一个问题', '旧问题', true),
    '改问另一个问题'
  )
})
