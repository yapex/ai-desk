import { useCallback, useEffect, useState } from 'react'
import { CheckCircle2, Loader2, Plus, Sparkles } from 'lucide-react'
import { api } from '../api/client'
import type { KnowledgeQuestionItem } from '../types'

interface QuestionTankPanelProps {
  wikiId: string
  onAskQuestion: (text: string) => void
  onChanged?: () => void
}

export function QuestionTankPanel({
  wikiId,
  onAskQuestion,
  onChanged,
}: QuestionTankPanelProps) {
  const [questions, setQuestions] = useState<KnowledgeQuestionItem[]>([])
  const [loading, setLoading] = useState(false)
  const [newTitle, setNewTitle] = useState('')
  const [extracting, setExtracting] = useState(false)
  const [notice, setNotice] = useState('')

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const res = await api.listLoopQuestions('open')
      setQuestions(res.questions || [])
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const handleAdd = async () => {
    const title = newTitle.trim()
    if (!title) return
    const res = await api.createLoopQuestion({ title })
    setQuestions((prev) => [res.question, ...prev])
    setNewTitle('')
    onChanged?.()
  }

  const handleExtract = async () => {
    setExtracting(true)
    setNotice('')
    try {
      const res = await api.extractLoopQuestions(wikiId || 'yapex_ob')
      setNotice(`已扫描提取 ${res.created_count} 条新问题`)
      await load()
      onChanged?.()
    } finally {
      setExtracting(false)
    }
  }

  const handleMarkAnswered = async (id: string) => {
    await api.patchLoopQuestion(id, { status: 'answered' })
    setQuestions((prev) => prev.filter((q) => q.id !== id))
    onChanged?.()
  }

  return (
    <div className="space-y-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
        <span className="opacity-65">活跃问题池（{questions.length} 条）· 新入收件箱材料将自动匹配</span>
        <div className="flex items-center gap-2">
          {notice && <span className="text-emerald-600 font-medium">{notice}</span>}
          <button
            type="button"
            disabled={extracting}
            onClick={() => void handleExtract()}
            className="inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 font-semibold hover:bg-black/5"
            style={{ borderColor: 'var(--wd-border)', color: 'var(--wd-accent)' }}
          >
            {extracting ? <Loader2 className="h-3 w-3 animate-spin" /> : <Sparkles className="h-3 w-3" />}
            从 Wiki 自动提取未答之问
          </button>
        </div>
      </div>

      <div className="flex gap-1.5">
        <input
          type="text"
          value={newTitle}
          onChange={(e) => setNewTitle(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.nativeEvent.isComposing) void handleAdd()
          }}
          placeholder="挂一个当前最想弄清楚的商业或投资问题…"
          className="flex-1 rounded-xl border px-3 py-1.5 text-xs outline-none"
          style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
        />
        <button
          type="button"
          disabled={!newTitle.trim()}
          onClick={() => void handleAdd()}
          className="inline-flex items-center gap-1 rounded-xl px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-45"
          style={{ backgroundColor: 'var(--wd-accent)' }}
        >
          <Plus className="h-3.5 w-3.5" />
          挂载
        </button>
      </div>

      {loading && questions.length === 0 ? (
        <div className="py-6 text-center text-xs opacity-55">加载活跃问题…</div>
      ) : questions.length === 0 ? (
        <div
          className="rounded-xl border px-4 py-5 text-center text-xs opacity-60"
          style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
        >
          问题舱暂无待解问题，可手动挂载或从 Wiki 活页自动提取。
        </div>
      ) : (
        <div className="space-y-1.5">
          {questions.slice(0, 8).map((q) => (
            <div
              key={q.id}
              className="flex items-start justify-between gap-2 rounded-xl border p-2.5 text-xs"
              style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
            >
              <button
                type="button"
                onClick={() => onAskQuestion(`结合双库既有证据回答这个问题：${q.title}`)}
                className="min-w-0 flex-1 text-left space-y-0.5 hover:opacity-85"
              >
                <div className="font-semibold leading-snug">{q.title}</div>
                <div className="flex flex-wrap items-center gap-1.5 text-[10px] opacity-60">
                  {q.company && <span>{q.company}</span>}
                  {q.topic_cluster && <span>· {q.topic_cluster}</span>}
                  {q.linked_docs.length > 0 && <span>· 已命中 {q.linked_docs.length} 篇稿件</span>}
                </div>
              </button>
              <button
                type="button"
                onClick={() => void handleMarkAnswered(q.id)}
                title="标记为已解答"
                className="shrink-0 rounded-lg border px-2 py-1 text-[10px] font-medium opacity-75 hover:border-emerald-500 hover:text-emerald-700"
                style={{ borderColor: 'var(--wd-border)' }}
              >
                <CheckCircle2 className="h-3 w-3 inline mr-0.5" />
                已解
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
