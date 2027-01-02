import type {
  ActiveQATask,
  AgentAuthStatus,
  AgentReauthJob,
  AppConfig,
  ArchiveRunReports,
  CuratorPrefs,
  CuratorStatusResponse,
  DeskIntentResponse,
  DeskRadarResponse,
  ExtensionEntry,
  ExtensionProbeResult,
  ExtensionServiceKey,
  ExtensionsResponse,
  FilingAnnotation,
  FilingAnnotationsResponse,
  FilingCatalogCompany,
  FilingMarkdownResponse,
  FilingMetaResponse,
  FilingPrefs,
  FilingPrepassResponse,
  FilingScanJob,
  InboxBatchAction,
  InboxBatchResponse,
  InboxChannel,
  InboxChannelCounts,
  InboxDoc,
  InboxIngestOverrides,
  InboxIngestPlan,
  InboxReviewStatus,
  InboxStatusCounts,
  InboxTriageResult,
  IrDownloadJob,
  IrSuggestion,
  KnowledgeCardItemData,
  KnowledgeCardNote,
  KnowledgeCardVerdict,
  KnowledgeQuestionItem,
  LLMProfileInput,
  LLMTaskRoutes,
  LoopJobKey,
  LoopJobRunRecord,
  LoopSchedulerPrefs,
  LoopSchedulerStatusResponse,
  PageMaterialsResponse,
  PiAgentConfig,
  QACitation,
  QAMessage,
  QAMessageMeta,
  QAMode,
  QAThread,
  ReaderPrefs,
  ResearchBatchRecord,
  ResearchFastpathConfig,
  ResearchRunRecord,
  QuotaStatsResponse,
  PriceLineEntry,
  PriceLineRule,
  PriceWatchResult,
  TrackedCompany,
  TrackingAssumption,
  TrackingItem,
  TrackingSummary,
  VicCatalogCounts,
  VicCatalogItem,
  VicCatalogResponse,
  VicDigestDetail,
  VicItemDetail,
  VicScreenJob,
  WikiActivityResponse,
  WikiCardsResponse,
  WikiPageData,
  WikiPageMetadataResponse,
  WikiProfile,
  WikiSearchResponse,
  WikiTreeResponse,
  WritebackDraftResponse,
  WritebackIntent,
  WritebackRun,
} from '../types'

