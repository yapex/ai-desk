import { isValidElement, useMemo, useState, type ReactNode } from 'react'
import ReactMarkdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { X } from 'lucide-react'
import { slugifyHeading } from '../utils/markdown'

interface MarkdownArticleProps {
  markdown: string
  className?: string
  onNavigateWikilink?: (relPath: string, anchor?: string) => void
  onResolveWikilink?: (rawTarget: string) => void
  onMissingWikilink?: (rawTarget: string) => void
  onOpenFilingLink?: (relPath: string) => void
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
}: MarkdownArticleProps) {
  const [lightboxSrc, setLightboxSrc] = useState<{ src: string; alt: string } | null>(null)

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
            className="max-h-[90vh] max-w-[94vw] rounded-lg object-contain shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          />
        </div>
      )}
    </>
  )
}
