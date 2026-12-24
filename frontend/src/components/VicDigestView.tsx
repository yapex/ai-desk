import { ArrowLeft, ExternalLink, Loader2, Rocket, Sparkles } from 'lucide-react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { GFM_MARKDOWN_COMPONENTS } from '../utils/markdownComponents'
import type { ReaderPrefs, VicDigestDetail, VicOpportunityItem } from '../types'

interface VicDigestViewProps {
  detail: VicDigestDetail | null
  loading: boolean
  error: string | null
  prefs: ReaderPrefs
  onBack: () => void
  onConvertToResearch: (item: VicOpportunityItem) => void
  onOpenAi: (seedQuestion?: string) => void
}

export function VicDigestView({
  detail,
  loading,
  error,
  prefs,
  onBack,
  onConvertToResearch,
  onOpenAi,
}: VicDigestViewProps) {
  return (
    <div className="flex h-full min-h-0 flex-col" style={{ backgroundColor: 'var(--wd-bg)' }}>
      {/* Clean top bar (no sidebar clutter) */}
      <header
        className="flex shrink-0 items-center justify-between gap-2 border-b px-4 py-2.5"
        style={{
          backgroundColor: 'var(--wd-surface)',
          borderColor: 'var(--wd-border)',
        }}
      >
        <div className="flex min-w-0 items-center gap-2.5">
          <button
            type="button"
            onClick={onBack}
            className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-semibold hover:bg-black/5"
            style={{ borderColor: 'var(--wd-border)' }}
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            返回案头
          </button>
          <div className="truncate text-sm font-bold">
            VIC 挖宝快筛 {detail?.run_date ? `· ${detail.run_date}` : ''}
          </div>
        </div>
        <button
          type="button"
          onClick={() => onOpenAi('对照巴菲特 Wiki 的护城河标准，评估本期 VIC 快筛里最值得深挖的公司。')}
          className="inline-flex items-center gap-1 rounded-full px-3 py-1 text-xs font-semibold text-white"
          style={{ backgroundColor: 'var(--wd-accent)' }}
        >
          <Sparkles className="h-3.5 w-3.5" />
          问 AI
        </button>
      </header>

      <div className="flex-1 overflow-y-auto px-4 py-6 pb-24">
        <div className="mx-auto max-w-3xl space-y-5">
          {loading ? (
            <div className="flex items-center justify-center gap-2 py-16 text-xs opacity-65">
              <Loader2 className="h-4 w-4 animate-spin" />
              正在加载 VIC 快筛日报...
            </div>
          ) : error ? (
            <div className="rounded-xl border border-rose-300 bg-rose-50 px-4 py-3 text-xs text-rose-800">
              {error}
            </div>
          ) : !detail ? (
            <div className="py-16 text-center text-xs opacity-60">暂无 VIC 快筛记录</div>
          ) : (
            <>
              {/* Curated Yes Cards */}
              {detail.yes_items.length > 0 && (
                <section className="space-y-3">
                  <div className="text-xs font-bold opacity-70">
                    精选可挖标的（芒格门 Yes · 三市场可直接转投研）
                  </div>
                  {detail.yes_items.map((item) => (
                    <div
                      key={`${item.id}-${item.ticker}`}
                      className="rounded-2xl border p-4 shadow-sm space-y-2.5"
                      style={{
                        backgroundColor: 'var(--wd-surface)',
                        borderColor: 'var(--wd-border)',
                      }}
                    >
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div>
                          <div className="flex items-center gap-2">
                            <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-bold text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200">
                              芒格门 Yes
                            </span>
                            <h3 className="text-sm font-bold">
                              ${item.ticker} {item.company_cn || item.name}
                            </h3>
                          </div>
                          <div className="mt-1 text-xs opacity-65">
                            {item.exchange || item.market} · 作者 {item.author || '未知'} · {item.idea_date}
                          </div>
                        </div>
                        <div className="flex items-center gap-2">
                          {item.link && (
                            <a
                              href={item.link}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-xs font-medium hover:bg-black/5"
                              style={{ borderColor: 'var(--wd-border)' }}
                            >
                              <ExternalLink className="h-3.5 w-3.5" />
                              原文
                            </a>
                          )}
                          <button
                            type="button"
                            onClick={() => onConvertToResearch(item)}
                            className="inline-flex items-center gap-1 rounded-lg px-3 py-1.5 text-xs font-semibold text-white"
                            style={{ backgroundColor: 'var(--wd-accent)' }}
                          >
                            <Rocket className="h-3.5 w-3.5" />
                            转入投研流程
                          </button>
                        </div>
                      </div>

                      {item.one_liner && (
                        <p className="text-xs leading-relaxed">
                          <strong>生意一句话：</strong>
                          {item.one_liner}
                        </p>
                      )}
                      {item.reason && (
                        <p className="text-xs leading-relaxed opacity-85">
                          <strong>判卷理由：</strong>
                          {item.reason}
                        </p>
                      )}
                      {item.top_l1_to_verify && (
                        <div
                          className="rounded-xl border px-3 py-2 text-[11px] leading-relaxed"
                          style={{
                            backgroundColor: 'var(--wd-surface-soft)',
                            borderColor: 'var(--wd-border)',
                          }}
                        >
                          <strong>待核 L1 关键证据：</strong>
                          {item.top_l1_to_verify}
                        </div>
                      )}
                    </div>
                  ))}
                </section>
              )}

              {/* Non-3-market Yes */}
              {detail.non_3market_yes.length > 0 && (
                <section className="space-y-2">
                  <div className="text-xs font-bold opacity-70">非三市场备选（供启发阅读）</div>
                  <div className="grid gap-2.5 sm:grid-cols-2">
                    {detail.non_3market_yes.map((item) => (
                      <div
                        key={`${item.id}-${item.ticker}`}
                        className="rounded-xl border p-3.5 text-xs space-y-1.5"
                        style={{
                          backgroundColor: 'var(--wd-surface-soft)',
                          borderColor: 'var(--wd-border)',
                        }}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <strong>
                            ${item.ticker} {item.company_cn || item.name}
                          </strong>
                          <span className="rounded-full border px-2 py-0.5 text-[10px] opacity-70" style={{ borderColor: 'var(--wd-border)' }}>
                            {item.exchange || item.market}
                          </span>
                        </div>
                        <p className="opacity-80 line-clamp-3">{item.one_liner || item.reason}</p>
                        {item.ineligible_reason && (
                          <div className="text-[11px] opacity-55">{item.ineligible_reason}</div>
                        )}
                      </div>
                    ))}
                  </div>
                </section>
              )}

              {/* Full Digest Markdown */}
              {detail.digest_markdown && (
                <section
                  className="rounded-2xl border p-5"
                  style={{
                    backgroundColor: 'var(--wd-surface)',
                    borderColor: 'var(--wd-border)',
                  }}
                >
                  <div
                    className={`wiki-prose min-w-0 ${prefs.font_family === 'serif' ? 'font-serif' : ''}`}
                    style={{
                      fontSize: `${Math.min(prefs.font_size, 16)}px`,
                      lineHeight: prefs.line_height,
                    }}
                  >
                    <ReactMarkdown remarkPlugins={[remarkGfm]} components={GFM_MARKDOWN_COMPONENTS}>
                      {detail.digest_markdown}
                    </ReactMarkdown>
                  </div>
                </section>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  )
}
