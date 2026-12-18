import { useEffect, useState } from 'react'
import {
  AlertCircle,
  CheckCircle2,
  Cpu,
  Database,
  KeyRound,
  Loader2,
  Plus,
  RefreshCw,
  Route,
  Star,
  Trash2,
  X,
} from 'lucide-react'
import { api } from '../api/client'
import type {
  AppConfig,
  LLMProtocol,
  LLMProviderTemplate,
  LLMReasoningEffort,
  LLMTaskRoutes,
  LLMTaskSlot,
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
  initialTab?: 'backends' | 'routing' | 'wikis'
  onClose: () => void
  onUpdated: (cfg: AppConfig) => void
  onWikisUpdated: () => Promise<void>
}

const PROTOCOL_LABELS: Record<LLMProtocol, string> = {
  t3: 'T3 Code（本机免配）',
  gemini_dock: 'GeminiDock（本机 Gemini.app）',
  openai_compatible: 'OpenAI 兼容',
  anthropic: 'Anthropic Claude',
  gemini: 'Gemini 原生',
}

const PROTOCOL_SHORT: Record<LLMProtocol, string> = {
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

const TASK_ROUTE_META: { slot: LLMTaskSlot; title: string; desc: string }[] = [
  {
    slot: 'qa',
    title: '划词与全库问答 (Phase 1)',
    desc: '右侧 AI 案头流式提问与知识挖掘默认使用的模型',
  },
  {
    slot: 'writeback',
    title: '合规写回与挖掘整理 (Phase 2 预留)',
    desc: '后续按库 SCHEMA / wiki.py 执行自动落盘与 Diff 审查的后端',
  },
  {
    slot: 'annotate',
    title: '原始财报 PDF 辅助划线 (Phase 3 预留)',
    desc: '后续滑动窗口预标财报 PDF 与 Wiki 联动对照卡片的后端',
  },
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
  const [tab, setTab] = useState<'backends' | 'routing' | 'wikis'>(initialTab)
  const [profiles, setProfiles] = useState<DraftProfile[]>(() => initialPartition.profiles)
  const [defaultProfileId, setDefaultProfileId] = useState<string>(config.default_profile_id)
  const [taskRoutes, setTaskRoutes] = useState<LLMTaskRoutes>(() =>
    sanitizeTaskRoutes(config.task_routes, initialPartition.profiles)
  )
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

  const patchSelected = (patch: Partial<DraftProfile>) => {
    if (!selected) return
    setProfiles((prev) => prev.map((p) => (p.id === selected.id ? { ...p, ...patch } : p)))
  }

  const handleAddTemplate = (tpl: LLMProviderTemplate) => {
    const newId = `prof-${Date.now().toString(36)}`
    const nextProf: DraftProfile = {
      id: newId,
      name: tpl.label,
      protocol: tpl.protocol,
      template_id: tpl.id,
      provider: tpl.protocol === 't3' ? config.t3_provider : '',
      model: tpl.default_model || '',
      base_url: tpl.base_url,
      has_api_key: false,
      api_key_masked: '',
      requires_api_key: tpl.requires_api_key,
      reasoning_effort: tpl.reasoning_effort ?? '',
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
      const updated = await api.updateSettings(payload)
      onUpdated(updated)
      setMessage({ text: '后端配置已保存并跨端同步' })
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

  return (
    <div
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
          <div className="flex items-center gap-1 rounded-xl p-1 text-xs" style={{ backgroundColor: 'rgba(128,128,128,0.1)' }}>
            {(
              [
                ['backends', '模型后端', Cpu],
                ['routing', '场景路由', Route],
                ['wikis', 'Wiki 挂载', Database],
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

                  {selected.protocol !== 't3' && (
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

                  {selected.protocol === 't3' && (
                    <label className="block space-y-1 text-xs">
                      <span className="opacity-65">T3 Provider</span>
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

                  {selected.protocol !== 't3' && selected.protocol !== 'gemini_dock' && (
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
                    {profiles.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name}
                      </option>
                    ))}
                  </select>
                </div>
              ))}
            </div>
          )}

          {tab === 'wikis' && (
            <div className="space-y-5">
              <div className="space-y-2">
                <div className="text-xs font-semibold opacity-65">已挂载的本地 Wiki（原目录只读保护）</div>
                {wikis.map((w) => (
                  <div
                    key={w.id}
                    className="flex items-center justify-between gap-3 rounded-xl border p-3.5"
                    style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
                  >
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
                ))}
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
        </div>

        {/* Footer */}
        <div
          className="flex items-center justify-between border-t px-5 py-3"
          style={{ borderColor: 'var(--wd-border)' }}
        >
          <div className="text-xs">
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
            {tab !== 'wikis' && (
              <button
                type="button"
                disabled={saving}
                onClick={() => void handleSave()}
                className="rounded-lg px-4 py-1.5 text-xs font-semibold text-white"
                style={{ backgroundColor: 'var(--wd-accent)' }}
              >
                {saving ? '保存中...' : '保存后端设置'}
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}
