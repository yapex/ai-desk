import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { BarChart3, ExternalLink, Maximize2, X } from 'lucide-react'
import type { QAVisual } from '../types'
import {
  VISUAL_DEFAULT_HEIGHT,
  buildVisualIframeUrl,
  buildVisualThemePayload,
  clampVisualFrameHeight,
  type WikiDeskTheme,
} from '../utils/qaVisuals'

interface QaVisualCardProps {
  visual: QAVisual
  isMobileSheet?: boolean
}

function readCurrentTheme(): WikiDeskTheme {
  if (typeof document === 'undefined') return 'warm'
  const raw = document.documentElement.getAttribute('data-theme')
  if (raw === 'dark' || raw === 'clean' || raw === 'warm') return raw
  return 'warm'
}

export function QaVisualCard({ visual, isMobileSheet = false }: QaVisualCardProps) {
  const [theme, setTheme] = useState<WikiDeskTheme>(() => readCurrentTheme())
  const [frameHeight, setFrameHeight] = useState<number>(() =>
    clampVisualFrameHeight(visual.height, VISUAL_DEFAULT_HEIGHT)
  )
  const [expanded, setExpanded] = useState(false)
  const iframeRef = useRef<HTMLIFrameElement>(null)
  const modalIframeRef = useRef<HTMLIFrameElement>(null)

  const initialSrc = useMemo(() => buildVisualIframeUrl(visual.url, readCurrentTheme()), [visual.url])
  const externalHref = useMemo(() => buildVisualIframeUrl(visual.url, theme), [visual.url, theme])

  const sendThemeToFrame = useCallback((win: Window | null | undefined, nextTheme: WikiDeskTheme) => {
    if (!win) return
    const payload = buildVisualThemePayload(nextTheme)
    win.postMessage(
      {
        jsonrpc: '2.0',
        method: 'ui/notifications/host-context-changed',
        params: {
          theme: payload.appearance,
          styles: { variables: payload.variables },
        },
      },
      '*'
    )
  }, [])

  // Observe wiki-desk data-theme changes without reloading the iframe.
  useEffect(() => {
    if (typeof document === 'undefined' || typeof MutationObserver === 'undefined') return
    const observer = new MutationObserver(() => {
      setTheme(readCurrentTheme())
    })
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['data-theme'],
    })
    return () => observer.disconnect()
  }, [])

  useEffect(() => {
    sendThemeToFrame(iframeRef.current?.contentWindow, theme)
    sendThemeToFrame(modalIframeRef.current?.contentWindow, theme)
  }, [theme, sendThemeToFrame])

  // Listen to auto-height and external link requests from the sandboxed visual bridge.
  useEffect(() => {
    const onMessage = (ev: MessageEvent) => {
      const fromInline = ev.source === iframeRef.current?.contentWindow
      const fromModal = ev.source === modalIframeRef.current?.contentWindow
      if (!fromInline && !fromModal) return
      const data = ev.data
      if (!data || data.jsonrpc !== '2.0') return
      if (data.method === 'ui/notifications/size-changed' && fromInline) {
        const nextH = clampVisualFrameHeight(data.params?.height, frameHeight)
        setFrameHeight(nextH)
      } else if (data.method === 'ui/open-link') {
        const rawUrl = typeof data.params?.url === 'string' ? data.params.url.trim() : ''
        if (/^https?:\/\//i.test(rawUrl)) {
          window.open(rawUrl, '_blank', 'noopener,noreferrer')
        }
      }
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [frameHeight])

  // Close fullscreen viewer on Escape without bubbling to outer modal.
  useEffect(() => {
    if (!expanded) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation()
        setExpanded(false)
      }
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [expanded])

  return (
    <>
      <div
        className="overflow-hidden rounded-xl border"
        style={{
          backgroundColor: 'var(--wd-surface)',
          borderColor: 'var(--wd-border)',
        }}
      >
        <div
          className="flex items-center justify-between gap-2 border-b px-3 py-2 text-[11px]"
          style={{
            backgroundColor: 'var(--wd-surface-soft)',
            borderColor: 'var(--wd-border)',
          }}
        >
          <div className="flex min-w-0 items-center gap-1.5 font-semibold" style={{ color: 'var(--wd-ink)' }}>
            <BarChart3 className="h-3.5 w-3.5 shrink-0" style={{ color: 'var(--wd-accent)' }} />
            <span className="truncate">{visual.title}</span>
          </div>
          <div className="flex shrink-0 items-center gap-1">
            <button
              type="button"
              onClick={() => setExpanded(true)}
              title="全屏放大交互查看"
              aria-label="全屏放大图表"
              className="inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[10px] hover:bg-black/5"
              style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
            >
              <Maximize2 className="h-3 w-3" />
              <span className="hidden sm:inline">全屏</span>
            </button>
            <a
              href={externalHref}
              target="_blank"
              rel="noopener noreferrer"
              title="在新标签页打开完整图表"
              aria-label="在新标签页打开图表"
              className="inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[10px] hover:bg-black/5"
              style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
            >
              <ExternalLink className="h-3 w-3" />
              <span className="hidden sm:inline">新标签</span>
            </a>
          </div>
        </div>

        {isMobileSheet ? (
          <div className="overflow-x-auto">
            <iframe
              ref={iframeRef}
              src={initialSrc}
              title={visual.title}
              sandbox="allow-scripts"
              onLoad={() => sendThemeToFrame(iframeRef.current?.contentWindow, theme)}
              className="block w-full min-w-[620px] border-0"
              style={{ height: `${frameHeight}px`, backgroundColor: 'var(--wd-bg)' }}
            />
          </div>
        ) : (
          <iframe
            ref={iframeRef}
            src={initialSrc}
            title={visual.title}
            sandbox="allow-scripts"
            onLoad={() => sendThemeToFrame(iframeRef.current?.contentWindow, theme)}
            className="block w-full border-0"
            style={{ height: `${frameHeight}px`, backgroundColor: 'var(--wd-bg)' }}
          />
        )}

        {isMobileSheet && (
          <div
            className="border-t px-3 py-1 text-center text-[10px] opacity-65"
            style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
          >
            可左右滑动查看完整图表 · 点右上角全屏
          </div>
        )}
      </div>

      {expanded && (
        <div
          data-wd-modal="true"
          className="fixed inset-0 z-[70] flex flex-col bg-black/75 p-2 sm:p-4 backdrop-blur-[2px]"
          onClick={() => setExpanded(false)}
        >
          <div
            className="flex h-full w-full flex-col overflow-hidden rounded-2xl border shadow-2xl"
            style={{
              backgroundColor: 'var(--wd-surface)',
              borderColor: 'var(--wd-border)',
              color: 'var(--wd-ink)',
            }}
            onClick={(e) => e.stopPropagation()}
          >
            <div
              className="flex shrink-0 items-center justify-between gap-2 border-b px-3.5 py-2.5"
              style={{
                backgroundColor: 'var(--wd-surface-soft)',
                borderColor: 'var(--wd-border)',
              }}
            >
              <div className="flex min-w-0 items-center gap-2 text-xs font-semibold">
                <BarChart3 className="h-4 w-4 shrink-0" style={{ color: 'var(--wd-accent)' }} />
                <span className="truncate">{visual.title}</span>
              </div>
              <div className="flex shrink-0 items-center gap-1.5">
                <a
                  href={externalHref}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-[11px] hover:bg-black/5"
                  style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                >
                  <ExternalLink className="h-3.5 w-3.5" />
                  新标签打开
                </a>
                <button
                  type="button"
                  onClick={() => setExpanded(false)}
                  aria-label="关闭全屏图表"
                  className="rounded-lg border p-1.5 hover:bg-black/5"
                  style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
            </div>
            <div className="min-h-0 flex-1 overflow-auto" style={{ backgroundColor: 'var(--wd-bg)' }}>
              <iframe
                ref={modalIframeRef}
                src={externalHref}
                title={`${visual.title}（全屏）`}
                sandbox="allow-scripts"
                onLoad={() => sendThemeToFrame(modalIframeRef.current?.contentWindow, theme)}
                className="block h-full w-full min-h-[520px] min-w-[680px] md:min-w-0 border-0"
                style={{ backgroundColor: 'var(--wd-bg)' }}
              />
            </div>
          </div>
        </div>
      )}
    </>
  )
}
