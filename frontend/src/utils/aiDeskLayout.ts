export const DESKTOP_SIDEBAR_MIN_WIDTH = 1024
export const DESKTOP_AI_AUTO_OPEN_MIN_WIDTH = 1280

export interface AiDeskContextInput {
  activeTab: 'wiki' | 'inbox' | 'filings'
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
}

export interface AiDeskContext {
  available: boolean
  scopeType: 'wiki' | 'inbox' | 'filing'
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
  drawerMode: 'hidden' | 'docked-desktop' | 'overlay-mobile'
  showMobileFab: boolean
  swipeClosesAiDrawer: boolean
}

export function getInitialAiDeskOpen(viewportWidth: number): boolean {
  return viewportWidth >= DESKTOP_AI_AUTO_OPEN_MIN_WIDTH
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
  return {
    available: Boolean(input.activeWikiId),
    scopeType: 'wiki',
    scopeId: input.activeWikiId,
    scopeLabel: input.activeWikiName || '知识库',
    currentPagePath: input.currentPath,
    currentPageTitle: input.pageTitle || '',
  }
}

export function resolveAiDeskPresentation(input: {
  available: boolean
  aiOpen: boolean
  viewportWidth: number
  coarseSelection: string
}): AiDeskPresentation {
  const isDesktop = input.viewportWidth >= DESKTOP_SIDEBAR_MIN_WIDTH
  const renderDrawer = input.available && input.aiOpen
  return {
    renderDrawer,
    drawerMode: !renderDrawer ? 'hidden' : isDesktop ? 'docked-desktop' : 'overlay-mobile',
    showMobileFab: input.available && !isDesktop && (!input.aiOpen || Boolean(input.coarseSelection)),
    swipeClosesAiDrawer: input.available && input.aiOpen && !isDesktop,
  }
}

export function formatCoarseSelectionFabLabel(
  coarseSelection: string,
  scopeType: 'wiki' | 'inbox' | 'filing',
  filingPageNumber = 0
): string {
  if (!coarseSelection) return '问 AI'
  if (scopeType === 'filing' && filingPageNumber > 0) {
    return `引用选中提问 (${coarseSelection.length}字 · p.${filingPageNumber})`
  }
  return `引用选中提问 (${coarseSelection.length}字)`
}
