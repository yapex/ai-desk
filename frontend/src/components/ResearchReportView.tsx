import { useEffect, useState } from 'react'
import { ArrowLeft, AlertTriangle, CheckCircle2, FileCheck2, Loader2, Sparkles, Upload } from 'lucide-react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import type { ArchiveRunReports, ReaderPrefs } from '../types'
import { GFM_MARKDOWN_COMPONENTS } from '../utils/markdownComponents'
import { resolveRiskGateDisplay } from '../utils/riskGateBadge'

interface ResearchReportViewProps {
  data: ArchiveRunReports | null
  loading: boolean
  error: string | null
  prefs: ReaderPrefs
  publishing?: boolean
  onBack: () => void
  onOpenAi: (seedQuote?: string, seedQuestion?: string) => void
  onPublish?: (runId: string) => void
}

export function ResearchReportView({
  data,
  loading,
  error,
  prefs,
  publishing = false,
  onBack,
  onOpenAi,
  onPublish,
}: ResearchReportViewProps) {
  const [activeKey, setActiveKey] = useState<string>('')
  const [selectionText, setSelectionText] = useState('')

  useEffect(() => {
    if (!data?.reports?.length) {
      setActiveKey('')
      return
    }
    const preferred =
      data.reports.find((r) => r.key === 'teardown') ||
      data.reports.find((r) => r.key === '3r') ||
      data.reports[0]
    setActiveKey(preferred.key + ':' + preferred.filename)
  }, [data?.run_id])

  const activeDoc =
    data?.reports.find((r) => `${r.key}:${r.filename}` === activeKey) || data?.reports[0] || null
  const riskDisp = resolveRiskGateDisplay(data?.risk_gate)

  useEffect(() => {
    const onSelectionChange = () => {
      const selObj = window.getSelection()
      const sel = selObj?.toString().trim() || ''
      if (!selObj || selObj.isCollapsed || sel.length < 6) {
        setSelectionText('')
      }
    }
    document.addEventListener('selectionchange', onSelectionChange)
    return () => document.removeEventListener('selectionchange', onSelectionChange)
  }, [])

  const handleMouseUp = () => {
    const sel = window.getSelection()?.toString().trim() || ''
    if (sel.length >= 6 && sel.length <= 500) {
      setSelectionText(sel)
    } else {
      setSelectionText('')
    }
  }

  return (
    <div className="relative flex h-full min-h-0 w-full min-w-0 flex-col overflow-x-hidden" style={{ backgroundColor: 'var(--wd-bg)' }}>
      {/* Clean full-width reader sub-bar — zero docked right QA sidebar */}
      <header
        className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b px-3 py-2 sm:px-5"
        style={{
          backgroundColor: 'var(--wd-surface)',
          borderColor: 'var(--wd-border)',
        }}
      >
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={onBack}
            className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-semibold hover:bg-black/5"
            style={{ borderColor: 'var(--wd-border)' }}
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            返回
          </button>
          <span className="truncate text-xs font-bold sm:text-sm">
            {data ? `${data.company_name} ${data.period || ''}`.trim() : '投研报告精读'}
          </span>
          {data?.reports?.length ? (
            <div className="flex flex-wrap items-center gap-1">
              {data.reports.map((rep) => {
                const keyId = `${rep.key}:${rep.filename}`
                const isAct = activeDoc && `${activeDoc.key}:${activeDoc.filename}` === keyId
                return (
                  <button
                    key={keyId}
                    type="button"
                    onClick={() => setActiveKey(keyId)}
                    className={`rounded-lg px-2.5 py-1 text-[11px] font-semibold transition-colors ${
                      isAct ? 'text-white' : 'opacity-65 hover:opacity-100'
                    }`}
                    style={isAct ? { backgroundColor: 'var(--wd-accent)' } : undefined}
                  >
                    {rep.label}
                  </button>
                )
              })}
            </div>
          ) : null}
        </div>

        <div className="flex items-center gap-2">
          {data?.data_quality?.badge && (
            <span
              title={data.data_quality.headline || data.data_quality.badge}
              className="rounded-full border px-2 py-0.5 text-[10px] font-semibold"
              style={{ borderColor: 'var(--wd-border)' }}
            >
              {data.data_quality.badge}
            </span>
          )}
          {riskDisp && (
            <span
              title={riskDisp.tooltip}
              className={`rounded-full border px-2 py-0.5 text-[10px] font-bold ${riskDisp.pillClass}`}
            >
              {riskDisp.badge}
            </span>
          )}
          {data?.l0_passed === true && (
            <span className="inline-flex items-center gap-1 rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-bold text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200">
              <CheckCircle2 className="h-3 w-3" />
              L0 全绿
            </span>
          )}
          {onPublish && data && (
            <button
              type="button"
              disabled={publishing}
              onClick={() => onPublish(data.run_id)}
              className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-[11px] font-semibold hover:bg-black/5 disabled:opacity-50"
              style={{ borderColor: 'var(--wd-border)' }}
            >
              {publishing ? <Loader2 className="h-3 w-3 animate-spin" /> : <Upload className="h-3 w-3" />}
              验收归档
            </button>
          )}
          <button
            type="button"
            onClick={() => onOpenAi('', '')}
            className="inline-flex items-center gap-1 rounded-full px-3 py-1 text-xs font-semibold text-white transition-opacity hover:opacity-90"
            style={{ backgroundColor: 'var(--wd-accent)' }}
          >
            <Sparkles className="h-3.5 w-3.5" />
            问 AI
          </button>
        </div>
      </header>

      {/* Full-width editorial report body */}
      <div className="flex-1 min-w-0 overflow-y-auto overflow-x-hidden px-4 py-6 pb-28 sm:px-6" onMouseUp={handleMouseUp}>
        <div className="mx-auto w-full min-w-0 max-w-3xl">
          {riskDisp?.needsAttention && (
            <div className={`mb-4 space-y-1 rounded-xl border px-3.5 py-2.5 text-xs ${riskDisp.bannerClass}`}>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 font-semibold">
                  <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
                  排雷灯号提醒
                </span>
                <span className={`rounded-full border px-2 py-0.5 text-[10px] font-bold ${riskDisp.pillClass}`}>
                  {riskDisp.badge}
                </span>
              </div>
              {data?.risk_gate?.headline && (
                <div className="leading-relaxed opacity-90">{data.risk_gate.headline}</div>
              )}
              {(data?.risk_gate?.red_flags || []).length > 0 && (
                <div className="text-[11px] font-medium">
                  命中红灯：{(data?.risk_gate?.red_flags || []).join('；')}
                </div>
              )}
              {data?.risk_gate?.top_doubt && (
                <div className="text-[11px] opacity-80">
                  最大未排除疑点：{data.risk_gate.top_doubt}
                </div>
              )}
            </div>
          )}
          {loading ? (
            <div className="flex items-center justify-center gap-2 py-20 text-xs opacity-65">
              <Loader2 className="h-4 w-4 animate-spin" />
              正在加载投研报告...
            </div>
          ) : error ? (
            <div className="rounded-xl border border-rose-300 bg-rose-50 px-4 py-3 text-xs text-rose-800">
              {error}
            </div>
          ) : !activeDoc ? (
            <div className="flex flex-col items-center gap-2 py-20 text-xs opacity-60">
              <FileCheck2 className="h-6 w-6 opacity-50" />
              <span>该研究包暂无可精读的 Markdown 报告</span>
            </div>
          ) : (
            <article
              className={`wiki-prose w-full min-w-0 ${prefs.font_family === 'serif' ? 'font-serif' : ''}`}
              style={{
                fontSize: `${prefs.font_size}px`,
                lineHeight: prefs.line_height,
              }}
            >
              <ReactMarkdown remarkPlugins={[remarkGfm]} components={GFM_MARKDOWN_COMPONENTS}>
                {activeDoc.content}
              </ReactMarkdown>
            </article>
          )}
        </div>
      </div>

      {/* Inline selection prompt pill */}
      {selectionText && (
        <button
          type="button"
          onMouseDown={(e) => e.preventDefault()}
          onClick={() => {
            onOpenAi(selectionText, '')
            setSelectionText('')
          }}
          className="fixed bottom-20 left-1/2 z-40 -translate-x-1/2 inline-flex items-center gap-1.5 rounded-full px-4 py-2 text-xs font-semibold text-white shadow-xl"
          style={{ backgroundColor: 'var(--wd-accent)' }}
        >
          <Sparkles className="h-3.5 w-3.5" />
          划词追问选中片段
        </button>
      )}
    </div>
  )
}
