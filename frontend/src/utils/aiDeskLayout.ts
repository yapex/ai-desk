import type { QAMessageMeta } from '../types'

export const MOBILE_SHEET_MAX_WIDTH = 768
export const DESKTOP_SIDEBAR_MIN_WIDTH = 1024
export const DESKTOP_AI_AUTO_OPEN_MIN_WIDTH = 1280
export const SLOW_RESEARCH_WARN_SEC = 150

export interface AiDeskContextInput {
  activeTab: 'home' | 'wiki' | 'inbox' | 'filings' | 'research' | 'vic' | 'flow'
  activeWikiId: string
  activeWikiName?: string
  currentPath: string
  pageTitle?: string
  activeInboxDoc: { doc_id: string; title?: string } | null
  activeFiling: {
    material: { rel_path: string; name: string }
    entityPath: string
    entityTitle: string
  } | null
  filingPageNumber: number
  activeResearchRun?: {
    run_id: string
    company_name: string
    period?: string
  } | null
}

export interface AiDeskContext {
  available: boolean
  scopeType: 'wiki' | 'inbox' | 'filing' | 'research'
  scopeId: string
  scopeLabel: string
  currentPagePath: string
  currentPageTitle: string
  threadListPagePath?: string
  wikiIdForCrossCheck?: string
  filingContext?: {
    filingPath: string
    pageNumber?: number
    entityPath?: string
    title?: string
  }
}

export interface AiDeskPresentation {
  renderDrawer: boolean
  drawerMode: 'hidden' | 'modal'
  showMobileFab: boolean
  swipeClosesAiDrawer: boolean
}

export interface UnifiedModalLayoutInput {
  viewportWidth: number
  isCoarsePointer: boolean
  modalMode: 'closed' | 'minimized' | 'maximized'
}

export interface UnifiedModalLayout {
  isMobileSheet: boolean
  useTouchFab: boolean
  showKeyboardHints: boolean
  showDesktopHistorySidebar: boolean
}

export interface MobileFabState {
  tone: 'selection' | 'running' | 'done' | 'minimized' | 'default'
  label: string
  showSpinner: boolean
  showDot: boolean
  hasMultiTasks: boolean
}

export interface ResearchStatusLabel {
  headline: string
  detail: string
  canCancel: boolean
  isSlow: boolean
  slowHint: string
}

export interface BackgroundTaskItem {
  messageId: string
  threadId: string
  title: string
  stage: string
  elapsedSec: number
}

export interface UnreadDoneItem {
  threadId: string
  title: string
}

export interface ActiveBackgroundSummary {
  visible: boolean
  level: 'idle' | 'running' | 'done'
  label: string
  targetThreadId: string | null
  count: number
}

/** Default closed across all viewports so the reading canvas remains full-width. */
export function getInitialAiDeskOpen(_viewportWidth: number): boolean {
  return false
}

export function resolveAiDeskContext(input: AiDeskContextInput): AiDeskContext {
  if (input.activeTab === 'filings') {
    if (input.activeFiling && input.activeWikiId) {
      return {
        available: true,
        scopeType: 'filing',
        scopeId: input.activeWikiId,
        scopeLabel: input.activeFiling.material.name || '原始财报',
        currentPagePath: input.activeFiling.material.rel_path,
        currentPageTitle: input.activeFiling.material.name,
        threadListPagePath: input.activeFiling.material.rel_path,
        filingContext: {
          filingPath: input.activeFiling.material.rel_path,
          pageNumber: input.filingPageNumber > 0 ? input.filingPageNumber : undefined,
          entityPath: input.activeFiling.entityPath || undefined,
          title: input.activeFiling.material.name,
        },
      }
    }
    return {
      available: false,
      scopeType: 'filing',
      scopeId: '',
      scopeLabel: '原始财报',
      currentPagePath: '',
      currentPageTitle: '',
    }
  }
  if (input.activeTab === 'inbox') {
    if (input.activeInboxDoc) {
      return {
        available: true,
        scopeType: 'inbox',
        scopeId: input.activeInboxDoc.doc_id,
        scopeLabel: input.activeInboxDoc.title || '报告收件箱',
        currentPagePath: input.activeInboxDoc.doc_id,
        currentPageTitle: input.activeInboxDoc.title || '',
        wikiIdForCrossCheck: input.activeWikiId || undefined,
      }
    }
    return {
      available: false,
      scopeType: 'inbox',
      scopeId: '',
      scopeLabel: '报告收件箱',
      currentPagePath: '',
      currentPageTitle: '',
    }
  }
  if (input.activeTab === 'research' && input.activeResearchRun) {
    const label = `${input.activeResearchRun.company_name} ${input.activeResearchRun.period || ''}`.trim()
    return {
      available: true,
      scopeType: 'research',
      scopeId: input.activeResearchRun.run_id,
      scopeLabel: label || '投研报告',
      currentPagePath: '',
      currentPageTitle: label || '投研报告',
    }
  }
  return {
    available: Boolean(input.activeWikiId),
    scopeType: 'wiki',
    scopeId: input.activeWikiId,
    scopeLabel: input.activeWikiName || '知识库',
    currentPagePath: input.activeTab === 'wiki' ? input.currentPath : '',
    currentPageTitle: input.activeTab === 'wiki' ? input.pageTitle || '' : '',
  }
}

