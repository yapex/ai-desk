export type LLMProtocol = 'pi' | 'gemini_dock' | 'openai_compatible' | 'anthropic' | 'gemini' | 't3'
export type LLMTaskSlot = 'overview' | 'qa' | 'research' | 'writeback' | 'annotate'
export type QAMode = 'overview' | 'qa' | 'research'
export type UnifiedModalMode = 'closed' | 'minimized' | 'maximized'
export type LLMReasoningEffort = '' | 'off' | 'none' | 'minimal' | 'low' | 'medium' | 'high' | 'xhigh' | 'max'
export type ReaderTheme = 'warm' | 'clean' | 'dark'

export interface LLMProviderTemplate {
  id: string
  label: string
  protocol: LLMProtocol
  base_url: string
  default_provider?: string
  default_model: string
  requires_api_key: boolean
  reasoning_effort?: LLMReasoningEffort
  suggested_models: string[]
  hint: string
}

export interface LLMProfilePublic {
  id: string
  name: string
  protocol: LLMProtocol
  template_id: string
  provider: string
  model: string
  base_url: string
  has_api_key: boolean
  api_key_masked: string
  requires_api_key: boolean
  reasoning_effort?: LLMReasoningEffort
  t3_options: Record<string, string>
}

export interface LLMProfileInput {
  id: string
  name: string
  protocol: LLMProtocol
  template_id: string
  provider: string
  model: string
  base_url: string
  api_key?: string
  clear_api_key?: boolean
  requires_api_key: boolean
  reasoning_effort?: LLMReasoningEffort
  t3_options: Record<string, string>
}

export interface LLMTaskRoutes {
  overview?: string | null
  qa: string | null
  research?: string | null
  writeback: string | null
  annotate: string | null
}

export type FilingScanMode = 'sliding_window' | 'full_doc_on_open' | 'manual'

export interface FilingPrefs {
  scan_mode: FilingScanMode
  auto_prepass: boolean
  lookahead_pages: number
  include_core_sections: boolean
  concurrency: number
  max_annotations_per_page: number
  min_page_chars: number
  default_categories: FilingAnnotationCategory[]
}

export interface ReaderPrefs {
  theme: ReaderTheme
  font_size: number
  font_family: 'sans' | 'serif'
  line_height: number
}

export interface WikiPreset {
  id: string
  label: string
  prompt: string
}

export interface T3ModelOption {
  id: string
  label: string
  option_key: string | null
  options: string[]
  default_option: string | null
}

export interface T3ProviderCatalog {
  provider: string
  label: string
  models: T3ModelOption[]
}

export interface PiAgentConfig {
  provider: string
  model: string
  thinking: LLMReasoningEffort
  base_url?: string
  api_style?: string
  has_api_key?: boolean
  api_key_masked?: string
  api_key?: string
  clear_api_key?: boolean
  fallback_provider: string
  fallback_model: string
  auto_fallback: boolean
  skills: string[]
  read_only_tools_for_qa: boolean
  heartbeat_timeout_sec: number
}

export interface PiProviderCatalog {
  provider: string
  label: string
  requires_api_key?: boolean
  env_key?: string
  models: { id: string; label: string }[]
}

export interface DeskCapabilities {
  gemini_dock_enabled: boolean
  magpie_enabled: boolean
  mineru_enabled: boolean
}

export type ExtensionServiceKey = 'mineru' | 'gemini_dock' | 'magpie'

export interface ExtensionEntry {
  enabled: boolean
  url: string
}

export interface ExtensionsConfig {
  gemini_dock: ExtensionEntry
  mineru: ExtensionEntry
  magpie: ExtensionEntry
}

export interface ExtensionsResponse {
  extensions: ExtensionsConfig
  capabilities: DeskCapabilities
}

export interface ExtensionProbeResult {
  ok: boolean
  service: ExtensionServiceKey
  url: string
  status_code: number | null
  latency_ms: number
  detail: string
}

export interface TrackedCompany {
  canonical_code: string
  symbol: string
  name: string
  market: string
  currency?: string
  tier: string
  tracking_enabled: boolean
  added_at?: string
  frozen_since?: string
  next_report_date: string
  next_period: string
  last_analyzed_period: string
  last_analyzed_at: string
  source: string
  notes: string
  created_at: string
  updated_at: string
}

export interface TrackingItem {
  id: string
  canonical_code: string
  company: string
  source: string
  content: string
  trigger_type: '到期' | '条件' | '事件' | string
  due: string | null
  falsifier: string | null
  status: 'open' | 'done' | 'expired' | 'escalated' | string
  resolved_note: string | null
  resolved_at?: string | null
  created_at: string
  updated_at: string
}

export interface TrackingAssumption {
  id: string
  canonical_code: string
  company: string
  hypothesis: string
  verify: string
  falsifier: string
  type: string
  status: 'healthy' | 'leading' | 'triggered' | 'invalid' | 'confirmed' | string
  next_check: string
  note: string
  updated_at: string
}

export interface PriceLineRule {
  action: string
  threshold: number
  status: 'healthy' | 'leading' | 'triggered' | string
  triggered_at: string | null
  note: string
}

export interface PriceLineEntry {
  canonical_code: string
  company: string
  ticker: string
  source_report: string
  enabled: boolean
  lines: PriceLineRule[]
  last_checked: string
  last_price: number | null
  updated_at: string
}

