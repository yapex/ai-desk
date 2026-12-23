import type { InboxBatchAction, InboxReviewStatus } from '../types/index.ts'

export const DEFAULT_INBOX_STATUS_FILTER: 'all' | InboxReviewStatus = 'pending'

export interface BatchableInboxDoc {
  doc_id: string
  review_status?: InboxReviewStatus
  pinned?: boolean
  question_count?: number
}

export interface BatchSelectionSummary {
  total: number
  selectedVisibleIds: string[]
  pendingIds: string[]
  rejectedIds: string[]
  ingestedIds: string[]
  eligibleIngestIds: string[]
  pinnedIds: string[]
  unpinnedIds: string[]
  allVisibleSelected: boolean
  someVisibleSelected: boolean
  hasQaNotes: boolean
}

export function pruneSelectedIds(selectedIds: string[], visibleIds: string[]): string[] {
  if (selectedIds.length === 0 || visibleIds.length === 0) return []
  const selectedSet = new Set(selectedIds)
  const out: string[] = []
  for (const id of visibleIds) {
    if (selectedSet.has(id)) {
      out.push(id)
    }
  }
  return out
}

export function toggleDocSelection(
  selectedIds: string[],
  targetId: string,
  visibleIds: string[],
  anchorId: string | null,
  shiftKey: boolean
): { selectedIds: string[]; anchorId: string } {
  const currentSet = new Set(selectedIds)
  const targetIdx = visibleIds.indexOf(targetId)

  if (shiftKey && anchorId && targetIdx !== -1) {
    const anchorIdx = visibleIds.indexOf(anchorId)
    if (anchorIdx !== -1) {
      const start = Math.min(anchorIdx, targetIdx)
      const end = Math.max(anchorIdx, targetIdx)
      const shouldSelect = !currentSet.has(targetId)
      for (let i = start; i <= end; i++) {
        if (shouldSelect) {
          currentSet.add(visibleIds[i])
        } else {
          currentSet.delete(visibleIds[i])
        }
      }
      return {
        selectedIds: visibleIds.filter((id) => currentSet.has(id)),
        anchorId,
      }
    }
  }

  if (currentSet.has(targetId)) {
    currentSet.delete(targetId)
  } else {
    currentSet.add(targetId)
  }

  return {
    selectedIds: visibleIds.filter((id) => currentSet.has(id)),
    anchorId: targetId,
  }
}

export function toggleSelectAllVisible(selectedIds: string[], visibleIds: string[]): string[] {
  if (visibleIds.length === 0) return []
  const selectedSet = new Set(selectedIds)
  const allSelected = visibleIds.every((id) => selectedSet.has(id))
  return allSelected ? [] : [...visibleIds]
}

export function invertVisibleSelection(selectedIds: string[], visibleIds: string[]): string[] {
  if (visibleIds.length === 0) return []
  const selectedSet = new Set(selectedIds)
  return visibleIds.filter((id) => !selectedSet.has(id))
}

export function summarizeBatchSelection(
  docs: BatchableInboxDoc[],
  selectedIds: string[]
): BatchSelectionSummary {
  const selectedSet = new Set(selectedIds)
  const selectedVisibleIds: string[] = []
  const pendingIds: string[] = []
  const rejectedIds: string[] = []
  const ingestedIds: string[] = []
  const eligibleIngestIds: string[] = []
  const pinnedIds: string[] = []
  const unpinnedIds: string[] = []
  let hasQaNotes = false

  for (const doc of docs) {
    if (!selectedSet.has(doc.doc_id)) continue
    selectedVisibleIds.push(doc.doc_id)
    const status: InboxReviewStatus = doc.review_status || 'pending'
    if (status === 'ingested') {
      ingestedIds.push(doc.doc_id)
    } else if (status === 'rejected') {
      rejectedIds.push(doc.doc_id)
      eligibleIngestIds.push(doc.doc_id)
    } else {
      pendingIds.push(doc.doc_id)
      eligibleIngestIds.push(doc.doc_id)
    }
    if (doc.pinned) {
      pinnedIds.push(doc.doc_id)
    } else {
      unpinnedIds.push(doc.doc_id)
    }
    if ((doc.question_count || 0) > 0) {
      hasQaNotes = true
    }
  }

  const total = selectedVisibleIds.length
  const allVisibleSelected = docs.length > 0 && total === docs.length
  const someVisibleSelected = total > 0 && total < docs.length

  return {
    total,
    selectedVisibleIds,
    pendingIds,
    rejectedIds,
    ingestedIds,
    eligibleIngestIds,
    pinnedIds,
    unpinnedIds,
    allVisibleSelected,
    someVisibleSelected,
    hasQaNotes,
  }
}

export function formatBatchActionResult(params: {
  action: InboxBatchAction
  review_status?: 'pending' | 'rejected'
  succeeded: number
  skipped: number
  failed: number
}): string {
  const verb =
    params.action === 'delete'
      ? '已删除'
      : params.action === 'pin'
        ? '已置顶'
        : params.action === 'unpin'
          ? '已取消置顶'
          : params.action === 'ingest'
            ? '已入库'
            : params.review_status === 'rejected'
              ? '已标记暂不入库'
              : '已恢复待审'

  const base = `${verb} ${params.succeeded} 篇稿件`
  const extras: string[] = []
  if (params.skipped > 0) extras.push(`跳过 ${params.skipped} 篇`)
  if (params.failed > 0) extras.push(`失败 ${params.failed} 篇`)
  return extras.length > 0 ? `${base}（${extras.join('，')}）` : base
}