export function resolveAiDeskPresentation(input: {
  available: boolean
  aiOpen: boolean
  viewportWidth: number
  coarseSelection: string
  isCoarsePointer?: boolean
}): AiDeskPresentation {
  const isTouchOrNarrow =
    input.viewportWidth < DESKTOP_SIDEBAR_MIN_WIDTH || Boolean(input.isCoarsePointer)
  const renderDrawer = input.available && input.aiOpen
  return {
    renderDrawer,
    drawerMode: renderDrawer ? 'modal' : 'hidden',
    showMobileFab: input.available && isTouchOrNarrow && (!input.aiOpen || Boolean(input.coarseSelection)),
    swipeClosesAiDrawer: input.available && input.aiOpen && isTouchOrNarrow,
  }
}

export function resolveUnifiedModalLayout(input: UnifiedModalLayoutInput): UnifiedModalLayout {
  const isMobileSheet = input.viewportWidth < MOBILE_SHEET_MAX_WIDTH
  const useTouchFab = input.viewportWidth < DESKTOP_SIDEBAR_MIN_WIDTH || input.isCoarsePointer
  const showKeyboardHints = !input.isCoarsePointer && input.viewportWidth >= DESKTOP_SIDEBAR_MIN_WIDTH
  const showDesktopHistorySidebar = !isMobileSheet && input.modalMode === 'maximized'
  return {
    isMobileSheet,
    useTouchFab,
    showKeyboardHints,
    showDesktopHistorySidebar,
  }
}

export function resolveMobileFabState(input: {
  coarseSelection: string
  scopeType: 'wiki' | 'inbox' | 'filing' | 'research'
  filingPageNumber?: number
  bgSummary: ActiveBackgroundSummary
  runningCount: number
  firstRunningElapsedSec?: number
  hasReturnAnchor?: boolean
}): MobileFabState {
  if (input.coarseSelection) {
    return {
      tone: 'selection',
      label: formatCoarseSelectionFabLabel(
        input.coarseSelection,
        input.scopeType,
        input.filingPageNumber || 0
      ),
      showSpinner: false,
      showDot: false,
      hasMultiTasks: false,
    }
  }
  if (input.runningCount > 1) {
    return {
      tone: 'running',
      label: `${input.runningCount} 个研究运行中`,
      showSpinner: true,
      showDot: false,
      hasMultiTasks: true,
    }
  }
  if (input.runningCount === 1 || input.bgSummary.level === 'running') {
    const sec = Math.max(0, Math.round(input.firstRunningElapsedSec || 0))
    return {
      tone: 'running',
      label: `运行中 · ${sec}s`,
      showSpinner: true,
      showDot: false,
      hasMultiTasks: false,
    }
  }
  if (input.bgSummary.level === 'done') {
    return {
      tone: 'done',
      label: '研究已完成 · 查看',
      showSpinner: false,
      showDot: true,
      hasMultiTasks: false,
    }
  }
  if (input.hasReturnAnchor) {
    return {
      tone: 'minimized',
      label: '↩ 回到问答',
      showSpinner: false,
      showDot: true,
      hasMultiTasks: false,
    }
  }
  if (input.bgSummary.visible && input.bgSummary.level === 'idle') {
    return {
      tone: 'minimized',
      label: '继续研究',
      showSpinner: false,
      showDot: true,
      hasMultiTasks: false,
    }
  }
  return {
    tone: 'default',
    label: '问 AI',
    showSpinner: false,
    showDot: false,
    hasMultiTasks: false,
  }
}