export interface TrackingSummary {
  companies_count: number
  open_items_count: number
  overdue_items_count: number
  due_within_14d_count: number
  assumptions_count: number
  triggered_assumptions: TrackingAssumption[]
  leading_assumptions: TrackingAssumption[]
  price_lines_count: number
  triggered_price_lines: Array<{
    canonical_code: string
    company: string
    ticker: string
    action: string
    threshold: number
    status: string
    triggered_at: string | null
    last_price: number | null
  }>
  leading_price_lines: Array<{
    canonical_code: string
    company: string
    ticker: string
    action: string
    threshold: number
    status: string
    triggered_at: string | null
    last_price: number | null
  }>
}

export interface PriceWatchResult {
  today: string
  dry_run: boolean
  checked_count: number
  failed: Array<{ canonical_code: string; company: string; ticker: string }>
  all_failed: boolean
  alert_count: number
  alert_text: string
}

export interface PiSkillOption {
  id: string
  label: string
  default: string
}

export interface AppConfig {
  ai_mode: string
  has_gemini_api_key: boolean
  gemini_api_key_masked: string
  gemini_model: string
  gemini_base_url: string
  t3_provider: string
  t3_model: string
  t3_options: Record<string, string>
  pi_provider?: string
  pi_model?: string
  pi_thinking?: LLMReasoningEffort
  pi_agent_config?: PiAgentConfig
  research_fastpath_config?: ResearchFastpathConfig
  capabilities?: DeskCapabilities
  extensions?: ExtensionsConfig
  needs_onboarding?: boolean
  llm_profiles: LLMProfilePublic[]
  default_profile_id: string
  task_routes: LLMTaskRoutes
  active_qa_profile_needs_key: boolean
  reader_prefs: ReaderPrefs
  filing_prefs: FilingPrefs
  llm_provider_templates: LLMProviderTemplate[]
  gemini_model_options: { id: string; label: string }[]
  t3_model_catalog: T3ProviderCatalog[]
  pi_model_catalog?: PiProviderCatalog[]
  pi_available_skills?: PiSkillOption[]
  pi_thinking_options?: LLMReasoningEffort[]
  wiki_presets: WikiPreset[]
  inbox_history_limit: number
  inbox_retention_limit: number
}

export interface WikiProfile {
  id: string
  name: string
  root_path: string
  entry_page: string
  schema_page: string
  agents_page: string
  log_page: string
  pinned_pages: string[]
  include_top: string[]
  linked_wiki_ids?: string[]
  sort_order: number
  exists: boolean
  has_zg_index: boolean
  page_count?: number
}

export interface WikiTreeNode {
  kind: 'dir' | 'file'
  name: string
  path: string
  title?: string
  page_type?: string
  updated?: string
  is_archived?: boolean
  count?: number
  collapsed_by_default?: boolean
  children?: WikiTreeNode[]
}

export interface WikiPinnedItem {
  path: string
  title: string
  page_type: string
}

export interface WikiTreeResponse {
  wiki: WikiProfile
  total_pages: number
  pinned_pages: WikiPinnedItem[]
  tree: WikiTreeNode[]
}

export interface WikiHeading {
  level: number
  text: string
  id: string
}

export interface WikiOutlink {
  raw_target: string
  resolved_path: string | null
  title: string
  anchor: string
  kind: string
  exists: boolean
}

export interface WikiBacklink {
  source_path: string
  source_title: string
  source_type: string
  snippet: string
  is_archived: boolean
  is_raw: boolean
  is_entry_page?: boolean
}

export interface WikiActivityItem {
  rel_path: string
  title: string
  page_type: string
  folder: string
  date: string
  action: 'create' | 'update'
  is_raw: boolean
  source: string
}

export interface WikiActivityDuplicate {
  rel_path: string
  title: string
  kind: 'body_identical' | 'wechat_url'
  detail: string
  matches: string[]
}

export interface WikiActivityResponse {
  today: string
  window_days: number
  window_start: string
  window_end: string
  today_total: number
  recent_total: number
  today_items: WikiActivityItem[]
  recent_items: WikiActivityItem[]
  today_duplicates: WikiActivityDuplicate[]
  sources_used: string[]
}

export interface WikiRelatedRef {
  name: string
  resolved_path: string | null
}

export interface WikiCrossLink {
  wiki_id: string
  wiki_name: string
  rel_path: string
  title: string
  page_type: string
  match_kind: 'explicit_backlink' | 'same_entity' | 'related_research'
  snippet: string
}

export interface WikiVerifiedEvent {
  by: string
  at: string
  is_human: boolean
  is_current: boolean
}

export interface WikiGeneratedMeta {
  by: string
  at?: string
}

export interface WikiPageMetadataResponse {
  wiki_id: string
  path: string
  changed: boolean
  committed: boolean
  description: string
  generated: WikiGeneratedMeta | null
  verified: WikiVerifiedEvent[]
  trust_tier: 'unverified' | 'machine-confirmed' | 'human-reviewed'
  has_trust_metadata: boolean
  verified_stale_after_edit: boolean
  latest_verified_by: string
  latest_verified_at: string
  stale_after: string
  stale_state: 'unset' | 'fresh' | 'stale' | 'malformed'
  is_stale: boolean
  days_until_stale: number | null
}

