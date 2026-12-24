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

/**
 * Strip a leading `# H1` line when it duplicates the document title header already shown above.
 */
export function stripLeadingDuplicateH1(md: string, title: string): string {
  const normalizedTitle = (title || '').replace(/[\s\u3000]+/g, ' ').trim().toLowerCase()
  if (!normalizedTitle) return md || ''
  const clean = (md || '').replace(/^\uFEFF/, '').replace(/\r\n/g, '\n')
  const lines = clean.split('\n')
  let firstIdx = 0
  while (firstIdx < lines.length && !lines[firstIdx].trim()) {
    firstIdx += 1
  }
  if (firstIdx >= lines.length) return clean
  const m = lines[firstIdx].match(/^[ \t]*#[ \t]+(.+?)[ \t]*#*[ \t]*$/)
  if (!m) return clean
  const headingNorm = m[1].replace(/[\s\u3000]+/g, ' ').trim().toLowerCase()
  if (headingNorm !== normalizedTitle) return clean
  let nextIdx = firstIdx + 1
  while (nextIdx < lines.length && !lines[nextIdx].trim()) {
    nextIdx += 1
  }
  return lines.slice(nextIdx).join('\n')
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
          if (/^wiki:/i.test(target)) {
            const spec = target.slice('wiki:'.length).trim()
            const slashIdx = spec.indexOf('/')
            if (slashIdx > 0) {
              const refWid = spec.slice(0, slashIdx).trim()
              const refRel = spec.slice(slashIdx + 1).trim()
              const base = refRel.split('#')[0].trim()
              const display = alias || (base.split('/').pop() || refRel).replace(/\.(md|markdown)$/i, '') || refRel
              return `[↗ ${display}](#cross-wiki/${encodeURIComponent(refWid)}/${encodeURIComponent(refRel)})`
            }
          }
          const base = target.split('#')[0].trim()
          const display = alias || (base.split('/').pop() || target).replace(/\.md$/i, '') || target
          return `[${display}](#wikilink-resolve/${encodeURIComponent(target)})`
        }
      )
      const withFileLinks = withWikilinks.replace(
        /\[([^\]]+)\]\(file:\/\/\/([^)\n]+)\)/gi,
        (full, rawLabel: string, rawPathPart: string) => {
          let decoded = rawPathPart
          try {
            decoded = decodeURIComponent(rawPathPart)
          } catch {
            decoded = rawPathPart
          }
          const clean = decoded.replace(/^\/+/, '').split('#')[0]
          const irIdx = clean.indexOf('/ir-materials/')
          if (irIdx >= 0) {
            const rel = clean.slice(irIdx + '/ir-materials/'.length)
            return `[📄 ${rawLabel}](#filing-open/${encodeURIComponent(rel)})`
          }
          const wsMatch = clean.match(/\/workspace\/(yapex_ob|warren_buffett_wiki)\/(.+\.(?:md|markdown))$/i)
          if (wsMatch) {
            return `[↗ ${rawLabel}](#cross-wiki/${encodeURIComponent(wsMatch[1])}/${encodeURIComponent(wsMatch[2])})`
          }
          return full
        }
      )
      const withWorkspaceBackticks = withFileLinks.replace(
        /`~\/workspace\/(ir-materials|yapex_ob|warren_buffett_wiki)\/([^`\n]+)`/g,
        (_m, rootName: string, relRaw: string) => {
          const rel = relRaw.trim()
          const baseName = rel.split('/').pop() || rel
          if (rootName === 'ir-materials') {
            return `[📄 ${baseName}](#filing-open/${encodeURIComponent(rel)})`
          }
          const disp = baseName.replace(/\.(md|markdown)$/i, '') || baseName
          return `[↗ ${disp}](#cross-wiki/${encodeURIComponent(rootName)}/${encodeURIComponent(rel)})`
        }
      )
      return withWorkspaceBackticks.replace(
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