export function formatCoarseSelectionFabLabel(
  coarseSelection: string,
  scopeType: 'wiki' | 'inbox' | 'filing' | 'research',
  filingPageNumber = 0
): string {
  if (!coarseSelection) return '问 AI'
  if (scopeType === 'filing' && filingPageNumber > 0) {
    return `引用选中提问 (${coarseSelection.length}字 · p.${filingPageNumber})`
  }
  return `引用选中提问 (${coarseSelection.length}字)`
}

export function formatResearchStatusLabel(
  meta: QAMessageMeta | undefined,
  elapsedSec: number
): ResearchStatusLabel {
  const stage = String(meta?.stage || 'running').toLowerCase()
  const sec = Math.max(0, Math.round(elapsedSec))
  const model = String(meta?.model || '').trim()
  const err = String(meta?.error || '').trim()

  if (stage === 'queued') {
    const waiting = typeof meta?.queue_waiting === 'number' ? meta.queue_waiting : undefined
    const active = typeof meta?.active_slots === 'number' ? meta.active_slots : undefined
    const total = typeof meta?.total_slots === 'number' ? meta.total_slots : undefined
    const slotText =
      active !== undefined && total !== undefined ? `槽位 ${active}/${total} 占用` : '等待可用槽位'
    const waitText = waiting && waiting > 0 ? `排队 ${waiting} 项 · ` : ''
    return {
      headline: '排队中 · 等待 Gemini.app',
      detail: `${waitText}${slotText} · 已等待 ${sec}s`,
      canCancel: true,
      isSlow: sec >= SLOW_RESEARCH_WARN_SEC,
      slowHint: sec >= SLOW_RESEARCH_WARN_SEC ? '排队时间较长，可继续阅读正文或取消排队' : '',
    }
  }

  if (stage === 'preparing' || stage === 'starting') {
    return {
      headline: '正在打包库内底稿与缺口清单',
      detail: `准备送入联网研究引擎 · 已用 ${sec}s`,
      canCancel: false,
      isSlow: false,
      slowHint: '',
    }
  }

  if (stage === 'cancelled') {
    return {
      headline: '已取消本次外网查证',
      detail: '未消耗槽位，可随时重试或切换后端',
      canCancel: false,
      isSlow: false,
      slowHint: '',
    }
  }

  if (stage === 'failed' || stage === 'error') {
    return {
      headline: '外网查证失败',
      detail: err || '执行遇到异常，可重试或改用 T3 Code 查证',
      canCancel: false,
      isSlow: false,
      slowHint: '',
    }
  }

  const isSlow = sec >= SLOW_RESEARCH_WARN_SEC
  const labelModel = model ? `（${model}）` : ''
  return {
    headline: `Gemini.app 外网查证中${labelModel}`,
    detail: `已运行 ${sec}s · 深度查证通常需 30–120s`,
    canCancel: false,
    isSlow,
    slowHint: isSlow ? '仍在深度查证，可继续后台等待，或检查 Gemini.app 是否停在确认卡' : '',
  }
}

export function resolveActiveBackgroundSummary(
  runningTasks: BackgroundTaskItem[],
  minimizedThread: { threadId: string; title: string } | null,
  unreadDone: UnreadDoneItem[]
): ActiveBackgroundSummary {
  if (runningTasks.length > 1) {
    return {
      visible: true,
      level: 'running',
      label: `${runningTasks.length} 个研究任务后台运行中`,
      targetThreadId: runningTasks[0].threadId,
      count: runningTasks.length,
    }
  }
  if (runningTasks.length === 1) {
    const t = runningTasks[0]
    const shortTitle = t.title.slice(0, 14) || '外网深挖'
    const tag = t.stage === 'queued' ? '排队中' : `${Math.max(0, Math.round(t.elapsedSec))}s`
    return {
      visible: true,
      level: 'running',
      label: `${shortTitle} · ${tag}`,
      targetThreadId: t.threadId,
      count: 1,
    }
  }
  if (unreadDone.length > 0) {
    const d = unreadDone[0]
    const shortTitle = d.title.slice(0, 14) || '研究任务'
    return {
      visible: true,
      level: 'done',
      label: `${shortTitle} · 已完成，点此查看`,
      targetThreadId: d.threadId,
      count: unreadDone.length,
    }
  }
  if (minimizedThread) {
    const shortTitle = minimizedThread.title.slice(0, 14) || '上次对话'
    return {
      visible: true,
      level: 'idle',
      label: `继续对话：${shortTitle}`,
      targetThreadId: minimizedThread.threadId,
      count: 0,
    }
  }
  return {
    visible: false,
    level: 'idle',
    label: '',
    targetThreadId: null,
    count: 0,
  }
}

