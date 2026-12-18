import { useEffect, useRef, useState } from 'react'
import {
  ArrowLeft,
  ExternalLink,
  FileCode2,
  FileText,
  PanelLeft,
  Pin,
  Plus,
  Search,
  Sparkles,
  Trash2,
  Upload,
  X,
} from 'lucide-react'
import { api } from '../api/client'
import type { InboxDoc, ReaderPrefs } from '../types'
import { stripFrontmatter } from '../utils/markdown'
import { MarkdownArticle } from './MarkdownArticle'

interface InboxViewProps {
  docs: InboxDoc[]
  activeDoc: InboxDoc | null
  prefs: ReaderPrefs
  aiOpen: boolean
  onRefreshList: (q?: string) => Promise<void>
  onSelectDoc: (docId: string) => void
  onCloseDoc: () => void
  onToggleSidebar: () => void
  onToggleAi: () => void
  onAskSelection: (quote: string) => void
  onSelectionChangeCoarse: (quote: string) => void
}

export function InboxView({
  docs,
  activeDoc,
  prefs,
  aiOpen,
  onRefreshList,
  onSelectDoc,
  onCloseDoc,
  onToggleSidebar,
  onToggleAi,
  onAskSelection,
  onSelectionChangeCoarse,
}: InboxViewProps) {
  const [searchQ, setSearchQ] = useState('')
  const [importOpen, setImportOpen] = useState(false)
  const [importTitle, setImportTitle] = useState('')
  const [importFormat, setImportFormat] = useState<'auto' | 'markdown' | 'html'>('auto')
  const [importContent, setImportContent] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [importErr, setImportErr] = useState<string | null>(null)
  const mdRef = useRef<HTMLDivElement>(null)
  const iframeRef = useRef<HTMLIFrameElement>(null)

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void onRefreshList(searchQ)
    }, 180)
    return () => window.clearTimeout(timer)
  }, [searchQ, onRefreshList])

  // Selection watcher for Markdown Inbox docs
  useEffect(() => {
    if (!activeDoc || activeDoc.format !== 'markdown') return
    const isCoarse = () =>
      window.matchMedia('(pointer: coarse), (any-pointer: coarse)').matches

    const onMouseUp = () => {
      const container = mdRef.current
      if (!container) return
      const sel = window.getSelection()
      if (!sel || sel.isCollapsed || sel.rangeCount === 0) return
      if (!container.contains(sel.getRangeAt(0).commonAncestorContainer)) return
      const text = sel.toString().trim()
      if (text.length < 2) return
      if (isCoarse()) {
        onSelectionChangeCoarse(text.slice(0, 1200))
      } else {
        onSelectionChangeCoarse(text.slice(0, 1200))
      }
    }
    document.addEventListener('mouseup', onMouseUp)
    return () => document.removeEventListener('mouseup', onMouseUp)
  }, [activeDoc, onSelectionChangeCoarse])

  const bindIframeSelection = () => {
    const doc = iframeRef.current?.contentDocument
    if (!doc) return
    const handleSel = () => {
      const sel = doc.getSelection()
      const text = sel ? sel.toString().trim() : ''
      if (text.length >= 2) {
        onSelectionChangeCoarse(text.slice(0, 1200))
      }
    }
    doc.addEventListener('mouseup', handleSel)
    doc.addEventListener('selectionchange', handleSel)
  }

  const handleFilePick = async (file: File | undefined) => {
    if (!file) return
    const text = await file.text()
    setImportContent(text)
    if (!importTitle.trim()) {
      setImportTitle(file.name.replace(/\.(md|markdown|html|htm|txt)$/i, ''))
    }
    if (/\.html?$/i.test(file.name)) setImportFormat('html')
    else if (/\.(md|markdown)$/i.test(file.name)) setImportFormat('markdown')
  }

  const handleSubmitImport = async () => {
    if (!importContent.trim()) {
      setImportErr('请先粘贴内容或选择本地 HTML / Markdown 文件')
      return
    }
    setSubmitting(true)
    setImportErr(null)
    try {
      const created = await api.submitInboxDoc({
        title: importTitle.trim() || undefined,
        format: importFormat,
        content: importContent,
        source_hint: '网页端手动导入',
      })
      setImportOpen(false)
      setImportTitle('')
      setImportContent('')
      await onRefreshList(searchQ)
      onSelectDoc(created.doc_id)
    } catch (err) {
      setImportErr(err instanceof Error ? err.message : '导入失败')
    } finally {
      setSubmitting(false)
    }
  }

  const handleTogglePin = async (doc: InboxDoc) => {
    await api.updateInboxDoc(doc.doc_id, { pinned: !doc.pinned })
    await onRefreshList(searchQ)
  }

  const handleDelete = async (doc: InboxDoc) => {
    await api.deleteInboxDoc(doc.doc_id)
    if (activeDoc?.doc_id === doc.doc_id) onCloseDoc()
    await onRefreshList(searchQ)
  }

  return (
    <div className="flex h-full min-w-0 flex-1 flex-col">
      {/* Header */}
      <header
        className="flex h-12 shrink-0 items-center justify-between gap-2 border-b px-3 lg:px-5"
        style={{
          backgroundColor: 'var(--wd-surface-soft)',
          borderColor: 'var(--wd-border)',
        }}
      >
        <div className="flex min-w-0 items-center gap-2">
          <button
            type="button"
            onClick={onToggleSidebar}
            className="rounded-lg p-1.5 hover:bg-black/5"
            title="展开/收起侧栏"
          >
            <PanelLeft className="h-4 w-4" />
          </button>
          {activeDoc ? (
            <>
              <button
                type="button"
                onClick={onCloseDoc}
                className="flex items-center gap-1 rounded-lg px-2 py-1 text-xs font-medium hover:bg-black/5"
              >
                <ArrowLeft className="h-3.5 w-3.5" />
                返回列表
              </button>
              <span className="truncate text-sm font-semibold">{activeDoc.title}</span>
            </>
          ) : (
            <span className="text-sm font-semibold">临时报告收件箱</span>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          {activeDoc && (
            <a
              href={activeDoc.raw_url}
              target="_blank"
              rel="noopener noreferrer"
              className="flex items-center gap-1 rounded-lg border px-2 py-1 text-xs hover:bg-black/5"
              style={{ borderColor: 'var(--wd-border)' }}
            >
              <ExternalLink className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">原样网页</span>
            </a>
          )}
          <button
            type="button"
            onClick={() => setImportOpen(true)}
            className="flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium hover:bg-black/5"
            style={{ borderColor: 'var(--wd-border)' }}
          >
            <Plus className="h-3.5 w-3.5" />
            导入报告
          </button>
          <button
            type="button"
            onClick={onToggleAi}
            className="flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-semibold"
            style={
              aiOpen
                ? { backgroundColor: 'var(--wd-accent)', color: '#fff' }
                : { backgroundColor: 'var(--wd-accent-soft)', color: 'var(--wd-accent)' }
            }
          >
            <Sparkles className="h-3.5 w-3.5" />
            AI 案头
          </button>
        </div>
      </header>

      {/* Body */}
      {activeDoc ? (
        activeDoc.format === 'html' ? (
          <div className="flex-1 bg-white">
            <iframe
              ref={iframeRef}
              src={activeDoc.raw_url}
              title={activeDoc.title}
              className="h-full w-full border-0"
              onLoad={bindIframeSelection}
            />
          </div>
        ) : (
          <div className="flex-1 overflow-y-auto px-3 py-5 sm:px-6 sm:py-8">
            <article
              ref={mdRef}
              className="mx-auto max-w-[820px] rounded-2xl border px-5 py-6 sm:px-10 sm:py-9 shadow-xs"
              style={{
                backgroundColor: 'var(--wd-surface)',
                borderColor: 'var(--wd-border)',
                '--wd-font-size': `${prefs.font_size}px`,
                '--wd-line-height': String(prefs.line_height),
              } as React.CSSProperties}
            >
              <div className="mb-5 border-b pb-3 flex items-center justify-between gap-2" style={{ borderColor: 'var(--wd-border)' }}>
                <div>
                  <h1 className="text-xl font-bold">{activeDoc.title}</h1>
                  {activeDoc.source_hint && (
                    <div className="text-xs opacity-55 mt-1">{activeDoc.source_hint}</div>
                  )}
                </div>
                <button
                  type="button"
                  onClick={() => onAskSelection('')}
                  className="shrink-0 rounded-lg px-2.5 py-1 text-xs font-medium"
                  style={{ backgroundColor: 'var(--wd-accent-soft)', color: 'var(--wd-accent)' }}
                >
                  基于本文提问
                </button>
              </div>
              <MarkdownArticle markdown={stripFrontmatter(activeDoc.markdown_content || '')} />
            </article>
          </div>
        )
      ) : (
        <div className="flex-1 overflow-y-auto p-4 sm:p-6">
          <div className="mx-auto max-w-3xl space-y-4">
            <div className="flex items-center gap-2 rounded-xl border px-3 py-2" style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}>
              <Search className="h-4 w-4 opacity-50" />
              <input
                type="text"
                value={searchQ}
                onChange={(e) => setSearchQ(e.target.value)}
                placeholder="筛选收件箱报告标题或来源..."
                className="flex-1 bg-transparent text-sm outline-none"
              />
            </div>

            {docs.length === 0 ? (
              <div
                className="rounded-2xl border border-dashed p-12 text-center text-xs opacity-60 space-y-2"
                style={{ borderColor: 'var(--wd-border)' }}
              >
                <p>收件箱暂无报告</p>
                <p>可通过右上角「+ 导入报告」粘贴/上传，或由 Agent 调用 POST /api/docs 推送 /d/&lt;id&gt; 链接。</p>
              </div>
            ) : (
              <div className="space-y-2">
                {docs.map((doc) => (
                  <div
                    key={doc.doc_id}
                    className="flex items-center justify-between gap-3 rounded-xl border p-3.5 transition-colors hover:border-blue-400/50"
                    style={{
                      backgroundColor: 'var(--wd-surface)',
                      borderColor: 'var(--wd-border)',
                    }}
                  >
                    <button
                      type="button"
                      onClick={() => onSelectDoc(doc.doc_id)}
                      className="min-w-0 flex-1 text-left"
                    >
                      <div className="flex items-center gap-2">
                        {doc.format === 'html' ? (
                          <FileCode2 className="h-4 w-4 shrink-0 text-amber-600" />
                        ) : (
                          <FileText className="h-4 w-4 shrink-0 text-blue-600" />
                        )}
                        <span className="truncate text-sm font-semibold">{doc.title}</span>
                        {doc.pinned && (
                          <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-amber-700">
                            置顶
                          </span>
                        )}
                      </div>
                      <div className="mt-1 flex flex-wrap items-center gap-2 pl-6 text-[11px] opacity-55">
                        <span>/d/{doc.doc_id}</span>
                        <span>· {doc.format.toUpperCase()}</span>
                        {doc.source_hint && <span className="truncate">· {doc.source_hint}</span>}
                      </div>
                    </button>

                    <div className="flex shrink-0 items-center gap-1">
                      <button
                        type="button"
                        onClick={() => handleTogglePin(doc)}
                        title={doc.pinned ? '取消置顶' : '置顶'}
                        className={`rounded-lg p-1.5 hover:bg-black/5 ${
                          doc.pinned ? 'text-amber-600' : 'opacity-50'
                        }`}
                      >
                        <Pin className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => handleDelete(doc)}
                        title="删除快照"
                        className="rounded-lg p-1.5 opacity-50 hover:bg-red-500/10 hover:text-red-600 hover:opacity-100"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {/* Import Modal */}
      {importOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4 backdrop-blur-xs"
          onClick={() => setImportOpen(false)}
        >
          <div
            className="w-full max-w-xl rounded-2xl border p-5 shadow-2xl space-y-4"
            style={{
              backgroundColor: 'var(--wd-surface)',
              borderColor: 'var(--wd-border)',
            }}
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold">导入 HTML / Markdown 报告到收件箱</h3>
              <button
                type="button"
                onClick={() => setImportOpen(false)}
                className="rounded-lg p-1 opacity-60 hover:bg-black/5"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="grid grid-cols-3 gap-2">
              <input
                type="text"
                value={importTitle}
                onChange={(e) => setImportTitle(e.target.value)}
                placeholder="可选标题（留空自动识别）"
                className="col-span-2 rounded-lg border px-3 py-1.5 text-xs outline-none"
                style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
              />
              <select
                value={importFormat}
                onChange={(e) => setImportFormat(e.target.value as 'auto' | 'markdown' | 'html')}
                className="rounded-lg border px-2 py-1.5 text-xs outline-none"
                style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
              >
                <option value="auto">自动识别格式</option>
                <option value="markdown">Markdown</option>
                <option value="html">HTML</option>
              </select>
            </div>

            <label
              className="flex cursor-pointer items-center justify-center gap-2 rounded-xl border border-dashed py-3 text-xs opacity-75 hover:opacity-100"
              style={{ borderColor: 'var(--wd-border)' }}
            >
              <Upload className="h-4 w-4" />
              <span>选择本地 .md / .html 文件，或在下方直接粘贴全文</span>
              <input
                type="file"
                accept=".md,.markdown,.html,.htm,.txt"
                className="hidden"
                onChange={(e) => void handleFilePick(e.target.files?.[0])}
              />
            </label>

            <textarea
              rows={8}
              value={importContent}
              onChange={(e) => setImportContent(e.target.value)}
              placeholder="在此粘贴 Markdown 或完整 HTML..."
              className="w-full rounded-xl border p-3 text-xs font-mono outline-none"
              style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
            />

            {importErr && <div className="text-xs text-red-500">{importErr}</div>}

            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setImportOpen(false)}
                className="rounded-lg border px-3 py-1.5 text-xs"
                style={{ borderColor: 'var(--wd-border)' }}
              >
                取消
              </button>
              <button
                type="button"
                disabled={submitting}
                onClick={() => void handleSubmitImport()}
                className="rounded-lg px-4 py-1.5 text-xs font-semibold text-white disabled:opacity-50"
                style={{ backgroundColor: 'var(--wd-accent)' }}
              >
                {submitting ? '导入中...' : '导入并打开'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
