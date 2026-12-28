import { useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  FileCode2,
  FilePlus2,
  GitCommitHorizontal,
  History,
  Loader2,
  RotateCcw,
  Sparkles,
  X,
} from 'lucide-react'
import { api } from '../api/client'
import type {
  InboxDoc,
  QACitation,
  WikiProfile,
  WikiTreeNode,
  WritebackIntent,
  WritebackRun,
} from '../types'

export interface WritebackInboxDocInfo {
  docId: string
  title: string
  format: 'markdown' | 'html'
  sourceHint?: string | null
  hasQANotes?: boolean
}

export interface WritebackModalProps {
  open: boolean
  initialMode: 'create' | 'history'
  initialRunId?: string | null
  defaultIntent?: WritebackIntent
  isWholeThread?: boolean
  threadMessageCount?: number
  wikis: WikiProfile[]
  activeWikiId: string
  tree: WikiTreeNode[]
  currentPagePath: string
  sourceContent: string
  sourceQuote?: string
  sourceCitations?: QACitation[]
  threadId?: string
  messageId?: string
  inboxDoc?: WritebackInboxDocInfo | null
  onClose: () => void
  onNavigatePage: (wikiId: string, relPath: string) => void
  onWikiMutated: (wikiId: string) => Promise<void>
  onInboxIngested?: (doc: InboxDoc) => Promise<void> | void
  onInboxReverted?: () => Promise<void> | void
}

const OB_CATEGORIES = ['对话产出', '随机概念', '随机漫步', '精读', '播客', '未分类']

const PAGE_TYPES = [
  { id: 'research', label: '专题活页 (research)' },
  { id: 'entity', label: '公司实体页 (entity)' },
  { id: 'concept', label: '方法论 / 概念 (concept)' },
  { id: 'industry', label: '行业活页 (industry)' },
  { id: 'topic', label: '横切主题 (topic)' },
  { id: 'people', label: '人物活页 (people)' },
]

function flattenLivePages(nodes: WikiTreeNode[]): { path: string; title: string; stem: string }[] {
  const out: { path: string; title: string; stem: string }[] = []
  const walk = (arr: WikiTreeNode[]) => {
    for (const n of arr) {
      if (n.kind === 'file') {
        if (!n.is_archived && !n.path.startsWith('raw/')) {
          const base = n.name.replace(/\.md$/i, '')
          out.push({ path: n.path, title: n.title || base, stem: base })
        }
      } else if (n.children) {
        walk(n.children)
      }
    }
  }
  walk(nodes)
  return out
}

function inferPageTypeFromPath(relPath: string): string {
  if (relPath.startsWith('entities/')) return 'entity'
  if (relPath.startsWith('concepts/') || relPath.startsWith('wiki/concepts/')) return 'concept'
  if (relPath.startsWith('industries/')) return 'industry'
  if (relPath.startsWith('people/') || relPath.startsWith('wiki/people/')) return 'people'
  if (relPath.startsWith('topics/')) return 'topic'
  return 'research'
}

