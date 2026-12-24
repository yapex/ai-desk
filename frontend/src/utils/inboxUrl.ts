const URL_IN_TEXT_RE = /https?:\/\/[^\s<>"'`，。；：！？、》〉」』）】（）]+/i
const URL_IN_TEXT_GLOBAL_RE = /https?:\/\/[^\s<>"'`，。；：！？、》〉」』）】（）]+/gi
const TRAILING_PUNCT_RE = /[.,;:!?'"`)\]}，。；：！？、》〉」』）】]+$/
const HTML_BLOCK_TAG_RE = /<(?:!doctype|html|head|body|article|div|p|section|table)\b/i

function cleanMatchedUrl(raw: string): string | null {
  let candidate = raw.replace(TRAILING_PUNCT_RE, '')
  while (candidate.endsWith(')') && (candidate.match(/\(/g)?.length || 0) < (candidate.match(/\)/g)?.length || 0)) {
    candidate = candidate.slice(0, -1)
  }
  try {
    const parsed = new URL(candidate)
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return null
    return candidate
  } catch {
    return null
  }
}

export function extractSubmissionUrl(input: string): string | null {
  const text = (input || '').trim()
  if (!text) return null
  const match = text.match(URL_IN_TEXT_RE)
  if (!match) return null
  return cleanMatchedUrl(match[0])
}

export function detectUrlSubmission(input: string): string | null {
  const trimmed = (input || '').trim()
  if (!trimmed) return null
  if (HTML_BLOCK_TAG_RE.test(trimmed)) return null

  const nonEmptyLines = trimmed
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
  if (nonEmptyLines.length === 0 || nonEmptyLines.length > 3) return null
  if (nonEmptyLines.length > 1 && nonEmptyLines[0].startsWith('# ')) return null

  const rawMatches = trimmed.match(URL_IN_TEXT_GLOBAL_RE)
  if (!rawMatches || rawMatches.length !== 1) return null

  const cleanedUrl = cleanMatchedUrl(rawMatches[0])
  if (!cleanedUrl) return null

  const residual = trimmed.replace(rawMatches[0], '').replace(/\s+/g, ' ').trim()
  if (residual.length > 120) return null

  return cleanedUrl
}

export function isStandaloneUrlText(input: string): boolean {
  const trimmed = (input || '').trim()
  if (!trimmed || /\s/.test(trimmed)) return false
  try {
    const parsed = new URL(trimmed)
    return parsed.protocol === 'http:' || parsed.protocol === 'https:'
  } catch {
    return false
  }
}

export function getDocSourceUrl(doc: { ingest_meta?: Record<string, unknown> | null } | null | undefined): string | null {
  const raw = doc?.ingest_meta?.source_url
  if (typeof raw !== 'string') return null
  const trimmed = raw.trim()
  if (!trimmed) return null
  try {
    const parsed = new URL(trimmed)
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return null
    return trimmed
  } catch {
    return null
  }
}