export type DeskScrollTarget = 'none' | 'top' | 'chat-end'

export function resolveDeskAutoScrollTarget(input: {
  isOpen: boolean
  isOverviewOnly: boolean
  hasMultiTurn: boolean
  liveMode: 'overview' | 'qa' | 'research' | null
}): DeskScrollTarget {
  if (!input.isOpen) return 'none'
  if (input.liveMode === 'overview' || (input.isOverviewOnly && !input.hasMultiTurn)) {
    return 'top'
  }
  if (input.hasMultiTurn || input.liveMode === 'qa' || input.liveMode === 'research') {
    return 'chat-end'
  }
  return 'none'
}

export function resolveSearchHitsExpanded(input: {
  hasSearchResult: boolean
  userOverride: boolean | null
  hasMultiTurn: boolean
}): boolean {
  if (!input.hasSearchResult) return false
  if (input.userOverride !== null) return input.userOverride
  return !input.hasMultiTurn
}

export interface CmdJAction {
  nextModalMode: 'closed' | 'minimized' | 'maximized'
  resumeThreadId: string | null
}

export function resolveCmdJAction(input: {
  modalMode: 'closed' | 'minimized' | 'maximized'
  hasActiveThread: boolean
  latestThreadId: string | null
  returnAnchorThreadId?: string | null
}): CmdJAction {
  const isOpen = input.modalMode === 'maximized'
  if (isOpen) {
    if (!input.hasActiveThread && input.latestThreadId) {
      return {
        nextModalMode: 'maximized',
        resumeThreadId: input.latestThreadId,
      }
    }
    return {
      nextModalMode: input.hasActiveThread ? 'minimized' : 'closed',
      resumeThreadId: null,
    }
  }
  if (input.returnAnchorThreadId) {
    return {
      nextModalMode: 'maximized',
      resumeThreadId: input.returnAnchorThreadId,
    }
  }
  return {
    nextModalMode: 'maximized',
    resumeThreadId: !input.hasActiveThread ? input.latestThreadId : null,
  }
}

export function formatIrDownloadStage(
  stage: string,
  elapsedSec: number
): { headline: string; detail: string } {
  const sec = Math.max(0, Math.round(elapsedSec))
  const s = (stage || '').toLowerCase()
  if (s === 'indexing') {
    return {
      headline: '正在刷新本地语义索引',
      detail: `为刚拉取的原件建立 zg 检索索引 · 已用 ${sec}s`,
    }
  }
  if (s === 'done') {
    return {
      headline: '一手材料已就绪',
      detail: `共耗时 ${sec}s，已自动挂载并准备续答`,
    }
  }
  if (s === 'error') {
    return {
      headline: '拉取一手材料失败',
      detail: `已运行 ${sec}s，可调整代码或期次后重试`,
    }
  }
  if (s === 'cancelled') {
    return {
      headline: '已取消拉取',
      detail: `已用 ${sec}s`,
    }
  }
  return {
    headline: '正在拉取一手原件（CNINFO/HKEX/SEC）',
    detail: `调用本机 data-pipeline 下载并转写 · 已用 ${sec}s`,
  }
}

export interface AutoGrowHeightInput {
  scrollHeight: number
  minHeight: number
  maxHeight: number
  isEmpty?: boolean
}

export interface AutoGrowHeightResult {
  height: number
  overflowY: 'hidden' | 'auto'
}

export function computeAutoGrowHeight(input: AutoGrowHeightInput): AutoGrowHeightResult {
  const minH = Math.max(0, Math.round(input.minHeight))
  const maxH = Math.max(minH, Math.round(input.maxHeight))
  if (input.isEmpty) {
    return { height: minH, overflowY: 'hidden' }
  }
  const raw = Number.isFinite(input.scrollHeight) ? Math.ceil(input.scrollHeight) : minH
  if (raw <= minH) {
    return { height: minH, overflowY: 'hidden' }
  }
  if (raw > maxH) {
    return { height: maxH, overflowY: 'auto' }
  }
  return { height: raw, overflowY: 'hidden' }
}

export interface ModalViewportBoxInput {
  isMobileSheet: boolean
  useTouchFab: boolean
  visualViewportHeight: number | null
  visualViewportOffsetTop: number
}

