import { useEffect, useState } from 'react'
import {
  AlertCircle,
  CheckCircle2,
  Cpu,
  Database,
  FileSpreadsheet,
  KeyRound,
  Loader2,
  Moon,
  Plug,
  Plus,
  RefreshCw,
  Route,
  Sparkles,
  Star,
  Trash2,
  X,
} from 'lucide-react'
import { api } from '../api/client'
import { CURRENT_APP_BUILD, checkForAppUpdate } from '../utils/pwaUpdate'
import { LoopSchedulerSection } from './LoopSchedulerSection'
import type {
  AgentAuthStatus,
  AppConfig,
  CuratorPrefs,
  CuratorStatusResponse,
  ExtensionProbeResult,
  ExtensionsConfig,
  ExtensionServiceKey,
  FilingAnnotationCategory,
  FilingPrefs,
  FilingScanMode,
  LLMProtocol,
  LLMProviderTemplate,
  LLMReasoningEffort,
  LLMTaskRoutes,
  LLMTaskSlot,
  PiAgentConfig,
  QuotaStatsResponse,
  ResearchFastpathConfig,
  WikiProfile,
} from '../types'
import {
  buildConfigSavePayload,
  filterVisibleTemplates,
  partitionSettingsProfiles,
  sanitizeTaskRoutes,
  SELECTABLE_PROTOCOLS,
  type DraftProfile,
} from '../utils/settingsProfiles'

interface SettingsModalProps {
  config: AppConfig
  wikis: WikiProfile[]
  initialTab?: 'backends' | 'routing' | 'filings' | 'wikis' | 'agent' | 'extensions'
  onClose: () => void
  onUpdated: (cfg: AppConfig) => void
  onWikisUpdated: () => Promise<void>
}

const PROTOCOL_LABELS: Record<LLMProtocol, string> = {
  pi: '专属 Pi Agent（本机隔离）',
  t3: 'T3 Code（旧版兼容）',
  gemini_dock: 'GeminiDock（本机 Gemini.app）',
  openai_compatible: 'OpenAI 兼容',
  anthropic: 'Anthropic Claude',
  gemini: 'Gemini 原生',
}

const PROTOCOL_SHORT: Record<LLMProtocol, string> = {
  pi: 'Pi',
  t3: 'T3',
  gemini_dock: 'GDock',
  openai_compatible: 'OAI',
  anthropic: 'Claude',
  gemini: 'Gemini',
}

const REASONING_EFFORT_OPTIONS: { value: LLMReasoningEffort; label: string }[] = [
  { value: '', label: '模型默认' },
  { value: 'none', label: '关闭思考 · 极速' },
  { value: 'low', label: '轻度' },
  { value: 'medium', label: '中度' },
  { value: 'high', label: '深度' },
]

const PI_THINKING_CHOICES: { value: LLMReasoningEffort; label: string }[] = [
  { value: 'off', label: 'off · 关闭思考（最快）' },
  { value: 'minimal', label: 'minimal · 极简' },
  { value: 'low', label: 'low · 轻度' },
  { value: 'medium', label: 'medium · 中度' },
  { value: 'high', label: 'high · 深度' },
  { value: 'xhigh', label: 'xhigh · 极深（推荐备料）' },
  { value: 'max', label: 'max · 最高' },
]

const DEFAULT_PI_AGENT_LOCAL: PiAgentConfig = {
  provider: 'google-ai-ultra',
  model: 'gemini-helium',
  thinking: 'xhigh',
  base_url: '',
  api_style: 'openai-completions',
  has_api_key: false,
  api_key_masked: '',
  fallback_provider: 'magpie',
  fallback_model: 'google/models/gemini-4-helium',
  auto_fallback: true,
  skills: ['invest-shared', 'data-pipeline', '3r-framework', 'risk-scan', 'earnings-teardown'],
  read_only_tools_for_qa: true,
  heartbeat_timeout_sec: 180,
}

const WEB_RESEARCH_PROTOCOLS = new Set<LLMProtocol>(['gemini_dock', 'pi', 'gemini'])

const TASK_ROUTE_META: { slot: LLMTaskSlot; title: string; desc: string }[] = [
  {
    slot: 'overview',
    title: '快速预整合（⌘K 首答）',
    desc: '推荐使用响应快的模型（留空则自动跟随默认后端）：回车 1–2s 盘点库内已有记录并显式诊断缺口',
  },
  {
    slot: 'qa',
    title: '库内深度追问 (Phase 1)',
    desc: '围绕当前页、全库笔记或财报原文展开多轮讨论的默认后端',
  },
  {
    slot: 'research',
    title: '外网深挖研究（联网查证）',
    desc: '支持 GeminiDock / 专属 Pi Agent / Gemini 原生等具备深度检索能力的后端，默认异步排队不阻塞阅读',
  },
  {
    slot: 'writeback',
    title: '合规写回与整场研究沉淀 (Phase 2)',
    desc: '按库 SCHEMA / wiki.py 提炼整场研究或单条问答并执行 Lint 体检与 Diff 审查的后端',
  },
  {
    slot: 'annotate',
    title: '原始财报 PDF 辅助划线 (Phase 3)',
    desc: '滑动窗口预标与全篇扫描财报 PDF 对照卡片的后端',
  },
]

const DEFAULT_FILING_PREFS_LOCAL: FilingPrefs = {
  scan_mode: 'sliding_window',
  auto_prepass: true,
  lookahead_pages: 5,
  include_core_sections: true,
  concurrency: 4,
  max_annotations_per_page: 4,
  min_page_chars: 60,
  default_categories: ['corroborate', 'falsify', 'drift', 'risk'],
}

const FILING_SCAN_MODE_OPTIONS: {
  id: FilingScanMode
  title: string
  desc: string
}[] = [
  {
    id: 'sliding_window',
    title: '滑动窗口提前预标（推荐日常精读）',
    desc: '打开与翻页时自动从当前页向后提前划线 N 页（默认 5 页），翻到即亮',
  },
  {
    id: 'full_doc_on_open',
    title: '打开即全篇扫描（测试验收 / 深度研读）',
    desc: '打开未完备财报后自动并发扫描全篇所有页码，生成完整覆盖热力图',
  },
  {
    id: 'manual',
    title: '仅手动划线',
    desc: '不自动预标，仅响应「划本页」或「全篇划线」主动触发',
  },
]

const FILING_CATEGORY_OPTIONS: { id: FilingAnnotationCategory; label: string }[] = [
  { id: 'corroborate', label: '印证' },
  { id: 'falsify', label: '证伪' },
  { id: 'drift', label: '口径漂移' },
  { id: 'risk', label: '风险提示' },
]

