import { useCallback, useEffect, useRef, useState } from 'react'
import {
  ArrowLeft,
  BookOpen,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  FilePlus2,
  Loader2,
  Send,
  Sparkles,
  Square,
  Trash2,
  X,
} from 'lucide-react'
import { api } from '../api/client'
import type { QACitation, QAMessage, QAThread } from '../types'
import { linkifyAiWikilinks } from '../utils/markdown'
import { MarkdownArticle } from './MarkdownArticle'

export interface InlineQATurn {
  localId: string
  threadId: string
  pageNumber: number
  quote: string
  question: string
  answer: string
  citations: QACitation[]
  modelLabel: string
  messageId: string
  status: 'running' | 'answered' | 'error'
  errorDetail?: string
}

export interface WritebackSeedPayload {
  content: string
  quote: string
  citations: QACitation[]
  threadId: string
  messageId: string
}

export interface UseImmersiveInlineQAOptions {
  scopeType: 'filing' | 'inbox'
  scopeId: string
  wikiId?: string
  filingPath?: string
  entityPath?: string
  docTitle?: string
  currentPage?: number
  activeBackendLabel: string
  coarseSelection: string
  quickPrompts?: string[]
  onClearCoarseSelection: () => void
  onJumpToPage?: (pageNumber: number) => void
  onJumpToWikiPage: (relPath: string) => void
  onResolveWikilink: (rawTarget: string) => void
  onOpenWriteback: (seed: WritebackSeedPayload) => void
  onOpenModelRouting: () => void
  onQuestionCompleted?: () => void
}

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

function parsePageFromTitle(title: string, fallbackPage: number): number {
  const m = String(title || '').match(/\bp\.(\d+)\b/i)
  if (m) {
    const n = Number(m[1])
    if (Number.isFinite(n) && n >= 1) return n
  }
  return Math.max(1, fallbackPage || 1)
}

function threadsToTurns(threads: QAThread[]): InlineQATurn[] {
  const ordered = [...threads].sort((a, b) => a.created_at.localeCompare(b.created_at))
  const turns: InlineQATurn[] = []
  for (const th of ordered) {
    const pg = parsePageFromTitle(th.title, 1)
    const msgs: QAMessage[] = th.messages || []
    let active: InlineQATurn | null = null
    for (const m of msgs) {
      if (m.role === 'user') {
        if (active && active.status === 'running') {
          active.status = 'error'
          active.errorDetail = '未收到完整回复（连接已中断，可重试或追问）'
        }
        active = {
          localId: `srv-${m.id}`,
          threadId: th.id,
          pageNumber: pg,
          quote: m.quote || '',
          question: m.content,
          answer: '',
          citations: [],
          modelLabel: '',
          messageId: '',
          status: 'running',
        }
        turns.push(active)
      } else if (m.role === 'assistant') {
        const isErr = m.status === 'error'
        const isRunning = m.status === 'running'
        const nextStatus: InlineQATurn['status'] = isRunning
          ? 'running'
          : isErr
            ? 'error'
            : 'answered'
        if (!active) {
          active = {
            localId: `srv-${m.id}`,
            threadId: th.id,
            pageNumber: pg,
            quote: '',
            question: '对话回复',
            answer: isErr || isRunning ? '' : m.content,
            citations: m.citations || [],
            modelLabel: m.model_label || '',
            messageId: m.id,
            status: nextStatus,
            errorDetail: isErr ? m.content : undefined,
          }
          turns.push(active)
        } else {
          active.answer =
            isErr || isRunning
              ? active.answer
              : active.answer
                ? `${active.answer}\n\n${m.content}`
                : m.content
          active.citations = m.citations || active.citations
          active.modelLabel = m.model_label || active.modelLabel
          active.messageId = m.id
          active.status = nextStatus
          if (isErr) active.errorDetail = m.content
          active = null
        }
      }
    }
    if (active && active.status === 'running') {
      active.status = 'error'
      active.errorDetail = '未收到完整回复（连接已中断，可重试或追问）'
    }
  }
  return turns
}

