import { isValidElement, useEffect, useMemo, useState, type ReactNode } from 'react'
import ReactMarkdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { BarChart3, X } from 'lucide-react'
import type { QAVisual } from '../types'
import { slugifyHeading } from '../utils/markdown'
import { isSafeVisualUrl } from '../utils/qaVisuals'
import { QaVisualCard } from './QaVisualCard'

interface MarkdownArticleProps {
  markdown: string
  className?: string
  onNavigateWikilink?: (relPath: string, anchor?: string) => void
  onResolveWikilink?: (rawTarget: string) => void
  onMissingWikilink?: (rawTarget: string) => void
  onOpenFilingLink?: (relPath: string) => void
  onOpenCrossWikiLink?: (wikiId: string, relPath: string, anchor?: string) => void
}

function parseWikiVisualHref(href: string, rawLabel: string): QAVisual | null {
  if (!href.startsWith('#wiki-visual/')) return null
  let decoded = ''
  try {
    decoded = decodeURIComponent(href.slice('#wiki-visual/'.length))
  } catch {
    return null
  }
  if (!isSafeVisualUrl(decoded)) return null
  const cleanTitle = rawLabel.replace(/^📊\s*/, '').replace(/^交互图表[：:]\s*/, '').trim() || '交互图表'
  return {
    id: `wiki_vis_${decoded}`,
    kind: 'html',
    title: cleanTitle,
    url: decoded,
  }
}

function extractText(node: ReactNode): string {
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (Array.isArray(node)) return node.map(extractText).join('')
  if (isValidElement<{ children?: ReactNode }>(node)) {
    return extractText(node.props.children)
  }
  return ''
}

const CALLOUT_STYLES: Record<string, { label: string; border: string; bg: string }> = {
  note: { label: '笔记 · NOTE', border: '#2563EB', bg: 'rgba(37, 99, 235, 0.07)' },
  info: { label: '信息 · INFO', border: '#0284C7', bg: 'rgba(2, 132, 199, 0.07)' },
  tip: { label: '技巧 · TIP', border: '#059669', bg: 'rgba(5, 150, 105, 0.08)' },
  important: { label: '重要 · IMPORTANT', border: '#7C3AED', bg: 'rgba(124, 58, 237, 0.08)' },
  warning: { label: '警告 · WARNING', border: '#D97706', bg: 'rgba(217, 119, 6, 0.09)' },
  caution: { label: '高风险 · CAUTION', border: '#DC2626', bg: 'rgba(220, 38, 38, 0.08)' },
}

