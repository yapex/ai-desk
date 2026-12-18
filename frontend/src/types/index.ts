export type LLMProtocol = 't3' | 'gemini_dock' | 'openai_compatible' | 'anthropic' | 'gemini'
export type LLMTaskSlot = 'qa' | 'writeback' | 'annotate'
export type LLMReasoningEffort = '' | 'none' | 'low' | 'medium' | 'high'
export type ReaderTheme = 'warm' | 'clean' | 'dark'

export interface LLMProviderTemplate {
  id: string
  label: string
  protocol: LLMProtocol
  base_url: string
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
  qa: string | null
  writeback: string | null
  annotate: string | null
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

export interface AppConfig {
  ai_mode: string
  has_gemini_api_key: boolean
  gemini_api_key_masked: string
  gemini_model: string
  gemini_base_url: string
  t3_provider: string
  t3_model: string
  t3_options: Record<string, string>
  llm_profiles: LLMProfilePublic[]
  default_profile_id: string
  task_routes: LLMTaskRoutes
  active_qa_profile_needs_key: boolean
  reader_prefs: ReaderPrefs
  llm_provider_templates: LLMProviderTemplate[]
  gemini_model_options: { id: string; label: string }[]
  t3_model_catalog: T3ProviderCatalog[]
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
}

export interface WikiRelatedRef {
  name: string
  resolved_path: string | null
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
  is_archived: boolean
  is_raw: boolean
}

export interface SearchPageHit {
  rel_path: string
  title: string
  stem: string
  page_type: string
  tags: string[]
  updated: string
  is_archived: boolean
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

export interface WikiSearchResponse {
  query: string
  mode: string
  engine: string
  elapsed_ms: number
  page_hits: SearchPageHit[]
  content_hits: SearchContentHit[]
}

export interface QACitation {
  rel_path: string
  title: string
  page_type: string
  heading: string
  snippet: string
  engine: string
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
  created_at: string
}

export interface QAThread {
  id: string
  scope_type: 'wiki' | 'inbox'
  scope_id: string
  page_path: string
  title: string
  backend_id: string
  t3_thread_id: string | null
  t3_thread_link: string | null
  created_at: string
  updated_at: string
  message_count?: number
  messages?: QAMessage[]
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
  url_path: string
  raw_url: string
  markdown_content?: string | null
  context_text?: string
}
