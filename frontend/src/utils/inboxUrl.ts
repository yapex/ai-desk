const URL_IN_TEXT_RE = /https?:\/\/[^\s<>"'`，。；：！？、》〉」』）】（）]+/i
const TRAILING_PUNCT_RE = /[.,;:!?'"`)\]}，。；：！？、》〉」』）】]+$/

export function extractSubmissionUrl(input: string): string | null {
  const text = (input || '').trim()
  if (!text) return null
  const match = text.match(URL_IN_TEXT_RE)
  if (!match) return null
  let candidate = match[0].replace(TRAILING_PUNCT_RE, '')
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
