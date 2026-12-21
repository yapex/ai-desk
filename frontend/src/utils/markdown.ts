/** Shared Markdown slugification and client-side AI wikilink linker. */

export function slugifyHeading(text: string): string {
  const stripped = text
    .replace(/!\[\[[^\]]+\]\]/g, '')
    .replace(/\[\[([^|\]]+)(?:\\?\|([^\]]+))?\]\]/g, (_m, a, b) => b || a)
    .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
    .replace(/[`*_~]/g, '')
    .trim()
    .toLowerCase()
  const slug = stripped.replace(/[^\w\u4e00-\u9fff-]+/g, '-').replace(/^-+|-+$/g, '')
  return slug || 'section'
}

/**
 * Strip YAML frontmatter for clean Inbox Markdown rendering and turn raw [[target|alias]]
 * written by AI replies into clickable #wikilink-resolve/ links.
 */
export function stripFrontmatter(md: string): string {
  const clean = (md || '').replace(/^\uFEFF/, '').replace(/\r\n/g, '\n')
  const m = clean.match(/^---\s*\n[\s\S]*?\n---\s*(?:\n|$)/)
  return m ? clean.slice(m[0].length) : clean
}

export function linkifyAiWikilinks(md: string): string {
  const lines = (md || '').split('\n')
  let inFence = false
  let fenceChar = ''
  return lines
    .map((line) => {
      const fm = line.match(/^\s*(`{3,}|~{3,})/)
      if (fm) {
        const ch = fm[1][0]
        if (!inFence) {
          inFence = true
          fenceChar = ch
        } else if (ch === fenceChar) {
          inFence = false
          fenceChar = ''
        }
        return line
      }
      if (inFence) return line
      const withWikilinks = line.replace(
        /`\[\[([^\[\]\n]+?)\]\]`|(?<!!)\[\[([^\[\]\n]+?)\]\]/g,
        (_m, wrappedInner: string | undefined, plainInner: string | undefined) => {
          const inner = wrappedInner ?? plainInner ?? ''
          const parts = inner.split(/\\\||\|/)
          const target = (parts[0] || '').trim()
          const alias = (parts[1] || '').trim()
          if (/^filing:/i.test(target)) {
            const filingPath = target.slice('filing:'.length).trim()
            const base = filingPath.split('#')[0].trim()
            const display = alias || (base.split('/').pop() || filingPath).replace(/\.(md|txt|pdf)$/i, '') || filingPath
            return `[📄 ${display}](#filing-open/${encodeURIComponent(filingPath)})`
          }
          const base = target.split('#')[0].trim()
          const display = alias || (base.split('/').pop() || target).replace(/\.md$/i, '') || target
          return `[${display}](#wikilink-resolve/${encodeURIComponent(target)})`
        }
      )
      return withWikilinks.replace(
        /`((?:[A-Za-z0-9_\u4e00-\u9fff.\-·（）()]+\/)*[A-Za-z0-9_\u4e00-\u9fff.\-·（）()]+\.md(?:#[^`\s]+)?)`/g,
        (_m, rawPath: string) => {
          const base = rawPath.split('#')[0].trim()
          const display = (base.split('/').pop() || rawPath).replace(/\.md$/i, '') || rawPath
          return `[${display}](#wikilink-resolve/${encodeURIComponent(rawPath)})`
        }
      )
    })
    .join('\n')
}