export interface ModalViewportBox {
  backdropTopPx: number | null
  backdropHeightPx: number | null
  backdropPaddingTopPx: number | null
  backdropPaddingBottomPx: number | null
  cardHeightPx: number | null
  cardMaxHeightPx: number | null
}

/**
 * Compute explicit backdrop & card pixel bounds pinned to window.visualViewport
 * on touch devices so fullscreen iPad/iPhone modals keep the single bottom
 * composer pinned cleanly above the software keyboard.
 */
export function resolveModalViewportBox(input: ModalViewportBoxInput): ModalViewportBox {
  if (
    !(input.isMobileSheet || input.useTouchFab) ||
    input.visualViewportHeight === null ||
    !Number.isFinite(input.visualViewportHeight) ||
    input.visualViewportHeight <= 0
  ) {
    return {
      backdropTopPx: null,
      backdropHeightPx: null,
      backdropPaddingTopPx: null,
      backdropPaddingBottomPx: null,
      cardHeightPx: null,
      cardMaxHeightPx: null,
    }
  }

  const vvH = Math.round(input.visualViewportHeight)
  const vvTop = Math.max(0, Math.round(input.visualViewportOffsetTop || 0))

  if (input.isMobileSheet) {
    return {
      backdropTopPx: vvTop,
      backdropHeightPx: vvH,
      backdropPaddingTopPx: 0,
      backdropPaddingBottomPx: 0,
      cardHeightPx: vvH,
      cardMaxHeightPx: vvH,
    }
  }

  const pad = 8
  const avail = Math.max(180, vvH - pad * 2)
  return {
    backdropTopPx: vvTop,
    backdropHeightPx: vvH,
    backdropPaddingTopPx: pad,
    backdropPaddingBottomPx: pad,
    cardHeightPx: avail,
    cardMaxHeightPx: avail,
  }
}

export type QaErrorActionKind = 'retry_same_route' | 'reauth_pi' | 'switch_web_research' | 'switch_pi'

export interface QaErrorActionDescriptor {
  kind: QaErrorActionKind
  label: string
  mode?: 'qa' | 'research'
}

const AUTH_EXPIRED_PATTERNS = [
  'oauth refresh failed',
  'sign-in is no longer valid',
  'invalid_grant',
  'invalid_state',
  'run /login',
  '授权已失效',
  '授权已过期',
]

export function isAuthExpiredError(msg: {
  content?: string
  meta?: {
    auth_expired?: boolean
    error_code?: string
    error?: string
  }
}): boolean {
  if (msg.meta?.auth_expired || msg.meta?.error_code === 'pi_auth_expired') {
    return true
  }
  const combined = `${msg.meta?.error || ''}\n${msg.content || ''}`.toLowerCase()
  return AUTH_EXPIRED_PATTERNS.some((p) => combined.includes(p))
}

export function resolveQaErrorActions(
  msg: {
    mode?: string
    content?: string
    meta?: {
      protocol?: string
      auth_expired?: boolean
      error_code?: string
      error?: string
    }
  },
  opts: {
    hasResearchRoute: boolean
    hasPiProfile: boolean
  }
): QaErrorActionDescriptor[] {
  const actions: QaErrorActionDescriptor[] = []
  const protocol = (msg.meta?.protocol || '').trim()
  const retryMode: 'qa' | 'research' = msg.mode === 'research' ? 'research' : 'qa'

  if (isAuthExpiredError(msg)) {
    actions.push({ kind: 'reauth_pi', label: '去重新授权 Pi' })
  }

  actions.push({
    kind: 'retry_same_route',
    label: '原路由重试',
    mode: retryMode,
  })

  if (protocol !== 'gemini_dock' && opts.hasResearchRoute) {
    actions.push({
      kind: 'switch_web_research',
      label: '改用联网深研（GeminiDock）',
    })
  }

  if (protocol !== 'pi' && opts.hasPiProfile) {
    actions.push({
      kind: 'switch_pi',
      label: '改用专属 Pi Agent 查证',
    })
  }

  return actions
}

/**
 * Determine the next value of the home omnibox input after submitting a query.
 * - Preserves current input if submission failed or was not accepted (`submitted === false`).
 * - Clears input if submission succeeded and the user has not replaced the draft in-flight.
 * - Preserves any newly typed draft if the user edited the input while intent routing ran.
 */
export function resolveHomeInputAfterSubmit(
  currentInput: string,
  submittedQuery: string,
  submitted: boolean
): string {
  if (!submitted) return currentInput
  return currentInput.trim() === submittedQuery.trim() ? '' : currentInput
}