export interface WikiPageData {
  wiki_id: string
  rel_path: string
  stem: string
  title: string
  page_type: string
  tags: string[]
  created: string
  updated: string
  sources: string[]
  related_to: WikiRelatedRef[]
  frontmatter: Record<string, unknown>
  headings: WikiHeading[]
  processed_markdown: string
  raw_markdown: string
  outlinks: WikiOutlink[]
  backlinks: WikiBacklink[]
  cross_wiki_links?: WikiCrossLink[]
  is_archived: boolean
  is_raw: boolean
  is_entry_page?: boolean
  description?: string
  generated?: WikiGeneratedMeta | null
  verified?: WikiVerifiedEvent[]
  trust_tier?: 'unverified' | 'machine-confirmed' | 'human-reviewed'
  has_trust_metadata?: boolean
  verified_stale_after_edit?: boolean
  latest_verified_by?: string
  latest_verified_at?: string
  stale_after?: string
  stale_state?: 'unset' | 'fresh' | 'stale' | 'malformed'
  is_stale?: boolean
  days_until_stale?: number | null
}

export interface WikiActivityItem {
  rel_path: string
  title: string
  page_type: string
  folder: string
  date: string
  action: 'create' | 'update'
  is_raw: boolean
  source: string
}

export interface WikiActivityDuplicate {
  rel_path: string
  title: string
  kind: 'body_identical' | 'wechat_url'
  detail: string
  matches: string[]
}

export interface WikiActivityResponse {
  today: string
  window_days: number
  window_start: string
  window_end: string
  today_total: number
  recent_total: number
  today_items: WikiActivityItem[]
  recent_items: WikiActivityItem[]
  today_duplicates: WikiActivityDuplicate[]
  sources_used: string[]
}

export interface SearchPageHit {
  rel_path: string
  title: string
  stem: string
  page_type: string
  tags: string[]
  updated: string
  is_archived: boolean
  description?: string
}

export interface SearchContentHit {
  rel_path: string
  title: string
  page_type: string
  line_start: number
  line_end: number
  heading: string
  snippet: string
  engine: string
}

export interface FederatedSearchGroup {
  wiki_id: string
  wiki_name: string
  engine: string
  elapsed_ms: number
  page_hits: SearchPageHit[]
  content_hits: SearchContentHit[]
}

export interface WikiSearchResponse {
  query: string
  mode: string
  engine: string
  elapsed_ms: number
  page_hits: SearchPageHit[]
  content_hits: SearchContentHit[]
  federated_results?: FederatedSearchGroup[]
}

export interface QACitation {
  rel_path: string
  title: string
  page_type: string
  heading: string
  snippet: string
  engine?: string
  kind?: 'wiki' | 'filing' | 'cross_wiki' | 'research_report'
  tier?: string
  wiki_id?: string
  wiki_name?: string
}

export interface IrDownloadSuggestion {
  mode: 'prepare' | 'filings' | 'transcript'
  symbol: string
  code: string
  year: number | null
  filing_kind: string
  period: string
  include_bundle: boolean
  label: string
}

export interface IrInvestDbSummary {
  exists: boolean
  dir_name: string
  has_bundle: boolean
  bundle_periods: string[]
  disclosure_periods: string[]
  quote_periods: string[]
  has_db_md: boolean
}

export interface IrSuggestion {
  detected: boolean
  code?: string
  symbol?: string
  market?: string
  display_name?: string
  has_local_materials?: boolean
  has_invest_db?: boolean
  has_zg_index?: boolean
  filing_count?: number
  transcript_count?: number
  years_covered?: number[]
  missing_years?: number[]
  missing_transcript?: boolean
  sample_filings?: string[]
  sample_transcripts?: string[]
  invest_db_summary?: IrInvestDbSummary
  summary_text?: string
  suggested_download?: IrDownloadSuggestion | null
}

export interface IrDownloadJob {
  id: string
  code: string
  symbol: string
  mode: 'prepare' | 'filings' | 'transcript'
  year: number | null
  filing_kind: string
  period: string
  status: 'running' | 'done' | 'error' | 'cancelled'
  stage: string
  started_at: string
  finished_at: string | null
  log_tail: string
  error: string
  inventory: IrSuggestion | null
}

export interface QAVisual {
  id: string
  kind: 'html'
  title: string
  url: string
  source_name?: string
  height?: number
  created_at?: string
}

export interface QAMessageMeta {
  stage?: string
  started_at?: string
  finished_at?: string
  protocol?: string
  model?: string
  allow_web?: boolean
  has_gap?: boolean
  ir_codes?: string[]
  federated_wikis?: { id: string; name: string }[]
  visuals?: QAVisual[]
  gd_job_id?: string
  gd_base_url?: string
  queue_waiting?: number
  active_slots?: number
  total_slots?: number
  elapsed_sec?: number
  can_answer_now?: boolean
  tool_trace?: string[]
  answered_fast_override?: boolean
  used_fallback?: boolean
  fallback_reason?: string
  auth_expired?: boolean
  error_code?: string
  error?: string
  [key: string]: unknown
}

export interface QAMessage {
  id: string
  thread_id: string
  role: 'user' | 'assistant'
  content: string
  quote: string
  page_path: string
  citations: QACitation[]
  model_label: string
  status: string
  mode?: QAMode
  meta?: QAMessageMeta
  created_at: string
}

