import {
  BookOpen,
  MessageSquarePlus,
  Play,
  RotateCcw,
  Settings2,
  Square,
  Trash2,
  X,
} from 'lucide-react'
import type {
  FilingAnnotation,
  FilingAnnotationCategory,
  FilingPageScanRecord,
  FilingScanSummary,
} from '../../types'
import { CAT_META, SOURCE_LABELS } from './constants'

interface FilingScanOverviewModalProps {
  materialName: string
  pageCount: number
  currentPage: number
  donePages: number
  errorPages: number
  coveragePct: number
  isScanning: boolean
  scanSummary: FilingScanSummary | null
  activeModelLabel: string
  inflightPages: number[]
  scanByPage: Record<number, FilingPageScanRecord>
  annotationsCount: number
  filteredCards: FilingAnnotation[]
  filterCategory: 'all' | FilingAnnotationCategory
  scopeFilter: 'all' | 'page'
  onClose: () => void
  onChangeFilterCategory: (cat: 'all' | FilingAnnotationCategory) => void
  onChangeScopeFilter: (scope: 'all' | 'page') => void
  onStartFullScan: (opts?: { force?: boolean; retryFailedOnly?: boolean }) => void
  onCancelScan: () => void
  onOpenFilingSettings: () => void
  onScrollToPage: (pg: number) => void
  onDeleteAnnotation: (annId: string) => void
  onJumpToWikiPage: (relPath: string) => void
  onAskFromAnnotation: (ann: FilingAnnotation) => void
}

