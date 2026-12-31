import type {
  InboxChannel,
  InboxDoc,
  KnowledgeCardItemData,
  KnowledgeCardKind,
  LoopJobKey,
  TriageNovelty,
  TriageRecommendedAction,
} from '../types/index.ts'

export const INBOX_CHANNELS: { id: 'all' | InboxChannel; label: string; emoji: string }[] = [
  { id: 'all', label: '全部', emoji: '' },
  { id: 'primary_watch', label: '一手追踪', emoji: '📡' },
  { id: 'sprout', label: '夜班发芽', emoji: '🌱' },
  { id: 'mature', label: '聚类催熟', emoji: '🧩' },
  { id: 'curate', label: '对话萃取', emoji: '💬' },
  { id: 'conflict', label: '冲突裁决', emoji: '⚡' },
  { id: 'external', label: '外部输入', emoji: '📥' },
]

export function classifyInboxChannel(doc: InboxDoc): InboxChannel {
  const meta = doc.ingest_meta as Record<string, unknown> | null | undefined
  if (meta && typeof meta.loop_channel === 'string') {
    const ch = meta.loop_channel.trim().toLowerCase()
    if (
      ch === 'sprout' ||
      ch === 'mature' ||
      ch === 'curate' ||
      ch === 'conflict' ||
      ch === 'primary_watch' ||
      ch === 'external'
    ) {
      return ch
    }
  }
  const hint = (doc.source_hint || '').trim()
  const title = (doc.title || '').trim()
  if (hint.includes('一手信息追踪') || title.startsWith('[一手追踪]')) return 'primary_watch'
  if (hint.includes('夜班发芽') || hint.includes('本地发芽') || title.startsWith('[发芽]')) return 'sprout'
  if (hint.includes('聚类催熟') || hint.includes('概念催熟') || title.startsWith('[催熟]')) return 'mature'
  if (hint.includes('夜间自动沉淀') || hint.includes('对话萃取') || title.startsWith('[沉淀]')) return 'curate'
  if (
    hint.includes('冲突裁决') ||
    hint.includes('反驳舱') ||
    title.startsWith('[冲突') ||
    title.startsWith('🔴 [冲突')
  ) {
    return 'conflict'
  }
  return 'external'
}

export function filterInboxDocsByChannel(
  docs: InboxDoc[],
  channel: 'all' | InboxChannel
): InboxDoc[] {
  if (channel === 'all') return docs
  return docs.filter((d) => classifyInboxChannel(d) === channel)
}

export function formatNoveltyBadge(novelty: TriageNovelty | string): {
  label: string
  className: string
} {
  if (novelty === 'conflict') {
    return {
      label: '🔴 潜在冲突',
      className: 'bg-rose-500/15 text-rose-700 dark:text-rose-300 border-rose-400/50',
    }
  }
  if (novelty === 'duplicate') {
    return {
      label: '⚪ 库内已有',
      className: 'bg-slate-500/15 text-slate-700 dark:text-slate-300 border-slate-400/40',
    }
  }
  return {
    label: '🟢 新增量',
    className: 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border-emerald-400/50',
  }
}

export function formatCardKindBadge(kind: KnowledgeCardKind | string): {
  label: string
  className: string
} {
  switch (kind) {
    case 'concept':
      return {
        label: '概念活页',
        className: 'bg-blue-500/12 text-blue-700 dark:text-blue-300',
      }
    case 'entity_verdict':
      return {
        label: '公司判定',
        className: 'bg-emerald-500/12 text-emerald-700 dark:text-emerald-300',
      }
    case 'research':
      return {
        label: '专题研究',
        className: 'bg-violet-500/12 text-violet-700 dark:text-violet-300',
      }
    case 'topic_people':
      return {
        label: '主题/人物',
        className: 'bg-cyan-500/12 text-cyan-700 dark:text-cyan-300',
      }
    default:
      return {
        label: '待挖掘碎片',
        className: 'bg-amber-500/15 text-amber-800 dark:text-amber-300',
      }
  }
}

