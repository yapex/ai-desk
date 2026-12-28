import { useState } from 'react'
import {
  Archive,
  BookOpen,
  Check,
  Flame,
  Link2,
  Loader2,
  MessageSquarePlus,
  Send,
  ShieldAlert,
  Sparkles,
  ThumbsDown,
  ThumbsUp,
  X,
} from 'lucide-react'
import { api } from '../api/client'
import type {
  KnowledgeCardItemData,
  KnowledgeCardNote,
  KnowledgeCardVerdict,
} from '../types'
import { formatCardKindBadge } from '../utils/knowledgeLoop'
import { formatStaleBadge, formatTrustTierBadge } from '../utils/okfMetadata'

interface KnowledgeCardItemProps {
  card: KnowledgeCardItemData
  onSelectCluster?: (cluster: string) => void
  onOpenPage: (wikiId: string, relPath: string) => void
  onContinueChat: (card: KnowledgeCardItemData) => void
  onStateChanged: (wikiId: string, relPath: string, patch: Partial<KnowledgeCardItemData>) => void
  onArchived?: (wikiId: string, relPath: string) => void
  onQuestionCreated?: (title: string) => void
  onNotify?: (msg: string) => void
  compact?: boolean
}

export function KnowledgeCardItem({
  card,
  onSelectCluster,
  onOpenPage,
  onContinueChat,
  onStateChanged,
  onArchived,
  onQuestionCreated,
  onNotify,
  compact = false,
}: KnowledgeCardItemProps) {
  const [drawer, setDrawer] = useState<'none' | 'expand' | 'related' | 'note' | 'counter'>('none')
  const [busy, setBusy] = useState<string>('')
  const [expandedText, setExpandedText] = useState<string | null>(null)
  const [relatedCards, setRelatedCards] = useState<KnowledgeCardItemData[] | null>(null)
  const [notes, setNotes] = useState<KnowledgeCardNote[] | null>(null)
  const [noteInput, setNoteInput] = useState('')
  const [counterResult, setCounterResult] = useState<{
    note: KnowledgeCardNote
    suggested_question: string
  } | null>(null)
  const [confirmArchive, setConfirmArchive] = useState(false)

  const badge = formatCardKindBadge(card.kind)
  const trustBadge = formatTrustTierBadge(card)
  const staleBadge = formatStaleBadge(card)

  const handleVerdict = async (next: KnowledgeCardVerdict) => {
    const eff: KnowledgeCardVerdict = card.verdict === next ? 'normal' : next
    setBusy(next)
    try {
      await api.patchWikiCardState(card.wiki_id, {
        rel_path: card.rel_path,
        verdict: eff,
      })
      onStateChanged(card.wiki_id, card.rel_path, { verdict: eff })
      onNotify?.(eff === 'useful' ? '已标为有用，后续优先唤醒' : eff === 'dismissed' ? '已标为不要并降权隐藏' : '已恢复默认状态')
    } finally {
      setBusy('')
    }
  }

  const handleUsed = async () => {
    setBusy('used')
    try {
      await api.patchWikiCardState(card.wiki_id, {
        rel_path: card.rel_path,
        increment_manual_use: true,
      })
      onStateChanged(card.wiki_id, card.rel_path, {
        manual_use_count: card.manual_use_count + 1,
        outlet_score: card.outlet_score + 3,
      })
      onNotify?.('已记录一次实战调用（出口密度 +3）')
    } finally {
      setBusy('')
    }
  }

  const handleToggleExpand = async () => {
    if (drawer === 'expand') {
      setDrawer('none')
      return
    }
    setDrawer('expand')
    if (expandedText === null) {
      setBusy('expand')
      try {
        const pg = await api.getWikiPage(card.wiki_id, card.rel_path)
        setExpandedText(pg.processed_markdown || pg.raw_markdown || card.summary)
      } catch {
        setExpandedText(card.summary)
      } finally {
        setBusy('')
      }
    }
  }

  const handleToggleRelated = async () => {
    if (drawer === 'related') {
      setDrawer('none')
      return
    }
    setDrawer('related')
    if (relatedCards === null) {
      setBusy('related')
      try {
        const res = await api.getRelatedWikiCards(card.wiki_id, card.rel_path, 8)
        setRelatedCards(res.related || [])
      } catch {
        setRelatedCards([])
      } finally {
        setBusy('')
      }
    }
  }

  const handleToggleNote = async () => {
    if (drawer === 'note') {
      setDrawer('none')
      return
    }
    setDrawer('note')
    if (notes === null) {
      setBusy('note')
      try {
        const res = await api.listWikiCardNotes(card.wiki_id, card.rel_path)
        setNotes(res.notes || [])
      } catch {
        setNotes([])
      } finally {
        setBusy('')
      }
    }
  }

  const handleSubmitNote = async () => {
    const content = noteInput.trim()
    if (!content) return
    setBusy('save-note')
    try {
      const res = await api.addWikiCardNote(card.wiki_id, {
        rel_path: card.rel_path,
        note_kind: 'append',
        content,
      })
      setNotes((prev) => [res.note, ...(prev || [])])
      setNoteInput('')
      onStateChanged(card.wiki_id, card.rel_path, {
        open_note_count: card.open_note_count + 1,
      })
      onNotify?.('已记下批注，随时可一键送回收件箱升格')
    } finally {
      setBusy('')
    }
  }

  const handlePromoteNotes = async () => {
    setBusy('promote')
    try {
      const res = await api.promoteWikiCardNotes(card.wiki_id, card.rel_path)
      setNotes((prev) => (prev || []).map((n) => (n.status === 'open' ? { ...n, status: 'merged' } : n)))
      onStateChanged(card.wiki_id, card.rel_path, { open_note_count: 0 })
      onNotify?.(`已将 ${res.promoted_count} 条批注打包送回收件箱（${res.doc.title}）`)
    } finally {
      setBusy('')
    }
  }

  const handleCounter = async () => {
    if (drawer === 'counter' && counterResult) {
      setDrawer('none')
      return
    }
    setDrawer('counter')
    setBusy('counter')
    try {
      const res = await api.runCounterArgument({
        scope_type: 'wiki',
        wiki_id: card.wiki_id,
        target_id: card.rel_path,
      })
      setCounterResult({ note: res.note, suggested_question: res.suggested_question })
      setNotes((prev) => (prev ? [res.note, ...prev] : [res.note]))
      onStateChanged(card.wiki_id, card.rel_path, {
        open_note_count: card.open_note_count + 1,
      })
    } finally {
      setBusy('')
    }
  }

  const handleAddSuggestedQuestion = async () => {
    if (!counterResult?.suggested_question) return
    setBusy('add-q')
    try {
      await api.createLoopQuestion({
        title: counterResult.suggested_question,
        source_type: 'counter',
        source_ref: card.rel_path,
        company: card.kind === 'entity_verdict' ? card.title : '',
        topic_cluster: card.topic_cluster,
      })
      onQuestionCreated?.(counterResult.suggested_question)
      onNotify?.('已挂入案头「问题舱」')
    } finally {
      setBusy('')
    }
  }

  const handleArchive = async () => {
    setBusy('archive')
    try {
      await api.archiveWikiSpark(card.wiki_id, card.rel_path)
      setConfirmArchive(false)
      onArchived?.(card.wiki_id, card.rel_path)
      onNotify?.('已安全归档至 _archive/raw_ideas/')
    } finally {
      setBusy('')
    }
  }

  const canArchive =
    card.rel_path.startsWith('raw/ideas/') || card.rel_path.startsWith('raw/daily/')

  return (
    <article
      className={`rounded-2xl border transition-colors ${compact ? 'p-3' : 'p-4'} space-y-2.5`}
      style={{
        backgroundColor: 'var(--wd-surface)',
        borderColor: card.verdict === 'useful' ? 'var(--wd-accent)' : 'var(--wd-border)',
        opacity: card.verdict === 'dismissed' ? 0.6 : 1,
      }}
    >
      {/* Top Meta Line */}
      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
        <div className="flex flex-wrap items-center gap-1.5 min-w-0">
          {card.updated && <span className="font-mono opacity-55">{card.updated.slice(0, 10)}</span>}
          <span className="rounded px-1.5 py-0.5 text-[10px] font-semibold bg-black/5">
            {card.is_linked ? `🔗 ${card.wiki_name}` : card.wiki_name}
          </span>
          <span className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${badge.className}`}>
            {badge.label}
          </span>
          {card.is_unclassified && (
            <span className="rounded px-1.5 py-0.5 text-[10px] font-semibold bg-amber-500/20 text-amber-800 dark:text-amber-300">
              未分类存量
            </span>
          )}
          {card.relation_reason && (
            <span className="rounded px-1.5 py-0.5 text-[10px] font-semibold bg-purple-500/15 text-purple-700 dark:text-purple-300">
              {card.relation_reason}
            </span>
          )}
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          {card.outlet_score > 0 && (
            <span className="inline-flex items-center gap-0.5 rounded-full bg-orange-500/12 px-2 py-0.5 text-[10px] font-bold text-orange-700 dark:text-orange-300">
              <Flame className="h-3 w-3" />
              出口 {card.outlet_score}
            </span>
          )}
          {card.open_note_count > 0 && (
            <span className="rounded-full bg-blue-500/12 px-2 py-0.5 text-[10px] font-semibold text-blue-700 dark:text-blue-300">
              {card.open_note_count} 条批注
            </span>
          )}
          {card.is_stale && staleBadge && (
            <span
              className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${staleBadge.className}`}
              title={staleBadge.title}
            >
              {card.stale_state === 'malformed' ? '⏰ 日期异常' : '⏰ 数据到期'}
            </span>
          )}
          {card.trust_tier === 'machine-confirmed' && trustBadge && (
            <span
              className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${trustBadge.className}`}
              title={trustBadge.title}
            >
              ⚙ 机器已验
            </span>
          )}
          {card.trust_tier === 'human-reviewed' && trustBadge && (
            <span
              className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${trustBadge.className}`}
              title={trustBadge.title}
            >
              ✓ 已核
            </span>
          )}
        </div>
      </div>

      {/* Title & 2-Line Distillation */}
      <button
        type="button"
        onClick={() => onOpenPage(card.wiki_id, card.rel_path)}
        className="block w-full text-left group"
      >
        <h3 className={`${compact ? 'text-xs' : 'text-sm'} font-bold leading-snug group-hover:underline`}>
          {card.title}
        </h3>
        <p className={`mt-1 line-clamp-2 ${compact ? 'text-[11px]' : 'text-xs'} leading-relaxed opacity-80`}>
          {card.summary}
        </p>
      </button>

      {/* Outlet Targets & Cluster Capsule */}
      <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
        <button
          type="button"
          onClick={() => onSelectCluster?.(card.topic_cluster)}
          className="rounded-full border px-2.5 py-0.5 text-[10px] font-semibold hover:opacity-85"
          style={{
            backgroundColor: 'var(--wd-surface-soft)',
            borderColor: 'var(--wd-border)',
            color: 'var(--wd-accent)',
          }}
        >
          {card.topic_cluster}
        </button>
        {card.applicable_targets.length > 0 && (
          <span className="truncate text-[10px] opacity-60">
            适用：{card.applicable_targets.join('、')}
          </span>
        )}
      </div>

      {/* Two-Row Action Circuit */}
      <div className="flex flex-col gap-1.5 pt-1 border-t" style={{ borderColor: 'var(--wd-border)' }}>
        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            disabled={busy === 'useful'}
            onClick={() => void handleVerdict('useful')}
            className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium transition-colors ${
              card.verdict === 'useful'
                ? 'border-emerald-500 bg-emerald-500/15 text-emerald-700 dark:text-emerald-300'
                : 'hover:bg-black/5'
            }`}
            style={card.verdict === 'useful' ? undefined : { borderColor: 'var(--wd-border)' }}
          >
            <ThumbsUp className="h-3 w-3" />
            有用
          </button>
          <button
            type="button"
            disabled={busy === 'used'}
            onClick={() => void handleUsed()}
            className="inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium hover:bg-black/5"
            style={{ borderColor: 'var(--wd-border)' }}
            title="标记已在分析或决策中使用过一次（出口密度 +3）"
          >
            <Check className="h-3 w-3" />
            用过{card.manual_use_count > 0 ? ` (${card.manual_use_count})` : ''}
          </button>
          <button
            type="button"
            disabled={busy === 'dismissed'}
            onClick={() => void handleVerdict('dismissed')}
            className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium transition-colors ${
              card.verdict === 'dismissed'
                ? 'border-slate-500 bg-slate-500/15 text-slate-700 dark:text-slate-300'
                : 'hover:bg-black/5 opacity-75'
            }`}
            style={card.verdict === 'dismissed' ? undefined : { borderColor: 'var(--wd-border)' }}
          >
            <ThumbsDown className="h-3 w-3" />
            不要
          </button>
          <button
            type="button"
            onClick={() => void handleToggleExpand()}
            className="inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium hover:bg-black/5"
            style={{ borderColor: 'var(--wd-border)' }}
          >
            <BookOpen className="h-3 w-3" />
            {drawer === 'expand' ? '收起原文' : '展开原文'}
          </button>
          <button
            type="button"
            onClick={() => void handleToggleRelated()}
            className="inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium hover:bg-black/5"
            style={{ borderColor: 'var(--wd-border)' }}
          >
            <Link2 className="h-3 w-3" />
            相关
          </button>
          {canArchive && (
            confirmArchive ? (
              <span className="inline-flex items-center gap-1 rounded-lg bg-rose-500/10 px-2 py-0.5 text-[10px] text-rose-700 dark:text-rose-300">
                移至归档？
                <button
                  type="button"
                  disabled={busy === 'archive'}
                  onClick={() => void handleArchive()}
                  className="font-bold underline"
                >
                  确认
                </button>
                <button type="button" onClick={() => setConfirmArchive(false)}>
                  <X className="h-3 w-3" />
                </button>
              </span>
            ) : (
              <button
                type="button"
                onClick={() => setConfirmArchive(true)}
                className="inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium opacity-70 hover:border-rose-400 hover:text-rose-700"
                style={{ borderColor: 'var(--wd-border)' }}
              >
                <Archive className="h-3 w-3" />
                归档清零
              </button>
            )
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            onClick={() => onContinueChat(card)}
            className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-[11px] font-semibold"
            style={{ backgroundColor: 'var(--wd-accent-soft)', color: 'var(--wd-accent)' }}
          >
            <Sparkles className="h-3 w-3" />
            接着聊
          </button>
          <button
            type="button"
            onClick={() => void handleToggleNote()}
            className="inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium hover:bg-black/5"
            style={{ borderColor: 'var(--wd-border)' }}
          >
            <MessageSquarePlus className="h-3 w-3" />
            补一句
          </button>
          <button
            type="button"
            disabled={busy === 'counter'}
            onClick={() => void handleCounter()}
            className="inline-flex items-center gap-1 rounded-lg border border-amber-500/40 bg-amber-500/10 px-2 py-1 text-[11px] font-medium text-amber-800 hover:bg-amber-500/20 dark:text-amber-300"
          >
            {busy === 'counter' ? <Loader2 className="h-3 w-3 animate-spin" /> : <ShieldAlert className="h-3 w-3" />}
            找反例
          </button>
        </div>
      </div>

      {/* Inline Drawers */}
      {drawer === 'expand' && (
        <div
          className="rounded-xl border p-3 text-xs leading-relaxed whitespace-pre-wrap max-h-72 overflow-y-auto"
          style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
        >
          {busy === 'expand' ? '正在读取原文…' : expandedText || card.summary}
        </div>
      )}

      {drawer === 'related' && (
        <div
          className="rounded-xl border p-3 space-y-1.5"
          style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
        >
          <div className="text-[11px] font-semibold opacity-65">关联卡片（反链 / 出链 / 跨库同簇）</div>
          {busy === 'related' ? (
            <div className="text-xs opacity-55">检索关联网络…</div>
          ) : !relatedCards || relatedCards.length === 0 ? (
            <div className="text-xs opacity-55">暂无直接关联卡片</div>
          ) : (
            <div className="grid gap-1.5 sm:grid-cols-2">
              {relatedCards.map((rel) => (
                <button
                  key={`${rel.wiki_id}:${rel.rel_path}`}
                  type="button"
                  onClick={() => onOpenPage(rel.wiki_id, rel.rel_path)}
                  className="rounded-lg border p-2 text-left text-xs hover:border-[var(--wd-accent)]"
                  style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                >
                  <div className="flex items-center justify-between gap-1">
                    <span className="truncate font-semibold">{rel.title}</span>
                    <span className="shrink-0 text-[10px] opacity-55">{rel.relation_reason || rel.wiki_name}</span>
                  </div>
                  <div className="mt-0.5 line-clamp-1 text-[10px] opacity-65">{rel.summary}</div>
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      {drawer === 'note' && (
        <div
          className="rounded-xl border p-3 space-y-2"
          style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
        >
          <div className="flex gap-1.5">
            <input
              type="text"
              value={noteInput}
              onChange={(e) => setNoteInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.nativeEvent.isComposing) void handleSubmitNote()
              }}
              placeholder="补一句直觉、反例或适用条件（零污染存侧车，随时送回收件箱）…"
              className="flex-1 rounded-lg border px-2.5 py-1.5 text-xs outline-none"
              style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
            />
            <button
              type="button"
              disabled={!noteInput.trim() || busy === 'save-note'}
              onClick={() => void handleSubmitNote()}
              className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-semibold text-white disabled:opacity-45"
              style={{ backgroundColor: 'var(--wd-accent)' }}
            >
              <Send className="h-3 w-3" />
              保存
            </button>
          </div>
          {(notes || []).length > 0 && (
            <div className="space-y-1.5">
              <div className="flex items-center justify-between text-[10px] opacity-70">
                <span>历史批注（{(notes || []).length}）</span>
                {(notes || []).some((n) => n.status === 'open') && (
                  <button
                    type="button"
                    disabled={busy === 'promote'}
                    onClick={() => void handlePromoteNotes()}
                    className="font-semibold underline"
                    style={{ color: 'var(--wd-accent)' }}
                  >
                    送回收件箱升格
                  </button>
                )}
              </div>
              {(notes || []).map((n) => (
                <div
                  key={n.id}
                  className="rounded-lg border px-2.5 py-1.5 text-[11px] leading-relaxed"
                  style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                >
                  <span className="mr-1.5 font-semibold opacity-65">
                    {n.note_kind === 'counter' ? '⚡ 反例' : '💬 补一句'} · {n.status === 'merged' ? '已送回' : '待合并'}
                  </span>
                  <span>{n.content}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {drawer === 'counter' && (
        <div
          className="rounded-xl border border-amber-400/50 bg-amber-50/70 p-3 space-y-2 text-xs dark:bg-amber-950/30"
        >
          {busy === 'counter' ? (
            <div className="flex items-center gap-1.5 opacity-75">
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
              正在调取双库判例与排雷边界进行反驳…
            </div>
          ) : counterResult ? (
            <>
              <div className="whitespace-pre-wrap leading-relaxed">{counterResult.note.content}</div>
              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-amber-400/30 pt-2">
                <span className="truncate text-[11px] opacity-75">
                  追问：{counterResult.suggested_question}
                </span>
                <button
                  type="button"
                  disabled={busy === 'add-q'}
                  onClick={() => void handleAddSuggestedQuestion()}
                  className="shrink-0 rounded-full bg-amber-600 px-2.5 py-0.5 text-[10px] font-semibold text-white hover:bg-amber-700"
                >
                  一键挂入问题舱
                </button>
              </div>
            </>
          ) : (
            <div className="opacity-65">暂未生成反驳结果</div>
          )}
        </div>
      )}
    </article>
  )
}