export function WritebackModal({
  open,
  initialMode,
  initialRunId = null,
  defaultIntent,
  isWholeThread = false,
  threadMessageCount = 0,
  wikis,
  activeWikiId,
  tree,
  currentPagePath,
  sourceContent,
  sourceQuote = '',
  sourceCitations = [],
  threadId = '',
  messageId = '',
  inboxDoc = null,
  onClose,
  onNavigatePage,
  onWikiMutated,
  onInboxIngested,
  onInboxReverted,
}: WritebackModalProps) {
  const [tab, setTab] = useState<'create' | 'history'>(initialMode)
  const [targetWikiId, setTargetWikiId] = useState(activeWikiId || wikis[0]?.id || '')
  const [intent, setIntent] = useState<WritebackIntent>('raw')
  const [pageType, setPageType] = useState('research')
  const [rawKind, setRawKind] = useState<'idea' | 'report'>('idea')
  const [category, setCategory] = useState('对话产出')
  const [company, setCompany] = useState('')
  const [targetPagePath, setTargetPagePath] = useState(currentPagePath || '')
  const [userInstruction, setUserInstruction] = useState('')
  const [includeQaNotes, setIncludeQaNotes] = useState(false)

  const [title, setTitle] = useState(() => {
    const first = (sourceContent || '').trim().split('\n')[0]?.replace(/^#+\s*/, '') || '问答沉淀'
    return first.slice(0, 36)
  })
  const [targetName, setTargetName] = useState('')
  const [tagsInput, setTagsInput] = useState('methodology')
  const [sourcesInput, setSourcesInput] = useState(() =>
    currentPagePath && !currentPagePath.startsWith('..')
      ? `会话:ai-desk, ${currentPagePath}`
      : '会话:ai-desk'
  )
  const [summary, setSummary] = useState('')
  const [staleAfter, setStaleAfter] = useState('')
  const [markdown, setMarkdown] = useState(sourceContent || '')
  const [previewPath, setPreviewPath] = useState('')
  const [draftWarnings, setDraftWarnings] = useState<string[]>([])
  const [draftModelLabel, setDraftModelLabel] = useState('')

  const [drafting, setDrafting] = useState(false)
  const [applying, setApplying] = useState(false)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const autoDraftKeyRef = useRef('')
  const [remoteTrees, setRemoteTrees] = useState<Record<string, WikiTreeNode[]>>({})
  const [loadingTargetTree, setLoadingTargetTree] = useState(false)

  const [runs, setRuns] = useState<WritebackRun[]>([])
  const [loadingRuns, setLoadingRuns] = useState(false)
  const [selectedRun, setSelectedRun] = useState<WritebackRun | null>(null)
  const [diffExpanded, setDiffExpanded] = useState(true)
  const [confirmRevertId, setConfirmRevertId] = useState<string | null>(null)
  const [reverting, setReverting] = useState(false)

  const activeWikiObj = useMemo(
    () => wikis.find((w) => w.id === activeWikiId),
    [wikis, activeWikiId]
  )
  const linkedRefIds = useMemo(
    () => new Set(activeWikiObj?.linked_wiki_ids || []),
    [activeWikiObj]
  )
  const hasCrossWikiCitations = useMemo(
    () => sourceCitations.some((c) => c.kind === 'cross_wiki'),
    [sourceCitations]
  )
  const effectiveTargetTree =
    targetWikiId === activeWikiId ? tree : remoteTrees[targetWikiId] || []
  const livePages = useMemo(() => flattenLivePages(effectiveTargetTree), [effectiveTargetTree])

  useEffect(() => {
    if (!open || !targetWikiId || targetWikiId === activeWikiId) return
    if (remoteTrees[targetWikiId]) return
    let cancelled = false
    setLoadingTargetTree(true)
    void api
      .getWikiTree(targetWikiId, false)
      .then((res) => {
        if (!cancelled) {
          setRemoteTrees((prev) => ({ ...prev, [targetWikiId]: res.tree || [] }))
        }
      })
      .catch(() => {
        // leave empty if remote wiki fails to load
      })
      .finally(() => {
        if (!cancelled) setLoadingTargetTree(false)
      })
    return () => {
      cancelled = true
    }
  }, [open, targetWikiId, activeWikiId, remoteTrees])

  const loadRuns = async (selectId?: string) => {
    setLoadingRuns(true)
    try {
      const res = await api.listWritebackRuns(targetWikiId || undefined, 40)
      const list = res.runs || []
      setRuns(list)
      if (selectId) {
        const found = list.find((r) => r.id === selectId)
        if (found) setSelectedRun(found)
      } else if (!selectedRun && list.length > 0) {
        setSelectedRun(list[0])
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '加载写回历史失败')
    } finally {
      setLoadingRuns(false)
    }
  }

  useEffect(() => {
    if (!open) {
      autoDraftKeyRef.current = ''
      return
    }
    setTab(initialMode)
    setTargetWikiId(activeWikiId || wikis[0]?.id || '')
    setErrorMsg(null)
    setConfirmRevertId(null)
    setStaleAfter('')
    if (initialMode === 'history') {
      void loadRuns(initialRunId || undefined)
    } else if (inboxDoc) {
      setTitle((inboxDoc.title || '收件箱入库').slice(0, 60))
      setCategory('精读')
      setRawKind('idea')
      setTagsInput('精读')
      const srcParts = [`收件箱:${inboxDoc.docId}`]
      if (inboxDoc.sourceHint) {
        const cleanedHint = inboxDoc.sourceHint.replace(/,/g, ' ').trim()
        if (cleanedHint) srcParts.push(cleanedHint)
      }
      setSourcesInput(srcParts.join(', '))
      setIncludeQaNotes(Boolean(inboxDoc.hasQANotes))
      setMarkdown(sourceContent || '')
      setDraftWarnings([])
      setPreviewPath('')
    } else {
      const nextIntent: WritebackIntent = defaultIntent || (isWholeThread ? 'new_topic' : 'raw')
      setIntent(nextIntent)
      if (nextIntent === 'new_topic') {
        setPageType('research')
      }
      const firstLine = (sourceContent || '').trim().split('\n')[0]?.replace(/^#+\s*/, '') || '问答沉淀'
      setTitle(isWholeThread ? '' : firstLine.slice(0, 36))
      setSourcesInput(
        currentPagePath && !currentPagePath.startsWith('..')
          ? `会话:ai-desk, ${currentPagePath}`
          : '会话:ai-desk'
      )
      setIncludeQaNotes(false)
      setMarkdown(isWholeThread && threadId ? '' : sourceContent || '')
      setDraftWarnings([])
      setPreviewPath('')
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, initialMode, initialRunId, inboxDoc?.docId, isWholeThread, defaultIntent, threadId])

  useEffect(() => {
    if (!open || initialMode !== 'create' || !isWholeThread || !threadId) return
    const key = `${threadId}:${activeWikiId}`
    if (autoDraftKeyRef.current === key) return
    autoDraftKeyRef.current = key
    void handleGenerateDraft()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, initialMode, isWholeThread, threadId, activeWikiId])

  useEffect(() => {
    if (open && tab === 'history') {
      void loadRuns()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, targetWikiId])

  if (!open) return null

  const handleSelectLiveTarget = (relPath: string) => {
    setTargetPagePath(relPath)
    const found = livePages.find((p) => p.path === relPath)
    if (found) {
      setTargetName(found.stem)
      setTitle(`${found.stem}更新`)
      setPageType(inferPageTypeFromPath(relPath))
    }
  }

  const handleGenerateDraft = async () => {
    if (!targetWikiId || (!inboxDoc && !sourceContent.trim() && !(isWholeThread && threadId))) return
    setDrafting(true)
    setErrorMsg(null)
    try {
      const effPageType = intent === 'raw' ? rawKind : pageType
      const res = inboxDoc
        ? await api.draftInboxIngest(inboxDoc.docId, {
            wiki_id: targetWikiId,
            intent,
            target_page_path: intent === 'update_live' ? targetPagePath : '',
            page_type: effPageType,
            category,
            company,
            user_instruction: userInstruction,
            include_qa_notes: includeQaNotes,
          })
        : await api.draftWriteback({
            wiki_id: targetWikiId,
            intent,
            content: isWholeThread && threadId ? '' : sourceContent,
            thread_id: isWholeThread && threadId ? threadId : undefined,
            page_path: currentPagePath,
            quote: sourceQuote,
            citations: sourceCitations as unknown as Record<string, unknown>[],
            target_page_path: intent === 'update_live' ? targetPagePath : '',
            page_type: effPageType,
            category,
            company,
            user_instruction: userInstruction,
          })
      const d = res.draft
      setTitle(d.title)
      setPageType(d.page_type)
      if (d.category) setCategory(d.category)
      if (d.company) setCompany(d.company)
      setTargetName(d.target_name)
      setTagsInput((d.tags || []).join(', '))
      setSourcesInput((d.sources || []).join(', '))
      setSummary(d.summary || '')
      setMarkdown(d.markdown || '')
      setPreviewPath(d.preview_rel_path || '')
      setDraftWarnings(res.warnings || [])
      setDraftModelLabel(res.model_label || '')
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '生成合规草稿失败')
    } finally {
      setDrafting(false)
    }
  }

  const handleApply = async () => {
    if (!targetWikiId || !title.trim() || !markdown.trim()) {
      setErrorMsg('请填写标题与正文内容')
      return
    }
    setApplying(true)
    setErrorMsg(null)
    try {
      const effPageType = intent === 'raw' ? rawKind : pageType
      const tags = tagsInput
        .split(/[,，]/)
        .map((s) => s.trim())
        .filter(Boolean)
      const sources = sourcesInput
        .split(/[,，]/)
        .map((s) => s.trim())
        .filter(Boolean)

      let run: WritebackRun
      if (inboxDoc) {
        const res = await api.applyInboxIngest(inboxDoc.docId, {
          wiki_id: targetWikiId,
          intent,
          title: title.trim(),
          markdown: markdown.trim(),
          page_type: effPageType,
          category,
          company: company.trim(),
          target_name: (targetName || title).trim(),
          tags,
          sources,
          summary: summary.trim(),
          description: summary.trim(),
          stale_after: staleAfter.trim(),
        })
        run = res.run
        await onInboxIngested?.(res.doc)
      } else {
        run = await api.applyWriteback({
          wiki_id: targetWikiId,
          intent,
          title: title.trim(),
          markdown: markdown.trim(),
          page_type: effPageType,
          category,
          company: company.trim(),
          target_name: (targetName || title).trim(),
          tags,
          sources,
          summary: summary.trim(),
          description: summary.trim(),
          stale_after: staleAfter.trim(),
          thread_id: threadId,
          message_id: messageId,
        })
      }
      setSelectedRun(run)
      setTab('history')
      await loadRuns(run.id)
      await onWikiMutated(targetWikiId)
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '落盘写入失败')
    } finally {
      setApplying(false)
    }
  }

  const handleRevert = async (runId: string) => {
    setReverting(true)
    setErrorMsg(null)
    try {
      const updated = await api.revertWritebackRun(runId)
      setConfirmRevertId(null)
      setSelectedRun(updated)
      await loadRuns(updated.id)
      await onWikiMutated(updated.wiki_id)
      await onInboxReverted?.()
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Git 回滚失败')
    } finally {
      setReverting(false)
    }
  }

  const renderDiffLines = (diffText: string) => {
    if (!diffText.trim()) {
      return <div className="text-xs opacity-55">无 Diff 内容</div>
    }
    return (
      <pre
        className="max-h-72 overflow-auto rounded-xl border p-3 text-[11px] leading-relaxed font-mono"
        style={{
          backgroundColor: 'var(--wd-code-bg)',
          borderColor: 'var(--wd-border)',
        }}
      >
        {diffText.split('\n').map((line, idx) => {
          let cls = 'opacity-85'
          if (line.startsWith('+') && !line.startsWith('+++')) {
            cls = 'text-emerald-700 dark:text-emerald-300 bg-emerald-500/10 block'
          } else if (line.startsWith('-') && !line.startsWith('---')) {
            cls = 'text-rose-700 dark:text-rose-300 bg-rose-500/10 block'
          } else if (line.startsWith('@@')) {
            cls = 'text-sky-600 dark:text-sky-300 font-semibold block'
          } else if (line.startsWith('diff ') || line.startsWith('+++') || line.startsWith('---')) {
            cls = 'font-bold opacity-70 block'
          } else {
            cls = 'block opacity-80'
          }
          return (
            <span key={idx} className={cls}>
              {line || ' '}
            </span>
          )
        })}
      </pre>
    )
  }

  return (
    <div
      data-wd-modal="true"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-3 sm:p-5 backdrop-blur-[2px]"
      onClick={onClose}
    >
      <div
        className="flex max-h-[92vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl border shadow-2xl"
        style={{
          backgroundColor: 'var(--wd-surface)',
          borderColor: 'var(--wd-border)',
          color: 'var(--wd-ink)',
        }}
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div
          className="flex items-center justify-between gap-2 border-b px-4 py-3"
          style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
        >
          <div className="flex items-center gap-2">
            <FilePlus2 className="h-4 w-4 text-amber-600" />
            <span className="text-sm font-bold">
              {inboxDoc && tab === 'create'
                ? `收件箱审阅入库 · ${inboxDoc.title}`
                : '合规沉淀回写 · Diff/Lint 审计与 Git 回滚'}
            </span>
          </div>
          <div className="flex items-center gap-1.5">
            <div
              className="flex rounded-lg p-0.5 text-xs"
              style={{ backgroundColor: 'rgba(128,128,128,0.1)' }}
            >
              <button
                type="button"
                onClick={() => setTab('create')}
                className="flex items-center gap-1 rounded-md px-2.5 py-1 font-medium transition-colors"
                style={
                  tab === 'create'
                    ? { backgroundColor: 'var(--wd-surface)', color: 'var(--wd-accent)' }
                    : { color: 'var(--wd-muted)' }
                }
              >
                <Sparkles className="h-3.5 w-3.5" />
                沉淀草稿
              </button>
              <button
                type="button"
                onClick={() => setTab('history')}
                className="flex items-center gap-1 rounded-md px-2.5 py-1 font-medium transition-colors"
                style={
                  tab === 'history'
                    ? { backgroundColor: 'var(--wd-surface)', color: 'var(--wd-accent)' }
                    : { color: 'var(--wd-muted)' }
                }
              >
                <History className="h-3.5 w-3.5" />
                执行报告与回滚
              </button>
            </div>
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg p-1.5 opacity-60 hover:bg-black/5 hover:opacity-100"
              aria-label="关闭"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Error Banner */}
        {errorMsg && (
          <div className="flex items-center justify-between gap-2 border-b border-red-300 bg-red-50/90 px-4 py-2 text-xs text-red-700">
            <span>{errorMsg}</span>
            <button type="button" onClick={() => setErrorMsg(null)} className="underline">
              关闭
            </button>
          </div>
        )}

        {/* Body */}
        {tab === 'create' ? (
          <div className="flex-1 overflow-y-auto p-4 sm:p-5 space-y-4">
            {isWholeThread && threadId && (
              <div
                className="flex items-center justify-between gap-2 rounded-xl border px-3 py-2 text-xs"
                style={{
                  backgroundColor: 'var(--wd-accent-soft)',
                  borderColor: 'var(--wd-accent)',
                  color: 'var(--wd-accent)',
                }}
              >
                <span>
                  将整场研究会话（{threadMessageCount || '多'} 条消息与查证来源）提炼为合规专题笔记
                </span>
                <span className="text-[11px] opacity-80">推荐：新专题</span>
              </div>
            )}
            {/* Target Wiki + Intent */}
            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <label className="mb-1 flex items-center justify-between text-[11px] font-semibold opacity-65">
                  <span>目标知识库</span>
                  {loadingTargetTree && (
                    <span className="inline-flex items-center gap-1 font-normal opacity-75">
                      <Loader2 className="h-3 w-3 animate-spin" />
                      加载目录…
                    </span>
                  )}
                </label>
                <select
                  value={targetWikiId}
                  onChange={(e) => {
                    const nextWid = e.target.value
                    setTargetWikiId(nextWid)
                    setTargetPagePath('')
                    setTargetName('')
                    setPreviewPath('')
                    setDraftWarnings([])
                  }}
                  className="w-full rounded-lg border px-2.5 py-1.5 text-xs outline-none"
                  style={{
                    backgroundColor: 'var(--wd-surface-soft)',
                    borderColor: 'var(--wd-border)',
                  }}
                >
                  {wikis.map((w) => (
                    <option key={w.id} value={w.id}>
                      {w.name}
                      {w.id === activeWikiId
                        ? '（当前主库）'
                        : linkedRefIds.has(w.id)
                          ? '（联邦参考库）'
                          : ''}
                    </option>
                  ))}
                </select>
                {hasCrossWikiCitations && (
                  <div className="mt-1 text-[10px] text-amber-700 dark:text-amber-300 leading-snug">
                    🔗 含跨库引用：落盘时指向目标库自身的链接会自动转为库内双链，他库保持 [[wiki:库id/...]] 规范。
                  </div>
                )}
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-semibold opacity-65">补充整理要求（可选）</label>
                <input
                  type="text"
                  value={userInstruction}
                  onChange={(e) => setUserInstruction(e.target.value)}
                  placeholder="例如：重点保留证伪阈值表，关联腾讯资本开支"
                  className="w-full rounded-lg border px-2.5 py-1.5 text-xs outline-none"
                  style={{
                    backgroundColor: 'var(--wd-surface-soft)',
                    borderColor: 'var(--wd-border)',
                  }}
                />
              </div>
            </div>

            {/* 3 Intents */}
            <div className="grid gap-2 sm:grid-cols-3">
              {[
                {
                  id: 'raw' as const,
                  title: '收件到 raw/',
                  desc: '一次性快照落 raw/ideas 或 raw/reports，合规留存不覆盖活页',
                },
                {
                  id: 'update_live' as const,
                  title: '消化进相关活页',
                  desc: '在既有 entities / research 等活页末尾按日期追加更新并刷新 updated',
                },
                {
                  id: 'new_topic' as const,
                  title: '挖掘新专题 / 概念页',
                  desc: '新建结构化活页并自动登记 index.md 与 log.md',
                },
              ].map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => setIntent(opt.id)}
                  className="rounded-xl border p-2.5 text-left transition-all"
                  style={
                    intent === opt.id
                      ? {
                          backgroundColor: 'var(--wd-accent-soft)',
                          borderColor: 'var(--wd-accent)',
                        }
                      : {
                          backgroundColor: 'var(--wd-surface-soft)',
                          borderColor: 'var(--wd-border)',
                        }
                  }
                >
                  <div className="text-xs font-bold">{opt.title}</div>
                  <div className="mt-0.5 text-[11px] opacity-65 leading-snug">{opt.desc}</div>
                </button>
              ))}
            </div>

            {/* Intent-specific target options */}
            <div className="grid gap-3 sm:grid-cols-3">
              {intent === 'raw' ? (
                <>
                  <div>
                    <label className="mb-1 block text-[11px] font-semibold opacity-65">原料落位类型</label>
                    <select
                      value={rawKind}
                      onChange={(e) => setRawKind(e.target.value as 'idea' | 'report')}
                      className="w-full rounded-lg border px-2.5 py-1.5 text-xs outline-none"
                      style={{
                        backgroundColor: 'var(--wd-surface-soft)',
                        borderColor: 'var(--wd-border)',
                      }}
                    >
                      <option value="idea">思考原料 (raw/ideas/)</option>
                      <option value="report">公司分析报告 (raw/reports/)</option>
                    </select>
                  </div>
                  {rawKind === 'idea' ? (
                    <div>
                      <label className="mb-1 block text-[11px] font-semibold opacity-65">Ideas 分类</label>
                      <select
                        value={category}
                        onChange={(e) => setCategory(e.target.value)}
                        className="w-full rounded-lg border px-2.5 py-1.5 text-xs outline-none"
                        style={{
                          backgroundColor: 'var(--wd-surface-soft)',
                          borderColor: 'var(--wd-border)',
                        }}
                      >
                        {OB_CATEGORIES.map((c) => (
                          <option key={c} value={c}>
                            {c}
                          </option>
                        ))}
                      </select>
                    </div>
                  ) : (
                    <div>
                      <label className="mb-1 block text-[11px] font-semibold opacity-65">公司目录名</label>
                      <input
                        type="text"
                        value={company}
                        onChange={(e) => setCompany(e.target.value)}
                        placeholder="如：腾讯控股"
                        className="w-full rounded-lg border px-2.5 py-1.5 text-xs outline-none"
                        style={{
                          backgroundColor: 'var(--wd-surface-soft)',
                          borderColor: 'var(--wd-border)',
                        }}
                      />
                    </div>
                  )}
                </>
              ) : (
                <>
                  <div>
                    <label className="mb-1 block text-[11px] font-semibold opacity-65">活页类型</label>
                    <select
                      value={pageType}
                      onChange={(e) => setPageType(e.target.value)}
                      className="w-full rounded-lg border px-2.5 py-1.5 text-xs outline-none"
                      style={{
                        backgroundColor: 'var(--wd-surface-soft)',
                        borderColor: 'var(--wd-border)',
                      }}
                    >
                      {PAGE_TYPES.map((pt) => (
                        <option key={pt.id} value={pt.id}>
                          {pt.label}
                        </option>
                      ))}
                    </select>
                  </div>
                  {intent === 'update_live' ? (
                    <div className="sm:col-span-2">
                      <label className="mb-1 block text-[11px] font-semibold opacity-65">
                        选择待追加更新的既有活页
                      </label>
                      <select
                        value={targetPagePath}
                        onChange={(e) => handleSelectLiveTarget(e.target.value)}
                        className="w-full rounded-lg border px-2.5 py-1.5 text-xs outline-none"
                        style={{
                          backgroundColor: 'var(--wd-surface-soft)',
                          borderColor: 'var(--wd-border)',
                        }}
                      >
                        <option value="">— 选择活页 —</option>
                        {livePages.map((p) => (
                          <option key={p.path} value={p.path}>
                            {p.title} ({p.path})
                          </option>
                        ))}
                      </select>
                    </div>
                  ) : (
                    <div className="sm:col-span-2">
                      <label className="mb-1 block text-[11px] font-semibold opacity-65">新页面文件名（官方简称 / 主题名）</label>
                      <input
                        type="text"
                        value={targetName}
                        onChange={(e) => setTargetName(e.target.value)}
                        placeholder={title || '如：腾讯资本开支'}
                        className="w-full rounded-lg border px-2.5 py-1.5 text-xs outline-none"
                        style={{
                          backgroundColor: 'var(--wd-surface-soft)',
                          borderColor: 'var(--wd-border)',
                        }}
                      />
                    </div>
                  )}
                </>
              )}

              <div className="flex items-end">
                <button
                  type="button"
                  disabled={drafting || (!inboxDoc && !sourceContent.trim())}
                  onClick={() => void handleGenerateDraft()}
                  className="flex w-full items-center justify-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-semibold transition-colors hover:border-amber-500 disabled:opacity-50"
                  style={{
                    backgroundColor: 'var(--wd-accent-soft)',
                    borderColor: 'var(--wd-border)',
                    color: 'var(--wd-accent)',
                  }}
                >
                  {drafting ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Sparkles className="h-3.5 w-3.5" />
                  )}
                  {drafting
                    ? '正在按规范总结整理...'
                    : isWholeThread
                      ? '重新总结整理整场对话'
                      : 'AI 按规范生成合规草稿'}
                </button>
              </div>
            </div>

            {inboxDoc && inboxDoc.hasQANotes && (
              <label className="flex cursor-pointer items-center gap-2 text-xs opacity-85">
                <input
                  type="checkbox"
                  checked={includeQaNotes}
                  onChange={(e) => setIncludeQaNotes(e.target.checked)}
                  className="accent-amber-600"
                />
                <span>AI 整理入库草稿时，一并附带本篇收件箱伴读问答纪要</span>
              </label>
            )}

            {(previewPath || draftModelLabel) && (
              <div
                className="flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3 py-2 text-[11px]"
                style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
              >
                {previewPath && (
                  <span>
                    预计落盘路径：<code className="font-mono font-semibold">{previewPath}</code>
                  </span>
                )}
                {draftModelLabel && <span className="opacity-60">编审模型：{draftModelLabel}</span>}
              </div>
            )}

            {draftWarnings.length > 0 && (
              <div className="rounded-xl border border-amber-300 bg-amber-50/80 p-3 text-xs text-amber-800 space-y-1">
                <div className="flex items-center gap-1.5 font-semibold">
                  <AlertTriangle className="h-3.5 w-3.5" />
                  双链预检提示
                </div>
                {draftWarnings.map((w, i) => (
                  <div key={i}>• {w}</div>
                ))}
              </div>
            )}

            {/* Editable Metadata + Markdown */}
            <div className="grid gap-3 sm:grid-cols-3">
              <div>
                <label className="mb-1 block text-[11px] font-semibold opacity-65">标题 / 主题</label>
                <input
                  type="text"
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  className="w-full rounded-lg border px-2.5 py-1.5 text-xs outline-none"
                  style={{
                    backgroundColor: 'var(--wd-surface-soft)',
                    borderColor: 'var(--wd-border)',
                  }}
                />
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-semibold opacity-65">Tags（逗号分隔）</label>
                <input
                  type="text"
                  value={tagsInput}
                  onChange={(e) => setTagsInput(e.target.value)}
                  className="w-full rounded-lg border px-2.5 py-1.5 text-xs outline-none"
                  style={{
                    backgroundColor: 'var(--wd-surface-soft)',
                    borderColor: 'var(--wd-border)',
                  }}
                />
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-semibold opacity-65">Sources（白名单）</label>
                <input
                  type="text"
                  value={sourcesInput}
                  onChange={(e) => setSourcesInput(e.target.value)}
                  className="w-full rounded-lg border px-2.5 py-1.5 text-xs outline-none"
                  style={{
                    backgroundColor: 'var(--wd-surface-soft)',
                    borderColor: 'var(--wd-border)',
                  }}
                />
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-3">
              <div className="sm:col-span-2">
                <label className="mb-1 block text-[11px] font-semibold opacity-65">
                  一句话摘要（description / index 说明，可选）
                </label>
                <input
                  type="text"
                  value={summary}
                  onChange={(e) => setSummary(e.target.value)}
                  placeholder="供检索预览、卡片摘要与 index.md 使用"
                  className="w-full rounded-lg border px-2.5 py-1.5 text-xs outline-none"
                  style={{
                    backgroundColor: 'var(--wd-surface-soft)',
                    borderColor: 'var(--wd-border)',
                  }}
                />
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-semibold opacity-65">
                  数据到期日（stale_after，可选）
                </label>
                <div className="flex items-center gap-1.5">
                  <input
                    type="date"
                    value={staleAfter}
                    onChange={(e) => setStaleAfter(e.target.value)}
                    className="w-full rounded-lg border px-2.5 py-1.5 text-xs outline-none"
                    style={{
                      backgroundColor: 'var(--wd-surface-soft)',
                      borderColor: 'var(--wd-border)',
                    }}
                  />
                  {staleAfter && (
                    <button
                      type="button"
                      onClick={() => setStaleAfter('')}
                      className="shrink-0 text-[11px] opacity-60 hover:opacity-100 underline"
                    >
                      清除
                    </button>
                  )}
                </div>
              </div>
            </div>

            <div>
              <label className="mb-1 block text-[11px] font-semibold opacity-65">
                待写入 Markdown 正文（不含 YAML frontmatter，由写入脚本自动补齐合规头）
              </label>
              {drafting && isWholeThread ? (
                <div
                  className="flex h-48 flex-col items-center justify-center gap-2 rounded-xl border border-dashed p-4 text-center text-xs"
                  style={{
                    backgroundColor: 'var(--wd-accent-soft)',
                    borderColor: 'var(--wd-accent)',
                    color: 'var(--wd-accent)',
                  }}
                >
                  <Loader2 className="h-5 w-5 animate-spin" />
                  <div className="font-semibold">
                    正在总结整理整场对话（共 {threadMessageCount || '多'} 轮问答）…
                  </div>
                  <div className="opacity-75">去重提炼核心结论、时间轴与双链出处，请稍候</div>
                </div>
              ) : (
                <textarea
                  rows={10}
                  value={markdown}
                  onChange={(e) => setMarkdown(e.target.value)}
                  className="w-full rounded-xl border p-3 font-mono text-xs leading-relaxed outline-none"
                  style={{
                    backgroundColor: 'var(--wd-surface-soft)',
                    borderColor: 'var(--wd-border)',
                  }}
                />
              )}
            </div>

            <div className="flex items-center justify-end gap-2 pt-1">
              <button
                type="button"
                onClick={onClose}
                className="rounded-lg border px-3.5 py-2 text-xs font-medium hover:bg-black/5"
                style={{ borderColor: 'var(--wd-border)' }}
              >
                取消
              </button>
              <button
                type="button"
                disabled={applying || drafting || !title.trim() || !markdown.trim()}
                onClick={() => void handleApply()}
                className="flex items-center gap-1.5 rounded-lg px-4 py-2 text-xs font-semibold text-white disabled:opacity-45"
                style={{ backgroundColor: 'var(--wd-accent)' }}
              >
                {applying ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <GitCommitHorizontal className="h-3.5 w-3.5" />
                )}
                {applying
                  ? '正在合规落盘、Lint 体检与提交...'
                  : inboxDoc
                    ? '同意入库并提交 Git'
                    : '合规落盘并提交 Git'}
              </button>
            </div>
          </div>
        ) : (
          /* Execution Report & History Tab */
          <div className="flex min-h-0 flex-1 flex-col sm:flex-row">
            {/* Runs List */}
            <div
              className="w-full sm:w-64 shrink-0 overflow-y-auto border-b sm:border-b-0 sm:border-r p-2.5 space-y-1.5 max-h-48 sm:max-h-none"
              style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
            >
              <div className="flex items-center justify-between px-1.5 py-1 text-[11px] font-semibold opacity-60">
                <span>历史写回记录 ({runs.length})</span>
                {loadingRuns && <Loader2 className="h-3 w-3 animate-spin" />}
              </div>
              {runs.length === 0 && !loadingRuns && (
                <div className="px-2 py-6 text-center text-xs opacity-50">暂无沉淀记录</div>
              )}
              {runs.map((r) => {
                const active = selectedRun?.id === r.id
                return (
                  <button
                    key={r.id}
                    type="button"
                    onClick={() => {
                      setSelectedRun(r)
                      setConfirmRevertId(null)
                    }}
                    className="w-full rounded-xl border p-2 text-left transition-colors"
                    style={
                      active
                        ? {
                            backgroundColor: 'var(--wd-accent-soft)',
                            borderColor: 'var(--wd-accent)',
                          }
                        : {
                            backgroundColor: 'var(--wd-surface)',
                            borderColor: 'var(--wd-border)',
                          }
                    }
                  >
                    <div className="flex items-center justify-between gap-1.5">
                      <span className="truncate text-xs font-semibold">{r.title || r.intent}</span>
                      <span
                        className={`shrink-0 rounded-full px-1.5 py-0.5 text-[10px] font-semibold ${
                          r.status === 'committed'
                            ? 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300'
                            : r.status === 'reverted'
                              ? 'bg-slate-500/15 text-slate-600 dark:text-slate-300'
                              : 'bg-rose-500/15 text-rose-700 dark:text-rose-300'
                        }`}
                      >
                        {r.status === 'committed'
                          ? '已提交'
                          : r.status === 'reverted'
                            ? '已回滚'
                            : r.status}
                      </span>
                    </div>
                    <div className="mt-1 flex items-center justify-between text-[10px] opacity-55">
                      <span>{r.wiki_id} · {r.intent}</span>
                      <span>{r.created_at.slice(0, 16).replace('T', ' ')}</span>
                    </div>
                  </button>
                )
              })}
            </div>

            {/* Selected Report Detail */}
            <div className="flex-1 overflow-y-auto p-4 sm:p-5 space-y-4">
              {!selectedRun ? (
                <div className="py-16 text-center text-xs opacity-50">
                  从左侧选择一条记录查看 Diff、Lint 对比与回滚操作
                </div>
              ) : (
                <>
                  {/* Run Summary + Revert Button */}
                  <div
                    className="flex flex-wrap items-start justify-between gap-3 rounded-xl border p-3.5"
                    style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
                  >
                    <div className="space-y-1 min-w-0">
                      <div className="flex items-center gap-2">
                        <CheckCircle2
                          className={`h-4 w-4 ${
                            selectedRun.status === 'committed'
                              ? 'text-emerald-600'
                              : selectedRun.status === 'reverted'
                                ? 'text-slate-500'
                                : 'text-rose-600'
                          }`}
                        />
                        <span className="text-sm font-bold">{selectedRun.title || '写回执行'}</span>
                      </div>
                      <div className="text-[11px] font-mono opacity-70 break-all">
                        {selectedRun.commit_before ? `${selectedRun.commit_before.slice(0, 8)} → ` : ''}
                        {selectedRun.commit_after ? selectedRun.commit_after.slice(0, 8) : '(无 commit)'}
                        {selectedRun.revert_commit ? ` (已回滚: ${selectedRun.revert_commit.slice(0, 8)})` : ''}
                      </div>
                    </div>

                    {selectedRun.status === 'committed' && selectedRun.commit_after && (
                      <div className="flex items-center gap-2">
                        {confirmRevertId === selectedRun.id ? (
                          <>
                            <button
                              type="button"
                              disabled={reverting}
                              onClick={() => void handleRevert(selectedRun.id)}
                              className="flex items-center gap-1 rounded-lg bg-rose-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-50"
                            >
                              {reverting ? (
                                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                              ) : (
                                <RotateCcw className="h-3.5 w-3.5" />
                              )}
                              确认 git revert
                            </button>
                            <button
                              type="button"
                              onClick={() => setConfirmRevertId(null)}
                              className="rounded-lg border px-2.5 py-1.5 text-xs"
                              style={{ borderColor: 'var(--wd-border)' }}
                            >
                              取消
                            </button>
                          </>
                        ) : (
                          <button
                            type="button"
                            onClick={() => setConfirmRevertId(selectedRun.id)}
                            className="flex items-center gap-1.5 rounded-lg border border-rose-300 bg-rose-50/80 px-3 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-100"
                          >
                            <RotateCcw className="h-3.5 w-3.5" />
                            一键 git revert 回滚
                          </button>
                        )}
                      </div>
                    )}
                  </div>

                  {/* Target Files */}
                  <div>
                    <div className="mb-1.5 text-xs font-bold opacity-75">
                      改动文件（{selectedRun.target_paths.length}）
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {selectedRun.target_paths.map((p) => (
                        <button
                          key={p}
                          type="button"
                          onClick={() => {
                            if (p.endsWith('.md')) {
                              onNavigatePage(selectedRun.wiki_id, p)
                              onClose()
                            }
                          }}
                          className="rounded-lg border px-2.5 py-1 text-xs font-mono hover:underline"
                          style={{
                            backgroundColor: 'var(--wd-accent-soft)',
                            borderColor: 'var(--wd-border)',
                            color: 'var(--wd-accent)',
                          }}
                        >
                          {p}
                        </button>
                      ))}
                    </div>
                  </div>

                  {/* Lint Report Before vs After */}
                  {selectedRun.lint_report?.deltas && (
                    <div>
                      <div className="mb-1.5 flex items-center justify-between text-xs font-bold">
                        <span>
                          Lint 体检前后红线对比（引擎：{selectedRun.lint_report.engine || 'builtin'}）
                        </span>
                        {selectedRun.lint_report.regressed ? (
                          <span className="rounded-full bg-rose-500/15 px-2 py-0.5 text-[11px] text-rose-700">
                            ⚠️ 红线项上升
                          </span>
                        ) : (
                          <span className="rounded-full bg-emerald-500/15 px-2 py-0.5 text-[11px] text-emerald-700">
                            ✓ 红线零退化
                          </span>
                        )}
                      </div>
                      <div
                        className="overflow-x-auto rounded-xl border"
                        style={{ borderColor: 'var(--wd-border)' }}
                      >
                        <table className="w-full text-xs">
                          <thead>
                            <tr
                              className="border-b text-left"
                              style={{ backgroundColor: 'var(--wd-table-head)', borderColor: 'var(--wd-border)' }}
                            >
                              <th className="px-3 py-2 font-semibold">检查项</th>
                              <th className="px-3 py-2 font-semibold">写入前</th>
                              <th className="px-3 py-2 font-semibold">写入后</th>
                              <th className="px-3 py-2 font-semibold">变化</th>
                              <th className="px-3 py-2 font-semibold">判定</th>
                            </tr>
                          </thead>
                          <tbody>
                            {selectedRun.lint_report.deltas.map((d) => (
                              <tr key={d.key} className="border-b last:border-b-0" style={{ borderColor: 'var(--wd-border)' }}>
                                <td className="px-3 py-1.5">
                                  <span>{d.label}</span>
                                  {d.redline && (
                                    <span className="ml-1.5 rounded bg-amber-500/15 px-1 py-0.5 text-[10px] text-amber-700">
                                      红线
                                    </span>
                                  )}
                                </td>
                                <td className="px-3 py-1.5 tabular-nums">{d.before}</td>
                                <td className="px-3 py-1.5 tabular-nums">{d.after}</td>
                                <td
                                  className={`px-3 py-1.5 tabular-nums font-semibold ${
                                    d.delta > 0
                                      ? 'text-rose-600'
                                      : d.delta < 0
                                        ? 'text-emerald-600'
                                        : 'opacity-55'
                                  }`}
                                >
                                  {d.delta > 0 ? `+${d.delta}` : d.delta}
                                </td>
                                <td className="px-3 py-1.5 text-[11px]">
                                  {d.status === 'regressed' ? (
                                    <span className="text-rose-600 font-semibold">上升</span>
                                  ) : d.status === 'improved' ? (
                                    <span className="text-emerald-600 font-semibold">改善</span>
                                  ) : (
                                    <span className="opacity-60">持平</span>
                                  )}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  )}

                  {/* Git Diff Viewer */}
                  <div>
                    <button
                      type="button"
                      onClick={() => setDiffExpanded((v) => !v)}
                      className="mb-1.5 flex items-center gap-1 text-xs font-bold opacity-80 hover:opacity-100"
                    >
                      {diffExpanded ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
                      <FileCode2 className="h-3.5 w-3.5" />
                      Git Commit 逐行 Diff 摘要
                    </button>
                    {diffExpanded && renderDiffLines(selectedRun.diff_summary)}
                  </div>
                </>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
