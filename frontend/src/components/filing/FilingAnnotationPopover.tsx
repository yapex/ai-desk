import { BookOpen, MessageSquarePlus, Trash2, X } from 'lucide-react'
import type { FilingAnnotation } from '../../types'
import { CAT_META, SOURCE_LABELS } from './constants'

interface FilingAnnotationPopoverProps {
  ann: FilingAnnotation
  x: number
  y: number
  onClose: () => void
  onDelete: (annId: string) => void
  onJumpToWikiPage: (relPath: string) => void
  onAskFromAnnotation: (ann: FilingAnnotation) => void
}

export function FilingAnnotationPopover({
  ann,
  x,
  y,
  onClose,
  onDelete,
  onJumpToWikiPage,
  onAskFromAnnotation,
}: FilingAnnotationPopoverProps) {
  const metaStyle = CAT_META[ann.category] || CAT_META.corroborate
  return (
    <div
      onClick={(e) => e.stopPropagation()}
      className="fixed z-40 w-[min(360px,calc(100vw-24px))] rounded-2xl border p-3.5 shadow-2xl space-y-2.5"
      style={{
        ...(typeof window !== 'undefined' && window.innerWidth < 640
          ? { left: 12, bottom: 72 }
          : { left: x, top: y }),
        backgroundColor: 'var(--wd-surface)',
        borderColor: 'var(--wd-border)',
      }}
    >
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5">
          <span
            className="rounded-full px-2 py-0.5 text-[10px] font-bold"
            style={{ backgroundColor: metaStyle.badgeBg, color: metaStyle.badgeText }}
          >
            {metaStyle.label}
          </span>
          <span className="font-mono text-[11px] font-semibold opacity-70">
            p.{ann.page_number}
          </span>
          <span className="text-[10px] opacity-50">
            {SOURCE_LABELS[ann.source_mode] || ann.source_mode}
          </span>
        </div>
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={() => onDelete(ann.id)}
            title="删除这条 AI 划线"
            className="rounded p-1 opacity-55 hover:bg-red-500/10 hover:text-red-600 hover:opacity-100"
          >
            <Trash2 className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            onClick={onClose}
            className="rounded p-1 opacity-60 hover:bg-black/5"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      <div
        className="rounded-lg border-l-2 px-2.5 py-1.5 text-[11px] italic opacity-90 max-h-24 overflow-y-auto"
        style={{
          backgroundColor: 'var(--wd-surface-soft)',
          borderColor: metaStyle.border,
        }}
      >
        “{ann.quote}”
      </div>

      <div className="text-xs leading-relaxed">{ann.reason}</div>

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
              回跳 [[{wp.replace(/\.md$/, '').split('/').pop()}]]
            </button>
          ))}
        </div>
      )}

      <div
        className="flex items-center justify-end gap-2 border-t pt-2"
        style={{ borderColor: 'var(--wd-border)' }}
      >
        <button
          type="button"
          onClick={() => {
            onClose()
            onAskFromAnnotation(ann)
          }}
          className="flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-semibold text-white"
          style={{ backgroundColor: 'var(--wd-accent)' }}
        >
          <MessageSquarePlus className="h-3.5 w-3.5" />
          继续沉浸追问
        </button>
      </div>
    </div>
  )
}
