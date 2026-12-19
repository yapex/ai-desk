import { useEffect, useRef, useState } from 'react'
import { FileText, Loader2, Search, Sparkles, X } from 'lucide-react'
import { api } from '../api/client'
import type { WikiSearchResponse } from '../types'

interface SearchModalProps {
  wikiId: string
  wikiName: string
  hasZgIndex: boolean
  initialQuery?: string
  onClose: () => void
  onSelectPage: (relPath: string) => void
}

export function SearchModal({
  wikiId,
  wikiName,
  hasZgIndex,
  initialQuery = '',
  onClose,
  onSelectPage,
}: SearchModalProps) {
  const [query, setQuery] = useState(initialQuery)
  const [mode, setMode] = useState<'auto' | 'zg' | 'lexical'>('auto')
  const [loading, setLoading] = useState(false)
  const [result, setResult] = useState<WikiSearchResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const inputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    inputRef.current?.focus()
    inputRef.current?.select()
  }, [])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  useEffect(() => {
    const q = query.trim()
    if (!q) {
      setResult(null)
      setError(null)
      return
    }
    let cancelled = false
    const timer = window.setTimeout(async () => {
      setLoading(true)
      setError(null)
      try {
        const res = await api.searchWiki(wikiId, q, mode, 16)
        if (!cancelled) setResult(res)
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : '检索失败')
      } finally {
        if (!cancelled) setLoading(false)
      }
    }, 180)
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [wikiId, query, mode])

  return (
    <div
      data-wd-modal="true"
      className="fixed inset-0 z-50 flex items-start justify-center bg-black/45 p-3 pt-[8vh] backdrop-blur-xs"
      onClick={onClose}
    >
      <div
        className="w-full max-w-2xl overflow-hidden rounded-2xl border shadow-2xl"
        style={{
          backgroundColor: 'var(--wd-surface)',
          borderColor: 'var(--wd-border)',
          color: 'var(--wd-ink)',
        }}
        onClick={(e) => e.stopPropagation()}
      >
        {/* Search Bar */}
        <div
          className="flex items-center gap-2.5 border-b px-4 py-3"
          style={{ borderColor: 'var(--wd-border)' }}
        >
          <Search className="h-4 w-4 shrink-0 opacity-60" />
          <input
            ref={inputRef}
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={`在「${wikiName}」中检索标题、tag:标签 或语义全文...`}
            className="flex-1 bg-transparent text-sm outline-none"
          />
          {loading && <Loader2 className="h-4 w-4 animate-spin opacity-60" />}
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1 opacity-60 hover:bg-black/5 hover:opacity-100"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Mode Bar */}
        <div
          className="flex flex-wrap items-center justify-between gap-2 border-b px-4 py-2 text-xs"
          style={{
            backgroundColor: 'var(--wd-surface-soft)',
            borderColor: 'var(--wd-border)',
            color: 'var(--wd-muted)',
          }}
        >
          <div className="flex items-center gap-1.5">
            {(['auto', 'zg', 'lexical'] as const).map((m) => (
              <button
                key={m}
                type="button"
                disabled={m === 'zg' && !hasZgIndex}
                onClick={() => setMode(m)}
                className="rounded-md px-2 py-0.5 font-medium transition-colors disabled:opacity-40"
                style={
                  mode === m
                    ? { backgroundColor: 'var(--wd-accent-soft)', color: 'var(--wd-accent)' }
                    : undefined
                }
              >
                {m === 'auto' ? '智能混合' : m === 'zg' ? 'zg 语义' : '纯文本'}
              </button>
            ))}
          </div>
          {result && (
            <span className="flex items-center gap-1 text-[11px] opacity-75">
              {result.engine === 'zg' && <Sparkles className="h-3 w-3 text-amber-500" />}
              引擎：{result.engine} · {result.elapsed_ms} ms
            </span>
          )}
        </div>

        {/* Results */}
        <div className="max-h-[62vh] overflow-y-auto p-3 space-y-4">
          {error && <div className="p-3 text-xs text-red-500">{error}</div>}
          {!query.trim() && (
            <div className="py-10 text-center text-xs opacity-55 space-y-1.5">
              <p>输入关键词按标题、正文或语义快速定位，例如：腾讯 资本开支、安全边际、tag:moat</p>
            </div>
          )}

          {result && result.page_hits.length === 0 && result.content_hits.length === 0 && !loading && (
            <div className="py-10 text-center text-xs opacity-55">
              未找到匹配结果，可尝试换个关键词或切换「纯文本」检索。
            </div>
          )}

          {result && result.page_hits.length > 0 && (
            <div>
              <div className="mb-1.5 px-2 text-[11px] font-semibold uppercase tracking-wider opacity-55">
                页面命中（{result.page_hits.length}）
              </div>
              <div className="space-y-1">
                {result.page_hits.map((hit) => (
                  <button
                    key={hit.rel_path}
                    type="button"
                    onClick={() => {
                      onSelectPage(hit.rel_path)
                      onClose()
                    }}
                    className="flex w-full items-center justify-between gap-3 rounded-xl px-3 py-2 text-left transition-colors hover:bg-black/5"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2 text-sm font-medium">
                        <FileText className="h-3.5 w-3.5 shrink-0 opacity-60" />
                        <span className="truncate">{hit.title}</span>
                        {hit.page_type && (
                          <span
                            className="rounded px-1.5 py-0.5 text-[10px]"
                            style={{ backgroundColor: 'var(--wd-accent-soft)', color: 'var(--wd-accent)' }}
                          >
                            {hit.page_type}
                          </span>
                        )}
                      </div>
                      <div className="truncate text-[11px] opacity-55 pl-5">{hit.rel_path}</div>
                    </div>
                    {hit.updated && <span className="text-[11px] opacity-45 shrink-0">{hit.updated}</span>}
                  </button>
                ))}
              </div>
            </div>
          )}

          {result && result.content_hits.length > 0 && (
            <div>
              <div className="mb-1.5 px-2 text-[11px] font-semibold uppercase tracking-wider opacity-55">
                正文 / 语义片段（{result.content_hits.length}）
              </div>
              <div className="space-y-1.5">
                {result.content_hits.map((hit, idx) => (
                  <button
                    key={`${hit.rel_path}-${hit.line_start}-${idx}`}
                    type="button"
                    onClick={() => {
                      onSelectPage(hit.rel_path)
                      onClose()
                    }}
                    className="block w-full rounded-xl border p-3 text-left transition-colors hover:border-blue-400/50"
                    style={{
                      backgroundColor: 'var(--wd-surface-soft)',
                      borderColor: 'var(--wd-border)',
                    }}
                  >
                    <div className="mb-1 flex items-center justify-between gap-2">
                      <span className="text-xs font-semibold" style={{ color: 'var(--wd-accent)' }}>
                        {hit.title}
                        {hit.heading ? ` · ${hit.heading}` : ''}
                      </span>
                      <span className="text-[10px] opacity-50 tabular-nums">
                        {hit.rel_path}:{hit.line_start}
                      </span>
                    </div>
                    <div className="line-clamp-3 whitespace-pre-wrap text-xs opacity-80 leading-relaxed">
                      {hit.snippet}
                    </div>
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