export function MarkdownArticle({
  markdown,
  className = '',
  onNavigateWikilink,
  onResolveWikilink,
  onMissingWikilink,
  onOpenFilingLink,
  onOpenCrossWikiLink,
}: MarkdownArticleProps) {
  const [lightboxSrc, setLightboxSrc] = useState<{ src: string; alt: string } | null>(null)
  const [visualModal, setVisualModal] = useState<QAVisual | null>(null)
  const [isMobileViewport, setIsMobileViewport] = useState<boolean>(() =>
    typeof window !== 'undefined' ? window.innerWidth < 768 : false
  )

  useEffect(() => {
    if (typeof window === 'undefined') return
    const onResize = () => setIsMobileViewport(window.innerWidth < 768)
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])

  const headingCounts = new Map<string, number>()
  const nextHeadingId = (children: ReactNode): string => {
    const base = slugifyHeading(extractText(children))
    const cnt = (headingCounts.get(base) ?? 0) + 1
    headingCounts.set(base, cnt)
    return cnt === 1 ? base : `${base}-${cnt}`
  }

  const remarkPlugins = useMemo(() => [remarkGfm], [])

  const components: Components = {
    h1: ({ children }) => <h1 id={nextHeadingId(children)}>{children}</h1>,
    h2: ({ children }) => <h2 id={nextHeadingId(children)}>{children}</h2>,
    h3: ({ children }) => <h3 id={nextHeadingId(children)}>{children}</h3>,
    h4: ({ children }) => <h4 id={nextHeadingId(children)}>{children}</h4>,
    p: ({ node, children }) => {
      const hastChildren = (node?.children || []).filter(
        (c) => !(c.type === 'text' && !c.value.trim())
      )
      if (hastChildren.length === 1 && hastChildren[0].type === 'element' && hastChildren[0].tagName === 'a') {
        const href = String(hastChildren[0].properties?.href || '')
        const vis = parseWikiVisualHref(href, extractText(children))
        if (vis) {
          return (
            <div className="my-4">
              <QaVisualCard visual={vis} isMobileSheet={isMobileViewport} />
            </div>
          )
        }
      }
      return <p>{children}</p>
    },
    table: ({ children }) => (
      <div className="wiki-table-scroll">
        <table>{children}</table>
      </div>
    ),
    img: ({ src, alt }) => (
      <img
        src={src || ''}
        alt={alt || ''}
        loading="lazy"
        referrerPolicy="no-referrer"
        onClick={() => {
          if (src) setLightboxSrc({ src, alt: alt || '' })
        }}
      />
    ),
    blockquote: ({ children }) => {
      const txt = extractText(children).trim()
      const cm = txt.match(/^\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION|INFO)\]/i)
      if (cm) {
        const kind = cm[1].toLowerCase()
        const style = CALLOUT_STYLES[kind] || CALLOUT_STYLES.note
        return (
          <blockquote
            style={{
              borderLeftColor: style.border,
              backgroundColor: style.bg,
            }}
          >
            <div
              className="mb-1 text-[11px] font-bold tracking-wider uppercase"
              style={{ color: style.border }}
            >
              {style.label}
            </div>
            {children}
          </blockquote>
        )
      }
      return <blockquote>{children}</blockquote>
    },
    a: ({ href = '', children }) => {
      if (href.startsWith('#wikilink/')) {
        const rest = href.slice('#wikilink/'.length)
        const hashIdx = rest.indexOf('#')
        const rawPath = hashIdx >= 0 ? rest.slice(0, hashIdx) : rest
        const rawAnchor = hashIdx >= 0 ? rest.slice(hashIdx + 1) : ''
        const decodedPath = decodeURIComponent(rawPath)
        const decodedAnchor = rawAnchor ? decodeURIComponent(rawAnchor) : undefined
        return (
          <a
            href={href}
            className="wikilink-valid"
            onClick={(e) => {
              e.preventDefault()
              onNavigateWikilink?.(decodedPath, decodedAnchor)
            }}
          >
            {children}
          </a>
        )
      }
      if (href.startsWith('#wikilink-missing/')) {
        const rawTarget = decodeURIComponent(href.slice('#wikilink-missing/'.length).split('#')[0])
        return (
          <a
            href={href}
            className="wikilink-missing"
            title={`未建页或待匹配：${rawTarget}（点击尝试全库检索）`}
            onClick={(e) => {
              e.preventDefault()
              onMissingWikilink?.(rawTarget)
            }}
          >
            {children}
          </a>
        )
      }
      if (href.startsWith('#wiki-visual/')) {
        const vis = parseWikiVisualHref(href, extractText(children))
        if (vis) {
          return (
            <button
              type="button"
              onClick={() => setVisualModal(vis)}
              className="inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-xs font-medium hover:bg-black/5"
              style={{
                borderColor: 'var(--wd-accent)',
                backgroundColor: 'var(--wd-accent-soft)',
                color: 'var(--wd-accent)',
              }}
            >
              <BarChart3 className="h-3.5 w-3.5 shrink-0" />
              <span>{vis.title}</span>
            </button>
          )
        }
      }
      if (href.startsWith('#cross-wiki/')) {
        const rest = href.slice('#cross-wiki/'.length)
        const slashIdx = rest.indexOf('/')
        if (slashIdx > 0) {
          const refWid = decodeURIComponent(rest.slice(0, slashIdx))
          const tail = rest.slice(slashIdx + 1)
          const hashIdx = tail.indexOf('#')
          const rawPath = hashIdx >= 0 ? tail.slice(0, hashIdx) : tail
          const rawAnchor = hashIdx >= 0 ? tail.slice(hashIdx + 1) : ''
          const decodedPath = decodeURIComponent(rawPath)
          const decodedAnchor = rawAnchor ? decodeURIComponent(rawAnchor) : undefined
          return (
            <a
              href={href}
              className="wikilink-valid"
              title={`跨库跳转：${refWid} / ${decodedPath}`}
              onClick={(e) => {
                e.preventDefault()
                onOpenCrossWikiLink?.(refWid, decodedPath, decodedAnchor)
              }}
            >
              {children}
            </a>
          )
        }
      }
      if (href.startsWith('#filing-open/')) {
        const filingRel = decodeURIComponent(href.slice('#filing-open/'.length))
        return (
          <a
            href={href}
            className="filing-link-valid"
            title={`点击在财报精读台打开一手原文：${filingRel}（可随时一键返回问答）`}
            onClick={(e) => {
              e.preventDefault()
              onOpenFilingLink?.(filingRel)
            }}
          >
            {children}
          </a>
        )
      }
      if (href.startsWith('#wikilink-resolve/')) {
        const rawTarget = decodeURIComponent(href.slice('#wikilink-resolve/'.length))
        return (
          <a
            href={href}
            className="wikilink-valid"
            title={`点击查看库内原文：${rawTarget}（可随时一键返回问答）`}
            onClick={(e) => {
              e.preventDefault()
              onResolveWikilink?.(rawTarget)
            }}
          >
            {children}
          </a>
        )
      }
      if (href.startsWith('#')) {
        const targetId = decodeURIComponent(href.slice(1))
        return (
          <a
            href={href}
            onClick={(e) => {
              e.preventDefault()
              const el = document.getElementById(targetId)
              el?.scrollIntoView({ behavior: 'smooth', block: 'start' })
            }}
          >
            {children}
          </a>
        )
      }
      return (
        <a href={href} target="_blank" rel="noopener noreferrer">
          {children}
        </a>
      )
    },
  }

  return (
    <>
      <div className={`wiki-prose ${className}`}>
        <ReactMarkdown
          remarkPlugins={remarkPlugins}
          components={components}
          urlTransform={(url) =>
            url.trim().toLowerCase().startsWith('javascript:') ? '' : url
          }
        >
          {markdown}
        </ReactMarkdown>
      </div>

      {visualModal && (
        <div
          data-wd-modal="true"
          className="fixed inset-0 z-[70] flex items-center justify-center bg-black/75 p-3 backdrop-blur-[2px]"
          onClick={() => setVisualModal(null)}
        >
          <div
            className="w-full max-w-5xl max-h-[92vh] overflow-y-auto rounded-2xl border p-3 shadow-2xl"
            style={{
              backgroundColor: 'var(--wd-surface)',
              borderColor: 'var(--wd-border)',
            }}
            onClick={(e) => e.stopPropagation()}
          >
            <div className="mb-2 flex justify-end">
              <button
                type="button"
                onClick={() => setVisualModal(null)}
                aria-label="关闭图表弹窗"
                className="rounded-lg border p-1.5 hover:bg-black/5"
                style={{ borderColor: 'var(--wd-border)' }}
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <QaVisualCard visual={visualModal} isMobileSheet={isMobileViewport} />
          </div>
        </div>
      )}

      {lightboxSrc && (
        <div
          data-wd-modal="true"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 backdrop-blur-xs"
          onClick={() => setLightboxSrc(null)}
        >
          <button
            type="button"
            className="absolute top-4 right-4 rounded-full bg-white/15 p-2 text-white hover:bg-white/25"
            onClick={() => setLightboxSrc(null)}
            aria-label="关闭大图"
          >
            <X className="h-5 w-5" />
          </button>
          <img
            src={lightboxSrc.src}
            alt={lightboxSrc.alt}
            referrerPolicy="no-referrer"
            className="max-h-[90vh] max-w-[94vw] rounded-lg object-contain shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          />
        </div>
      )}
    </>
  )
}