export function FilingScanOverviewModal({
  materialName,
  pageCount,
  currentPage,
  donePages,
  errorPages,
  coveragePct,
  isScanning,
  scanSummary,
  activeModelLabel,
  inflightPages,
  scanByPage,
  annotationsCount,
  filteredCards,
  filterCategory,
  scopeFilter,
  onClose,
  onChangeFilterCategory,
  onChangeScopeFilter,
  onStartFullScan,
  onCancelScan,
  onOpenFilingSettings,
  onScrollToPage,
  onDeleteAnnotation,
  onJumpToWikiPage,
  onAskFromAnnotation,
}: FilingScanOverviewModalProps) {
  return (
    <div
      data-wd-modal="true"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-3 sm:p-5 backdrop-blur-xs"
      onClick={onClose}
    >
      <div
        className="flex max-h-[90vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl border shadow-2xl"
        style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
        onClick={(e) => e.stopPropagation()}
      >
        <div
          className="flex flex-wrap items-center justify-between gap-2 border-b px-4 py-3"
          style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
        >
          <div>
            <div className="text-sm font-bold">
              全篇划线覆盖验收 & 重点总览 · {materialName}
            </div>
            <div className="mt-0.5 text-[11px] opacity-65">
              已扫 {donePages}/{pageCount} 页 ({coveragePct}%) · 命中重点 {scanSummary?.ok_pages || 0} 页 · 空白跳过{' '}
              {scanSummary?.empty_pages || 0} 页 · 失败 {errorPages} 页 · 待扫{' '}
              {scanSummary?.pending_pages ?? Math.max(0, pageCount - donePages)} 页
              {activeModelLabel ? ` · 模型：${activeModelLabel}` : ''}
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            {isScanning ? (
              <button
                type="button"
                onClick={onCancelScan}
                className="flex items-center gap-1 rounded-lg bg-red-500 px-3 py-1 text-xs font-semibold text-white"
              >
                <Square className="h-3.5 w-3.5" />
                停止扫描
              </button>
            ) : (
              <>
                <button
                  type="button"
                  onClick={() => onStartFullScan({ force: false })}
                  className="flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-semibold text-white"
                  style={{ backgroundColor: 'var(--wd-accent)' }}
                >
                  <Play className="h-3.5 w-3.5" />
                  补全未扫页
                </button>
                <button
                  type="button"
                  onClick={() => onStartFullScan({ force: true })}
                  className="flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium hover:bg-black/5"
                  style={{ borderColor: 'var(--wd-border)' }}
                >
                  <RotateCcw className="h-3.5 w-3.5" />
                  重扫全篇
                </button>
                {errorPages > 0 && (
                  <button
                    type="button"
                    onClick={() => onStartFullScan({ retryFailedOnly: true })}
                    className="flex items-center gap-1 rounded-lg bg-red-500 px-2.5 py-1 text-xs font-semibold text-white"
                  >
                    重试失败 ({errorPages})
                  </button>
                )}
              </>
            )}
            <button
              type="button"
              onClick={() => {
                onClose()
                onOpenFilingSettings()
              }}
              className="rounded-lg border p-1.5 hover:bg-black/5"
              style={{ borderColor: 'var(--wd-border)' }}
              title="划线配置"
            >
              <Settings2 className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg p-1.5 opacity-60 hover:bg-black/5"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        <div className="flex-1 overflow-y-auto p-4 space-y-4" style={{ backgroundColor: 'var(--wd-bg)' }}>
          <div
            className="rounded-xl border p-3 space-y-2"
            style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
          >
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <span className="font-semibold">逐页扫描状态（点击页码直达）</span>
              <div className="flex flex-wrap items-center gap-3 text-[11px] opacity-75">
                <span className="flex items-center gap-1">
                  <span className="inline-block h-2.5 w-2.5 rounded-xs bg-emerald-500/70" />
                  有重点 ({scanSummary?.ok_pages || 0})
                </span>
                <span className="flex items-center gap-1">
                  <span className="inline-block h-2.5 w-2.5 rounded-xs bg-slate-300 dark:bg-slate-600" />
                  已扫无重点 ({scanSummary?.empty_pages || 0})
                </span>
                <span className="flex items-center gap-1">
                  <span className="inline-block h-2.5 w-2.5 rounded-xs bg-amber-400" />
                  进行中 ({inflightPages.length})
                </span>
                <span className="flex items-center gap-1">
                  <span className="inline-block h-2.5 w-2.5 rounded-xs bg-red-500" />
                  失败 ({errorPages})
                </span>
              </div>
            </div>

            <div className="flex flex-wrap gap-1">
              {Array.from({ length: pageCount }, (_, i) => i + 1).map((pg) => {
                const rec = scanByPage[pg]
                const isRun = inflightPages.includes(pg)
                let bg = 'rgba(128,128,128,0.1)'
                let text = 'var(--wd-muted)'
                let title = `第 ${pg} 页 · 未扫描`
                if (isRun) {
                  bg = 'rgba(245, 158, 11, 0.35)'
                  text = '#b45309'
                  title = `第 ${pg} 页 · 正在划线...`
                } else if (rec?.status === 'ok') {
                  bg = 'rgba(16, 185, 129, 0.28)'
                  text = '#047857'
                  title = `第 ${pg} 页 · 命中 ${rec.annotation_count} 处重点`
                } else if (rec?.status === 'empty') {
                  bg = 'rgba(148, 163, 184, 0.28)'
                  text = 'var(--wd-muted)'
                  title = `第 ${pg} 页 · 已扫无重点 / 封面目录`
                } else if (rec?.status === 'error') {
                  bg = 'rgba(244, 63, 94, 0.3)'
                  text = '#be123c'
                  title = `第 ${pg} 页 · 失败：${rec.error_msg || '未知错误'}`
                }
                const isCur = pg === currentPage
                return (
                  <button
                    key={pg}
                    type="button"
                    title={title}
                    onClick={() => {
                      onClose()
                      onScrollToPage(pg)
                    }}
                    className="h-6 min-w-[26px] rounded px-1 font-mono text-[10px] font-semibold transition-transform hover:scale-105"
                    style={{
                      backgroundColor: bg,
                      color: text,
                      outline: isCur ? '2px solid var(--wd-accent)' : undefined,
                    }}
                  >
                    {pg}
                  </button>
                )
              })}
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap gap-1">
              {(['all', 'corroborate', 'falsify', 'drift', 'risk'] as const).map((cat) => (
                <button
                  key={cat}
                  type="button"
                  onClick={() => onChangeFilterCategory(cat)}
                  className="rounded-lg border px-2.5 py-1 text-xs font-medium"
                  style={
                    filterCategory === cat
                      ? {
                          backgroundColor: 'var(--wd-accent-soft)',
                          borderColor: 'var(--wd-accent)',
                          color: 'var(--wd-accent)',
                        }
                      : {
                          backgroundColor: 'var(--wd-surface)',
                          borderColor: 'var(--wd-border)',
                        }
                  }
                >
                  {cat === 'all' ? '全部' : CAT_META[cat].label}
                </button>
              ))}
            </div>
            <div className="flex items-center gap-2 text-xs">
              <button
                type="button"
                onClick={() => onChangeScopeFilter('all')}
                className={`rounded px-2 py-0.5 ${scopeFilter === 'all' ? 'font-bold underline' : 'opacity-60'}`}
              >
                全文档 ({annotationsCount})
              </button>
              <button
                type="button"
                onClick={() => onChangeScopeFilter('page')}
                className={`rounded px-2 py-0.5 ${scopeFilter === 'page' ? 'font-bold underline' : 'opacity-60'}`}
              >
                仅当前第 {currentPage} 页
              </button>
            </div>
          </div>

          {filteredCards.length === 0 ? (
            <div
              className="rounded-xl border border-dashed py-10 text-center text-xs opacity-60"
              style={{ borderColor: 'var(--wd-border)' }}
            >
              当前筛选条件下暂无 AI 划线卡片。可点击上方「补全未扫页」对全文档进行一次性完整验收划线。
            </div>
          ) : (
            <div className="grid gap-2.5 sm:grid-cols-2">
              {filteredCards.map((ann) => {
                const metaStyle = CAT_META[ann.category] || CAT_META.corroborate
                return (
                  <div
                    key={ann.id}
                    className="flex flex-col justify-between rounded-xl border p-3 space-y-2"
                    style={{
                      backgroundColor: 'var(--wd-surface)',
                      borderColor: 'var(--wd-border)',
                    }}
                  >
                    <div className="space-y-2">
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5">
                          <span
                            className="rounded-full px-2 py-0.5 text-[10px] font-bold"
                            style={{
                              backgroundColor: metaStyle.badgeBg,
                              color: metaStyle.badgeText,
                            }}
                          >
                            {metaStyle.label}
                          </span>
                          <button
                            type="button"
                            onClick={() => {
                              onClose()
                              onScrollToPage(ann.page_number)
                            }}
                            className="font-mono text-[11px] font-semibold hover:underline"
                            style={{ color: 'var(--wd-accent)' }}
                          >
                            跳至 p.{ann.page_number} ↗
                          </button>
                          <span className="text-[10px] opacity-45">
                            {SOURCE_LABELS[ann.source_mode] || ann.source_mode}
                          </span>
                        </div>
                        <button
                          type="button"
                          onClick={() => onDeleteAnnotation(ann.id)}
                          className="rounded p-1 opacity-45 hover:bg-red-500/10 hover:text-red-600 hover:opacity-100"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>

                      <div
                        className="rounded-lg border-l-2 px-2.5 py-1.5 text-[11px] italic opacity-85 line-clamp-3"
                        style={{
                          backgroundColor: 'var(--wd-surface-soft)',
                          borderColor: metaStyle.border,
                        }}
                      >
                        “{ann.quote}”
                      </div>

                      <div className="text-xs leading-relaxed">{ann.reason}</div>
                    </div>

                    <div className="space-y-2 pt-1">
                      {ann.echoes_wiki_paths.length > 0 && (
                        <div className="flex flex-wrap gap-1">
                          {ann.echoes_wiki_paths.map((wp) => (
                            <button
                              key={wp}
                              type="button"
                              onClick={() => {
                                onClose()
                                onJumpToWikiPage(wp)
                              }}
                              className="flex items-center gap-1 rounded-md border px-2 py-0.5 text-[10px] font-semibold hover:underline"
                              style={{
                                backgroundColor: 'var(--wd-surface-soft)',
                                borderColor: 'var(--wd-border)',
                                color: 'var(--wd-accent)',
                              }}
                            >
                              <BookOpen className="h-2.5 w-2.5" />
                              [[{wp.replace(/\.md$/, '').split('/').pop()}]]
                            </button>
                          ))}
                        </div>
                      )}
                      <div
                        className="flex justify-end border-t pt-1.5"
                        style={{ borderColor: 'var(--wd-border)' }}
                      >
                        <button
                          type="button"
                          onClick={() => {
                            onClose()
                            onAskFromAnnotation(ann)
                          }}
                          className="flex items-center gap-1 text-[11px] font-semibold hover:underline"
                          style={{ color: 'var(--wd-accent)' }}
                        >
                          <MessageSquarePlus className="h-3 w-3" />
                          沉浸追问并沉淀 Wiki
                        </button>
                      </div>
                    </div>
                  </div>
                )
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