export function useImmersiveInlineQA(opts: UseImmersiveInlineQAOptions) {
  const { scopeType, scopeId, wikiId = '', filingPath = '', entityPath = '', currentPage = 1 } = opts

  const [serverTurns, setServerTurns] = useState<InlineQATurn[]>([])
  const [liveTurns, setLiveTurns] = useState<InlineQATurn[]>([])
  const [unreadReadyCount, setUnreadReadyCount] = useState(0)

  const [dropdownOpen, setDropdownOpen] = useState(false)
  const [askModalOpen, setAskModalOpen] = useState(false)
  const [askQuote, setAskQuote] = useState('')
  const [askPage, setAskPage] = useState(1)
  const [askInput, setAskInput] = useState('')
  const [askBanner, setAskBanner] = useState<string | null>(null)

  const [readerIndex, setReaderIndex] = useState<number | null>(null)
  const [followupInput, setFollowupInput] = useState('')
  const [toast, setToast] = useState<string | null>(null)

  const abortsRef = useRef<Record<string, AbortController>>({})
  const toastTimerRef = useRef<number | null>(null)
  const docKeyRef = useRef('')
  const currentDocKey = `${scopeType}::${scopeId}::${filingPath}`

  const showToast = useCallback((msg: string) => {
    setToast(msg)
    if (toastTimerRef.current) window.clearTimeout(toastTimerRef.current)
    toastTimerRef.current = window.setTimeout(() => setToast(null), 2600)
  }, [])

  const loadThreadsForScope = useCallback(async () => {
    if (!scopeId || (scopeType === 'filing' && !filingPath)) {
      setServerTurns([])
      return
    }
    const keySnap = `${scopeType}::${scopeId}::${filingPath}`
    try {
      const res = await api.listQAThreads(
        scopeType,
        scopeId,
        scopeType === 'filing' ? filingPath : undefined
      )
      const list = res.threads || []
      const fullList = await Promise.all(
        list.slice(0, 20).map((t) => api.getQAThread(t.id).catch(() => null))
      )
      if (docKeyRef.current !== keySnap) return
      const valid = fullList.filter((x): x is QAThread => Boolean(x))
      setServerTurns(threadsToTurns(valid))
    } catch {
      if (docKeyRef.current === keySnap) setServerTurns([])
    }
  }, [scopeType, scopeId, filingPath])

  useEffect(() => {
    docKeyRef.current = currentDocKey
    Object.values(abortsRef.current).forEach((c) => c.abort())
    abortsRef.current = {}
    setLiveTurns([])
    setServerTurns([])
    setUnreadReadyCount(0)
    setDropdownOpen(false)
    setAskModalOpen(false)
    setReaderIndex(null)
    void loadThreadsForScope()
    return () => {
      Object.values(abortsRef.current).forEach((c) => c.abort())
      abortsRef.current = {}
    }
  }, [currentDocKey, loadThreadsForScope])

  const hasServerRunning = serverTurns.some((t) => t.status === 'running')
  useEffect(() => {
    if (!hasServerRunning) return
    const timer = window.setInterval(() => {
      void loadThreadsForScope()
    }, 2500)
    return () => window.clearInterval(timer)
  }, [hasServerRunning, loadThreadsForScope])

  const visibleServerTurns = serverTurns.filter(
    (st) =>
      !(
        st.status === 'running' &&
        liveTurns.some(
          (lt) =>
            lt.status === 'running' &&
            lt.question === st.question &&
            (!lt.threadId || lt.threadId === st.threadId)
        )
      )
  )
  const allTurns = [...visibleServerTurns, ...liveTurns]
  const runningCount = allTurns.filter((t) => t.status === 'running').length
  const latestTurn = allTurns[allTurns.length - 1]
  const pillStatus: 'idle' | 'running' | 'error' | 'answered' =
    runningCount > 0
      ? 'running'
      : latestTurn?.status === 'error'
        ? 'error'
        : allTurns.length > 0
          ? 'answered'
          : 'idle'

  const openComposer = useCallback(
    (params?: { quote?: string; pageNumber?: number; questionSeed?: string }) => {
      setDropdownOpen(false)
      setAskBanner(null)
      setAskQuote((params?.quote || '').trim())
      setAskPage(params?.pageNumber !== undefined ? params.pageNumber : (currentPage ?? 1))
      if (params?.questionSeed !== undefined) {
        setAskInput(params.questionSeed)
      }
      setAskModalOpen(true)
    },
    [currentPage]
  )

  const dispatchQuestion = useCallback(
    async (args: {
      question: string
      quote: string
      pageNumber: number
      threadId: string | null
      openReaderImmediately: boolean
    }) => {
      const q = args.question.trim()
      if (!q || !scopeId || (scopeType === 'filing' && !filingPath)) return
      const localId = `live-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`
      const docKeySnap = docKeyRef.current
      const ctrl = new AbortController()
      abortsRef.current[localId] = ctrl

      const initialTurn: InlineQATurn = {
        localId,
        threadId: args.threadId || '',
        pageNumber: args.pageNumber,
        quote: args.quote.trim(),
        question: q,
        answer: '',
        citations: [],
        modelLabel: '',
        messageId: '',
        status: 'running',
      }

      const expectedIndex = visibleServerTurns.length + liveTurns.length
      setLiveTurns((prev) => [...prev, initialTurn])

      if (args.openReaderImmediately) {
        setAskModalOpen(false)
        setDropdownOpen(false)
        setUnreadReadyCount(0)
        setReaderIndex(expectedIndex)
      } else {
        setAskModalOpen(false)
        showToast('已向 AI 提问，后台回答中，可继续沉浸阅读…')
      }

      let resolvedTid = args.threadId || ''
      try {
        await api.askQAStream(
          {
            scope_type: scopeType,
            scope_id: scopeId,
            wiki_id: scopeType === 'inbox' ? wikiId || undefined : undefined,
            page_path: scopeType === 'filing' ? filingPath : scopeId,
            filing_path: scopeType === 'filing' ? filingPath : undefined,
            page_number: scopeType === 'filing' && args.pageNumber > 0 ? args.pageNumber : undefined,
            entity_path: scopeType === 'filing' ? entityPath || undefined : undefined,
            quote: args.quote.trim(),
            question: q,
            thread_id: args.threadId,
          },
          {
            onMeta: (meta) => {
              if (docKeyRef.current !== docKeySnap) return
              resolvedTid = meta.thread_id
              setLiveTurns((prev) =>
                prev.map((t) =>
                  t.localId === localId
                    ? {
                        ...t,
                        threadId: meta.thread_id,
                        citations: meta.citations || [],
                        modelLabel: meta.model_label || '',
                      }
                    : t
                )
              )
            },
            onDelta: (delta) => {
              if (docKeyRef.current !== docKeySnap) return
              setLiveTurns((prev) =>
                prev.map((t) =>
                  t.localId === localId ? { ...t, answer: t.answer + delta } : t
                )
              )
            },
            onDone: (done) => {
              if (docKeyRef.current !== docKeySnap) return
              resolvedTid = done.thread_id
              setLiveTurns((prev) =>
                prev.map((t) =>
                  t.localId === localId
                    ? {
                        ...t,
                        threadId: done.thread_id,
                        answer: done.message?.content || t.answer,
                        citations: done.citations || t.citations,
                        modelLabel: done.model_label || t.modelLabel,
                        messageId: done.message?.id || '',
                        status: 'answered',
                      }
                    : t
                )
              )
              opts.onQuestionCompleted?.()
              if (!args.openReaderImmediately) {
                setUnreadReadyCount((c) => c + 1)
                showToast('AI 回答已就绪，点击右上角「问答」或悬浮球查看')
              }
            },
            onError: (err) => {
              if (docKeyRef.current !== docKeySnap) return
              setLiveTurns((prev) =>
                prev.map((t) =>
                  t.localId === localId
                    ? { ...t, status: 'error', errorDetail: err }
                    : t
                )
              )
              showToast('AI 回答失败，可打开问答卡片重试')
            },
          },
          ctrl.signal
        )
        if (docKeyRef.current === docKeySnap && resolvedTid) {
          await loadThreadsForScope()
          setLiveTurns((prev) => prev.filter((t) => t.localId !== localId))
        }
      } catch (err) {
        if ((err as Error).name === 'AbortError') {
          setLiveTurns((prev) =>
            prev.map((t) =>
              t.localId === localId
                ? {
                    ...t,
                    status: t.answer ? 'answered' : 'error',
                    errorDetail: t.answer ? undefined : '已手动停止生成',
                  }
                : t
            )
          )
        } else {
          const msg = err instanceof Error ? err.message : '请求失败'
          setLiveTurns((prev) =>
            prev.map((t) =>
              t.localId === localId ? { ...t, status: 'error', errorDetail: msg } : t
            )
          )
        }
      } finally {
        delete abortsRef.current[localId]
      }
    },
    [scopeType, scopeId, wikiId, filingPath, entityPath, visibleServerTurns.length, liveTurns.length, showToast, loadThreadsForScope, opts]
  )

  const handleDeleteThread = useCallback(
    async (threadId: string) => {
      if (!threadId) return
      try {
        await api.deleteQAThread(threadId)
        setLiveTurns((prev) => prev.filter((t) => t.threadId !== threadId))
        await loadThreadsForScope()
        setReaderIndex(null)
        showToast('已删除该条问答会话')
      } catch {
        // ignore
      }
    },
    [loadThreadsForScope, showToast]
  )

  const prompts =
    opts.quickPrompts ||
    (scopeType === 'filing' ? DEFAULT_FILING_PROMPTS : DEFAULT_INBOX_PROMPTS)

  return {
    allTurns,
    runningCount,
    unreadReadyCount,
    pillStatus,
    dropdownOpen,
    setDropdownOpen: (v: boolean | ((prev: boolean) => boolean)) => {
      setDropdownOpen((prev) => {
        const next = typeof v === 'function' ? v(prev) : v
        if (next) setUnreadReadyCount(0)
        return next
      })
    },
    askModalOpen,
    setAskModalOpen,
    askQuote,
    setAskQuote,
    askPage,
    askInput,
    setAskInput,
    askBanner,
    setAskBanner,
    readerIndex,
    setReaderIndex: (idx: number | null) => {
      if (idx !== null) setUnreadReadyCount(0)
      setReaderIndex(idx)
    },
    followupInput,
    setFollowupInput,
    toast,
    prompts,
    openComposer,
    dispatchQuestion,
    handleDeleteThread,
    stopStream: (localId: string) => abortsRef.current[localId]?.abort(),
    ...opts,
  }
}