export function SettingsModal({
  config,
  wikis,
  initialTab = 'backends',
  onClose,
  onUpdated,
  onWikisUpdated,
}: SettingsModalProps) {
  const [initialPartition] = useState(() => partitionSettingsProfiles(config))
  const [tab, setTab] = useState<'backends' | 'routing' | 'filings' | 'wikis' | 'agent' | 'extensions'>(initialTab)
  const [extensions, setExtensions] = useState<ExtensionsConfig | null>(() => config.extensions || null)
  const [extDraftUrls, setExtDraftUrls] = useState<Record<ExtensionServiceKey, string>>(() => ({
    mineru: config.extensions?.mineru?.url || 'http://host.docker.internal:8792',
    gemini_dock: config.extensions?.gemini_dock?.url || 'http://host.docker.internal:8790',
    magpie: config.extensions?.magpie?.url || 'http://host.docker.internal:3425/v1',
  }))
  const [extSaving, setExtSaving] = useState<Record<string, boolean>>({})
  const [extProbes, setExtProbes] = useState<Record<string, ExtensionProbeResult | { loading: true }>>({})
  const [authStatus, setAuthStatus] = useState<AgentAuthStatus | null>(null)
  const [reauthBusy, setReauthBusy] = useState(false)
  const [curatorStatus, setCuratorStatus] = useState<CuratorStatusResponse | null>(null)
  const [curatorBusy, setCuratorBusy] = useState(false)
  const [piApiKeyInput, setPiApiKeyInput] = useState('')
  const [piClearApiKey, setPiClearApiKey] = useState(false)
  const [piAgentConfig, setPiAgentConfig] = useState<PiAgentConfig>(() => ({
    ...DEFAULT_PI_AGENT_LOCAL,
    ...(config.pi_agent_config || {}),
    skills: [...(config.pi_agent_config?.skills || DEFAULT_PI_AGENT_LOCAL.skills)],
  }))
  const [fastpathConfig, setFastpathConfig] = useState<ResearchFastpathConfig | null>(
    () => config.research_fastpath_config || null
  )
  const [quotaStats, setQuotaStats] = useState<QuotaStatsResponse | null>(null)

  useEffect(() => {
    if (tab !== 'agent') return
    void api.getAgentAuthStatus().then(setAuthStatus).catch(() => {})
    void api.getCuratorStatus().then(setCuratorStatus).catch(() => {})
    void api.getResearchQuotaStats(14).then(setQuotaStats).catch(() => {})
  }, [tab])

  useEffect(() => {
    if (tab !== 'extensions') return
    void api
      .getExtensions()
      .then((res) => {
        setExtensions(res.extensions)
        setExtDraftUrls({
          mineru: res.extensions.mineru.url,
          gemini_dock: res.extensions.gemini_dock.url,
          magpie: res.extensions.magpie.url,
        })
      })
      .catch((err) => {
        setMessage({ text: err instanceof Error ? err.message : '加载放大器状态失败', isError: true })
      })
  }, [tab])
  const [profiles, setProfiles] = useState<DraftProfile[]>(() => initialPartition.profiles)
  const [defaultProfileId, setDefaultProfileId] = useState<string>(config.default_profile_id)
  const [taskRoutes, setTaskRoutes] = useState<LLMTaskRoutes>(() =>
    sanitizeTaskRoutes(config.task_routes, initialPartition.profiles)
  )
  const [filingPrefs, setFilingPrefs] = useState<FilingPrefs>(() => ({
    ...DEFAULT_FILING_PREFS_LOCAL,
    ...(config.filing_prefs || {}),
  }))
  const [selectedId, setSelectedId] = useState<string>(
    config.default_profile_id || initialPartition.profiles[0]?.id || ''
  )
  const [showTemplates, setShowTemplates] = useState(false)

  const [fetchedModels, setFetchedModels] = useState<Record<string, { id: string; label: string }[]>>({})
  const [fetchingModels, setFetchingModels] = useState(false)
  const [testingConn, setTestingConn] = useState(false)
  const [testResult, setTestResult] = useState<{
    ok: boolean
    latency_ms: number
    reply_preview: string
    error: string | null
  } | null>(null)

  const [saving, setSaving] = useState(false)
  const [message, setMessage] = useState<{ text: string; isError?: boolean } | null>(null)

  // Wiki mount form state
  const [newWikiName, setNewWikiName] = useState('')
  const [newWikiRoot, setNewWikiRoot] = useState('')
  const [newWikiEntry, setNewWikiEntry] = useState('index.md')
  const [newWikiSchema, setNewWikiSchema] = useState('SCHEMA.md')
  const [wikiSaving, setWikiSaving] = useState(false)
  const [linkingWikiId, setLinkingWikiId] = useState<string | null>(null)
  const [checkingUpdate, setCheckingUpdate] = useState(false)

  useEffect(() => {
    if (!profiles.some((p) => p.id === selectedId) && profiles[0]) {
      setSelectedId(profiles[0].id)
    }
  }, [profiles, selectedId])

  useEffect(() => {
    setTestResult(null)
  }, [selectedId])

  const selected = profiles.find((p) => p.id === selectedId) || profiles[0]
  const templates = filterVisibleTemplates(config.llm_provider_templates)
  const piCatalog = config.pi_model_catalog || []
  const piSkills = config.pi_available_skills || []

  const patchSelected = (patch: Partial<DraftProfile>) => {
    if (!selected) return
    setProfiles((prev) => prev.map((p) => (p.id === selected.id ? { ...p, ...patch } : p)))
    if (selected.id === 'builtin-pi' || selected.protocol === 'pi') {
      setPiAgentConfig((prev) => ({
        ...prev,
        provider: patch.provider !== undefined ? patch.provider : prev.provider,
        model: patch.model !== undefined ? patch.model : prev.model,
        thinking: patch.reasoning_effort !== undefined ? patch.reasoning_effort : prev.thinking,
      }))
    }
  }

  const patchPiConfig = (patch: Partial<PiAgentConfig>) => {
    setPiAgentConfig((prev) => ({ ...prev, ...patch }))
    if (patch.provider !== undefined || patch.model !== undefined || patch.thinking !== undefined) {
      setProfiles((prev) =>
        prev.map((p) =>
          p.id === 'builtin-pi' || (p.protocol === 'pi' && !prev.some((x) => x.id === 'builtin-pi'))
            ? {
                ...p,
                provider: patch.provider !== undefined ? patch.provider : p.provider,
                model: patch.model !== undefined ? patch.model : p.model,
                reasoning_effort: patch.thinking !== undefined ? patch.thinking : p.reasoning_effort,
              }
            : p
        )
      )
    }
  }

  const handleAddTemplate = (tpl: LLMProviderTemplate) => {
    const newId = `prof-${Date.now().toString(36)}`
    const nextProf: DraftProfile = {
      id: newId,
      name: tpl.label,
      protocol: tpl.protocol,
      template_id: tpl.id,
      provider:
        tpl.protocol === 'pi'
          ? tpl.default_provider || piAgentConfig.provider || 'google-ai-ultra'
          : tpl.protocol === 't3'
            ? config.t3_provider
            : '',
      model: tpl.default_model || '',
      base_url: tpl.base_url,
      has_api_key: false,
      api_key_masked: '',
      requires_api_key: tpl.requires_api_key,
      reasoning_effort: tpl.reasoning_effort ?? (tpl.protocol === 'pi' ? 'xhigh' : ''),
      t3_options: {},
      api_key_input: '',
      clear_api_key: false,
      is_new: true,
    }
    setProfiles((prev) => [...prev, nextProf])
    setSelectedId(newId)
    setShowTemplates(false)
  }

  const handleSave = async () => {
    setSaving(true)
    setMessage(null)
    try {
      const payload = buildConfigSavePayload({
        profiles,
        defaultProfileId,
        taskRoutes,
      })
      const piPayload: Partial<PiAgentConfig> = {
        ...piAgentConfig,
      }
      if (piClearApiKey) {
        piPayload.clear_api_key = true
        delete piPayload.api_key
      } else if (piApiKeyInput.trim()) {
        piPayload.api_key = piApiKeyInput.trim()
      } else {
        delete piPayload.api_key
      }
      const updated = await api.updateSettings({
        ...payload,
        filing_prefs: filingPrefs,
        pi_agent_config: piPayload,
        ...(fastpathConfig ? { research_fastpath_config: fastpathConfig } : {}),
      })
      onUpdated(updated)
      if (updated.pi_agent_config) {
        setPiAgentConfig(updated.pi_agent_config)
        setPiApiKeyInput('')
        setPiClearApiKey(false)
      }
      if (updated.research_fastpath_config) {
        setFastpathConfig(updated.research_fastpath_config)
      }
      void api.getAgentAuthStatus().then(setAuthStatus).catch(() => {})
      setMessage({ text: '工作台与 Pi Agent 配置已保存并同步' })
    } catch (err) {
      setMessage({ text: err instanceof Error ? err.message : '保存失败', isError: true })
    } finally {
      setSaving(false)
    }
  }

  const handleTest = async () => {
    if (!selected) return
    setTestingConn(true)
    setTestResult(null)
    try {
      const res = await api.testLLM({
        profile_id: selected.is_new ? undefined : selected.id,
        protocol: selected.protocol,
        provider: selected.provider,
        model: selected.model,
        base_url: selected.base_url,
        api_key: selected.api_key_input || undefined,
        clear_api_key: selected.clear_api_key,
        requires_api_key: selected.requires_api_key,
        reasoning_effort: selected.reasoning_effort || '',
        t3_options: selected.t3_options,
      })
      setTestResult(res)
    } catch (err) {
      setTestResult({
        ok: false,
        latency_ms: 0,
        reply_preview: '',
        error: err instanceof Error ? err.message : '测试失败',
      })
    } finally {
      setTestingConn(false)
    }
  }

  const handleFetchModels = async () => {
    if (!selected) return
    setFetchingModels(true)
    try {
      const res = await api.listLLMModels({
        profile_id: selected.is_new ? undefined : selected.id,
        protocol: selected.protocol,
        provider: selected.provider,
        base_url: selected.base_url,
        api_key: selected.api_key_input || undefined,
        clear_api_key: selected.clear_api_key,
      })
      setFetchedModels((prev) => ({ ...prev, [selected.id]: res.models || [] }))
    } catch (err) {
      setMessage({ text: err instanceof Error ? err.message : '拉取模型失败', isError: true })
    } finally {
      setFetchingModels(false)
    }
  }

  const handleAddWiki = async () => {
    if (!newWikiName.trim() || !newWikiRoot.trim()) {
      setMessage({ text: '请填写 Wiki 名称与本地目录路径', isError: true })
      return
    }
    setWikiSaving(true)
    setMessage(null)
    try {
      await api.createWiki({
        name: newWikiName.trim(),
        root_path: newWikiRoot.trim(),
        entry_page: newWikiEntry.trim() || 'index.md',
        schema_page: newWikiSchema.trim() || 'SCHEMA.md',
      })
      setNewWikiName('')
      setNewWikiRoot('')
      await onWikisUpdated()
      setMessage({ text: '已挂载新本地 Wiki（原目录保持只读）' })
    } catch (err) {
      setMessage({ text: err instanceof Error ? err.message : '挂载失败', isError: true })
    } finally {
      setWikiSaving(false)
    }
  }

  const handleRemoveWiki = async (wikiId: string) => {
    try {
      await api.deleteWiki(wikiId)
      await onWikisUpdated()
      setMessage({ text: '已取消挂载（磁盘原目录未受影响）' })
    } catch (err) {
      setMessage({ text: err instanceof Error ? err.message : '移除失败', isError: true })
    }
  }

  const handleToggleLinkedWiki = async (primaryWiki: WikiProfile, refWikiId: string) => {
    if (linkingWikiId === primaryWiki.id) return
    const curIds = primaryWiki.linked_wiki_ids || []
    const exists = curIds.includes(refWikiId)
    const nextIds = exists ? curIds.filter((id) => id !== refWikiId) : [...curIds, refWikiId]
    setLinkingWikiId(primaryWiki.id)
    setMessage(null)
    try {
      await api.updateWiki(primaryWiki.id, { linked_wiki_ids: nextIds })
      await onWikisUpdated()
      const refName = wikis.find((x) => x.id === refWikiId)?.name || refWikiId
      setMessage({
        text: exists
          ? `已取消「${primaryWiki.name}」对「${refName}」的联邦关联`
          : `已将「${refName}」挂载为「${primaryWiki.name}」的联邦参考库`,
      })
    } catch (err) {
      setMessage({ text: err instanceof Error ? err.message : '更新联邦关联失败', isError: true })
    } finally {
      setLinkingWikiId(null)
    }
  }

  return (
    <div
      data-wd-modal="true"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-3 backdrop-blur-xs"
      onClick={onClose}
    >
      <div
        className="flex max-h-[90vh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl border shadow-2xl"
        style={{
          backgroundColor: 'var(--wd-surface)',
          borderColor: 'var(--wd-border)',
          color: 'var(--wd-ink)',
        }}
        onClick={(e) => e.stopPropagation()}
      >
        {/* Top Bar */}
        <div
          className="flex items-center justify-between border-b px-5 py-3.5"
          style={{ borderColor: 'var(--wd-border)' }}
        >
          <div className="flex items-center gap-2 text-sm font-bold">
            <Cpu className="h-4 w-4 text-amber-500" />
            <span>工作台设置</span>
          </div>
          <div className="flex flex-wrap items-center gap-1 rounded-xl p-1 text-xs" style={{ backgroundColor: 'rgba(128,128,128,0.1)' }}>
            {(
              [
                ['backends', '模型后端', Cpu],
                ['routing', '场景路由', Route],
                ['filings', '财报划线', FileSpreadsheet],
                ['wikis', 'Wiki 挂载', Database],
                ['extensions', '放大器', Plug],
                ['agent', 'Pi Agent 配置', Sparkles],
              ] as const
            ).map(([id, label, Icon]) => (
              <button
                key={id}
                type="button"
                onClick={() => setTab(id)}
                className="flex items-center gap-1 rounded-lg px-2.5 py-1 font-medium"
                style={
                  tab === id
                    ? { backgroundColor: 'var(--wd-surface)', color: 'var(--wd-accent)' }
                    : { color: 'var(--wd-muted)' }
                }
              >
                <Icon className="h-3.5 w-3.5" />
                {label}
              </button>
            ))}
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 opacity-60 hover:bg-black/5"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Content */}
        <div className="flex-1 overflow-y-auto p-5">
          {tab === 'backends' && (
            <div className="grid gap-4 md:grid-cols-[220px_1fr]">
              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold opacity-65">后端档案</span>
                  <button
                    type="button"
                    onClick={() => setShowTemplates((v) => !v)}
                    className="flex items-center gap-1 rounded-md px-2 py-0.5 text-xs font-medium"
                    style={{ backgroundColor: 'var(--wd-accent-soft)', color: 'var(--wd-accent)' }}
                  >
                    <Plus className="h-3 w-3" /> 新增
                  </button>
                </div>

                {showTemplates && (
                  <div
                    className="max-h-52 overflow-y-auto rounded-xl border p-1.5 space-y-1"
                    style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
                  >
                    {templates.map((tpl) => (
                      <button
                        key={tpl.id}
                        type="button"
                        onClick={() => handleAddTemplate(tpl)}
                        className="block w-full rounded-lg px-2.5 py-1.5 text-left text-xs hover:bg-black/5"
                      >
                        <div className="font-medium">{tpl.label}</div>
                      </button>
                    ))}
                  </div>
                )}

                <div className="space-y-1">
                  {profiles.map((p) => {
                    const isActive = p.id === selected?.id
                    const isDef = p.id === defaultProfileId
                    return (
                      <button
                        key={p.id}
                        type="button"
                        onClick={() => setSelectedId(p.id)}
                        className="flex w-full items-center justify-between rounded-xl border px-3 py-2 text-left text-xs"
                        style={
                          isActive
                            ? {
                                backgroundColor: 'var(--wd-accent-soft)',
                                borderColor: 'var(--wd-accent)',
                                color: 'var(--wd-accent)',
                              }
                            : {
                                backgroundColor: 'var(--wd-surface-soft)',
                                borderColor: 'var(--wd-border)',
                              }
                        }
                      >
                        <div className="min-w-0">
                          <div className="truncate font-semibold">{p.name}</div>
                          <div className="text-[10px] opacity-65">
                            {PROTOCOL_SHORT[p.protocol]} · {p.model || '未选模型'}
                          </div>
                        </div>
                        {isDef && <Star className="h-3.5 w-3.5 shrink-0 fill-amber-400 text-amber-400" />}
                      </button>
                    )
                  })}
                </div>
              </div>

              {selected && (
                <div
                  className="rounded-2xl border p-4 space-y-3.5"
                  style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-xs font-bold">{selected.name}</span>
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() => setDefaultProfileId(selected.id)}
                        className="rounded-lg border px-2.5 py-1 text-xs font-medium"
                        style={{ borderColor: 'var(--wd-border)' }}
                      >
                        {defaultProfileId === selected.id ? '★ 当前默认' : '设为默认'}
                      </button>
                      {profiles.length > 1 && (
                        <button
                          type="button"
                          onClick={() => {
                            const next = profiles.filter((p) => p.id !== selected.id)
                            setProfiles(next)
                            if (defaultProfileId === selected.id && next[0]) {
                              setDefaultProfileId(next[0].id)
                            }
                          }}
                          className="rounded-lg p-1.5 text-red-500 hover:bg-red-500/10"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      )}
                    </div>
                  </div>

                  <div className="grid gap-3 sm:grid-cols-2">
                    <label className="space-y-1 text-xs">
                      <span className="opacity-65">档案名称</span>
                      <input
                        type="text"
                        value={selected.name}
                        onChange={(e) => patchSelected({ name: e.target.value })}
                        className="w-full rounded-lg border px-2.5 py-1.5 outline-none"
                        style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                      />
                    </label>
                    <label className="space-y-1 text-xs">
                      <span className="opacity-65">协议类型</span>
                      <select
                        value={selected.protocol}
                        onChange={(e) =>
                          patchSelected({ protocol: e.target.value as LLMProtocol })
                        }
                        className="w-full rounded-lg border px-2.5 py-1.5 outline-none"
                        style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                      >
                        {SELECTABLE_PROTOCOLS.map((proto) => (
                          <option key={proto} value={proto}>
                            {PROTOCOL_LABELS[proto]}
                          </option>
                        ))}
                      </select>
                    </label>
                  </div>

                  {selected.protocol !== 'pi' && selected.protocol !== 't3' && (
                    <label className="block space-y-1 text-xs">
                      <span className="opacity-65">
                        Base URL {selected.protocol === 'gemini_dock' ? '(留空默认 http://127.0.0.1:8790)' : ''}
                      </span>
                      <input
                        type="text"
                        value={selected.base_url}
                        onChange={(e) => patchSelected({ base_url: e.target.value })}
                        placeholder={
                          selected.protocol === 'gemini_dock'
                            ? 'http://127.0.0.1:8790'
                            : 'https://...'
                        }
                        className="w-full rounded-lg border px-2.5 py-1.5 font-mono text-xs outline-none"
                        style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                      />
                    </label>
                  )}

                  {selected.protocol === 'pi' && (
                    <div className="grid gap-3 sm:grid-cols-2">
                      <label className="block space-y-1 text-xs">
                        <span className="opacity-65">Pi Provider</span>
                        {piCatalog.length > 0 ? (
                          <select
                            value={selected.provider}
                            onChange={(e) => {
                              const nextProv = e.target.value
                              const entry = piCatalog.find((c) => c.provider === nextProv)
                              const firstMod = entry?.models?.[0]?.id
                              patchSelected({
                                provider: nextProv,
                                model:
                                  firstMod && !entry?.models?.some((m) => m.id === selected.model)
                                    ? firstMod
                                    : selected.model,
                              })
                            }}
                            className="w-full rounded-lg border px-2.5 py-1.5 font-mono text-xs outline-none"
                            style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                          >
                            {piCatalog.map((c) => (
                              <option key={c.provider} value={c.provider}>
                                {c.provider} · {c.label}
                              </option>
                            ))}
                            {!piCatalog.some((c) => c.provider === selected.provider) && selected.provider && (
                              <option value={selected.provider}>{selected.provider}</option>
                            )}
                          </select>
                        ) : (
                          <input
                            type="text"
                            value={selected.provider}
                            onChange={(e) => patchSelected({ provider: e.target.value })}
                            placeholder="google-ai-ultra / magpie"
                            className="w-full rounded-lg border px-2.5 py-1.5 font-mono text-xs outline-none"
                            style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                          />
                        )}
                      </label>
                      <label className="block space-y-1 text-xs">
                        <span className="opacity-65">思考深度 (--thinking)</span>
                        <select
                          value={selected.reasoning_effort || 'xhigh'}
                          onChange={(e) =>
                            patchSelected({ reasoning_effort: e.target.value as LLMReasoningEffort })
                          }
                          className="w-full rounded-lg border px-2.5 py-1.5 text-xs outline-none"
                          style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                        >
                          {PI_THINKING_CHOICES.map((o) => (
                            <option key={o.value} value={o.value}>
                              {o.label}
                            </option>
                          ))}
                        </select>
                      </label>
                    </div>
                  )}

                  {selected.protocol === 't3' && (
                    <label className="block space-y-1 text-xs">
                      <span className="opacity-65">T3 Provider（旧版兼容）</span>
                      <input
                        type="text"
                        value={selected.provider}
                        onChange={(e) => patchSelected({ provider: e.target.value })}
                        className="w-full rounded-lg border px-2.5 py-1.5 font-mono text-xs outline-none"
                        style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                      />
                    </label>
                  )}

                  <div className="space-y-1 text-xs">
                    <div className="flex items-center justify-between">
                      <span className="opacity-65">Model ID</span>
                      <button
                        type="button"
                        disabled={fetchingModels}
                        onClick={() => void handleFetchModels()}
                        className="flex items-center gap-1 text-[11px] hover:underline"
                        style={{ color: 'var(--wd-accent)' }}
                      >
                        <RefreshCw className={`h-3 w-3 ${fetchingModels ? 'animate-spin' : ''}`} />
                        拉取可选模型
                      </button>
                    </div>
                    <input
                      type="text"
                      value={selected.model}
                      onChange={(e) => patchSelected({ model: e.target.value })}
                      className="w-full rounded-lg border px-2.5 py-1.5 font-mono text-xs outline-none"
                      style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                    />
                    {selected.protocol === 'pi' && (() => {
                      const currProvModels =
                        piCatalog.find((c) => c.provider === selected.provider)?.models || []
                      if (currProvModels.length === 0) return null
                      return (
                        <div className="flex flex-wrap gap-1 pt-1">
                          {currProvModels.slice(0, 12).map((m) => (
                            <button
                              key={m.id}
                              type="button"
                              onClick={() => patchSelected({ model: m.id })}
                              className="rounded border px-2 py-0.5 text-[10px] hover:border-[var(--wd-accent)]"
                              style={{
                                borderColor: selected.model === m.id ? 'var(--wd-accent)' : 'var(--wd-border)',
                                backgroundColor: selected.model === m.id ? 'var(--wd-accent-soft)' : 'var(--wd-surface)',
                              }}
                            >
                              {m.id}
                            </button>
                          ))}
                        </div>
                      )
                    })()}
                    {fetchedModels[selected.id] && fetchedModels[selected.id].length > 0 && (
                      <div className="flex flex-wrap gap-1 pt-1">
                        {fetchedModels[selected.id].slice(0, 10).map((m) => (
                          <button
                            key={m.id}
                            type="button"
                            onClick={() => patchSelected({ model: m.id })}
                            className="rounded border px-2 py-0.5 text-[10px] hover:border-blue-400"
                            style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                          >
                            {m.id}
                          </button>
                        ))}
                      </div>
                    )}
                  </div>

                  {selected.protocol === 'openai_compatible' && (
                    <label className="block space-y-1 text-xs">
                      <span className="opacity-65">思考深度 (reasoning_effort)</span>
                      <select
                        value={selected.reasoning_effort || ''}
                        onChange={(e) =>
                          patchSelected({ reasoning_effort: e.target.value as LLMReasoningEffort })
                        }
                        className="w-full rounded-lg border px-2.5 py-1.5 text-xs outline-none"
                        style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                      >
                        {REASONING_EFFORT_OPTIONS.map((o) => (
                          <option key={o.value} value={o.value}>
                            {o.label}
                          </option>
                        ))}
                      </select>
                    </label>
                  )}

                  {selected.protocol !== 'pi' && selected.protocol !== 't3' && selected.protocol !== 'gemini_dock' && (
                    <div className="space-y-1 text-xs">
                      <div className="flex items-center justify-between">
                        <span className="flex items-center gap-1 opacity-65">
                          <KeyRound className="h-3 w-3" /> API Key
                        </span>
                        {selected.has_api_key && (
                          <span className="text-[11px] opacity-60">
                            已存：{selected.api_key_masked}
                          </span>
                        )}
                      </div>
                      <input
                        type="password"
                        value={selected.api_key_input}
                        onChange={(e) =>
                          patchSelected({ api_key_input: e.target.value, clear_api_key: false })
                        }
                        placeholder={selected.requires_api_key ? '留空保持不变' : '本机免 Key 可留空'}
                        className="w-full rounded-lg border px-2.5 py-1.5 font-mono text-xs outline-none"
                        style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                      />
                    </div>
                  )}

                  <div className="flex items-center gap-2 pt-1">
                    <button
                      type="button"
                      disabled={testingConn}
                      onClick={() => void handleTest()}
                      className="flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium hover:bg-black/5"
                      style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                    >
                      {testingConn && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                      测试连接
                    </button>
                    {testResult && (
                      <span
                        className={`flex items-center gap-1 text-xs ${
                          testResult.ok ? 'text-emerald-600' : 'text-red-500'
                        }`}
                      >
                        {testResult.ok ? (
                          <>
                            <CheckCircle2 className="h-3.5 w-3.5" />
                            成功 ({testResult.latency_ms}ms) · {testResult.reply_preview}
                          </>
                        ) : (
                          <>
                            <AlertCircle className="h-3.5 w-3.5" />
                            {testResult.error}
                          </>
                        )}
                      </span>
                    )}
                  </div>
                </div>
              )}
            </div>
          )}

          {tab === 'routing' && (
            <div className="space-y-3">
              {TASK_ROUTE_META.map((item) => (
                <div
                  key={item.slot}
                  className="flex flex-col gap-2 rounded-xl border p-4 sm:flex-row sm:items-center sm:justify-between"
                  style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
                >
                  <div>
                    <div className="text-xs font-bold">{item.title}</div>
                    <div className="text-[11px] opacity-65 mt-0.5">{item.desc}</div>
                  </div>
                  <select
                    value={taskRoutes[item.slot] || ''}
                    onChange={(e) =>
                      setTaskRoutes((prev) => ({
                        ...prev,
                        [item.slot]: e.target.value || null,
                      }))
                    }
                    className="rounded-lg border px-2.5 py-1.5 text-xs outline-none"
                    style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                  >
                    <option value="">跟随默认后端</option>
                    {profiles.map((p) => {
                      const noWeb = item.slot === 'research' && !WEB_RESEARCH_PROTOCOLS.has(p.protocol)
                      return (
                        <option key={p.id} value={p.id}>
                          {p.name}
                          {noWeb ? '（无联网能力）' : ''}
                        </option>
                      )
                    })}
                  </select>
                </div>
              ))}
            </div>
          )}

          {tab === 'filings' && (
            <div className="space-y-4">
              {/* Scan Strategy */}
              <div className="space-y-2">
                <div className="text-xs font-bold">财报预标策略</div>
                <div className="grid gap-2 sm:grid-cols-3">
                  {FILING_SCAN_MODE_OPTIONS.map((opt) => {
                    const active = filingPrefs.scan_mode === opt.id
                    return (
                      <button
                        key={opt.id}
                        type="button"
                        onClick={() =>
                          setFilingPrefs((p) => ({
                            ...p,
                            scan_mode: opt.id,
                            auto_prepass: opt.id !== 'manual',
                          }))
                        }
                        className="rounded-xl border p-3 text-left transition-colors"
                        style={
                          active
                            ? {
                                backgroundColor: 'var(--wd-accent-soft)',
                                borderColor: 'var(--wd-accent)',
                                color: 'var(--wd-accent)',
                              }
                            : {
                                backgroundColor: 'var(--wd-surface-soft)',
                                borderColor: 'var(--wd-border)',
                              }
                        }
                      >
                        <div className="text-xs font-bold">{opt.title}</div>
                        <div className="mt-1 text-[11px] opacity-75 leading-relaxed">{opt.desc}</div>
                      </button>
                    )
                  })}
                </div>
              </div>

              {/* Lookahead & Concurrency */}
              <div
                className="grid gap-4 rounded-xl border p-4 sm:grid-cols-2"
                style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
              >
                <div className="space-y-1.5">
                  <div className="flex items-center justify-between text-xs">
                    <span className="font-semibold">向后提前划线页数（提前量）</span>
                    <span className="font-mono font-bold" style={{ color: 'var(--wd-accent)' }}>
                      +{filingPrefs.lookahead_pages} 页（共 {filingPrefs.lookahead_pages + 1} 页窗口）
                    </span>
                  </div>
                  <input
                    type="range"
                    min={1}
                    max={15}
                    value={filingPrefs.lookahead_pages}
                    onChange={(e) =>
                      setFilingPrefs((p) => ({ ...p, lookahead_pages: Number(e.target.value) }))
                    }
                    className="w-full accent-amber-600"
                  />
                  <div className="text-[11px] opacity-60">
                    翻到第 P 页时，优先处理第 P 页并自动向后提前划线 P+1 … P+{filingPrefs.lookahead_pages}
                  </div>
                </div>

                <div className="space-y-1.5">
                  <div className="flex items-center justify-between text-xs">
                    <span className="font-semibold">并发扫描数（1–8 页/批）</span>
                    <span className="font-mono font-bold" style={{ color: 'var(--wd-accent)' }}>
                      {filingPrefs.concurrency} 并发
                    </span>
                  </div>
                  <input
                    type="range"
                    min={1}
                    max={8}
                    value={filingPrefs.concurrency}
                    onChange={(e) =>
                      setFilingPrefs((p) => ({ ...p, concurrency: Number(e.target.value) }))
                    }
                    className="w-full accent-amber-600"
                  />
                  <div className="text-[11px] opacity-60">
                    全篇扫描推荐 4–6 并发；若第三方 API 限流可下调至 2
                  </div>
                </div>

                <div className="space-y-1">
                  <span className="text-xs font-semibold">单页最多划线数量（1–6 条）</span>
                  <input
                    type="number"
                    min={1}
                    max={6}
                    value={filingPrefs.max_annotations_per_page}
                    onChange={(e) =>
                      setFilingPrefs((p) => ({
                        ...p,
                        max_annotations_per_page: Math.max(1, Math.min(6, Number(e.target.value) || 4)),
                      }))
                    }
                    className="w-full rounded-lg border px-2.5 py-1.5 font-mono text-xs outline-none"
                    style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                  />
                </div>

                <div className="space-y-1">
                  <span className="text-xs font-semibold">空白/封面页跳过阈值（最小字符数）</span>
                  <input
                    type="number"
                    min={20}
                    max={500}
                    step={10}
                    value={filingPrefs.min_page_chars}
                    onChange={(e) =>
                      setFilingPrefs((p) => ({
                        ...p,
                        min_page_chars: Math.max(20, Math.min(500, Number(e.target.value) || 60)),
                      }))
                    }
                    className="w-full rounded-lg border px-2.5 py-1.5 font-mono text-xs outline-none"
                    style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                  />
                </div>
              </div>

              {/* Core sections & categories */}
              <div
                className="rounded-xl border p-4 space-y-3"
                style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
              >
                <label className="flex cursor-pointer items-center gap-2 text-xs font-semibold">
                  <input
                    type="checkbox"
                    checked={filingPrefs.include_core_sections}
                    onChange={(e) =>
                      setFilingPrefs((p) => ({ ...p, include_core_sections: e.target.checked }))
                    }
                    className="accent-amber-600"
                  />
                  <span>完成当前页 + 向后提前量后，顺带优先预标「核心财报章节」（财务摘要 / MD&A / 现金流）</span>
                </label>

                <div className="space-y-1.5">
                  <div className="text-xs font-semibold">默认启用划线维度（至少保留 1 项）</div>
                  <div className="flex flex-wrap gap-2">
                    {FILING_CATEGORY_OPTIONS.map((c) => {
                      const checked = filingPrefs.default_categories.includes(c.id)
                      return (
                        <button
                          key={c.id}
                          type="button"
                          onClick={() =>
                            setFilingPrefs((p) => {
                              const exists = p.default_categories.includes(c.id)
                              if (exists && p.default_categories.length <= 1) return p
                              const next = exists
                                ? p.default_categories.filter((x) => x !== c.id)
                                : [...p.default_categories, c.id]
                              return { ...p, default_categories: next }
                            })
                          }
                          className="rounded-lg border px-3 py-1 text-xs font-medium"
                          style={
                            checked
                              ? {
                                  backgroundColor: 'var(--wd-accent-soft)',
                                  borderColor: 'var(--wd-accent)',
                                  color: 'var(--wd-accent)',
                                }
                              : {
                                  backgroundColor: 'var(--wd-surface)',
                                  borderColor: 'var(--wd-border)',
                                  opacity: 0.65,
                                }
                          }
                        >
                          {checked ? '✓ ' : ''}
                          {c.label}
                        </button>
                      )
                    })}
                  </div>
                </div>
              </div>

              {/* Dedicated Annotate Backend Route */}
              {(() => {
                const effRouteId = taskRoutes.annotate || defaultProfileId
                const effProf = profiles.find((p) => p.id === effRouteId)
                const isSlowAgent = effProf?.protocol === 'pi' || effProf?.protocol === 't3' || effProf?.protocol === 'gemini_dock'
                return (
                  <div
                    className="rounded-xl border p-4 space-y-2"
                    style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
                  >
                    <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                      <div>
                        <div className="text-xs font-bold">财报批注专用模型路由</div>
                        <div className="text-[11px] opacity-65 mt-0.5">
                          同步「场景路由」中的原始财报划线模型，推荐极速直连模型
                        </div>
                      </div>
                      <select
                        value={taskRoutes.annotate || ''}
                        onChange={(e) =>
                          setTaskRoutes((prev) => ({
                            ...prev,
                            annotate: e.target.value || null,
                          }))
                        }
                        className="rounded-lg border px-2.5 py-1.5 text-xs outline-none"
                        style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                      >
                        <option value="">跟随默认后端</option>
                        {profiles.map((p) => (
                          <option key={p.id} value={p.id}>
                            {p.name} ({p.model || p.protocol})
                          </option>
                        ))}
                      </select>
                    </div>
                    {isSlowAgent && (
                      <div className="rounded-lg border border-amber-300 bg-amber-50/90 px-3 py-2 text-[11px] text-amber-800">
                        当前划线后端（{effProf?.name}）为慢速 Agent 会话模式，整本财报逐页扫描耗时会明显拉长；建议改选「Magpie 极速划线（hy4-flash·免Key）」或 Flash 类直连 API。
                      </div>
                    )}
                  </div>
                )
              })()}
            </div>
          )}

          {tab === 'wikis' && (
            <div className="space-y-5">
              <div className="space-y-2">
                <div className="text-xs font-semibold opacity-65">已挂载的本地 Wiki（原目录只读保护）</div>
                {wikis.map((w) => {
                  const otherWikis = wikis.filter((other) => other.id !== w.id)
                  const linkedIds = w.linked_wiki_ids || []
                  const isUpdatingLinks = linkingWikiId === w.id
                  return (
                    <div
                      key={w.id}
                      className="rounded-xl border p-3.5 space-y-2.5"
                      style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
                    >
                      <div className="flex items-center justify-between gap-3">
                        <div className="min-w-0">
                          <div className="flex items-center gap-2 text-xs font-bold">
                            <span>{w.name}</span>
                            {w.has_zg_index && (
                              <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] text-emerald-700">
                                zg 语义索引
                              </span>
                            )}
                          </div>
                          <div className="truncate font-mono text-[11px] opacity-60 mt-0.5">
                            {w.root_path} · 入口 {w.entry_page}
                          </div>
                        </div>
                        <button
                          type="button"
                          onClick={() => void handleRemoveWiki(w.id)}
                          title="取消挂载（不删硬盘文件）"
                          className="rounded-lg p-1.5 text-red-500 hover:bg-red-500/10"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                      {otherWikis.length > 0 && (
                        <div
                          className="flex flex-wrap items-center gap-1.5 border-t pt-2 text-[11px]"
                          style={{ borderColor: 'var(--wd-border)' }}
                        >
                          <span className="opacity-60 mr-0.5">联邦参考库：</span>
                          {otherWikis.map((other) => {
                            const checked = linkedIds.includes(other.id)
                            return (
                              <button
                                key={other.id}
                                type="button"
                                disabled={isUpdatingLinks}
                                onClick={() => void handleToggleLinkedWiki(w, other.id)}
                                className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-medium transition-colors disabled:opacity-50 ${
                                  checked
                                    ? 'border-amber-500/60 bg-amber-500/15 text-amber-700 dark:text-amber-300'
                                    : 'border-dashed opacity-70 hover:opacity-100'
                                }`}
                                style={!checked ? { borderColor: 'var(--wd-border)' } : undefined}
                              >
                                <span>{checked ? '🔗' : '+'}</span>
                                <span>{other.name}</span>
                              </button>
                            )
                          })}
                        </div>
                      )}
                    </div>
                  )
                })}
              </div>

              <div
                className="rounded-xl border p-4 space-y-3"
                style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
              >
                <div className="text-xs font-bold">挂载新的本地 LLM Wiki</div>
                <div className="grid gap-2.5 sm:grid-cols-2">
                  <input
                    type="text"
                    value={newWikiName}
                    onChange={(e) => setNewWikiName(e.target.value)}
                    placeholder="显示名称，如：Sam Wiki"
                    className="rounded-lg border px-3 py-1.5 text-xs outline-none"
                    style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                  />
                  <input
                    type="text"
                    value={newWikiRoot}
                    onChange={(e) => setNewWikiRoot(e.target.value)}
                    placeholder="绝对路径，如：~/workspace/sam_wiki"
                    className="rounded-lg border px-3 py-1.5 font-mono text-xs outline-none"
                    style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                  />
                  <input
                    type="text"
                    value={newWikiEntry}
                    onChange={(e) => setNewWikiEntry(e.target.value)}
                    placeholder="首页文件 (默认 index.md)"
                    className="rounded-lg border px-3 py-1.5 font-mono text-xs outline-none"
                    style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                  />
                  <input
                    type="text"
                    value={newWikiSchema}
                    onChange={(e) => setNewWikiSchema(e.target.value)}
                    placeholder="规范文件 (默认 SCHEMA.md)"
                    className="rounded-lg border px-3 py-1.5 font-mono text-xs outline-none"
                    style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                  />
                </div>
                <button
                  type="button"
                  disabled={wikiSaving}
                  onClick={() => void handleAddWiki()}
                  className="rounded-lg px-3.5 py-1.5 text-xs font-semibold text-white"
                  style={{ backgroundColor: 'var(--wd-accent)' }}
                >
                  {wikiSaving ? '挂载中...' : '+ 挂载本地目录'}
                </button>
              </div>
            </div>
          )}
          {tab === 'extensions' && (
            <div className="space-y-4 text-xs">
              <div className="space-y-1">
                <div className="text-sm font-bold">外部能力放大器（热开关，无需重启容器）</div>
                <p className="opacity-65">
                  最小内核默认关闭所有外部放大器；开启后立即生效并自动同步模型档案与能力标志，关闭后自动收起对应入口。
                </p>
              </div>
              {(
                [
                  {
                    key: 'mineru' as const,
                    title: 'MinerU PDF 深度解析',
                    desc: '增强扫描件、复杂表格与双栏财报 PDF 的 Markdown 解析精度（默认探针 /health）',
                    placeholder: 'http://host.docker.internal:8792',
                  },
                  {
                    key: 'gemini_dock' as const,
                    title: 'GeminiDock 浏览器三件套',
                    desc: '桥接宿主机 Gemini.app 控制面运行零 API 费三环投研与深度联网（默认探针 /v1/health）',
                    placeholder: 'http://host.docker.internal:8790',
                  },
                  {
                    key: 'magpie' as const,
                    title: 'Magpie 本机免 Key 代理',
                    desc: '接入宿主机高速 OpenAI 兼容网关，支持极速预整合与备用路由（默认探针 /v1/models）',
                    placeholder: 'http://host.docker.internal:3425/v1',
                  },
                ]
              ).map(({ key, title, desc, placeholder }) => {
                const entry = extensions?.[key] || { enabled: false, url: extDraftUrls[key] }
                const isBusy = Boolean(extSaving[key])
                const probe = extProbes[key]
                const syncAfterUpdate = async (
                  patch: Partial<{ enabled: boolean; url: string }>,
                  okText: string
                ) => {
                  setExtSaving((prev) => ({ ...prev, [key]: true }))
                  setMessage(null)
                  try {
                    const res = await api.updateExtensions({ [key]: patch })
                    setExtensions(res.extensions)
                    setExtDraftUrls((prev) => ({ ...prev, [key]: res.extensions[key].url }))
                    const freshCfg = await api.getConfig()
                    onUpdated(freshCfg)
                    const nextPart = partitionSettingsProfiles(freshCfg)
                    setProfiles(nextPart.profiles)
                    setDefaultProfileId(freshCfg.default_profile_id)
                    setTaskRoutes(sanitizeTaskRoutes(freshCfg.task_routes, nextPart.profiles))
                    setMessage({ text: okText })
                  } catch (err) {
                    setMessage({
                      text: err instanceof Error ? err.message : '更新放大器失败',
                      isError: true,
                    })
                  } finally {
                    setExtSaving((prev) => ({ ...prev, [key]: false }))
                  }
                }
                const runProbe = async () => {
                  setExtProbes((prev) => ({ ...prev, [key]: { loading: true } }))
                  try {
                    const res = await api.probeExtension(key, extDraftUrls[key].trim())
                    setExtProbes((prev) => ({ ...prev, [key]: res }))
                  } catch (err) {
                    setExtProbes((prev) => ({
                      ...prev,
                      [key]: {
                        ok: false,
                        service: key,
                        url: extDraftUrls[key].trim(),
                        status_code: null,
                        latency_ms: 0,
                        detail: err instanceof Error ? err.message : '探测失败',
                      },
                    }))
                  }
                }
                return (
                  <section
                    key={key}
                    className="space-y-3 rounded-xl border p-4"
                    style={{
                      backgroundColor: 'var(--wd-surface-soft)',
                      borderColor: entry.enabled ? 'var(--wd-accent)' : 'var(--wd-border)',
                    }}
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="min-w-0 space-y-0.5">
                        <div className="flex items-center gap-2 font-bold text-sm">
                          <span>{title}</span>
                          <span
                            className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                              entry.enabled
                                ? 'bg-emerald-100 text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200'
                                : 'bg-black/5 opacity-65'
                            }`}
                          >
                            {entry.enabled ? '已启用' : '已关闭'}
                          </span>
                        </div>
                        <div className="text-[11px] opacity-65">{desc}</div>
                      </div>
                      <button
                        type="button"
                        disabled={isBusy}
                        role="switch"
                        aria-checked={entry.enabled}
                        onClick={() =>
                          void syncAfterUpdate(
                            { enabled: !entry.enabled, url: extDraftUrls[key].trim() },
                            `${title}${!entry.enabled ? '已启用' : '已关闭'}（即时生效）`
                          )
                        }
                        className="relative inline-flex h-6 w-11 shrink-0 items-center rounded-full border transition-colors disabled:opacity-50"
                        style={{
                          backgroundColor: entry.enabled ? 'var(--wd-accent)' : 'rgba(128,128,128,0.25)',
                          borderColor: 'var(--wd-border)',
                        }}
                      >
                        <span
                          className={`inline-block h-4 w-4 rounded-full bg-white shadow transition-transform ${
                            entry.enabled ? 'translate-x-5' : 'translate-x-1'
                          }`}
                        />
                      </button>
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      <input
                        type="text"
                        value={extDraftUrls[key]}
                        onChange={(e) =>
                          setExtDraftUrls((prev) => ({ ...prev, [key]: e.target.value }))
                        }
                        placeholder={placeholder}
                        className="min-w-[220px] flex-1 rounded-lg border px-2.5 py-1.5 font-mono text-xs outline-none"
                        style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                      />
                      <button
                        type="button"
                        disabled={isBusy}
                        onClick={() =>
                          void syncAfterUpdate(
                            { url: extDraftUrls[key].trim() },
                            `${title}地址已保存`
                          )
                        }
                        className="rounded-lg border px-2.5 py-1.5 text-xs hover:bg-black/5 disabled:opacity-50"
                        style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                      >
                        保存地址
                      </button>
                      <button
                        type="button"
                        disabled={probe !== undefined && 'loading' in probe}
                        onClick={() => void runProbe()}
                        className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-xs font-medium hover:bg-black/5 disabled:opacity-50"
                        style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                      >
                        {probe !== undefined && 'loading' in probe ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : null}
                        测试连接
                      </button>
                    </div>

                    {probe && !('loading' in probe) && (
                      <div
                        className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-[11px] ${
                          probe.ok
                            ? 'bg-emerald-100/80 text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200'
                            : 'bg-rose-100/80 text-rose-800 dark:bg-rose-950/60 dark:text-rose-200'
                        }`}
                      >
                        {probe.ok ? (
                          <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
                        ) : (
                          <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                        )}
                        <span>
                          {probe.detail}
                          {probe.status_code !== null ? ` · HTTP ${probe.status_code}` : ''}
                          {probe.latency_ms ? ` · ${probe.latency_ms}ms` : ''}
                        </span>
                      </div>
                    )}
                  </section>
                )
              })}
            </div>
          )}
          {tab === 'agent' && (
            <div className="space-y-4 text-xs">
              {/* 1. Primary Pi Agent Routing */}
              <section
                className="rounded-xl border p-4 space-y-3"
                style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
              >
                <div>
                  <div className="text-sm font-bold">专属 Pi Agent · 主路由与思考档位</div>
                  <div className="opacity-65 mt-0.5">
                    独立于外部会话配置，运行在 AI Desk 隔离目录中；保存后自动同步「模型后端」中的 builtin-pi 档案。
                  </div>
                </div>
                <div className="grid gap-3 sm:grid-cols-3">
                  <label className="space-y-1">
                    <span className="font-medium opacity-75">主 Provider（可自由切换任意大模型）</span>
                    <input
                      type="text"
                      list="pi-provider-datalist"
                      value={piAgentConfig.provider}
                      onChange={(e) => {
                        const nextProv = e.target.value
                        const entry = piCatalog.find((c) => c.provider === nextProv)
                        const firstMod = entry?.models?.[0]?.id
                        patchPiConfig({
                          provider: nextProv,
                          model:
                            firstMod && !entry?.models?.some((m) => m.id === piAgentConfig.model)
                              ? firstMod
                              : piAgentConfig.model,
                        })
                      }}
                      placeholder="google / anthropic / openai / deepseek / google-ai-ultra"
                      className="w-full rounded-lg border px-2.5 py-1.5 font-mono text-xs outline-none"
                      style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                    />
                    <datalist id="pi-provider-datalist">
                      {piCatalog.map((c) => (
                        <option key={c.provider} value={c.provider}>
                          {c.label}
                        </option>
                      ))}
                    </datalist>
                  </label>
                  <label className="space-y-1">
                    <span className="font-medium opacity-75">主 Model ID</span>
                    <input
                      type="text"
                      value={piAgentConfig.model}
                      onChange={(e) => patchPiConfig({ model: e.target.value })}
                      className="w-full rounded-lg border px-2.5 py-1.5 font-mono text-xs outline-none"
                      style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                    />
                  </label>
                  <label className="space-y-1">
                    <span className="font-medium opacity-75">思考深度 (--thinking)</span>
                    <select
                      value={piAgentConfig.thinking || 'xhigh'}
                      onChange={(e) => patchPiConfig({ thinking: e.target.value as LLMReasoningEffort })}
                      className="w-full rounded-lg border px-2.5 py-1.5 text-xs outline-none"
                      style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                    >
                      {PI_THINKING_CHOICES.map((o) => (
                        <option key={o.value} value={o.value}>
                          {o.label}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>
                {(() => {
                  const ms = piCatalog.find((c) => c.provider === piAgentConfig.provider)?.models || []
                  if (!ms.length) return null
                  return (
                    <div className="flex flex-wrap gap-1.5">
                      {ms.slice(0, 12).map((m) => (
                        <button
                          key={m.id}
                          type="button"
                          onClick={() => patchPiConfig({ model: m.id })}
                          className="rounded-md border px-2 py-0.5 text-[10px] hover:border-[var(--wd-accent)]"
                          style={{
                            borderColor: piAgentConfig.model === m.id ? 'var(--wd-accent)' : 'var(--wd-border)',
                            backgroundColor: piAgentConfig.model === m.id ? 'var(--wd-accent-soft)' : 'var(--wd-surface)',
                          }}
                        >
                          {m.id}
                        </button>
                      ))}
                    </div>
                  )
                })()}
                {piAgentConfig.provider !== 'google-ai-ultra' && (
                  <div className="grid gap-3 border-t pt-3 sm:grid-cols-2" style={{ borderColor: 'var(--wd-border)' }}>
                    <label className="space-y-1">
                      <span className="font-medium opacity-75">
                        API Key（可选；留空自动读取环境变量或同名模型档案）
                      </span>
                      <div className="flex items-center gap-1.5">
                        <input
                          type="password"
                          value={piApiKeyInput}
                          onChange={(e) => {
                            setPiApiKeyInput(e.target.value)
                            if (e.target.value) setPiClearApiKey(false)
                          }}
                          placeholder={
                            piAgentConfig.has_api_key && !piClearApiKey
                              ? `已保存 (${piAgentConfig.api_key_masked || '••••'})，留空保持不变`
                              : '留空则自动复用环境变量或模型档案中的 Key'
                          }
                          className="w-full rounded-lg border px-2.5 py-1.5 font-mono text-xs outline-none"
                          style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                        />
                        {piAgentConfig.has_api_key && !piClearApiKey && (
                          <button
                            type="button"
                            onClick={() => {
                              setPiApiKeyInput('')
                              setPiClearApiKey(true)
                            }}
                            className="shrink-0 rounded-lg border px-2 py-1.5 text-[11px] hover:bg-black/5"
                            style={{ borderColor: 'var(--wd-border)' }}
                          >
                            清除
                          </button>
                        )}
                      </div>
                    </label>
                    <label className="space-y-1">
                      <span className="font-medium opacity-75">
                        自定义 Base URL（可选，接入自建网关/Ollama 时填写）
                      </span>
                      <input
                        type="text"
                        value={piAgentConfig.base_url || ''}
                        onChange={(e) => patchPiConfig({ base_url: e.target.value })}
                        placeholder="留空走 Provider 官方端点；例如 http://host.docker.internal:11434/v1"
                        className="w-full rounded-lg border px-2.5 py-1.5 font-mono text-xs outline-none"
                        style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                      />
                    </label>
                  </div>
                )}
              </section>

              {/* 2. Fallback & Guardrails */}
              <section
                className="rounded-xl border p-4 space-y-3"
                style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
              >
                <div className="text-sm font-bold">自动降级与运行守卫</div>
                <div className="flex flex-wrap gap-5">
                  <label className="flex cursor-pointer items-center gap-2 font-medium">
                    <input
                      type="checkbox"
                      checked={piAgentConfig.auto_fallback}
                      onChange={(e) => patchPiConfig({ auto_fallback: e.target.checked })}
                      className="accent-amber-600"
                    />
                    <span>Google 7 天授权过期时自动切备用路由</span>
                  </label>
                  <label className="flex cursor-pointer items-center gap-2 font-medium">
                    <input
                      type="checkbox"
                      checked={piAgentConfig.read_only_tools_for_qa}
                      onChange={(e) => patchPiConfig({ read_only_tools_for_qa: e.target.checked })}
                      className="accent-amber-600"
                    />
                    <span>问答模式允许只读工具（read/bash/grep/find/ls）</span>
                  </label>
                </div>
                <div className="grid gap-3 sm:grid-cols-3">
                  <label className="space-y-1">
                    <span className="font-medium opacity-75">备用 Provider</span>
                    <input
                      type="text"
                      value={piAgentConfig.fallback_provider}
                      onChange={(e) => patchPiConfig({ fallback_provider: e.target.value })}
                      className="w-full rounded-lg border px-2.5 py-1.5 font-mono text-xs outline-none"
                      style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                    />
                  </label>
                  <label className="space-y-1">
                    <span className="font-medium opacity-75">备用 Model ID</span>
                    <input
                      type="text"
                      value={piAgentConfig.fallback_model}
                      onChange={(e) => patchPiConfig({ fallback_model: e.target.value })}
                      className="w-full rounded-lg border px-2.5 py-1.5 font-mono text-xs outline-none"
                      style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                    />
                  </label>
                  <label className="space-y-1">
                    <span className="font-medium opacity-75">心跳超时（秒，30–900）</span>
                    <input
                      type="number"
                      min={30}
                      max={900}
                      value={piAgentConfig.heartbeat_timeout_sec}
                      onChange={(e) =>
                        patchPiConfig({
                          heartbeat_timeout_sec: Math.max(30, Math.min(900, Number(e.target.value) || 180)),
                        })
                      }
                      className="w-full rounded-lg border px-2.5 py-1.5 font-mono text-xs outline-none"
                      style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                    />
                  </label>
                </div>
              </section>

              {/* 3. Invest Skill Allowlist */}
              <section
                className="rounded-xl border p-4 space-y-2.5"
                style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
              >
                <div>
                  <div className="text-sm font-bold">挂载投研 Skill 白名单</div>
                  <div className="opacity-65 mt-0.5">
                    仅加载勾选的 Skill；严格禁连双库写入、MCP 与外部通用插件。
                  </div>
                </div>
                <div className="flex flex-wrap gap-2">
                  {(piSkills.length > 0
                    ? piSkills
                    : DEFAULT_PI_AGENT_LOCAL.skills.map((id) => ({ id, label: id, default: '1' }))
                  ).map((sk) => {
                    const checked = piAgentConfig.skills.includes(sk.id)
                    return (
                      <button
                        key={sk.id}
                        type="button"
                        onClick={() =>
                          patchPiConfig({
                            skills: checked
                              ? piAgentConfig.skills.filter((x) => x !== sk.id)
                              : [...piAgentConfig.skills, sk.id],
                          })
                        }
                        className="rounded-lg border px-2.5 py-1 text-[11px] font-medium transition-colors"
                        style={
                          checked
                            ? {
                                backgroundColor: 'var(--wd-accent-soft)',
                                borderColor: 'var(--wd-accent)',
                                color: 'var(--wd-accent)',
                              }
                            : {
                                backgroundColor: 'var(--wd-surface)',
                                borderColor: 'var(--wd-border)',
                                opacity: 0.65,
                              }
                        }
                        title={sk.id}
                      >
                        {checked ? '✓ ' : ''}
                        {sk.id}
                        {sk.label && sk.label !== sk.id ? `（${sk.label}）` : ''}
                      </button>
                    )
                  })}
                </div>
              </section>

              {/* 4. Provider Auth / Readiness Status */}
              <section
                className="rounded-xl border p-4 space-y-2.5"
                style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="text-sm font-bold">
                      {piAgentConfig.provider === 'google-ai-ultra'
                        ? 'Google AI Ultra · 7 天授权守卫'
                        : `Pi Provider 凭据状态（${piAgentConfig.provider}）`}
                    </div>
                    <div className="opacity-65 mt-0.5">
                      {piAgentConfig.provider === 'google-ai-ultra'
                        ? '仅使用 google-ai-ultra OAuth 时启用 7 天到期检测，避免任务卡顿。'
                        : '当前未使用 Google OAuth，无需 7 天续签；通过 API Key / 环境变量 / 自定义网关驱动。'}
                    </div>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => {
                        void api.getAgentAuthStatus(piAgentConfig.provider).then(setAuthStatus).catch(() => {})
                      }}
                      className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 hover:bg-black/5"
                      style={{ borderColor: 'var(--wd-border)' }}
                    >
                      <RefreshCw className="h-3.5 w-3.5" />
                      刷新状态
                    </button>
                    {piAgentConfig.provider === 'google-ai-ultra' && (
                      <button
                        type="button"
                        disabled={reauthBusy}
                        onClick={async () => {
                          setReauthBusy(true)
                          try {
                            const job = await api.startAgentReauth(false)
                            setMessage({ text: job.message || '已启动 Google OAuth 重新授权，请在弹出的浏览器完成登录' })
                          } catch (err) {
                            setMessage({ text: err instanceof Error ? err.message : '启动授权失败', isError: true })
                          } finally {
                            setReauthBusy(false)
                          }
                        }}
                        className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 font-semibold hover:bg-black/5 disabled:opacity-50"
                        style={{ borderColor: 'var(--wd-accent)', color: 'var(--wd-accent)' }}
                      >
                        {reauthBusy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <KeyRound className="h-3.5 w-3.5" />}
                        一键重新授权
                      </button>
                    )}
                  </div>
                </div>
                <div className="rounded-lg border px-3 py-2" style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}>
                  <div>
                    状态：<strong>{authStatus?.status || '检查中…'}</strong>
                    {piAgentConfig.provider === 'google-ai-ultra' && authStatus?.remaining_hours != null
                      ? `（预计剩余 ${authStatus.remaining_hours.toFixed(1)} 小时）`
                      : ''}
                  </div>
                  <div className="opacity-70 mt-1">{authStatus?.message || ''}</div>
                  {piAgentConfig.provider === 'google-ai-ultra' && (
                    <div className="opacity-60 mt-1">
                      当前备用路由：<code>{piAgentConfig.fallback_provider}/{piAgentConfig.fallback_model}</code>
                    </div>
                  )}
                </div>
              </section>

              <section
                className="rounded-xl border p-4 space-y-3"
                style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Moon className="h-4 w-4 opacity-70" />
                    <div>
                      <div className="text-sm font-bold">夜间定时自动沉淀策略</div>
                      <div className="opacity-65">CLI 调度命令：<code>ai-desk curate-sessions --json</code></div>
                    </div>
                  </div>
                  <button
                    type="button"
                    disabled={curatorBusy}
                    onClick={async () => {
                      setCuratorBusy(true)
                      try {
                        await api.runCuratorNow()
                        const fresh = await api.getCuratorStatus()
                        setCuratorStatus(fresh)
                        setMessage({ text: '已执行一次会话萃取' })
                      } catch (err) {
                        setMessage({ text: err instanceof Error ? err.message : '萃取失败', isError: true })
                      } finally {
                        setCuratorBusy(false)
                      }
                    }}
                    className="inline-flex items-center gap-1 rounded-lg px-3 py-1.5 font-semibold text-white disabled:opacity-50"
                    style={{ backgroundColor: 'var(--wd-accent)' }}
                  >
                    {curatorBusy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />}
                    立即扫描萃取一次
                  </button>
                </div>

                {curatorStatus && (
                  <div className="grid gap-3 sm:grid-cols-2">
                    <label className="space-y-1">
                      <span className="font-medium opacity-75">沉淀模式</span>
                      <select
                        value={curatorStatus.prefs.mode}
                        onChange={(e) => {
                          const mode = e.target.value as CuratorPrefs['mode']
                          void api.updateCuratorPrefs({ mode }).then(setCuratorStatus)
                        }}
                        className="w-full rounded-lg border px-2.5 py-1.5"
                        style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                      >
                        <option value="inbox_review">收件箱次日 5 秒放行（默认安全）</option>
                        <option value="auto_apply">自动落盘 + Git 一键回滚</option>
                      </select>
                    </label>
                    <label className="space-y-1">
                      <span className="font-medium opacity-75">目标知识库</span>
                      <select
                        value={curatorStatus.prefs.target_wiki_id}
                        onChange={(e) => {
                          void api.updateCuratorPrefs({ target_wiki_id: e.target.value }).then(setCuratorStatus)
                        }}
                        className="w-full rounded-lg border px-2.5 py-1.5"
                        style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                      >
                        {wikis.map((w) => (
                          <option key={w.id} value={w.id}>
                            {w.name} ({w.id})
                          </option>
                        ))}
                      </select>
                    </label>
                  </div>
                )}

                <div className="text-[11px] opacity-70">
                  待萃取会话：{curatorStatus?.pending_thread_count ?? 0} 个 · 最近记录：{curatorStatus?.recent_runs?.length ?? 0} 次
                </div>
                {curatorStatus?.recent_runs && curatorStatus.recent_runs.length > 0 && (
                  <div className="space-y-1">
                    {curatorStatus.recent_runs.slice(0, 4).map((r) => (
                      <div
                        key={r.id}
                        className="flex items-center justify-between rounded-lg border px-2.5 py-1.5 text-[11px]"
                        style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                      >
                        <span>
                          {r.trigger === 'cron' ? '定时' : '手动'} · {r.mode} · 扫描 {r.scanned_threads} / 提炼 {r.extracted_count}
                        </span>
                        <span className="font-mono opacity-55">{r.created_at.slice(0, 16).replace('T', ' ')}</span>
                      </div>
                    ))}
                  </div>
                )}
              </section>

              {fastpathConfig && (
                <div
                  className="rounded-xl border p-4 space-y-3 text-xs"
                  style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="font-semibold">投研快路径与双额度调度（Risk-First Gate）</div>
                    <span className="font-mono text-[11px] opacity-65">
                      策略={fastpathConfig.quota_policy} · 并发={fastpathConfig.company_concurrency}/{fastpathConfig.llm_concurrency}
                    </span>
                  </div>
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                    <label className="space-y-1">
                      <span className="block text-[11px] opacity-70">双额度调度策略（quota_policy）</span>
                      <select
                        value={fastpathConfig.quota_policy}
                        onChange={(e) =>
                          setFastpathConfig({
                            ...fastpathConfig,
                            quota_policy: e.target.value as ResearchFastpathConfig['quota_policy'],
                          })
                        }
                        className="w-full rounded-lg border px-2 py-1.5 text-xs"
                        style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                      >
                        <option value="balanced">balanced（默认·高时效走 Ultra，例行走 GeminiDock）</option>
                        <option value="speed_first">speed_first（全速优先 Ultra → Magpie → GD）</option>
                        <option value="quota_save">quota_save（零外接额度·切回 GeminiDock 主跑）</option>
                      </select>
                    </label>
                    <label className="space-y-1">
                      <span className="block text-[11px] opacity-70">公司并发上限（company_concurrency）</span>
                      <input
                        type="number"
                        min={1}
                        max={10}
                        value={fastpathConfig.company_concurrency}
                        onChange={(e) =>
                          setFastpathConfig({
                            ...fastpathConfig,
                            company_concurrency: Math.max(1, Math.min(10, Number(e.target.value) || 1)),
                          })
                        }
                        className="w-full rounded-lg border px-2 py-1.5 text-xs"
                        style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                      />
                    </label>
                    <label className="space-y-1">
                      <span className="block text-[11px] opacity-70">LLM 并发上限（llm_concurrency）</span>
                      <input
                        type="number"
                        min={1}
                        max={20}
                        value={fastpathConfig.llm_concurrency}
                        onChange={(e) =>
                          setFastpathConfig({
                            ...fastpathConfig,
                            llm_concurrency: Math.max(1, Math.min(20, Number(e.target.value) || 1)),
                          })
                        }
                        className="w-full rounded-lg border px-2 py-1.5 text-xs"
                        style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                      />
                    </label>
                  </div>
                  <div className="flex flex-wrap items-center gap-3">
                    <span className="text-[11px] opacity-70">排雷自动放行档位：</span>
                    {(['low', 'medium'] as const).map((tierKey) => {
                      const checked = fastpathConfig.risk_gate_auto_pass_tiers.includes(tierKey)
                      return (
                        <label key={tierKey} className="inline-flex items-center gap-1 text-[11px]">
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={(e) => {
                              const next = e.target.checked
                                ? Array.from(new Set([...fastpathConfig.risk_gate_auto_pass_tiers, tierKey]))
                                : fastpathConfig.risk_gate_auto_pass_tiers.filter((x) => x !== tierKey)
                              setFastpathConfig({ ...fastpathConfig, risk_gate_auto_pass_tiers: next })
                            }}
                          />
                          {tierKey === 'low' ? '🟢 低风险 (low)' : '🟡 中风险 (medium)'}
                        </label>
                      )
                    })}
                    {fastpathConfig.risk_gate_auto_pass_tiers.length === 0 && (
                      <span className="text-[11px] text-amber-600">（当前为全部挂起人工审核）</span>
                    )}
                    {!fastpathConfig.require_l0_for_gate_pass && (
                      <span className="text-[11px] text-red-600">⚠️ 已关闭 L0 门禁要求，失败报告可能自动放行</span>
                    )}
                  </div>
                  {quotaStats && (
                    <div className="rounded-lg border px-3 py-2 text-[11px] opacity-80" style={{ borderColor: 'var(--wd-border)' }}>
                      <div className="font-semibold mb-1">近 {quotaStats.days} 天额度池消耗观测</div>
                      <div className="flex flex-wrap gap-3 font-mono">
                        {Object.keys(quotaStats.pools).length === 0 ? (
                          <span>暂无快路径记录</span>
                        ) : (
                          Object.entries(quotaStats.pools).map(([pool, st]) => (
                            <span key={pool}>
                              {pool}: {st.run_count}次 / 均{Math.round(st.avg_wall_ms / 1000)}s / 429={st.rate_limit_hits} / 降级={st.fallback_count}
                            </span>
                          ))
                        )}
                      </div>
                    </div>
                  )}
                </div>
              )}

              <LoopSchedulerSection wikis={wikis} onMessage={setMessage} />
            </div>
          )}
        </div>

        {/* Footer */}
        <div
          className="flex flex-wrap items-center justify-between gap-2 border-t px-5 py-3"
          style={{ borderColor: 'var(--wd-border)' }}
        >
          <div className="flex items-center gap-2.5 text-xs">
            <span className="font-mono text-[11px] opacity-50">Build {CURRENT_APP_BUILD}</span>
            <button
              type="button"
              disabled={checkingUpdate}
              onClick={async () => {
                setCheckingUpdate(true)
                try {
                  const res = await checkForAppUpdate({
                    force: true,
                    autoReload: true,
                    onStatus: (m) => m && setMessage({ text: m }),
                  })
                  if (!res.hasUpdate) {
                    setMessage({ text: '当前已是最新版本' })
                  }
                } finally {
                  setCheckingUpdate(false)
                }
              }}
              className="rounded-md border px-2 py-0.5 text-[11px] hover:bg-black/5 disabled:opacity-50"
              style={{ borderColor: 'var(--wd-border)' }}
            >
              {checkingUpdate ? '检查中...' : '检查更新'}
            </button>
            {message && (
              <span className={message.isError ? 'text-red-500' : 'text-emerald-600'}>
                {message.text}
              </span>
            )}
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg border px-3 py-1.5 text-xs"
              style={{ borderColor: 'var(--wd-border)' }}
            >
              关闭
            </button>
            {tab !== 'wikis' && tab !== 'extensions' && (
              <button
                type="button"
                disabled={saving}
                onClick={() => void handleSave()}
                className="rounded-lg px-4 py-1.5 text-xs font-semibold text-white"
                style={{ backgroundColor: 'var(--wd-accent)' }}
              >
                {saving ? '保存中...' : '保存工作台设置'}
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}