export interface ActiveQATask {
  message_id: string
  thread_id: string
  thread_title: string
  scope_type: 'wiki' | 'inbox' | 'filing' | 'research'
  scope_id: string
  page_path: string
  mode: QAMode
  status: string
  model_label: string
  meta: QAMessageMeta
  created_at: string
}

export interface QAThread {
  id: string
  scope_type: 'wiki' | 'inbox' | 'filing' | 'research'
  scope_id: string
  page_path: string
  title: string
  backend_id: string
  t3_thread_id: string | null
  t3_thread_link: string | null
  gd_conv_id?: string | null
  created_at: string
  updated_at: string
  message_count?: number
  messages?: QAMessage[]
}

export type InboxReviewStatus = 'pending' | 'ingested' | 'rejected'

export type InboxBatchAction = 'delete' | 'pin' | 'unpin' | 'set_status' | 'ingest'

export interface InboxBatchItemResult {
  doc_id: string
  status: 'ok' | 'skipped' | 'error'
  reason?: string
  doc?: InboxDoc
  run_id?: string
  wiki_id?: string
  target_paths?: string[]
}

export interface InboxBatchResponse {
  action: InboxBatchAction
  requested: number
  succeeded: number
  skipped: number
  failed: number
  results: InboxBatchItemResult[]
  deleted_ids?: string[]
  counts: InboxStatusCounts
}

export interface InboxStatusCounts {
  all: number
  pending: number
  ingested: number
  rejected: number
}

export interface InboxDoc {
  doc_id: string
  title: string
  format: 'markdown' | 'html'
  source_key: string | null
  source_hint: string | null
  thread_id: string | null
  thread_link: string | null
  question_count: number
  pinned: boolean
  byte_size: number
  created_at: number
  updated_at: number
  last_opened_at: number
  last_asked_at: number | null
  last_interacted_at: number
  review_status: InboxReviewStatus
  ingested_wiki_id: string
  ingested_run_id: string
  ingested_paths: string[]
  ingested_at: number | null
  ingest_meta?: Record<string, unknown> | null
  url_path: string
  raw_url: string
  markdown_content?: string | null
  context_text?: string
}

export type WritebackIntent = 'raw' | 'update_live' | 'new_topic'

export interface InboxIngestOverrides {
  intent?: WritebackIntent
  page_type?: string
  category?: string
  company?: string
  title?: string
  target_name?: string
  tags?: string[]
  summary?: string
}

export interface InboxIngestArchiveItem {
  kind: string
  source_rel_path: string
  archive_rel_path: string
  method: string
  new_rel_path: string
}

export interface InboxIngestWriteItem {
  action: string
  kind?: string
  intent?: string
  page_type?: string
  category?: string
  company?: string
  target_name?: string
  fixed_name?: string
  title: string
  target_rel_path: string
  description: string
  tags: string[]
}

export interface InboxIngestSkippedItem {
  label: string
  reason: string
}

export interface InboxIngestSelectableItem {
  id: string
  label: string
  title: string
  kind: string
  default_selected: boolean
  selectable: boolean
  target_rel_path: string
  archive_from_path: string
  archive_to_path: string
  reason: string
  char_count: number
}

export interface InboxIngestPlan {
  doc_id: string
  wiki_id: string
  wiki_name: string
  adapter: string
  strategy: 'declared_manifest' | 'invest_workup_bundle' | 'html_multipage_auto' | 'single_doc_auto' | string
  strategy_label: string
  mode: 'new_company' | 'update_existing' | 'manifest' | 'multipage_html' | 'single_doc' | string
  company: string
  symbol?: string
  period?: string
  as_of?: string
  summary_text: string
  can_customize_single: boolean
  items: InboxIngestSelectableItem[]
  to_archive: InboxIngestArchiveItem[]
  to_write: InboxIngestWriteItem[]
  skipped_items: InboxIngestSkippedItem[]
  single_defaults?: {
    intent: WritebackIntent
    page_type: string
    category: string
    company: string
    title: string
    target_name: string
    tags: string[]
    summary: string
  }
}

export interface WritebackDraft {
  title: string
  intent: WritebackIntent
  page_type: string
  category: string
  company: string
  target_name: string
  tags: string[]
  sources: string[]
  summary: string
  markdown: string
  preview_rel_path: string
}

export interface WritebackDraftResponse {
  adapter: string
  model_label: string
  draft: WritebackDraft
  warnings: string[]
}

export interface WritebackLintDelta {
  key: string
  label: string
  redline: boolean
  before: number
  after: number
  delta: number
  status: 'ok' | 'improved' | 'regressed'
}

export interface WritebackLintReport {
  engine: string
  total_pages_before: number
  total_pages_after: number
  deltas: WritebackLintDelta[]
  regressed: boolean
  regressions: WritebackLintDelta[]
  details_after: Record<string, unknown>
  after_revert?: Record<string, unknown>
}

export interface WritebackRun {
  id: string
  wiki_id: string
  thread_id: string
  message_id: string
  intent: WritebackIntent | string
  title: string
  commit_before: string
  commit_after: string
  revert_commit: string
  target_paths: string[]
  draft: Partial<WritebackDraft>
  diff_summary: string
  lint_report: Partial<WritebackLintReport>
  status: 'pending' | 'running' | 'committed' | 'reverted' | 'failed' | 'no_changes'
  error: string | null
  created_at: string
  updated_at: string
}

