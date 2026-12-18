import type {
  AppConfig,
  InboxDoc,
  LLMProfileInput,
  LLMTaskRoutes,
  QACitation,
  QAMessage,
  QAThread,
  ReaderPrefs,
  WikiPageData,
  WikiProfile,
  WikiSearchResponse,
  WikiTreeResponse,
} from '../types'

async function reqJson<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, init)
  if (!resp.ok) {
    let msg = `HTTP ${resp.status}`
    try {
      const data = await resp.json()
      msg = data.detail || data.error || msg
    } catch {
      // ignore non-json error
    }
    throw new Error(msg)
  }
  return resp.json() as Promise<T>
}

export interface AskStreamHandlers {
  onMeta?: (meta: {
    thread_id: string
    citations: QACitation[]
    model_label: string
    protocol: string
  }) => void
  onDelta?: (delta: string) => void
  onDone?: (done: {
    thread_id: string
    message: QAMessage
    citations: QACitation[]
    model_label: string
  }) => void
  onError?: (err: string) => void
}

export const api = {
  getConfig: () => reqJson<AppConfig>('/api/config'),

  updateSettings: (payload: {
    llm_profiles?: LLMProfileInput[]
    default_profile_id?: string
    task_routes?: LLMTaskRoutes
    reader_prefs?: Partial<ReaderPrefs>
  }) =>
    reqJson<AppConfig>('/api/settings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  testLLM: (payload: Record<string, unknown>) =>
    reqJson<{
      ok: boolean
      latency_ms: number
      protocol: string
      model: string
      reply_preview: string
      error: string | null
    }>('/api/llm/test', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  listLLMModels: (payload: Record<string, unknown>) =>
    reqJson<{ models: { id: string; label: string }[] }>('/api/llm/models', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  listWikis: () => reqJson<{ wikis: WikiProfile[] }>('/api/wikis'),

  createWiki: (payload: {
    id?: string
    name: string
    root_path: string
    entry_page?: string
    schema_page?: string
    agents_page?: string
    log_page?: string
  }) =>
    reqJson<WikiProfile>('/api/wikis', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  deleteWiki: (wikiId: string) =>
    reqJson<{ ok: boolean }>(`/api/wikis/${encodeURIComponent(wikiId)}`, {
      method: 'DELETE',
    }),

  getWikiTree: (wikiId: string, refresh = false) =>
    reqJson<WikiTreeResponse>(
      `/api/wikis/${encodeURIComponent(wikiId)}/tree?refresh=${refresh ? 'true' : 'false'}`
    ),

  getWikiPage: (wikiId: string, path: string) =>
    reqJson<WikiPageData>(
      `/api/wikis/${encodeURIComponent(wikiId)}/page?path=${encodeURIComponent(path)}`
    ),

  resolveWikilink: (wikiId: string, target: string, fromPath = '') =>
    reqJson<{ target: string; resolved_path: string | null; exists: boolean }>(
      `/api/wikis/${encodeURIComponent(wikiId)}/resolve?target=${encodeURIComponent(
        target
      )}&from_path=${encodeURIComponent(fromPath)}`
    ),

  searchWiki: (wikiId: string, q: string, mode = 'auto', limit = 15) =>
    reqJson<WikiSearchResponse>(
      `/api/wikis/${encodeURIComponent(wikiId)}/search?q=${encodeURIComponent(
        q
      )}&mode=${encodeURIComponent(mode)}&limit=${limit}`
    ),

  listQAThreads: (scopeType: 'wiki' | 'inbox', scopeId: string, pagePath?: string) => {
    const params = new URLSearchParams({
      scope_type: scopeType,
      scope_id: scopeId,
    })
    if (pagePath) params.set('page_path', pagePath)
    return reqJson<{ threads: QAThread[] }>(`/api/qa/threads?${params.toString()}`)
  },

  getQAThread: (threadId: string) =>
    reqJson<QAThread>(`/api/qa/threads/${encodeURIComponent(threadId)}`),

  deleteQAThread: (threadId: string) =>
    reqJson<{ ok: boolean }>(`/api/qa/threads/${encodeURIComponent(threadId)}`, {
      method: 'DELETE',
    }),

  async askQAStream(
    payload: {
      scope_type: 'wiki' | 'inbox'
      scope_id: string
      page_path?: string
      quote?: string
      question?: string
      preset?: string
      include_current_page?: boolean
      thread_id?: string | null
      profile_id?: string
      model?: string
    },
    handlers: AskStreamHandlers,
    signal?: AbortSignal
  ): Promise<void> {
    const resp = await fetch('/api/qa/ask', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      signal,
    })
    if (!resp.ok || !resp.body) {
      let errMsg = `HTTP ${resp.status}`
      try {
        const d = await resp.json()
        errMsg = d.detail || d.error || errMsg
      } catch {
        // ignore
      }
      throw new Error(errMsg)
    }

    const reader = resp.body.getReader()
    const decoder = new TextDecoder('utf-8')
    let buffer = ''

    const processFrame = (frame: string) => {
      const lines = frame.split('\n')
      let evName = 'message'
      const dataLines: string[] = []
      for (const ln of lines) {
        if (ln.startsWith('event:')) {
          evName = ln.slice(6).trim()
        } else if (ln.startsWith('data:')) {
          dataLines.push(ln.slice(5).trim())
        }
      }
      if (dataLines.length === 0) return
      const rawData = dataLines.join('\n')
      let parsed: any
      try {
        parsed = JSON.parse(rawData)
      } catch {
        return
      }
      if (evName === 'meta') handlers.onMeta?.(parsed)
      else if (evName === 'delta') handlers.onDelta?.(String(parsed.text || ''))
      else if (evName === 'done') handlers.onDone?.(parsed)
      else if (evName === 'error') handlers.onError?.(String(parsed.detail || '未知错误'))
    }

    while (true) {
      const { value, done } = await reader.read()
      if (value) {
        buffer += decoder.decode(value, { stream: true })
        let idx: number
        while ((idx = buffer.indexOf('\n\n')) !== -1) {
          const frame = buffer.slice(0, idx)
          buffer = buffer.slice(idx + 2)
          if (frame.trim()) processFrame(frame)
        }
      }
      if (done) break
    }
    if (buffer.trim()) processFrame(buffer)
  },

  listInboxDocs: (q = '', limit = 20) =>
    reqJson<{ documents: InboxDoc[]; history_limit: number; retention_limit: number }>(
      `/api/docs?q=${encodeURIComponent(q)}&limit=${limit}`
    ),

  getInboxDoc: (docId: string, touch = true, includeContent = true) =>
    reqJson<InboxDoc>(
      `/api/docs/${encodeURIComponent(docId)}?touch=${touch ? 'true' : 'false'}&include_content=${
        includeContent ? 'true' : 'false'
      }`
    ),

  submitInboxDoc: (payload: {
    content: string
    format?: string
    title?: string
    source_key?: string
    source_hint?: string
  }) =>
    reqJson<InboxDoc>('/api/docs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  updateInboxDoc: (docId: string, payload: { pinned?: boolean; title?: string }) =>
    reqJson<InboxDoc>(`/api/docs/${encodeURIComponent(docId)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  deleteInboxDoc: (docId: string) =>
    reqJson<{ ok: boolean }>(`/api/docs/${encodeURIComponent(docId)}`, {
      method: 'DELETE',
    }),
}