export type ImmersiveInlineQAController = ReturnType<typeof useImmersiveInlineQA>

export function ImmersiveQATopPill({ qa }: { qa: ImmersiveInlineQAController }) {
  const dotColor =
    qa.pillStatus === 'running'
      ? '#d97706'
      : qa.pillStatus === 'error'
        ? '#dc2626'
        : qa.pillStatus === 'answered'
          ? '#059669'
          : '#9ca3af'

  const label =
    qa.runningCount > 0
      ? `回答中 (${qa.runningCount})`
      : qa.allTurns.length > 0
        ? `问答 (${qa.allTurns.length})`
        : '问答'

  return (
    <button
      type="button"
      onClick={() => qa.setDropdownOpen((v) => !v)}
      title="查看当前文档的沉浸式问答记录与状态"
      className="flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-semibold transition-colors"
      style={
        qa.dropdownOpen
          ? {
              backgroundColor: 'var(--wd-accent-soft)',
              borderColor: 'var(--wd-accent)',
              color: 'var(--wd-accent)',
            }
          : {
              backgroundColor: 'var(--wd-surface)',
              borderColor: 'var(--wd-border)',
              color: 'var(--wd-ink)',
            }
      }
    >
      <span
        className={`h-2 w-2 shrink-0 rounded-full ${qa.runningCount > 0 ? 'ring-2 ring-amber-500/35' : ''}`}
        style={{ backgroundColor: dotColor }}
      />
      <span>{label}</span>
      {qa.unreadReadyCount > 0 && (
        <span className="rounded-full bg-amber-500 px-1.5 text-[10px] font-bold text-white">
          +{qa.unreadReadyCount}
        </span>
      )}
    </button>
  )
}