export type FilingMaterialKind = 'pdf' | 'transcript' | 'report'

export interface FilingMaterialItem {
  rel_path: string
  name: string
  title: string
  code: string
  kind: FilingMaterialKind
  ext: string
  size_bytes: number
  mtime: number
  has_markdown?: boolean
}

export interface DeferredFilingSection {
  id: string
  pages: string
  title: string
  tier: 'A' | 'B' | 'C' | string
}

export interface FilingQueueProgress {
  pending: boolean
  done_pages: number
  total_pages: number
  is_urgent: boolean
  active_status: string
  task_ids: string[]
}

export interface FilingMarkdownResponse {
  path: string
  md_path: string | null
  content: string
  source: 'sibling_md' | 'mineru' | 'mineru_section' | 'queued_priority' | 'sibling_txt' | 'pymupdf_fallback' | 'direct_file' | string
  page_count: number
  effective_tier?: string | null
  cached?: boolean
  deferred_sections?: DeferredFilingSection[]
  queue_progress?: FilingQueueProgress | null
}

export interface PageMaterialsResponse {
  entity_path: string
  entity_title: string
  matched_codes: string[]
  materials: FilingMaterialItem[]
}

export interface FilingCatalogCompany {
  code: string
  label: string
  pdf_count: number
  transcript_count: number
  report_count: number
  files: FilingMaterialItem[]
}

export interface FilingTocItem {
  level: number
  title: string
  page: number
}

export interface FilingCoreSection {
  id: string
  label: string
  title: string
  page: number
}

export interface FilingMetaResponse {
  path: string
  kind: FilingMaterialKind
  matched_entity_path?: string
  matched_entity_title?: string
  page_count: number
  toc: FilingTocItem[]
  core_sections: FilingCoreSection[]
  recommended_prepass_pages: number[]
}

export type FilingAnnotationCategory = 'corroborate' | 'falsify' | 'drift' | 'risk'

export interface FilingHighlightRect {
  x: number
  y: number
  w: number
  h: number
}

export interface FilingAnnotation {
  id: string
  wiki_id: string
  entity_path: string
  filing_path: string
  page_number: number
  quote: string
  locator: {
    matched?: boolean
    rects?: FilingHighlightRect[]
  }
  reason: string
  category: FilingAnnotationCategory
  echoes_wiki_paths: string[]
  source_mode: 'pre_pass' | 'on_demand' | 'full_scan'
  created_at: string
}

export interface FilingPageScanRecord {
  page_number: number
  source_mode: string
  model_label: string
  annotation_count: number
  status: 'ok' | 'empty' | 'error'
  error_msg: string
  scanned_at: string
}

export interface FilingScanSummary {
  total_pages: number
  ok_pages: number
  empty_pages: number
  error_pages: number
  pending_pages: number
  annotation_count: number
  coverage_pct: number
}

export interface FilingScanJob {
  wiki_id: string
  entity_path: string
  filing_path: string
  total_pages: number
  target_pages: number
  completed_pages: number
  failed_pages: number
  annotations_added: number
  running: boolean
  cancelled: boolean
  force: boolean
  retry_failed_only: boolean
  concurrency: number
  last_error: string
  started_at: string
  finished_at: string | null
}

export interface FilingAnnotationsResponse {
  resolved_entity_path?: string
  total_pages?: number
  annotations: FilingAnnotation[]
  scanned_pages: number[]
  page_scans?: FilingPageScanRecord[]
  inflight_pages: number[]
  summary?: FilingScanSummary
  job?: FilingScanJob | null
  active_model_label?: string
  active_protocol?: string
}

export interface FilingPrepassResponse {
  queued_pages: number[]
  inflight_pages: number[]
  scanned_pages: number[]
}

// ---------- AI Desk: Auth Guard, Radar, VIC, Intent, Research Runs, Curator ----------

export interface AgentAuthStatus {
  provider: string
  status: 'ok' | 'expiring_soon' | 'expired' | 'unconfigured'
  cli_status?: string
  requires_oauth?: boolean
  remaining_hours: number | null
  expires_at: string | null
  last_reauth_at?: string | null
  fallback_provider: string
  fallback_model: string
  reauth_available: boolean
  message: string
  checked_at: string
}

export interface AgentReauthJob {
  ok: boolean
  job_id: string
  provider: string
  mode: 'local_browser' | 'remote_url'
  status: 'starting' | 'running' | 'waiting_user' | 'done' | 'error'
  auth_url: string
  user_code: string
  message: string
  started_at: string
  finished_at: string | null
  error: string
}

export interface DataQualityItem {
  footnote_no?: number
  field: string
  field_label?: string
  period?: string
  severity: 'blocking' | 'warning' | 'info' | string
  reason_code: 'missed_extract' | 'undisclosed' | 'basis_anomaly' | 'industry_na' | string
  reason_zh?: string
  affected_rings?: string[]
  affected_tables?: string[]
  action?: string
}

export interface DataQualitySummary {
  grade: 'green' | 'yellow' | 'red' | string
  badge: string
  gate_passed: boolean
  headline?: string
  summary_counts?: {
    blocking?: number
    warning?: number
    info?: number
    by_reason?: Record<string, number>
  }
  report_path?: string
  auto_reprepared?: boolean
  sanity_checks?: { id: string; name: string; status: string; period?: string; detail?: string }[]
  items?: DataQualityItem[]
}

