import { useEffect, useRef, useState } from 'react'
import {
  BookOpen,
  ChevronDown,
  ChevronRight,
  FilePlus2,
  Loader2,
  Plus,
  Send,
  Sparkles,
  Square,
  Trash2,
  X,
} from 'lucide-react'
import { api } from '../api/client'
import type { QACitation, QAMessage, QAThread, WikiPreset } from '../types'
import { linkifyAiWikilinks } from '../utils/markdown'
import { MarkdownArticle } from './MarkdownArticle'

const DEFAULT_FILING_PROMPTS = [
  '对照 Wiki 既有判断，这条披露是否构成印证或证伪？',
  '拆解本页关键数据、会计口径变化与同比/环比驱动。',
  '本页是否有管理层叙事漂移、指引收窄或潜在现金流风险？',
]

const DEFAULT_INBOX_PROMPTS = [
  '对照当前 Wiki 判断，这份稿件是否值得入库，有没有冲突？',
  '提炼本稿件的核心结论、关键数据依据与潜在反证风险。',
  '哪些内容适合消化进既有公司活页，哪些更适合新开专题或留存 raw？',
]

interface AiDeskDrawerProps {
  open: boolean
  scopeType: 'wiki' | 'inbox' | 'filing'
  scopeId: string
  wikiId?: string
  scopeLabel: string
  currentPagePath: string
  currentPageTitle: string
  filingContext?: {
    filingPath: string
    pageNumber?: number
    entityPath?: string
    title?: string
  }
  pendingQuote: string
  pendingQuestion?: string
  presets: WikiPreset[]
  activeThread: QAThread | null
  threads: QAThread[]
  activeBackendLabel: string
  onClearQuote: () => void
  onClearPendingQuestion?: () => void
  onSelectThread: (threadId: string | null) => void
  onDeleteThread: (threadId: string) => void
  onThreadUpdated: (threadId: string) => Promise<void>
  onNavigateWikilink: (relPath: string) => void
  onResolveWikilink: (rawTarget: string) => void
  onOpenWriteback?: (msg: QAMessage) => void
  onOpenRoutingSettings?: () => void
  onClose: () => void
  focusTrigger: number
}