export function ImmersiveInlineQAOverlays({ qa }: { qa: ImmersiveInlineQAController }) {
  const askInputRef = useRef<HTMLTextAreaElement>(null)
  const readerBodyRef = useRef<HTMLDivElement>(null)
  const qaRef = useRef(qa)
  qaRef.current = qa
  const [citsOpen, setCitsOpen] = useState(false)

  useEffect(() => {
    if (qa.askModalOpen) {
      window.setTimeout(() => askInputRef.current?.focus(), 40)
    }
  }, [qa.askModalOpen])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        const cur = qaRef.current
        if (cur.readerIndex !== null) cur.setReaderIndex(null)
        else if (cur.askModalOpen) cur.setAskModalOpen(false)
        else if (cur.dropdownOpen) cur.setDropdownOpen(false)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  const isFiling = qa.scopeType === 'filing'
  const activeTurn =
    qa.readerIndex !== null ? qa.allTurns[qa.readerIndex] || null : null

  const submitModal = (openReaderImmediately: boolean) => {
    const q = qa.askInput.trim()
    if (!q) {
      qa.setAskBanner('请先输入问题')
      return
    }
    qa.setAskInput('')
    qa.setAskBanner(null)
    void qa.dispatchQuestion({
      question: q,
      quote: qa.askQuote,
      pageNumber: qa.askPage,
      threadId: null,
      openReaderImmediately,
    })
  }

  const submitFollowup = () => {
    if (!activeTurn) return
    const q = qa.followupInput.trim()
    if (!q) return
    qa.setFollowupInput('')
    void qa.dispatchQuestion({
      question: q,
      quote: activeTurn.quote,
      pageNumber: activeTurn.pageNumber,
      threadId: activeTurn.threadId || null,
      openReaderImmediately: true,
    })
  }

  const fabSelectionText = isFiling
    ? `引用选中提问 (${qa.coarseSelection.length}字 · p.${qa.currentPage || 1})`
    : `引用选中提问 (${qa.coarseSelection.length}字)`

  return (
    <>
      {/* Bottom-Right Translucent Floating Orb (ask-ai-inline style) */}
      <button
        type="button"
        onClick={() => {
          if (qa.coarseSelection) {
            const q = qa.coarseSelection
            qa.onClearCoarseSelection()
            qa.openComposer({ quote: q, pageNumber: qa.currentPage ?? 1 })
          } else {
            qa.openComposer({ quote: '', pageNumber: qa.currentPage ?? 1 })
          }
        }}
        title="向 AI 沉浸式提问"
        className="fixed right-5 z-30 flex items-center gap-1.5 rounded-full border px-4 py-2 text-xs font-semibold shadow-xl transition-transform active:scale-95"
        style={{
          bottom: 'max(20px, calc(16px + env(safe-area-inset-bottom, 0px)))',
          ...(qa.coarseSelection
            ? {
                backgroundColor: 'var(--wd-accent)',
                borderColor: 'var(--wd-accent)',
                color: '#ffffff',
              }
            : {
                backgroundColor: 'color-mix(in srgb, var(--wd-surface) 95%, transparent)',
                borderColor: 'var(--wd-border)',
                color: 'var(--wd-accent)',
              }),
        }}
      >
        <Sparkles className="h-3.5 w-3.5" />
        <span>{qa.coarseSelection ? fabSelectionText : '问 AI'}</span>
        {(qa.runningCount > 0 || qa.unreadReadyCount > 0) && (
          <span className="rounded-full bg-amber-500 px-1.5 py-0.5 text-[10px] font-bold text-white leading-none">
            {qa.runningCount > 0 ? qa.runningCount : `+${qa.unreadReadyCount}`}
          </span>
        )}
      </button>

      {/* Top-Right Q&A Status Dropdown */}
      {qa.dropdownOpen && (
        <>
          <div
            data-wd-modal="true"
            className="fixed inset-0 z-40"
            onClick={() => qa.setDropdownOpen(false)}
          />
          <div
            className="fixed right-3 z-50 flex w-[min(420px,calc(100vw-24px))] max-h-[76vh] flex-col overflow-hidden rounded-2xl border shadow-2xl"
            style={{
              top: 'calc(54px + env(safe-area-inset-top, 0px))',
              backgroundColor: 'var(--wd-surface)',
              borderColor: 'var(--wd-border)',
            }}
          >
            <div
              className="flex items-center justify-between gap-2 border-b px-3.5 py-2.5"
              style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
            >
              <button
                type="button"
                onClick={qa.onOpenModelRouting}
                title="点击切换问答后端路由"
                className="max-w-[230px] truncate rounded-full border px-2.5 py-0.5 text-[11px] font-medium hover:underline"
                style={{ borderColor: 'var(--wd-border)', color: 'var(--wd-muted)' }}
              >
                {qa.activeBackendLabel} ▾
              </button>
              <span className="text-[11px] opacity-55">
                {isFiling ? '本财报' : '本文'}共 {qa.allTurns.length} 题
              </span>
            </div>

            <div className="flex-1 overflow-y-auto p-2.5 space-y-2" style={{ backgroundColor: 'var(--wd-bg)' }}>
              {qa.allTurns.length === 0 ? (
                <div className="py-10 text-center text-xs opacity-60 leading-relaxed px-4">
                  暂无问答记录。
                  <br />
                  划选正文文字、或点击右下角「✦ 问 AI」即可无感提问，回答完成后自动通知。
                </div>
              ) : (
                [...qa.allTurns]
                  .map((t, idx) => ({ t, idx }))
                  .reverse()
                  .map(({ t, idx }) => (
                    <button
                      key={t.localId}
                      type="button"
                      onClick={() => {
                        qa.setDropdownOpen(false)
                        qa.setReaderIndex(idx)
                      }}
                      className="w-full rounded-xl border p-3 text-left transition-colors hover:border-blue-400"
                      style={{
                        backgroundColor: 'var(--wd-surface)',
                        borderColor: 'var(--wd-border)',
                      }}
                    >
                      <div className="flex items-center justify-between gap-2 text-[11px]">
                        <span className="font-mono font-semibold opacity-65">
                          Q{idx + 1}
                          {isFiling && t.pageNumber > 0 ? ` · p.${t.pageNumber}` : ''}
                        </span>
                        <span
                          className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
                            t.status === 'running'
                              ? 'bg-amber-500/15 text-amber-700'
                              : t.status === 'error'
                                ? 'bg-red-500/15 text-red-600'
                                : 'bg-emerald-500/15 text-emerald-700'
                          }`}
                        >
                          {t.status === 'running'
                            ? '思考/流式中'
                            : t.status === 'error'
                              ? '失败'
                              : '已回答'}
                        </span>
                      </div>
                      <div className="mt-1 line-clamp-2 text-xs font-semibold">{t.question}</div>
                      {t.quote && (
                        <div className="mt-1 truncate text-[11px] opacity-60">“{t.quote}”</div>
                      )}
                      {t.answer && (
                        <div className="mt-1 truncate text-[11px] opacity-75">
                          {t.answer.replace(/\s+/g, ' ').slice(0, 90)}
                        </div>
                      )}
                    </button>
                  ))
              )}
            </div>

            <div className="border-t p-2.5" style={{ borderColor: 'var(--wd-border)' }}>
              <button
                type="button"
                onClick={() => qa.openComposer({ quote: '', pageNumber: qa.currentPage || 1 })}
                className="w-full rounded-xl py-2 text-xs font-semibold text-white"
                style={{ backgroundColor: 'var(--wd-accent)' }}
              >
                {isFiling
                  ? `✦ 针对第 ${qa.currentPage || 1} 页提一个新问题`
                  : '✦ 围绕本文提一个新问题'}
              </button>
            </div>
          </div>
        </>
      )}

      {/* Compact Ask Modal (ask-ai-inline style) */}
      {qa.askModalOpen && (
        <div
          data-wd-modal="true"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4"
          onClick={() => qa.setAskModalOpen(false)}
        >
          <div
            className="w-full max-w-xl rounded-2xl border p-4 shadow-2xl space-y-3"
            style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2 min-w-0">
                <span className="flex items-center gap-1 text-sm font-bold truncate">
                  <Sparkles className="h-4 w-4 shrink-0 text-amber-500" />
                  {isFiling
                    ? `结合 Wiki 问 AI · 第 ${qa.askPage} 页`
                    : `收件箱伴读 · ${qa.docTitle || '当前报告'}`}
                </span>
                <button
                  type="button"
                  onClick={qa.onOpenModelRouting}
                  className="shrink-0 rounded-full border px-2.5 py-0.5 text-[11px] opacity-75 hover:opacity-100"
                  style={{ borderColor: 'var(--wd-border)' }}
                >
                  {qa.activeBackendLabel}
                </button>
              </div>
              <button
                type="button"
                onClick={() => qa.setAskModalOpen(false)}
                className="rounded-lg p-1 opacity-60 hover:bg-black/5"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {qa.askBanner && (
              <div className="rounded-lg border border-red-300 bg-red-50 px-3 py-1.5 text-xs text-red-700">
                {qa.askBanner}
              </div>
            )}

            {qa.askQuote && (
              <div
                className="rounded-xl border p-2.5"
                style={{ backgroundColor: 'var(--wd-accent-soft)', borderColor: 'var(--wd-accent)' }}
              >
                <div
                  className="mb-1 flex items-center justify-between text-[11px] font-semibold"
                  style={{ color: 'var(--wd-accent)' }}
                >
                  <span>
                    引用原文（{qa.askQuote.length} 字
                    {isFiling ? ` · p.${qa.askPage}` : ''}）
                  </span>
                  <button
                    type="button"
                    onClick={() => qa.setAskQuote('')}
                    className="rounded p-0.5 opacity-70 hover:opacity-100"
                    title="清除引用"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                </div>
                <div
                  className="max-h-28 overflow-y-auto border-l-2 pl-2 text-xs leading-relaxed opacity-90 whitespace-pre-wrap"
                  style={{ borderColor: 'var(--wd-accent)' }}
                >
                  {qa.askQuote}
                </div>
              </div>
            )}

            {!qa.askInput.trim() && (
              <div className="flex flex-wrap gap-1.5">
                {qa.prompts.map((qp) => (
                  <button
                    key={qp}
                    type="button"
                    onClick={() => qa.setAskInput(qp)}
                    className="rounded-lg border px-2.5 py-1 text-left text-[11px] hover:border-blue-400"
                    style={{
                      backgroundColor: 'var(--wd-surface-soft)',
                      borderColor: 'var(--wd-border)',
                    }}
                  >
                    ✦ {qp}
                  </button>
                ))}
              </div>
            )}

            <div
              className="rounded-xl border p-2.5"
              style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
            >
              <textarea
                ref={askInputRef}
                rows={3}
                value={qa.askInput}
                onChange={(e) => qa.setAskInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                    e.preventDefault()
                    submitModal(Boolean(e.metaKey || e.ctrlKey))
                  }
                }}
                placeholder="输入问题，按 Enter 后台提问不打断阅读；Ctrl/⌘+Enter 发送并直达回答详情…"
                className="w-full resize-none bg-transparent text-xs leading-relaxed outline-none"
              />
              <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
                <span className="text-[11px] opacity-55">
                  {isFiling
                    ? `自动携带第 ${qa.askPage} 页全文 + 关联 Wiki 判断`
                    : qa.wikiId
                      ? '自动携带报告全文 + 当前知识库关联对照检索'
                      : '自动携带当前报告正文'}
                </span>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => submitModal(true)}
                    className="rounded-lg border px-3 py-1 text-xs font-medium hover:bg-black/5"
                    style={{ borderColor: 'var(--wd-border)' }}
                  >
                    发送并查看
                  </button>
                  <button
                    type="button"
                    onClick={() => submitModal(false)}
                    className="flex items-center gap-1 rounded-lg px-3.5 py-1 text-xs font-semibold text-white"
                    style={{ backgroundColor: 'var(--wd-accent)' }}
                  >
                    <Send className="h-3 w-3" />
                    后台提问
                  </button>
                </div>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Single-Page Q&A Answer Reader Modal (ask-ai-inline style) */}
      {activeTurn && qa.readerIndex !== null && (
        <div
          data-wd-modal="true"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-3 sm:p-5"
          onClick={() => qa.setReaderIndex(null)}
        >
          <div
            className="flex max-h-[88vh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl border shadow-2xl"
            style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
            onClick={(e) => e.stopPropagation()}
          >
            <header
              className="flex items-center justify-between gap-2 border-b px-3.5 py-2.5"
              style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
            >
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => {
                    qa.setReaderIndex(null)
                    qa.setDropdownOpen(true)
                  }}
                  className="flex items-center gap-1 rounded-lg border px-2 py-1 text-xs hover:bg-black/5"
                  style={{ borderColor: 'var(--wd-border)' }}
                >
                  <ArrowLeft className="h-3.5 w-3.5" />
                  问题列表
                </button>
                <span className="font-mono text-xs font-semibold opacity-70">
                  Q{qa.readerIndex + 1} / {qa.allTurns.length}
                </span>
              </div>
              <div className="flex items-center gap-1">
                <button
                  type="button"
                  disabled={qa.readerIndex <= 0}
                  onClick={() => qa.setReaderIndex(Math.max(0, (qa.readerIndex || 0) - 1))}
                  className="flex items-center gap-0.5 rounded-lg border px-2 py-1 text-xs disabled:opacity-40 hover:bg-black/5"
                  style={{ borderColor: 'var(--wd-border)' }}
                >
                  <ChevronLeft className="h-3.5 w-3.5" />
                  上一题
                </button>
                <button
                  type="button"
                  disabled={qa.readerIndex >= qa.allTurns.length - 1}
                  onClick={() =>
                    qa.setReaderIndex(Math.min(qa.allTurns.length - 1, (qa.readerIndex || 0) + 1))
                  }
                  className="flex items-center gap-0.5 rounded-lg border px-2 py-1 text-xs disabled:opacity-40 hover:bg-black/5"
                  style={{ borderColor: 'var(--wd-border)' }}
                >
                  下一题
                  <ChevronRight className="h-3.5 w-3.5" />
                </button>
                {activeTurn.threadId && (
                  <button
                    type="button"
                    onClick={() => void qa.handleDeleteThread(activeTurn.threadId)}
                    title="删除所属对话"
                    className="rounded-lg p-1.5 opacity-55 hover:bg-red-500/10 hover:text-red-600 hover:opacity-100"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => qa.setReaderIndex(null)}
                  className="rounded-lg p-1.5 opacity-60 hover:bg-black/5"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
            </header>

            <div
              ref={readerBodyRef}
              className="flex-1 overflow-y-auto p-4 sm:p-5 space-y-3.5"
              style={{ backgroundColor: 'var(--wd-bg)' }}
            >
              {/* Question Card */}
              <div
                className="rounded-xl border p-3.5 space-y-2"
                style={{
                  backgroundColor: 'var(--wd-accent-soft)',
                  borderColor: 'color-mix(in srgb, var(--wd-accent) 35%, var(--wd-border))',
                }}
              >
                <div className="flex items-center justify-between gap-2 text-[11px]">
                  <span className="font-bold" style={{ color: 'var(--wd-accent)' }}>
                    提问
                  </span>
                  {isFiling && qa.onJumpToPage && activeTurn.pageNumber > 0 && (
                    <button
                      type="button"
                      onClick={() => {
                        qa.onJumpToPage?.(activeTurn.pageNumber)
                        qa.setReaderIndex(null)
                      }}
                      className="rounded-md px-2 py-0.5 font-mono font-semibold hover:underline"
                      style={{ backgroundColor: 'var(--wd-surface)', color: 'var(--wd-accent)' }}
                    >
                      定位第 {activeTurn.pageNumber} 页 ↗
                    </button>
                  )}
                </div>
                {activeTurn.quote && (
                  <div
                    className="rounded-lg border-l-2 px-2.5 py-1.5 text-xs italic opacity-85 whitespace-pre-wrap"
                    style={{
                      backgroundColor: 'var(--wd-surface)',
                      borderColor: 'var(--wd-accent)',
                    }}
                  >
                    “{activeTurn.quote}”
                  </div>
                )}
                <div className="text-sm font-semibold leading-relaxed whitespace-pre-wrap">
                  {activeTurn.question}
                </div>
              </div>

              {/* Citations */}
              {activeTurn.citations.length > 0 && (
                <div
                  className="rounded-xl border px-3.5 py-2.5"
                  style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                >
                  <button
                    type="button"
                    onClick={() => setCitsOpen((v) => !v)}
                    className="flex items-center gap-1.5 text-xs font-medium opacity-75 hover:opacity-100"
                  >
                    {citsOpen ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
                    <BookOpen className="h-3.5 w-3.5" />
                    关联参考了 {activeTurn.citations.length} 篇 Wiki 笔记
                  </button>
                  {citsOpen && (
                    <div className="mt-2 flex flex-wrap gap-1.5">
                      {activeTurn.citations.map((c) => (
                        <button
                          key={c.rel_path}
                          type="button"
                          onClick={() => {
                            qa.setReaderIndex(null)
                            qa.onJumpToWikiPage(c.rel_path)
                          }}
                          title={c.snippet}
                          className="rounded-md px-2 py-0.5 text-[11px] font-medium hover:underline"
                          style={{
                            backgroundColor: 'var(--wd-accent-soft)',
                            color: 'var(--wd-accent)',
                          }}
                        >
                          [[{c.title}]]
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {/* Answer Card */}
              <div
                className="rounded-xl border p-4 space-y-3"
                style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
              >
                {activeTurn.status === 'error' ? (
                  <div className="rounded-lg border border-red-300 bg-red-50/80 p-3 text-xs text-red-700">
                    {activeTurn.errorDetail || '模型请求失败'}
                  </div>
                ) : activeTurn.answer ? (
                  <div className="ai-reply-prose">
                    <MarkdownArticle
                      markdown={linkifyAiWikilinks(activeTurn.answer)}
                      onNavigateWikilink={(p) => {
                        qa.setReaderIndex(null)
                        qa.onJumpToWikiPage(p)
                      }}
                      onResolveWikilink={(raw) => {
                        qa.setReaderIndex(null)
                        qa.onResolveWikilink(raw)
                      }}
                    />
                  </div>
                ) : (
                  <div className="flex items-center gap-2 py-4 text-xs opacity-65">
                    <Loader2 className="h-4 w-4 animate-spin text-amber-500" />
                    正在结合当前正文与 Wiki 判断分析，你可以随时关闭窗口继续阅读…
                  </div>
                )}

                {activeTurn.status === 'running' && (
                  <div className="flex items-center justify-between border-t pt-2 text-[11px]" style={{ borderColor: 'var(--wd-border)' }}>
                    <span className="flex items-center gap-1.5 text-amber-700">
                      {activeTurn.answer && <Loader2 className="h-3 w-3 animate-spin" />}
                      {activeTurn.localId.startsWith('live-') ? '正在流式生成中...' : '后台仍在回答中，稍后自动刷新结果…'}
                    </span>
                    {activeTurn.localId.startsWith('live-') && (
                      <button
                        type="button"
                        onClick={() => qa.stopStream(activeTurn.localId)}
                        className="flex items-center gap-1 rounded-md bg-red-500 px-2.5 py-1 text-[11px] font-semibold text-white"
                      >
                        <Square className="h-3 w-3" />
                        停止
                      </button>
                    )}
                  </div>
                )}

                {activeTurn.status === 'answered' && activeTurn.answer && (
                  <div className="flex flex-wrap items-center justify-between gap-2 border-t pt-2.5" style={{ borderColor: 'var(--wd-border)' }}>
                    <button
                      type="button"
                      onClick={() => {
                        qa.setReaderIndex(null)
                        qa.onOpenWriteback({
                          content: activeTurn.answer,
                          quote: activeTurn.quote,
                          citations: activeTurn.citations,
                          threadId: activeTurn.threadId,
                          messageId: activeTurn.messageId,
                        })
                      }}
                      className="flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-semibold hover:underline"
                      style={{ backgroundColor: 'var(--wd-accent-soft)', color: 'var(--wd-accent)' }}
                    >
                      <FilePlus2 className="h-3.5 w-3.5" />
                      将此问答沉淀到 Wiki
                    </button>
                    {activeTurn.modelLabel && (
                      <span className="text-[11px] opacity-50">{activeTurn.modelLabel}</span>
                    )}
                  </div>
                )}
              </div>
            </div>

            <footer
              className="flex items-end gap-2 border-t p-3"
              style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
            >
              <textarea
                rows={2}
                value={qa.followupInput}
                onChange={(e) => qa.setFollowupInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                    e.preventDefault()
                    submitFollowup()
                  }
                }}
                placeholder="围绕当前段落与答案继续追问，按 Enter 发送…"
                className="flex-1 resize-none rounded-xl border px-3 py-2 text-xs leading-relaxed outline-none"
                style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
              />
              <button
                type="button"
                disabled={!qa.followupInput.trim()}
                onClick={submitFollowup}
                className="shrink-0 rounded-xl px-4 py-2 text-xs font-semibold text-white disabled:opacity-45"
                style={{ backgroundColor: 'var(--wd-accent)' }}
              >
                追问
              </button>
            </footer>
          </div>
        </div>
      )}

      {/* Subtle Toast */}
      {qa.toast && (
        <div
          className="pointer-events-none fixed bottom-6 left-1/2 z-[80] -translate-x-1/2 rounded-full bg-stone-900/95 px-4 py-1.5 text-xs font-medium text-white shadow-xl"
          role="status"
          aria-live="polite"
        >
          {qa.toast}
        </div>
      )}
    </>
  )
}