export interface RecentResearchItem {
  id: string
  source: 'local' | 'geminidock'
  run_id: string
  symbol: string
  company_dir: string
  company_name: string
  period: string
  as_of: string
  engine: 'hybrid' | 'geminidock' | 'pi' | string
  model: string
  status: string
  current_step?: string
  l0_passed: boolean | null
  data_quality?: DataQualitySummary | null
  risk_gate?: RiskGateSnapshot | null
  created_at: string
  updated_at: string
  archive_dir: string
  companion_doc_id?: string
  wiki_publish?: unknown
}

export interface EarningsReminderItem {
  ticker: string
  canonical_code: string
  name: string
  tier: string
  period: string
  next_report: string
  days_delta: number
  source: string
  status: 'due_pending' | 'upcoming' | 'scheduled' | 'done'
  matched_run_id: string
}

export interface VicOpportunityItem {
  id: string
  run_id: string
  run_date: string
  ticker: string
  canonical_symbol: string
  workup_symbol: string
  name: string
  company_cn: string
  idea_date: string
  author: string
  side: string
  link: string
  one_liner: string
  verdict: string
  reason: string
  why_author: string
  market: string
  exchange: string
  workup_eligible: boolean
  ineligible_reason: string
  top_l1_to_verify: string
  vault_match: string
  five_q: Record<string, string>
}

export type VicPriority = 'pinned' | 'P1' | 'P2' | 'P3'
export type VicBucket = 'actionable' | 'filtered' | 'short_vault' | 'ignored'

export interface VicCatalogCounts {
  total: number
  actionable: number
  yes_3market: number
  pending_actionable: number
  filtered: number
  short_vault: number
  ignored: number
}

export interface VicCatalogItem {
  id: string
  run_id: string
  ticker: string
  canonical_symbol: string
  workup_symbol: string
  name: string
  company_cn: string
  idea_date: string
  fetched_day: string
  author: string
  side: string
  link: string
  chars: number
  market: string
  exchange: string
  workup_eligible: boolean
  ineligible_reason: string
  in_vault: boolean
  deep_file: string
  verdict: string
  verdict_date: string
  one_liner: string
  why_author: string
  reason: string
  excerpt: string
  top_l1_to_verify: string
  five_q: Record<string, string>
  bucket: VicBucket
  effective_priority: VicPriority
  priority_source: 'user' | 'ai' | 'auto'
  user_priority: '' | VicPriority
  ignored: boolean
  note: string
  ai_screened_at: string
  ai_model: string
}

export interface VicScreenJob {
  job_id: string
  status: 'running' | 'done' | 'error'
  total: number
  completed: number
  failed: number
  current_id: string
  current_ticker: string
  idea_ids: string[]
  results: { idea_id: string; ticker: string; verdict: string; suggested_priority: string; company_cn: string }[]
  errors: { idea_id: string; ticker: string; error: string }[]
  message: string
  created_at: string
  finished_at: string
}

export interface VicCatalogResponse {
  counts: VicCatalogCounts
  items: VicCatalogItem[]
  active_job: VicScreenJob | null
  latest_run_id: string
  latest_run_date: string
  batches: { run_id: string; run_date: string; verdict_counts: Record<string, number>; digest_available: boolean }[]
}

export interface VicItemDetail {
  item: VicCatalogItem
  original_markdown: string
  truncated: boolean
  deep_markdown: string
}

export interface DeskRadarResponse {
  recent_research: RecentResearchItem[]
  waiting_human_runs?: ResearchRunRecord[]
  earnings: {
    explicit_alerts: EarningsReminderItem[]
    calendar_items: EarningsReminderItem[]
    tracking_available: boolean
    as_of?: string
  }
  vic: {
    latest_run_id: string
    latest_run_date: string
    verdict_counts: Record<string, number>
    digest_available: boolean
    yes_items: VicOpportunityItem[]
    non_3market_yes: VicOpportunityItem[]
    batches: { run_id: string; run_date: string; verdict_counts: Record<string, number>; digest_available: boolean }[]
    quick_files: { name: string; date: string }[]
    counts?: VicCatalogCounts
    top_items?: VicCatalogItem[]
    library_total?: number
    catalog_available?: boolean
  }
  auth_status: AgentAuthStatus
  geminidock_health: {
    enabled?: boolean
    online: boolean
    active_total: number
    total_slots: number
    waiting_count: number
  }
  knowledge_loop?: KnowledgeLoopRadarSummary
}

export interface VicDigestDetail {
  run_id: string
  run_date: string
  verdict_counts: Record<string, number>
  yes_items: VicOpportunityItem[]
  non_3market_yes: VicOpportunityItem[]
  digest_markdown: string
}

export interface ArchiveReportDoc {
  key: 'summary' | '3r' | 'risk' | 'teardown' | 'l2_blind' | 'other' | string
  label: string
  filename: string
  rel_path: string
  content: string
  char_count: number
}

export interface ArchiveRunReports {
  run_id: string
  symbol: string
  company_dir: string
  company_name: string
  period: string
  as_of: string
  model: string
  l0_passed: boolean | null
  data_quality?: DataQualitySummary | null
  risk_gate?: RiskGateSnapshot | null
  archive_dir: string
  reports: ArchiveReportDoc[]
}