export function formatRecommendedActionLabel(action: TriageRecommendedAction | string): string {
  switch (action) {
    case 'merge_live':
      return '建议并入既有活页'
    case 'new_concept':
      return '建议升格新概念页'
    case 'discard':
      return '建议直接丢弃'
    default:
      return '建议留存观察'
  }
}

export function formatLoopJobLabel(jobKey: LoopJobKey | string): string {
  switch (jobKey) {
    case 'daily_sprout':
      return '本地旧知唤醒与发芽'
    case 'nightly_curate':
      return '夜间会话与批注萃取'
    case 'cluster_mature':
      return '主题簇密度催熟'
    case 'conflict_scan':
      return '反驳舱冲突巡检'
    case 'primary_watch':
      return '关注公司一手信息追踪'
    default:
      return jobKey
  }
}

export function filterAndSortCards(
  cards: KnowledgeCardItemData[],
  options: {
    cluster?: string
    kind?: string
    verdict?: string
    sort?: 'outlet' | 'recent' | 'dormant'
    q?: string
  } = {}
): KnowledgeCardItemData[] {
  const cluster = (options.cluster || '').trim()
  const kind = (options.kind || 'all').trim().toLowerCase()
  const verdict = (options.verdict || 'active').trim().toLowerCase()
  const sort = options.sort || 'outlet'
  const qNorm = (options.q || '').trim().toLowerCase()

  let out = cards.slice()
  if (cluster && cluster !== 'all') {
    out = out.filter((c) => c.topic_cluster === cluster)
  }
  if (kind && kind !== 'all') {
    if (kind === 'unclassified') {
      out = out.filter((c) => c.is_unclassified)
    } else {
      out = out.filter((c) => c.kind === kind)
    }
  }
  if (verdict === 'active') {
    out = out.filter((c) => c.verdict !== 'dismissed')
  } else if (verdict === 'normal' || verdict === 'useful' || verdict === 'dismissed') {
    out = out.filter((c) => c.verdict === verdict)
  }
  if (qNorm) {
    out = out.filter((c) => {
      const hay = `${c.title} ${c.summary} ${c.topic_cluster} ${c.tags.join(' ')} ${c.applicable_targets.join(' ')}`.toLowerCase()
      return hay.includes(qNorm)
    })
  }

  if (sort === 'recent') {
    out.sort((a, b) => (b.updated || '0000-00-00').localeCompare(a.updated || '0000-00-00') || b.outlet_score - a.outlet_score)
  } else if (sort === 'dormant') {
    out.sort((a, b) => a.outlet_score - b.outlet_score || (a.updated || '9999-99-99').localeCompare(b.updated || '9999-99-99'))
  } else {
    out.sort((a, b) => b.outlet_score - a.outlet_score || Number(b.verdict === 'useful') - Number(a.verdict === 'useful') || (b.updated || '').localeCompare(a.updated || ''))
  }
  return out
}

export function computeClusterSummary(cards: KnowledgeCardItemData[]): { name: string; count: number }[] {
  const map = new Map<string, number>()
  for (const c of cards) {
    if (c.verdict === 'dismissed') continue
    map.set(c.topic_cluster, (map.get(c.topic_cluster) || 0) + 1)
  }
  return Array.from(map.entries())
    .map(([name, count]) => ({ name, count }))
    .sort((a, b) => b.count - a.count || a.name.localeCompare(b.name))
}

export function mergeUpdatedInboxDoc(
  prev: InboxDoc | null,
  updated: InboxDoc
): InboxDoc | null {
  if (!prev || prev.doc_id !== updated.doc_id) return prev
  return {
    ...prev,
    ...updated,
    markdown_content:
      updated.markdown_content !== undefined && updated.markdown_content !== null
        ? updated.markdown_content
        : prev.markdown_content,
    context_text:
      updated.context_text !== undefined && updated.context_text !== null
        ? updated.context_text
        : prev.context_text,
  }
}
