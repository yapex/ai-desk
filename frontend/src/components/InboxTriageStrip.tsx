import { useEffect, useRef, useState } from 'react'
import { Loader2, MessageSquarePlus, RefreshCw, Send, ShieldAlert } from 'lucide-react'
import { api } from '../api/client'
import type { InboxDoc, InboxTriageResult, KnowledgeCardNote } from '../types'
import { formatNoveltyBadge, formatRecommendedActionLabel } from '../utils/knowledgeLoop'

interface InboxTriageStripProps {
  doc: InboxDoc
  wikiId: string
  onDocUpdated?: (doc: InboxDoc) => void
  onJumpToWikiPage?: (wikiId: string, relPath: string) => void
  onNotify?: (msg: string) => void
  compact?: boolean
}

export function InboxTriageStrip({
  doc,
  wikiId,
  onDocUpdated,
  onJumpToWikiPage,
  onNotify,
  compact = false,
}: InboxTriageStripProps) {
  const meta = (doc.ingest_meta || {}) as Record<string, unknown>
  const triage = (meta.triage || null) as InboxTriageResult | null
  const [triagingDocId, setTriagingDocId] = useState<string | null>(null)
  const triaging = triagingDocId === doc.doc_id
  const [counterBusy, setCounterBusy] = useState(false)
  const [noteOpen, setNoteOpen] = useState(false)
  const [noteInput, setNoteInput] = useState('')
  const [notes, setNotes] = useState<KnowledgeCardNote[]>([])
  const [savingNote, setSavingNote] = useState(false)
  const autoTriagedRef = useRef<Set<string>>(new Set())
  const activeDocIdRef = useRef(doc.doc_id)
  activeDocIdRef.current = doc.doc_id

  useEffect(() => {
    setNotes([])
    if (!noteOpen) return
    let cancelled = false
    const targetId = doc.doc_id
    void api.listInboxDocNotes(targetId).then((res) => {
      if (!cancelled) setNotes(res.notes || [])
    })
    return () => {
      cancelled = true
    }
  }, [noteOpen, doc.doc_id])

  useEffect(() => {
    const targetId = doc.doc_id
    if (compact || triage || doc.review_status !== 'pending' || triagingDocId === targetId) return
    if (autoTriagedRef.current.has(targetId)) return
    autoTriagedRef.current.add(targetId)
    setTriagingDocId(targetId)
    void api
      .triageInboxDoc(targetId, wikiId)
      .then((res) => onDocUpdated?.(res.doc))
      .catch(() => {
        // Silent best-effort auto triage on open
      })
      .finally(() => {
        setTriagingDocId((cur) => (cur === targetId ? null : cur))
      })
  }, [compact, triage, doc.doc_id, doc.review_status, wikiId, triagingDocId, onDocUpdated])

  const handleRunTriage = async () => {
    const targetId = doc.doc_id
    setTriagingDocId(targetId)
    try {
      const res = await api.triageInboxDoc(targetId, wikiId)
      onDocUpdated?.(res.doc)
      onNotify?.('已完成入口预加工体检')
    } finally {
      setTriagingDocId((cur) => (cur === targetId ? null : cur))
    }
  }

  const handleAddNote = async () => {
    const content = noteInput.trim()
    if (!content) return
    setSavingNote(true)
    try {
      const res = await api.addInboxDocNote(doc.doc_id, {
        note_kind: 'append',
        content,
        wiki_id: wikiId,
      })
      setNotes((prev) => [res.note, ...prev])
      setNoteInput('')
      onNotify?.('已保存批注，入库时将自动合并进正文')
    } finally {
      setSavingNote(false)
    }
  }

  const handleCounter = async () => {
    setCounterBusy(true)
    try {
      const res = await api.runCounterArgument({
        scope_type: 'inbox',
        wiki_id: wikiId,
        target_id: doc.doc_id,
      })
      setNotes((prev) => [res.note, ...prev])
      setNoteOpen(true)
      onNotify?.('已生成三点式反驳批注')
    } finally {
      setCounterBusy(false)
    }
  }

  const noveltyBadge = triage ? formatNoveltyBadge(triage.novelty) : null

  return (
    <div
      className={`rounded-xl border ${compact ? 'mt-2 px-2.5 py-2' : 'mb-4 px-3.5 py-2.5'} text-[11px] space-y-1.5`}
      style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
      onClick={(e) => e.stopPropagation()}
    >
      <div className="flex flex-wrap items-center justify-between gap-1.5">
        <div className="flex flex-wrap items-center gap-1.5">
          {triage && noveltyBadge ? (
            <>
              <span className={`rounded-full border px-2 py-0.5 text-[10px] font-bold ${noveltyBadge.className}`}>
                {noveltyBadge.label}
              </span>
              <span className="rounded-full bg-black/5 px-2 py-0.5 text-[10px] font-medium">
                {triage.topic_cluster}
              </span>
              <span className="opacity-70">{formatRecommendedActionLabel(triage.recommended_action)}</span>
            </>
          ) : (
            <span className="opacity-60">尚未运行入口预加工体检（提炼命题 / 冲突检测 / 匹配问题）</span>
          )}
        </div>
        <div className="flex items-center gap-1">
          <button
            type="button"
            disabled={triaging}
            onClick={() => void handleRunTriage()}
            className="inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[10px] font-medium hover:bg-black/5"
            style={{ borderColor: 'var(--wd-border)' }}
          >
            <RefreshCw className={`h-2.5 w-2.5 ${triaging ? 'animate-spin' : ''}`} />
            {triage ? '重跑体检' : '预加工体检'}
          </button>
          <button
            type="button"
            onClick={() => setNoteOpen((v) => !v)}
            className="inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[10px] font-medium hover:bg-black/5"
            style={{ borderColor: 'var(--wd-border)' }}
          >
            <MessageSquarePlus className="h-2.5 w-2.5" />
            补一句
          </button>
          <button
            type="button"
            disabled={counterBusy}
            onClick={() => void handleCounter()}
            className="inline-flex items-center gap-1 rounded-md border border-amber-500/40 bg-amber-500/10 px-2 py-0.5 text-[10px] font-medium text-amber-800 hover:bg-amber-500/20 dark:text-amber-300"
          >
            {counterBusy ? <Loader2 className="h-2.5 w-2.5 animate-spin" /> : <ShieldAlert className="h-2.5 w-2.5" />}
            找反例
          </button>
        </div>
      </div>

      {triage && !compact && triage.propositions.length > 0 && (
        <ul className="list-disc pl-4 space-y-0.5 opacity-85">
          {triage.propositions.map((p, idx) => (
            <li key={idx}>{p}</li>
          ))}
        </ul>
      )}

      {triage && (triage.matched_questions.length > 0 || triage.related_pages.length > 0) && (
        <div className="flex flex-wrap items-center gap-1.5">
          {triage.matched_questions.map((mq) => (
            <span
              key={mq.id}
              className="rounded-md bg-violet-500/12 px-1.5 py-0.5 text-[10px] font-medium text-violet-700 dark:text-violet-300"
            >
              ❓ 关联问题：{mq.title.slice(0, 26)}
            </span>
          ))}
          {triage.related_pages.slice(0, 3).map((rp) => (
            <button
              key={`${rp.wiki_id}:${rp.rel_path}`}
              type="button"
              onClick={() => onJumpToWikiPage?.(rp.wiki_id || wikiId, rp.rel_path)}
              className="rounded-md bg-blue-500/10 px-1.5 py-0.5 text-[10px] font-medium text-blue-700 hover:underline dark:text-blue-300"
            >
              {rp.relation === 'conflict' ? '⚡ ' : ''}[[{rp.title}]]
            </button>
          ))}
        </div>
      )}

      {noteOpen && (
        <div className="space-y-1.5 pt-1 border-t" style={{ borderColor: 'var(--wd-border)' }}>
          <div className="flex gap-1.5">
            <input
              type="text"
              value={noteInput}
              onChange={(e) => setNoteInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.nativeEvent.isComposing) void handleAddNote()
              }}
              placeholder="补一句你的判断或待验证点，点击同意入库时自动合并进正文…"
              className="flex-1 rounded-md border px-2 py-1 text-[11px] outline-none"
              style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
            />
            <button
              type="button"
              disabled={!noteInput.trim() || savingNote}
              onClick={() => void handleAddNote()}
              className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-[10px] font-semibold text-white disabled:opacity-45"
              style={{ backgroundColor: 'var(--wd-accent)' }}
            >
              <Send className="h-2.5 w-2.5" />
              保存
            </button>
          </div>
          {notes.map((n) => (
            <div
              key={n.id}
              className="rounded-md border px-2 py-1 text-[11px] whitespace-pre-wrap leading-relaxed"
              style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
            >
              <span className="font-semibold opacity-65 mr-1">
                {n.note_kind === 'counter' ? '⚡ 反例' : '💬 批注'}：
              </span>
              {n.content}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