export interface ResearchFlowStepOption {
  key: 'prep' | '3r' | 'risk' | 'teardown' | 'l2_blind' | 'auto_notify'
  label: string
  desc: string
  default_selected: boolean
}

export interface ExistingAnalysisHint {
  run_id: string
  source: 'local' | 'geminidock'
  period: string
  as_of: string
  days_ago: number | null
  engine: string
  l0_passed: boolean | null
  covered_steps: string[]
  prev_skill_versions: Record<string, string>
  current_skill_versions: Record<string, string>
  version_known: boolean
  skill_changed: boolean
  changed_skills: string[]
  recommend_skip: boolean
  message: string
}

export interface ResearchDraftPlan {
  symbol: string
  canonical_code: string
  company_name: string
  period: string
  intent_kind: 'precise' | 'broad' | 'vic'
  selected_steps: string[]
  available_steps: ResearchFlowStepOption[]
  recommended_engine: 'hybrid' | 'geminidock' | 'pi'
  available_engines?: ('hybrid' | 'geminidock' | 'pi')[]
  gemini_dock_enabled?: boolean
  pi_model_label?: string
  engine_note: string
  skill_versions?: Record<string, string>
  existing_analysis?: ExistingAnalysisHint | null
}

export interface DeskIntentResponse {
  kind: 'general_qa' | 'research_precise' | 'research_broad'
  query: string
  reason: string
  draft_plan: ResearchDraftPlan | null
}

export interface ResearchStepRecord {
  id: string
  run_id: string
  step_key: string
  label: string
  status: 'pending' | 'running' | 'done' | 'error' | 'skipped' | 'cancelled'
  report_path: string
  l0_passed: boolean | null
  l0_report: Record<string, unknown>
  log_tail: string
  started_at: string | null
  finished_at: string | null
}

export interface RiskGateSnapshot {
  evaluated_at?: string
  passed?: boolean
  signal?: 'green' | 'yellow' | 'red'
  badge?: string
  tier_code?: 'low' | 'medium' | 'medium_high' | 'high' | 'exclude' | 'unknown'
  tier_label?: string
  headline?: string
  l0_passed?: boolean
  red_flags?: string[]
  top_doubt?: string
  report_path?: string
  auto_pass_tiers?: string[]
}

export interface ResearchBatchRecord {
  id: string
  title: string
  scope: string
  rings: string[]
  engine: string
  topology: string
  concurrency: number
  status: 'running' | 'waiting_human' | 'done' | 'partial_error' | 'cancelled'
  total_count: number
  done_count: number
  waiting_count: number
  error_count: number
  run_ids: string[]
  created_at: string
  updated_at: string
  finished_at: string | null
}

export interface ResearchFastpathConfig {
  default_engine: string
  topology: string
  quota_policy: 'speed_first' | 'balanced' | 'quota_save'
  provider: string
  fallback_chain: Array<{
    id: string
    engine: string
    provider: string
    quota_pool: string
    enabled: boolean
    max_company_concurrency: number
    max_llm_concurrency: number
    circuit_breaker: { fail_threshold: number; cooldown_sec: number }
  }>
  ring_models: Record<string, { model: string; thinking: string; timeout_sec: number }>
  risk_gate_auto_pass_tiers: string[]
  require_l0_for_gate_pass: boolean
  company_concurrency: number
  llm_concurrency: number
  rate_limit_max_retries: number
  max_autofix_retries: number
  brief_max_bytes: number
}

export interface QuotaStatsResponse {
  days: number
  group_by: string
  quota_policy: string
  pools: Record<string, {
    run_count: number
    ring_count: number
    total_wall_ms: number
    avg_wall_ms: number
    rate_limit_hits: number
    fallback_count: number
  }>
  daily: Record<string, Record<string, unknown>>
  circuit_breakers: Array<{
    id: string
    engine: string
    provider: string
    quota_pool: string
    enabled: boolean
    status: 'closed' | 'open' | 'half_open'
    remaining_cooldown_sec: number
    consecutive_failures: number
    last_reason: string
  }>
}

export interface ResearchRunRecord {
  id: string
  symbol: string
  canonical_code: string
  company_name: string
  period: string
  user_prompt: string
  intent_kind: string
  steps: string[]
  engine: 'pi_fastpath' | 'hybrid' | 'geminidock' | 'pi'
  status: 'running' | 'waiting_human' | 'done' | 'done_gated' | 'error' | 'cancelled'
  current_step: string
  gd_job_id: string
  pi_session_id: string
  work_dir: string
  archive_dir: string
  l0_summary: Record<string, unknown>
  batch_id?: string
  topology?: string
  risk_gate?: RiskGateSnapshot
  human_decision?: Record<string, unknown>
  timing?: Record<string, unknown>
  error: string
  created_at: string
  updated_at: string
  finished_at: string | null
  step_records?: ResearchStepRecord[]
}

export interface CuratorPrefs {
  enabled: boolean
  mode: 'inbox_review' | 'auto_apply'
  target_wiki_id: string
  min_messages: number
  schedule_hint: string
}

export interface CuratorRunRecord {
  id: string
  trigger: string
  mode: string
  scanned_threads: number
  extracted_count: number
  items: Record<string, unknown>[]
  status: string
  error: string
  created_at: string
  finished_at: string | null
}