export function AiDeskDrawer({
  open,
  scopeType,
  scopeId,
  wikiId,
  scopeLabel,
  currentPagePath,
  currentPageTitle,
  filingContext,
  pendingQuote,
  pendingQuestion,
  presets,
  activeThread,
  threads,
  activeBackendLabel,
  onClearQuote,
  onClearPendingQuestion,
  onSelectThread,
  onDeleteThread,
  onThreadUpdated,
  onNavigateWikilink,
  onResolveWikilink,
  onOpenWriteback,
  onOpenRoutingSettings,
  onClose,
  focusTrigger,
}: AiDeskDrawerProps) {
  const [input, setInput] = useState('')
  const [includeCurrentPage, setIncludeCurrentPage] = useState(true)
  const [streaming, setStreaming] = useState(false)
  const [streamText, setStreamText] = useState('')
  const [streamCitations, setStreamCitations] = useState<QACitation[]>([])
  const [streamError, setStreamError] = useState<string | null>(null)
  const [optimisticUserMsg, setOptimisticUserMsg] = useState<QAMessage | null>(null)
  const [expandedCits, setExpandedCits] = useState<Record<string, boolean>>({})

  const abortRef = useRef<AbortController | null>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const listEndRef = useRef<HTMLDivElement>(null)
  const scopeKey = `${scopeType}::${scopeId}::${filingContext?.filingPath || ''}`
  const scopeKeyRef = useRef(scopeKey)
  scopeKeyRef.current = scopeKey

  useEffect(() => {
    abortRef.current?.abort()
    abortRef.current = null
    setStreaming(false)
    setStreamText('')
    setStreamCitations([])
    setStreamError(null)
    setOptimisticUserMsg(null)
    return () => {
      abortRef.current?.abort()
      abortRef.current = null
    }
  }, [scopeKey])

  useEffect(() => {
    if (open) {
      window.setTimeout(() => inputRef.current?.focus(), 60)
    }
  }, [open, focusTrigger])

  useEffect(() => {
    if (pendingQuestion) {
      setInput(pendingQuestion)
      onClearPendingQuestion?.()
      window.setTimeout(() => inputRef.current?.focus(), 60)
    }
  }, [pendingQuestion, onClearPendingQuestion])

  const hasRunningAssistant =
    !streaming &&
    Boolean(
      activeThread?.messages?.some((m) => m.role === 'assistant' && m.status === 'running')
    )

  useEffect(() => {
    if (!hasRunningAssistant || !activeThread?.id) return
    const threadId = activeThread.id
    const timer = window.setInterval(() => {
      void onThreadUpdated(threadId)
    }, 2500)
    return () => window.clearInterval(timer)
  }, [hasRunningAssistant, activeThread?.id, onThreadUpdated])

  useEffect(() => {
    listEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [activeThread?.messages?.length, streamText, optimisticUserMsg])

  if (!open) return null

  const sendQuestion = async (questionOverride?: string, presetId?: string) => {
    const qText = (questionOverride ?? input).trim()
    if (!qText && !presetId) return
    if (streaming || !scopeId) return

    const scopeKeySnap = scopeKeyRef.current
    const displayQ =
      qText || presets.find((p) => p.id === presetId)?.label || '执行分析'
    const usedQuote = pendingQuote.trim()
    if (!questionOverride) setInput('')
    onClearQuote()
    setStreamError(null)
    setStreamText('')
    setStreamCitations([])
    setOptimisticUserMsg({
      id: 'pending-user',
      thread_id: activeThread?.id || '',
      role: 'user',
      content: displayQ,
      quote: usedQuote,
      page_path: currentPagePath,
      citations: [],
      model_label: '',
      status: 'done',
      created_at: new Date().toISOString(),
    })
    setStreaming(true)

    const ctrl = new AbortController()
    abortRef.current = ctrl
    let resolvedTid = activeThread?.id || ''

    try {
      await api.askQAStream(
        {
          scope_type: scopeType,
          scope_id: scopeId,
          wiki_id: scopeType === 'inbox' ? wikiId || undefined : undefined,
          page_path: currentPagePath,
          quote: usedQuote,
          question: qText || undefined,
          preset: presetId,
          include_current_page: scopeType === 'wiki' ? includeCurrentPage : undefined,
          thread_id: activeThread?.id || null,
          filing_path: scopeType === 'filing' ? filingContext?.filingPath : undefined,
          page_number:
            scopeType === 'filing' && filingContext?.pageNumber && filingContext.pageNumber > 0
              ? filingContext.pageNumber
              : undefined,
          entity_path: scopeType === 'filing' ? filingContext?.entityPath || undefined : undefined,
        },
        {
          onMeta: (meta) => {
            if (scopeKeyRef.current !== scopeKeySnap) return
            resolvedTid = meta.thread_id
            setStreamCitations(meta.citations || [])
          },
          onDelta: (delta) => {
            if (scopeKeyRef.current !== scopeKeySnap) return
            setStreamText((prev) => prev + delta)
          },
          onDone: (done) => {
            if (scopeKeyRef.current !== scopeKeySnap) return
            resolvedTid = done.thread_id
          },
          onError: (err) => {
            if (scopeKeyRef.current !== scopeKeySnap) return
            setStreamError(err)
          },
        },
        ctrl.signal
      )
      if (resolvedTid && scopeKeyRef.current === scopeKeySnap) {
        await onThreadUpdated(resolvedTid)
      }
    } catch (err) {
      if ((err as Error).name !== 'AbortError' && scopeKeyRef.current === scopeKeySnap) {
        setStreamError(err instanceof Error ? err.message : '请求失败')
        if (resolvedTid) {
          await onThreadUpdated(resolvedTid).catch(() => {})
        }
      }
    } finally {
      if (abortRef.current === ctrl) {
        abortRef.current = null
      }
      if (scopeKeyRef.current === scopeKeySnap) {
        setStreaming(false)
        setStreamText('')
        setOptimisticUserMsg(null)
      }
    }
  }

  const messages = activeThread?.messages || []
  const displayMessages = optimisticUserMsg ? [...messages, optimisticUserMsg] : messages

  return (
    <aside
      className="flex h-full w-full flex-col border-l sm:w-[400px] lg:w-[410px] shrink-0"
      style={{
        backgroundColor: 'var(--wd-surface)',
        borderColor: 'var(--wd-border)',
      }}
    >
      {/* Header */}
      <div
        className="flex items-center justify-between gap-2 border-b px-3.5 py-2.5"
        style={{
          backgroundColor: 'var(--wd-surface-soft)',
          borderColor: 'var(--wd-border)',
        }}
      >
        <div className="min-w-0">
          <div className="flex items-center gap-1.5 text-sm font-bold">
            <Sparkles className="h-4 w-4 text-amber-500" />
            <span>AI 案头伴读</span>
          </div>
          <div className="truncate text-[11px] opacity-60">
            <span>{scopeLabel}</span>
            {scopeType === 'filing' && filingContext?.pageNumber ? (
              <span> · p.{filingContext.pageNumber}</span>
            ) : null}
            <span> · </span>
            {onOpenRoutingSettings ? (
              <button
                type="button"
                onClick={onOpenRoutingSettings}
                title="点击切换问答后端路由"
                className="hover:underline"
              >
                {activeBackendLabel}
              </button>
            ) : (
              <span>{activeBackendLabel}</span>
            )}
          </div>
        </div>
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={() => onSelectThread(null)}
            title="新建对话"
            className="flex items-center gap-1 rounded-lg border px-2 py-1 text-xs hover:bg-black/5"
            style={{ borderColor: 'var(--wd-border)' }}
          >
            <Plus className="h-3.5 w-3.5" />
            新对话
          </button>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 opacity-60 hover:bg-black/5 hover:opacity-100"
            aria-label="关闭 AI 面板"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      </div>

      {/* Thread Selector & Context Controls */}
      <div
        className="flex flex-wrap items-center justify-between gap-2 border-b px-3.5 py-2 text-xs"
        style={{ borderColor: 'var(--wd-border)' }}
      >
        <div className="flex min-w-0 flex-1 items-center gap-1">
          <select
            value={activeThread?.id || ''}
            onChange={(e) => onSelectThread(e.target.value || null)}
            className="min-w-0 flex-1 truncate rounded-lg border px-2 py-1 text-xs outline-none"
            style={{
              backgroundColor: 'var(--wd-surface-soft)',
              borderColor: 'var(--wd-border)',
              color: 'var(--wd-ink)',
            }}
          >
            <option value="">✨ 新建会话...</option>
            {threads.map((t) => (
              <option key={t.id} value={t.id}>
                {t.title} ({t.message_count || 0})
              </option>
            ))}
          </select>
          {activeThread && (
            <button
              type="button"
              onClick={() => onDeleteThread(activeThread.id)}
              title="删除当前会话"
              className="rounded-lg p-1.5 opacity-55 hover:bg-red-500/10 hover:text-red-500 hover:opacity-100"
            >
              <Trash2 className="h-3.5 w-3.5" />
            </button>
          )}
        </div>

        {scopeType === 'wiki' && currentPagePath && (
          <label className="flex cursor-pointer items-center gap-1.5 text-[11px] opacity-80 select-none">
            <input
              type="checkbox"
              checked={includeCurrentPage}
              onChange={(e) => setIncludeCurrentPage(e.target.checked)}
              className="rounded accent-blue-600"
            />
            <span className="truncate max-w-[130px]" title={currentPageTitle}>
              带入当前页
            </span>
          </label>
        )}
      </div>

      {/* Messages Area */}
      <div className="flex-1 overflow-y-auto p-3.5 space-y-4">
        {displayMessages.length === 0 && !streaming && (
          <div className="space-y-3 py-4">
            <div className="text-xs opacity-65 leading-relaxed">
              {scopeType === 'filing'
                ? filingContext?.pageNumber
                  ? `可直接划选正文片段发问，或围绕当前第 ${filingContext.pageNumber} 页与关联 Wiki 判断交叉核验。`
                  : '可直接划选正文片段发问，或结合关联 Wiki 判断对整份财报/纪要交叉核验。'
                : scopeType === 'inbox'
                  ? wikiId
                    ? '可直接划选稿件片段发问，自动携带报告全文与当前知识库关联笔记进行审稿对照。'
                    : '可直接划选稿件片段发问，围绕当前报告正文提炼与核查。'
                  : '可直接划选正文片段发问，或全库联动检索提问（自动携带当前库内 Top-6 相关笔记）。'}
            </div>
            {scopeType === 'wiki' && presets.length > 0 && (
              <div className="space-y-1.5">
                <div className="text-[11px] font-semibold opacity-55">投研 & 挖掘快捷指令</div>
                <div className="flex flex-wrap gap-1.5">
                  {presets.map((p) => (
                    <button
                      key={p.id}
                      type="button"
                      onClick={() => void sendQuestion(undefined, p.id)}
                      className="rounded-lg border px-2.5 py-1.5 text-left text-xs font-medium transition-colors hover:border-blue-400"
                      style={{
                        backgroundColor: 'var(--wd-surface-soft)',
                        borderColor: 'var(--wd-border)',
                      }}
                    >
                      ✦ {p.label}
                    </button>
                  ))}
                </div>
              </div>
            )}
            {scopeType === 'filing' && (
              <div className="space-y-1.5">
                <div className="text-[11px] font-semibold opacity-55">财报精读快捷提问</div>
                <div className="flex flex-wrap gap-1.5">
                  {DEFAULT_FILING_PROMPTS.map((p) => (
                    <button
                      key={p}
                      type="button"
                      onClick={() => void sendQuestion(p)}
                      className="rounded-lg border px-2.5 py-1.5 text-left text-xs font-medium transition-colors hover:border-blue-400"
                      style={{
                        backgroundColor: 'var(--wd-surface-soft)',
                        borderColor: 'var(--wd-border)',
                      }}
                    >
                      ✦ {p}
                    </button>
                  ))}
                </div>
              </div>
            )}
            {scopeType === 'inbox' && (
              <div className="space-y-1.5">
                <div className="text-[11px] font-semibold opacity-55">收件箱审稿快捷提问</div>
                <div className="flex flex-wrap gap-1.5">
                  {DEFAULT_INBOX_PROMPTS.map((p) => (
                    <button
                      key={p}
                      type="button"
                      onClick={() => void sendQuestion(p)}
                      className="rounded-lg border px-2.5 py-1.5 text-left text-xs font-medium transition-colors hover:border-blue-400"
                      style={{
                        backgroundColor: 'var(--wd-surface-soft)',
                        borderColor: 'var(--wd-border)',
                      }}
                    >
                      ✦ {p}
                    </button>
                  ))}
                </div>
              </div>
            )}
            {threads.length > 0 && !activeThread && (
              <div className="space-y-1.5 pt-2 border-t" style={{ borderColor: 'var(--wd-border)' }}>
                <div className="text-[11px] font-semibold opacity-55">
                  历史对话（{threads.length}）
                </div>
                <div className="space-y-1">
                  {threads.slice(0, 5).map((t) => (
                    <button
                      key={t.id}
                      type="button"
                      onClick={() => onSelectThread(t.id)}
                      className="flex w-full items-center justify-between gap-2 rounded-lg border px-2.5 py-1.5 text-left text-xs hover:border-blue-400"
                      style={{
                        backgroundColor: 'var(--wd-surface-soft)',
                        borderColor: 'var(--wd-border)',
                      }}
                    >
                      <span className="truncate">{t.title}</span>
                      <span className="shrink-0 text-[10px] opacity-55">{t.message_count || 0}</span>
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}

        {displayMessages.map((msg) => {
          if (msg.role === 'user') {
            return (
              <div key={msg.id} className="flex flex-col items-end space-y-1">
                {msg.quote && (
                  <div
                    className="max-w-[92%] rounded-xl border-l-2 px-3 py-1.5 text-[11px] opacity-80 line-clamp-4"
                    style={{
                      backgroundColor: 'var(--wd-surface-soft)',
                      borderColor: 'var(--wd-accent)',
                    }}
                  >
                    “{msg.quote}”
                  </div>
                )}
                <div
                  className="max-w-[90%] rounded-2xl rounded-tr-sm px-3.5 py-2 text-xs leading-relaxed text-white whitespace-pre-wrap"
                  style={{ backgroundColor: 'var(--wd-accent)' }}
                >
                  {msg.content}
                </div>
              </div>
            )
          }

          const citsOpen = expandedCits[msg.id] ?? false
          return (
            <div
              key={msg.id}
              className="rounded-2xl border p-3.5 space-y-2.5"
              style={{
                backgroundColor: 'var(--wd-surface-soft)',
                borderColor: 'var(--wd-border)',
              }}
            >
              {msg.citations && msg.citations.length > 0 && (
                <div className="border-b pb-2" style={{ borderColor: 'var(--wd-border)' }}>
                  <button
                    type="button"
                    onClick={() =>
                      setExpandedCits((prev) => ({ ...prev, [msg.id]: !citsOpen }))
                    }
                    className="flex items-center gap-1 text-[11px] font-medium opacity-75 hover:opacity-100"
                  >
                    {citsOpen ? (
                      <ChevronDown className="h-3 w-3" />
                    ) : (
                      <ChevronRight className="h-3 w-3" />
                    )}
                    <BookOpen className="h-3 w-3" />
                    检索参考了 {msg.citations.length} 篇库内笔记
                  </button>
                  {citsOpen && (
                    <div className="mt-2 flex flex-wrap gap-1.5">
                      {msg.citations.map((c) => (
                        <button
                          key={c.rel_path}
                          type="button"
                          onClick={() => onNavigateWikilink(c.rel_path)}
                          title={c.snippet}
                          className="rounded-md px-2 py-0.5 text-[11px] font-medium hover:underline"
                          style={{
                            backgroundColor: 'var(--wd-accent-soft)',
                            color: 'var(--wd-accent)',
                          }}
                        >
                          {c.title}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {msg.status === 'error' ? (
                <div className="rounded-lg border border-red-300 bg-red-50/80 p-2.5 text-xs text-red-700">
                  {msg.content || '模型请求失败'}
                </div>
              ) : msg.status === 'running' && !msg.content ? (
                <div className="flex items-center gap-2 text-xs opacity-65">
                  <Loader2 className="h-3.5 w-3.5 animate-spin text-amber-500" />
                  后台仍在回答中，稍后自动刷新结果…
                </div>
              ) : (
                <>
                  <div className="ai-reply-prose">
                    <MarkdownArticle
                      markdown={linkifyAiWikilinks(msg.content)}
                      onNavigateWikilink={(p) => onNavigateWikilink(p)}
                      onResolveWikilink={onResolveWikilink}
                    />
                  </div>
                  {msg.status === 'running' && (
                    <div className="flex items-center gap-1.5 text-[11px] text-amber-700">
                      <Loader2 className="h-3 w-3 animate-spin" />
                      后台仍在回答中，稍后自动刷新结果…
                    </div>
                  )}
                </>
              )}

              {(msg.model_label || (onOpenWriteback && msg.status !== 'error' && msg.status !== 'running' && msg.content)) && (
                <div className="flex items-center justify-between gap-2 pt-1 border-t" style={{ borderColor: 'var(--wd-border)' }}>
                  {onOpenWriteback && msg.status !== 'error' && msg.status !== 'running' && msg.content ? (
                    <button
                      type="button"
                      onClick={() => onOpenWriteback(msg)}
                      className="flex items-center gap-1 rounded-md px-2 py-0.5 text-[11px] font-semibold hover:underline"
                      style={{
                        backgroundColor: 'var(--wd-accent-soft)',
                        color: 'var(--wd-accent)',
                      }}
                    >
                      <FilePlus2 className="h-3 w-3" />
                      沉淀到 Wiki
                    </button>
                  ) : (
                    <span />
                  )}
                  {msg.model_label && (
                    <div className="text-[10px] opacity-45 text-right">{msg.model_label}</div>
                  )}
                </div>
              )}
            </div>
          )
        })}

        {streaming && (
          <div
            className="rounded-2xl border p-3.5 space-y-2"
            style={{
              backgroundColor: 'var(--wd-surface-soft)',
              borderColor: 'var(--wd-border)',
            }}
          >
            {streamCitations.length > 0 && (
              <div className="flex flex-wrap items-center gap-1 border-b pb-2 text-[11px]" style={{ borderColor: 'var(--wd-border)' }}>
                <span className="opacity-60 mr-1">引用：</span>
                {streamCitations.map((c) => (
                  <button
                    key={c.rel_path}
                    type="button"
                    onClick={() => onNavigateWikilink(c.rel_path)}
                    className="rounded px-1.5 py-0.5 text-[10px]"
                    style={{
                      backgroundColor: 'var(--wd-accent-soft)',
                      color: 'var(--wd-accent)',
                    }}
                  >
                    {c.title}
                  </button>
                ))}
              </div>
            )}
            {streamText ? (
              <div className="ai-reply-prose">
                <MarkdownArticle
                  markdown={linkifyAiWikilinks(streamText)}
                  onNavigateWikilink={(p) => onNavigateWikilink(p)}
                  onResolveWikilink={onResolveWikilink}
                />
              </div>
            ) : (
              <div className="flex items-center gap-2 text-xs opacity-60">
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                正在检索知识库并思考...
              </div>
            )}
          </div>
        )}

        {streamError && (
          <div className="rounded-xl border border-red-300 bg-red-50/80 p-3 text-xs text-red-700">
            {streamError}
          </div>
        )}
        <div ref={listEndRef} />
      </div>

      {/* Composer */}
      <div
        className="border-t p-3 space-y-2"
        style={{
          backgroundColor: 'var(--wd-surface-soft)',
          borderColor: 'var(--wd-border)',
        }}
      >
        {pendingQuote && (
          <div
            className="flex items-start justify-between gap-2 rounded-xl border px-2.5 py-1.5 text-[11px]"
            style={{
              backgroundColor: 'var(--wd-surface)',
              borderColor: 'var(--wd-border)',
            }}
          >
            <span className="line-clamp-2 opacity-80">引用：{pendingQuote}</span>
            <button
              type="button"
              onClick={onClearQuote}
              className="shrink-0 opacity-60 hover:opacity-100"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        )}

        <div
          className="flex items-end gap-2 rounded-xl border p-2"
          style={{
            backgroundColor: 'var(--wd-surface)',
            borderColor: 'var(--wd-border)',
          }}
        >
          <textarea
            ref={inputRef}
            rows={2}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault()
                void sendQuestion()
              }
            }}
            placeholder={
              scopeType === 'filing'
                ? '结合财报与 Wiki 判断提问... (Enter 发送)'
                : scopeType === 'inbox'
                  ? '围绕当前稿件与 Wiki 审稿提问... (Enter 发送)'
                  : '提问当前页、串联全库或挖掘新概念... (Enter 发送)'
            }
            className="flex-1 resize-none bg-transparent text-xs outline-none leading-relaxed"
          />
          {streaming ? (
            <button
              type="button"
              onClick={() => abortRef.current?.abort()}
              title="停止生成"
              className="shrink-0 rounded-lg bg-red-500 p-2 text-white hover:bg-red-600"
            >
              <Square className="h-3.5 w-3.5" />
            </button>
          ) : (
            <button
              type="button"
              disabled={!input.trim()}
              onClick={() => void sendQuestion()}
              title="发送"
              className="shrink-0 rounded-lg p-2 text-white disabled:opacity-40"
              style={{ backgroundColor: 'var(--wd-accent)' }}
            >
              <Send className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      </div>
    </aside>
  )
}