async function reqJson<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, init)
  if (!resp.ok) {
    let msg = `HTTP ${resp.status}`
    try {
      const data = await resp.json()
      const rawDetail = data.detail ?? data.error
      if (typeof rawDetail === 'string' && rawDetail.trim()) {
        msg = rawDetail
      } else if (rawDetail !== undefined && rawDetail !== null) {
        msg = JSON.stringify(rawDetail)
      }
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
    message_id?: string
    mode?: QAMode
    meta?: QAMessageMeta
    citations: QACitation[]
    model_label: string
    protocol: string
  }) => void
  onStatus?: (status: {
    thread_id: string
    message_id?: string
    stage: string
    status?: string
    elapsed_sec?: number
    queue_waiting?: number
    active_slots?: number
    total_slots?: number
    gd_job_id?: string
    model?: string
    detail?: string
    can_answer_now?: boolean
    tool_trace?: string[]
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
    filing_prefs?: Partial<FilingPrefs>
    pi_agent_config?: Partial<PiAgentConfig>
    research_fastpath_config?: Partial<ResearchFastpathConfig>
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
    linked_wiki_ids?: string[]
  }) =>
    reqJson<WikiProfile>('/api/wikis', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  updateWiki: (
    wikiId: string,
    payload: Partial<{
      name: string
      root_path: string
      entry_page: string
      schema_page: string
      agents_page: string
      log_page: string
      linked_wiki_ids: string[]
    }>
  ) =>
    reqJson<WikiProfile>(`/api/wikis/${encodeURIComponent(wikiId)}`, {
      method: 'PATCH',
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

  updateWikiPageMetadata: (
    wikiId: string,
    payload: {
      path: string
      description?: string
      verify?: boolean
      verify_by?: string
      stale_after?: string
      clear_stale_after?: boolean
    }
  ) =>
    reqJson<WikiPageMetadataResponse>(
      `/api/wikis/${encodeURIComponent(wikiId)}/page/metadata`,
      {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      }
    ),

  getWikiActivity: (wikiId: string, days = 14, refresh = false) =>
    reqJson<WikiActivityResponse>(
      `/api/wikis/${encodeURIComponent(wikiId)}/activity?days=${encodeURIComponent(
        String(days)
      )}&refresh=${refresh ? 'true' : 'false'}`
    ),

  resolveWikilink: (wikiId: string, target: string, fromPath = '') =>
    reqJson<{ target: string; resolved_path: string | null; exists: boolean }>(
      `/api/wikis/${encodeURIComponent(wikiId)}/resolve?target=${encodeURIComponent(
        target
      )}&from_path=${encodeURIComponent(fromPath)}`
    ),

  searchWiki: (wikiId: string, q: string, mode = 'auto', limit = 15, federated = false) =>
    reqJson<WikiSearchResponse>(
      `/api/wikis/${encodeURIComponent(wikiId)}/search?q=${encodeURIComponent(
        q
      )}&mode=${encodeURIComponent(mode)}&limit=${limit}&federated=${federated ? 'true' : 'false'}`
    ),

  listQAThreads: (scopeType: 'wiki' | 'inbox' | 'filing' | 'research', scopeId: string, pagePath?: string) => {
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

  listActiveQA: () => reqJson<{ tasks: ActiveQATask[] }>('/api/qa/active'),

  cancelQAMessage: (messageId: string) =>
    reqJson<QAMessage>(`/api/qa/messages/${encodeURIComponent(messageId)}/cancel`, {
      method: 'POST',
    }),

  async askQAStream(
    payload: {
      scope_type: 'wiki' | 'inbox' | 'filing' | 'research'
      scope_id: string
      wiki_id?: string
      page_path?: string
      quote?: string
      question?: string
      preset?: string
      include_current_page?: boolean
      thread_id?: string | null
      profile_id?: string
      model?: string
      mode?: QAMode
      allow_web?: boolean
      filing_path?: string
      page_number?: number
      entity_path?: string
      ir_codes?: string[]
      federated?: boolean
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
      else if (evName === 'status') handlers.onStatus?.(parsed)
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

  listInboxDocs: (q = '', limit = 20, status: 'all' | InboxReviewStatus = 'all') => {
    const params = new URLSearchParams({
      q,
      limit: String(limit),
      status,
    })
    return reqJson<{
      documents: InboxDoc[]
      counts?: InboxStatusCounts
      history_limit: number
      retention_limit: number
    }>(`/api/docs?${params.toString()}`)
  },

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
    ingest_meta?: Record<string, unknown>
    auto_format?: boolean
    profile_id?: string
  }) =>
    reqJson<InboxDoc>('/api/docs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  uploadInboxFile: (payload: {
    file: File
    title?: string
    source_hint?: string
    parse_mode?: 'auto' | 'pymupdf' | 'mineru'
  }) => {
    const formData = new FormData()
    formData.append('file', payload.file)
    if (payload.title) formData.append('title', payload.title)
    if (payload.source_hint) formData.append('source_hint', payload.source_hint)
    formData.append('parse_mode', payload.parse_mode || 'auto')
    return reqJson<InboxDoc>('/api/docs/upload', {
      method: 'POST',
      body: formData,
    })
  },

  submitInboxUrl: (payload: {
    url: string
    title?: string
    source_hint?: string
    parse_mode?: 'auto' | 'pymupdf' | 'mineru'
  }) =>
    reqJson<InboxDoc>('/api/docs/url', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  updateInboxDoc: (
    docId: string,
    payload: { pinned?: boolean; title?: string; review_status?: InboxReviewStatus }
  ) =>
    reqJson<InboxDoc>(`/api/docs/${encodeURIComponent(docId)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  deleteInboxDoc: (docId: string) =>
    reqJson<{ ok: boolean }>(`/api/docs/${encodeURIComponent(docId)}`, {
      method: 'DELETE',
    }),

  batchInboxDocs: (payload: {
    action: InboxBatchAction
    doc_ids: string[]
    review_status?: 'pending' | 'rejected'
    wiki_id?: string
    include_qa_notes?: boolean
    skip_ingested?: boolean
  }) =>
    reqJson<InboxBatchResponse>('/api/docs/batch', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  planInboxIngest: (
    docId: string,
    payload: {
      wiki_id?: string
      include_qa_notes?: boolean
      overrides?: InboxIngestOverrides
    }
  ) =>
    reqJson<InboxIngestPlan>(`/api/docs/${encodeURIComponent(docId)}/ingest/plan`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  executeInboxIngest: (
    docId: string,
    payload: {
      wiki_id?: string
      include_qa_notes?: boolean
      overrides?: InboxIngestOverrides
      selected_item_ids?: string[]
    }
  ) =>
    reqJson<{ doc: InboxDoc; run: WritebackRun; plan: InboxIngestPlan }>(
      `/api/docs/${encodeURIComponent(docId)}/ingest/execute`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      }
    ),

  draftInboxIngest: (
    docId: string,
    payload: {
      wiki_id: string
      intent: WritebackIntent
      target_page_path?: string
      page_type?: string
      category?: string
      company?: string
      user_instruction?: string
      include_qa_notes?: boolean
      profile_id?: string
    }
  ) =>
    reqJson<WritebackDraftResponse>(`/api/docs/${encodeURIComponent(docId)}/ingest/draft`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  applyInboxIngest: (
    docId: string,
    payload: {
      wiki_id: string
      intent: WritebackIntent
      title?: string
      markdown?: string
      page_type?: string
      category?: string
      company?: string
      target_name?: string
      tags?: string[]
      sources?: string[]
      summary?: string
      description?: string
      stale_after?: string
    }
  ) =>
    reqJson<{ doc: InboxDoc; run: WritebackRun }>(
      `/api/docs/${encodeURIComponent(docId)}/ingest/apply`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      }
    ),

  // Phase 2: Compliant Wiki Writeback + Diff/Lint + Git Revert
  draftWriteback: (payload: {
    wiki_id: string
    intent: WritebackIntent
    content?: string
    thread_id?: string
    page_path?: string
    quote?: string
    citations?: Record<string, unknown>[]
    target_page_path?: string
    page_type?: string
    category?: string
    company?: string
    user_instruction?: string
    profile_id?: string
  }) =>
    reqJson<WritebackDraftResponse>('/api/writeback/draft', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  applyWriteback: (payload: {
    wiki_id: string
    intent: WritebackIntent
    title: string
    markdown: string
    page_type?: string
    category?: string
    company?: string
    target_name?: string
    tags?: string[]
    sources?: string[]
    summary?: string
    description?: string
    stale_after?: string
    thread_id?: string
    message_id?: string
  }) =>
    reqJson<WritebackRun>('/api/writeback/apply', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  quickSaveThreadWriteback: (payload: {
    wiki_id: string
    thread_id: string
    intent?: WritebackIntent
    page_type?: string
    category?: string
    user_instruction?: string
    profile_id?: string
  }) =>
    reqJson<{
      run: WritebackRun
      draft: WritebackDraftResponse['draft']
      warnings: string[]
      model_label: string
    }>('/api/writeback/thread-quick-save', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  listWritebackRuns: (wikiId?: string, limit = 30) => {
    const params = new URLSearchParams({ limit: String(limit) })
    if (wikiId) params.set('wiki_id', wikiId)
    return reqJson<{ runs: WritebackRun[] }>(`/api/writeback/runs?${params.toString()}`)
  },

  getWritebackRun: (runId: string) =>
    reqJson<WritebackRun>(`/api/writeback/runs/${encodeURIComponent(runId)}`),

  revertWritebackRun: (runId: string) =>
    reqJson<WritebackRun>(`/api/writeback/runs/${encodeURIComponent(runId)}/revert`, {
      method: 'POST',
    }),

  // Phase 3: ir-materials + Sliding-Window PDF Annotations
  getPageMaterials: (wikiId: string, path: string) =>
    reqJson<PageMaterialsResponse>(
      `/api/wikis/${encodeURIComponent(wikiId)}/materials?path=${encodeURIComponent(path)}`
    ),

  getFilingsCatalog: () => reqJson<{ companies: FilingCatalogCompany[] }>('/api/filings/catalog'),

  getFilingMeta: (path: string, wikiId?: string) => {
    const params = new URLSearchParams({ path })
    if (wikiId) params.set('wiki_id', wikiId)
    return reqJson<FilingMetaResponse>(`/api/filings/meta?${params.toString()}`)
  },

  getFilingText: (path: string) =>
    reqJson<{ path: string; name: string; ext: string; content: string }>(
      `/api/filings/text?path=${encodeURIComponent(path)}`
    ),

  getFilingMarkdown: (path: string, force = false, preferQueue = false) => {
    const params = new URLSearchParams({ path })
    if (force) params.set('force', 'true')
    if (preferQueue && !force) params.set('prefer_queue', 'true')
    return reqJson<FilingMarkdownResponse>(`/api/filings/markdown?${params.toString()}`)
  },

  convertFilingSection: (payload: { path: string; section_id: string; page_range: string }) =>
    reqJson<FilingMarkdownResponse>('/api/filings/markdown/convert-section', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  getFilingFileUrl: (path: string) => `/api/filings/file?path=${encodeURIComponent(path)}`,

  getFilingAnnotations: (wikiId: string, filingPath: string, entityPath = '') => {
    const params = new URLSearchParams({
      wiki_id: wikiId,
      filing_path: filingPath,
    })
    if (entityPath) params.set('entity_path', entityPath)
    return reqJson<FilingAnnotationsResponse>(`/api/filings/annotations?${params.toString()}`)
  },

  triggerFilingPrepass: (payload: {
    wiki_id: string
    entity_path?: string
    filing_path: string
    current_page: number
    window_ahead?: number
    include_core?: boolean
    profile_id?: string
  }) =>
    reqJson<FilingPrepassResponse>('/api/filings/prepass', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  startFilingFullScan: (payload: {
    wiki_id: string
    entity_path?: string
    filing_path: string
    force?: boolean
    retry_failed_only?: boolean
    concurrency?: number
    profile_id?: string
  }) =>
    reqJson<{ ok: boolean; resolved_entity_path: string; job: FilingScanJob }>(
      '/api/filings/scan-all',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      }
    ),

  cancelFilingScan: (payload: {
    wiki_id: string
    entity_path?: string
    filing_path: string
  }) =>
    reqJson<{ ok: boolean; resolved_entity_path: string; job: FilingScanJob | null }>(
      '/api/filings/scan-cancel',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      }
    ),

  annotateFilingPage: (payload: {
    wiki_id: string
    entity_path?: string
    filing_path: string
    page_number: number
    profile_id?: string
  }) =>
    reqJson<{ annotations: FilingAnnotation[] }>('/api/filings/annotate-page', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  deleteFilingAnnotation: (annId: string) =>
    reqJson<{ ok: boolean; deleted_id: string }>(
      `/api/filings/annotations/${encodeURIComponent(annId)}`,
      { method: 'DELETE' }
    ),

  suggestIrMaterials: (params: { query?: string; wikiId?: string; pagePath?: string }) => {
    const qs = new URLSearchParams()
    if (params.query) qs.set('query', params.query)
    if (params.wikiId) qs.set('wiki_id', params.wikiId)
    if (params.pagePath) qs.set('page_path', params.pagePath)
    return reqJson<IrSuggestion>(`/api/ir/suggest?${qs.toString()}`)
  },

  startIrDownload: (payload: {
    symbol: string
    mode: 'prepare' | 'filings' | 'transcript'
    year?: number | null
    filing_kind?: string
    period?: string
    include_bundle?: boolean
  }) =>
    reqJson<{ job: IrDownloadJob }>('/api/ir/download', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  listIrJobs: () => reqJson<{ jobs: IrDownloadJob[] }>('/api/ir/jobs'),

  getIrJob: (jobId: string) =>
    reqJson<{ job: IrDownloadJob }>(`/api/ir/jobs/${encodeURIComponent(jobId)}`),

  cancelIrJob: (jobId: string) =>
    reqJson<{ job: IrDownloadJob }>(`/api/ir/jobs/${encodeURIComponent(jobId)}/cancel`, {
      method: 'POST',
    }),

  // ---------- AI Desk: Auth Guard, Radar, Intent, Research Runs, Curator ----------

  getAgentAuthStatus: (provider?: string) =>
    reqJson<AgentAuthStatus>(
      provider ? `/api/agent/auth/status?provider=${encodeURIComponent(provider)}` : '/api/agent/auth/status'
    ),

  startAgentReauth: (remote?: boolean) =>
    reqJson<AgentReauthJob>('/api/agent/auth/reauth', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(remote === undefined ? {} : { remote }),
    }),

  getAgentReauthJob: (jobId: string) =>
    reqJson<AgentReauthJob>(`/api/agent/auth/reauth/${encodeURIComponent(jobId)}`),

  getDeskRadar: () => reqJson<DeskRadarResponse>('/api/desk/radar'),

  getVicDigest: (runId: string) =>
    reqJson<VicDigestDetail>(`/api/desk/vic/${encodeURIComponent(runId)}`),

  listVicItems: (params?: { tab?: string; market?: string; verdict?: string; q?: string }) => {
    const sp = new URLSearchParams()
    if (params?.tab) sp.set('tab', params.tab)
    if (params?.market) sp.set('market', params.market)
    if (params?.verdict) sp.set('verdict', params.verdict)
    if (params?.q) sp.set('q', params.q)
    const qs = sp.toString()
    return reqJson<VicCatalogResponse>(`/api/desk/vic/items${qs ? `?${qs}` : ''}`)
  },

  getVicItemDetail: (ideaId: string) =>
    reqJson<VicItemDetail>(`/api/desk/vic/items/${encodeURIComponent(ideaId)}`),

  updateVicItemState: (
    ideaId: string,
    payload: { user_priority?: '' | 'pinned' | 'P1' | 'P2' | 'P3'; ignored?: boolean; note?: string }
  ) =>
    reqJson<{ item: VicCatalogItem; counts: VicCatalogCounts }>(
      `/api/desk/vic/items/${encodeURIComponent(ideaId)}`,
      {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      }
    ),

  startVicScreen: (payload?: { idea_ids?: string[]; limit?: number; all_pending?: boolean }) =>
    reqJson<{ job: VicScreenJob }>('/api/desk/vic/screen', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload || {}),
    }),

  getVicScreenJob: (jobId: string) =>
    reqJson<{ job: VicScreenJob }>(`/api/desk/vic/screen/${encodeURIComponent(jobId)}`),

  getArchiveReports: (runId: string) =>
    reqJson<ArchiveRunReports>(`/api/desk/archive/${encodeURIComponent(runId)}`),

  classifyDeskIntent: (payload: {
    text: string
    wiki_id?: string
    extra_company?: { symbol?: string; name?: string; period?: string; from_vic?: boolean }
  }) =>
    reqJson<DeskIntentResponse>('/api/desk/intent', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  startResearchRun: (payload: {
    symbol: string
    company_name?: string
    period?: string
    user_prompt?: string
    intent_kind?: string
    steps: string[]
    engine?: 'hybrid' | 'geminidock' | 'pi'
    allow_fallback?: boolean
  }) =>
    reqJson<{ run: ResearchRunRecord }>('/api/research/runs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  listResearchRuns: () => reqJson<{ runs: ResearchRunRecord[] }>('/api/research/runs'),

  getResearchRun: (runId: string) =>
    reqJson<{ run: ResearchRunRecord }>(`/api/research/runs/${encodeURIComponent(runId)}`),

  cancelResearchRun: (runId: string) =>
    reqJson<{ run: ResearchRunRecord }>(`/api/research/runs/${encodeURIComponent(runId)}/cancel`, {
      method: 'POST',
    }),

  submitResearchGateDecision: (
    runId: string,
    payload: {
      action: 'continue' | 'continue_partial' | 'stop_and_archive' | 'retry_prepare' | 'continue_with_gaps'
      rings?: string[]
      human_note?: string
    }
  ) =>
    reqJson<{ run: ResearchRunRecord }>(`/api/research/runs/${encodeURIComponent(runId)}/gate-decision`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  getResearchRunDataQuality: (runId: string) =>
    reqJson<{ available: boolean; source: string; data_quality: import('../types').DataQualitySummary | null }>(
      `/api/research/runs/${encodeURIComponent(runId)}/data-quality`
    ),

  startResearchBatch: (payload: {
    title?: string
    scope?: 'holdings' | 'custom'
    symbols?: string[]
    period?: string
    rings?: string[]
    engine?: string
    topology?: string
    concurrency?: number
  }) =>
    reqJson<{ batch: ResearchBatchRecord }>('/api/research/batches', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  listResearchBatches: (limit = 20) =>
    reqJson<{ batches: ResearchBatchRecord[] }>(`/api/research/batches?limit=${limit}`),

  getResearchBatch: (batchId: string) =>
    reqJson<{ batch: ResearchBatchRecord; runs: ResearchRunRecord[] }>(
      `/api/research/batches/${encodeURIComponent(batchId)}`
    ),

  getResearchQuotaStats: (days = 14) =>
    reqJson<QuotaStatsResponse>(`/api/research/quota-stats?days=${days}`),

  getResearchRunReports: (runId: string) =>
    reqJson<ArchiveRunReports>(`/api/research/runs/${encodeURIComponent(runId)}/reports`),

  publishResearchRun: (runId: string, payload: { wiki_id?: string; force?: boolean }) =>
    reqJson<{ ok: boolean; runs: WritebackRun[] }>(
      `/api/research/runs/${encodeURIComponent(runId)}/publish`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      }
    ),

  answerNowQAMessage: (messageId: string) =>
    reqJson<{ ok: boolean; message_id: string; switching: boolean }>(
      `/api/qa/messages/${encodeURIComponent(messageId)}/answer-now`,
      { method: 'POST' }
    ),

  getCuratorStatus: () => reqJson<CuratorStatusResponse>('/api/curator/status'),

  updateCuratorPrefs: (prefs: Partial<CuratorPrefs>) =>
    reqJson<CuratorStatusResponse>('/api/curator/prefs', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(prefs),
    }),

  runCuratorNow: (payload?: { mode?: 'inbox_review' | 'auto_apply' }) =>
    reqJson<{ run: Record<string, unknown> }>('/api/curator/run', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload || {}),
    }),

  getExtensions: () => reqJson<ExtensionsResponse>('/api/extensions'),

  updateExtensions: (payload: Partial<Record<ExtensionServiceKey, Partial<ExtensionEntry>>>) =>
    reqJson<ExtensionsResponse>('/api/extensions', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  probeExtension: (service: ExtensionServiceKey, url = '') =>
    reqJson<ExtensionProbeResult>('/api/extensions/probe', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ service, url }),
    }),

  listTrackedCompanies: (includeDisabled = true) =>
    reqJson<{ items: TrackedCompany[] }>(
      `/api/desk/tracked?include_disabled=${includeDisabled ? 'true' : 'false'}`
    ),

  upsertTrackedCompany: (payload: {
    symbol: string
    name?: string
    market?: string
    tier?: string
    tracking_enabled?: boolean
    next_report_date?: string
    next_period?: string
    notes?: string
  }) =>
    reqJson<{ item: TrackedCompany }>('/api/desk/tracked', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  patchTrackedCompany: (
    code: string,
    payload: Partial<{
      name: string
      tier: string
      tracking_enabled: boolean
      next_report_date: string
      next_period: string
      notes: string
    }>
  ) =>
    reqJson<{ item: TrackedCompany }>(`/api/desk/tracked/${encodeURIComponent(code)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  deleteTrackedCompany: (code: string) =>
    reqJson<{ ok: boolean; deleted: string }>(`/api/desk/tracked/${encodeURIComponent(code)}`, {
      method: 'DELETE',
    }),

  getTrackingSummary: () =>
    reqJson<TrackingSummary>('/api/desk/tracking/summary'),

  listTrackingItems: (params?: {
    company?: string
    status?: string
    due_within?: string
    include_frozen?: boolean
  }) => {
    const q = new URLSearchParams()
    if (params?.company) q.set('company', params.company)
    q.set('status', params?.status || 'open')
    if (params?.due_within) q.set('due_within', params.due_within)
    if (params?.include_frozen) q.set('include_frozen', 'true')
    return reqJson<{ items: TrackingItem[] }>(`/api/desk/tracking/items?${q.toString()}`)
  },

  createTrackingItem: (payload: {
    company: string
    content: string
    trigger_type: string
    source?: string
    due?: string | null
    falsifier?: string | null
  }) =>
    reqJson<{ item: TrackingItem }>('/api/desk/tracking/items', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  resolveTrackingItem: (id: string, payload: { status: string; note: string }) =>
    reqJson<{ item: TrackingItem }>(`/api/desk/tracking/items/${encodeURIComponent(id)}/resolve`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  listTrackingAssumptions: (params?: { company?: string; status?: string }) => {
    const q = new URLSearchParams()
    if (params?.company) q.set('company', params.company)
    if (params?.status) q.set('status', params.status)
    const qs = q.toString()
    return reqJson<{ items: TrackingAssumption[] }>(
      `/api/desk/tracking/assumptions${qs ? `?${qs}` : ''}`
    )
  },

  upsertTrackingAssumption: (payload: {
    company: string
    id?: string
    hypothesis: string
    verify?: string
    falsifier?: string
    type?: string
    status?: string
    next_check?: string
    note?: string
  }) =>
    reqJson<{ item: TrackingAssumption }>('/api/desk/tracking/assumptions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  patchTrackingAssumption: (
    id: string,
    payload: Partial<{
      hypothesis: string
      verify: string
      falsifier: string
      type: string
      status: string
      next_check: string
      note: string
    }>
  ) =>
    reqJson<{ item: TrackingAssumption }>(`/api/desk/tracking/assumptions/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  deleteTrackingAssumption: (id: string) =>
    reqJson<{ ok: boolean; deleted: string }>(`/api/desk/tracking/assumptions/${encodeURIComponent(id)}`, {
      method: 'DELETE',
    }),

  listPriceLines: (company?: string) => {
    const q = company ? `?company=${encodeURIComponent(company)}` : ''
    return reqJson<{ items: PriceLineEntry[] }>(`/api/desk/tracking/price-lines${q}`)
  },

  upsertPriceLines: (payload: {
    company: string
    source_report?: string
    enabled?: boolean
    lines: PriceLineRule[]
    preserve_existing_status?: boolean
  }) =>
    reqJson<{ item: PriceLineEntry }>('/api/desk/tracking/price-lines', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  deletePriceLines: (code: string) =>
    reqJson<{ ok: boolean; deleted: string }>(`/api/desk/tracking/price-lines/${encodeURIComponent(code)}`, {
      method: 'DELETE',
    }),

  runPriceWatch: (payload?: { company?: string; dry_run?: boolean }) =>
    reqJson<PriceWatchResult>('/api/desk/tracking/price-watch', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload || { dry_run: true }),
    }),

  importTrackingJson: (payload?: { path?: string; overwrite?: boolean }) =>
    reqJson<{ ok: boolean; stats: Record<string, number> }>('/api/desk/tracking/import', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload || {}),
    }),

  // ---------- Knowledge OS v2.0 (Phase 1–3) ----------

  listInboxDocsByChannel: (params?: {
    limit?: number
    q?: string
    status?: 'all' | InboxReviewStatus
    channel?: 'all' | InboxChannel
  }) => {
    const q = new URLSearchParams()
    if (params?.limit) q.set('limit', String(params.limit))
    if (params?.q) q.set('q', params.q)
    if (params?.status) q.set('status', params.status)
    if (params?.channel) q.set('channel', params.channel)
    return reqJson<{
      documents: InboxDoc[]
      counts: InboxStatusCounts
      channel_counts: InboxChannelCounts
      history_limit: number
      retention_limit: number
    }>(`/api/docs?${q.toString()}`)
  },

  triageInboxDoc: (docId: string, wikiId = '') =>
    reqJson<{ doc: InboxDoc; triage: InboxTriageResult }>(
      `/api/docs/${encodeURIComponent(docId)}/triage`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ wiki_id: wikiId }),
      }
    ),

  listInboxDocNotes: (docId: string, status = '') => {
    const q = status ? `?status=${encodeURIComponent(status)}` : ''
    return reqJson<{ notes: KnowledgeCardNote[] }>(
      `/api/docs/${encodeURIComponent(docId)}/notes${q}`
    )
  },

  addInboxDocNote: (
    docId: string,
    payload: { note_kind?: 'append' | 'counter'; content: string; wiki_id?: string }
  ) =>
    reqJson<{ note: KnowledgeCardNote }>(`/api/docs/${encodeURIComponent(docId)}/notes`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        note_kind: payload.note_kind || 'append',
        content: payload.content,
        wiki_id: payload.wiki_id || '',
      }),
    }),

  getWikiCards: (
    wikiId: string,
    params?: {
      include_linked?: boolean
      cluster?: string
      kind?: string
      verdict?: string
      sort?: 'outlet' | 'recent' | 'dormant'
      q?: string
      limit?: number
    }
  ) => {
    const q = new URLSearchParams()
    if (params?.include_linked !== undefined) q.set('include_linked', String(params.include_linked))
    if (params?.cluster) q.set('cluster', params.cluster)
    if (params?.kind) q.set('kind', params.kind)
    if (params?.verdict) q.set('verdict', params.verdict)
    if (params?.sort) q.set('sort', params.sort)
    if (params?.q) q.set('q', params.q)
    if (params?.limit) q.set('limit', String(params.limit))
    return reqJson<WikiCardsResponse>(
      `/api/wiki/${encodeURIComponent(wikiId)}/cards?${q.toString()}`
    )
  },

  getRelatedWikiCards: (wikiId: string, relPath: string, limit = 8) =>
    reqJson<{ related: KnowledgeCardItemData[] }>(
      `/api/wiki/${encodeURIComponent(wikiId)}/cards/related?rel_path=${encodeURIComponent(relPath)}&limit=${limit}`
    ),

  patchWikiCardState: (
    wikiId: string,
    payload: {
      rel_path: string
      verdict?: KnowledgeCardVerdict
      topic_cluster?: string
      summary_override?: string
      increment_manual_use?: boolean
      used_target?: string
    }
  ) =>
    reqJson<{ state: Record<string, unknown> }>(
      `/api/wiki/${encodeURIComponent(wikiId)}/cards/state`,
      {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      }
    ),

  listWikiCardNotes: (wikiId: string, relPath: string, status = '') => {
    const q = new URLSearchParams({ rel_path: relPath })
    if (status) q.set('status', status)
    return reqJson<{ notes: KnowledgeCardNote[] }>(
      `/api/wiki/${encodeURIComponent(wikiId)}/cards/notes?${q.toString()}`
    )
  },

  addWikiCardNote: (
    wikiId: string,
    payload: { rel_path: string; note_kind?: 'append' | 'counter'; content: string }
  ) =>
    reqJson<{ note: KnowledgeCardNote }>(`/api/wiki/${encodeURIComponent(wikiId)}/cards/notes`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        rel_path: payload.rel_path,
        note_kind: payload.note_kind || 'append',
        content: payload.content,
      }),
    }),

  promoteWikiCardNotes: (wikiId: string, relPath: string) =>
    reqJson<{ doc: InboxDoc; promoted_count: number }>(
      `/api/wiki/${encodeURIComponent(wikiId)}/cards/promote-notes`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ rel_path: relPath }),
      }
    ),

  archiveWikiSpark: (wikiId: string, relPath: string) =>
    reqJson<{ archived_path: string; state: Record<string, unknown> }>(
      `/api/wiki/${encodeURIComponent(wikiId)}/cards/archive-spark`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ rel_path: relPath }),
      }
    ),

  runCounterArgument: (payload: {
    scope_type: 'wiki' | 'inbox'
    wiki_id: string
    target_id: string
    quote?: string
  }) =>
    reqJson<{
      note: KnowledgeCardNote
      suggested_question: string
      evidence: { rel_path: string; title: string; wiki_id: string }[]
    }>('/api/loop/counter', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  listLoopQuestions: (status = '') => {
    const q = status ? `?status=${encodeURIComponent(status)}` : ''
    return reqJson<{ questions: KnowledgeQuestionItem[] }>(`/api/loop/questions${q}`)
  },

  createLoopQuestion: (payload: {
    title: string
    detail?: string
    company?: string
    topic_cluster?: string
    source_type?: string
    source_ref?: string
  }) =>
    reqJson<{ question: KnowledgeQuestionItem }>('/api/loop/questions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  patchLoopQuestion: (
    questionId: string,
    payload: Partial<{
      title: string
      detail: string
      status: 'open' | 'answered' | 'archived'
      company: string
      topic_cluster: string
      answer_note: string
    }>
  ) =>
    reqJson<{ question: KnowledgeQuestionItem }>(
      `/api/loop/questions/${encodeURIComponent(questionId)}`,
      {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      }
    ),

  extractLoopQuestions: (wikiId = 'yapex_ob') =>
    reqJson<{ created_count: number; questions: KnowledgeQuestionItem[] }>(
      '/api/loop/questions/extract',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ wiki_id: wikiId }),
      }
    ),

  getLoopScheduler: () => reqJson<LoopSchedulerStatusResponse>('/api/loop/scheduler'),

  updateLoopScheduler: (payload: {
    enabled?: boolean
    target_wiki_id?: string
    cooldown_days?: number
    jobs?: Partial<Record<LoopJobKey, Partial<LoopSchedulerPrefs['jobs'][LoopJobKey]>>>
  }) =>
    reqJson<LoopSchedulerStatusResponse>('/api/loop/scheduler', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  runLoopJobNow: (jobKey: LoopJobKey) =>
    reqJson<{ run?: LoopJobRunRecord; accepted?: boolean; status?: string; job_key?: string }>(
      `/api/loop/jobs/${encodeURIComponent(jobKey)}/run`,
      {
        method: 'POST',
      }
    ),
}