export interface CuratorStatusResponse {
  prefs: CuratorPrefs
  recent_runs: CuratorRunRecord[]
  pending_thread_count: number
}

// ---------- Knowledge OS v2.0 (Phase 1–3) ----------

export type InboxChannel = 'sprout' | 'mature' | 'curate' | 'conflict' | 'primary_watch' | 'external'
export type TriageNovelty = 'incremental' | 'duplicate' | 'conflict'
export type TriageRecommendedAction = 'merge_live' | 'new_concept' | 'keep_raw' | 'discard'
export type KnowledgeCardKind = 'concept' | 'entity_verdict' | 'research' | 'topic_people' | 'unmined_spark'
export type KnowledgeCardVerdict = 'normal' | 'useful' | 'dismissed'
export type LoopJobKey = 'daily_sprout' | 'nightly_curate' | 'cluster_mature' | 'conflict_scan' | 'primary_watch'

export interface InboxChannelCounts {
  all: number
  sprout: number
  mature: number
  curate: number
  conflict: number
  primary_watch?: number
  external: number
}

export interface TriageRelatedPage {
  wiki_id: string
  rel_path: string
  title: string
  page_type: string
  relation: 'corroborate' | 'conflict' | 'extend'
  snippet: string
}

export interface TriageMatchedQuestion {
  id: string
  title: string
  company: string
  score: number
}

export interface InboxTriageResult {
  propositions: string[]
  topic_cluster: string
  novelty: TriageNovelty
  related_pages: TriageRelatedPage[]
  matched_questions: TriageMatchedQuestion[]
  recommended_action: TriageRecommendedAction
  recommended_target: string
  checked_at: string
  wiki_id: string
}

export interface KnowledgeCardNote {
  id: string
  scope_type: 'wiki' | 'inbox'
  wiki_id: string
  target_id: string
  note_kind: 'append' | 'counter'
  content: string
  status: 'open' | 'merged' | 'archived'
  meta: {
    quote?: string
    suggested_question?: string
    evidence?: { rel_path: string; title: string; wiki_id: string }[]
    [key: string]: unknown
  }
  created_at: string
  updated_at: string
}

export interface KnowledgeCardItemData {
  wiki_id: string
  wiki_name: string
  is_linked: boolean
  rel_path: string
  title: string
  kind: KnowledgeCardKind
  page_type: string
  is_unclassified: boolean
  updated: string
  created: string
  summary: string
  tags: string[]
  topic_cluster: string
  verdict: KnowledgeCardVerdict
  manual_use_count: number
  rag_hit_count: number
  backlink_count: number
  outlet_score: number
  applicable_targets: string[]
  last_sprouted_at: string
  last_used_at: string
  open_note_count: number
  relation_reason?: string
  description?: string
  trust_tier?: 'unverified' | 'machine-confirmed' | 'human-reviewed'
  has_trust_metadata?: boolean
  verified_stale_after_edit?: boolean
  stale_after?: string
  stale_state?: 'unset' | 'fresh' | 'stale' | 'malformed'
  is_stale?: boolean
  days_until_stale?: number | null
}

export interface WikiCardsResponse {
  wiki_id: string
  total_cards: number
  total_active: number
  unclassified_spark_count: number
  clusters: { name: string; count: number }[]
  cards: KnowledgeCardItemData[]
}

export interface KnowledgeQuestionItem {
  id: string
  title: string
  detail: string
  source_type: string
  source_ref: string
  company: string
  topic_cluster: string
  status: 'open' | 'answered' | 'archived'
  linked_docs: string[]
  answer_note: string
  created_at: string
  updated_at: string
}

export interface LoopJobConfig {
  enabled: boolean
  time: string
  max_items: number
  last_run_date: string
  scope?: 'holdings' | 'all'
  enable_ir_web?: boolean
  lookback_days?: number
}

export interface LoopSchedulerPrefs {
  enabled: boolean
  target_wiki_id: string
  cooldown_days: number
  jobs: Record<LoopJobKey, LoopJobConfig>
}

export interface LoopJobRunRecord {
  id: string
  job_key: LoopJobKey | string
  trigger: string
  run_date: string
  status: string
  summary: string
  created_count: number
  items: Record<string, unknown>[]
  error: string
  started_at: string
  finished_at: string
}

export interface LoopSchedulerStatusResponse {
  prefs: LoopSchedulerPrefs
  recent_runs: LoopJobRunRecord[]
}

export interface StaleWikiPageItem {
  wiki_id: string
  wiki_name: string
  rel_path: string
  title: string
  page_type: string
  description: string
  stale_after: string
  stale_state: 'stale' | 'malformed'
  days_until_stale: number | null
  trust_tier: 'unverified' | 'machine-confirmed' | 'human-reviewed'
  verified_stale_after_edit: boolean
  updated: string
}

export interface KnowledgeLoopRadarSummary {
  open_questions: KnowledgeQuestionItem[]
  daily_cards: KnowledgeCardItemData[]
  inbox_channel_counts: InboxChannelCounts
  unclassified_spark_count: number
  scheduler_enabled: boolean
  stale_pages?: StaleWikiPageItem[]
  stale_page_count?: number
  reverify_needed_count?: number
}
