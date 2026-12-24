import { useState } from 'react'
import {
  AlertCircle,
  CheckCircle2,
  Eye,
  EyeOff,
  Loader2,
  Plug,
  Sparkles,
  X,
} from 'lucide-react'
import { api } from '../api/client'
import type { AppConfig } from '../types'
import {
  buildOnboardingSettingsPayload,
  getOnboardingPreset,
  ONBOARDING_PRESETS,
} from '../utils/onboarding'

interface OnboardingModalProps {
  config: AppConfig
  onCompleted: (updated: AppConfig) => void
  onDismiss: () => void
  onOpenAdvanced: (tab: 'extensions' | 'backends') => void
}

export function OnboardingModal({
  config,
  onCompleted,
  onDismiss,
  onOpenAdvanced,
}: OnboardingModalProps) {
  const initialPreset = ONBOARDING_PRESETS[0]
  const [presetId, setPresetId] = useState(initialPreset.id)
  const [model, setModel] = useState(initialPreset.default_model)
  const [baseUrl, setBaseUrl] = useState(initialPreset.base_url)
  const [apiKey, setApiKey] = useState('')
  const [showKey, setShowKey] = useState(false)
  const [testing, setTesting] = useState(false)
  const [testResult, setTestResult] = useState<{
    ok: boolean
    latency_ms: number
    reply_preview: string
    error: string | null
  } | null>(null)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const preset = getOnboardingPreset(presetId)

  const handleSelectPreset = (nextId: string) => {
    const next = getOnboardingPreset(nextId)
    setPresetId(next.id)
    setModel(next.default_model)
    setBaseUrl(next.base_url)
    setTestResult(null)
    setError(null)
  }

  const handleTest = async () => {
    setError(null)
    setTestResult(null)
    if (!model.trim()) {
      setError('请先填写 Model ID')
      return
    }
    if (preset.requires_api_key && !apiKey.trim()) {
      setError('该预设需要填写 API Key 才能测试连接')
      return
    }
    if (preset.protocol === 'openai_compatible' && !baseUrl.trim()) {
      setError('请先填写 Base URL')
      return
    }
    setTesting(true)
    try {
      const res = await api.testLLM({
        protocol: preset.protocol,
        provider: preset.pi_provider,
        model: model.trim(),
        base_url: baseUrl.trim(),
        api_key: apiKey.trim() || undefined,
        requires_api_key: preset.requires_api_key,
        reasoning_effort: '',
        t3_options: {},
      })
      setTestResult(res)
    } catch (err) {
      setTestResult({
        ok: false,
        latency_ms: 0,
        reply_preview: '',
        error: err instanceof Error ? err.message : '连接测试失败',
      })
    } finally {
      setTesting(false)
    }
  }

  const handleSave = async () => {
    setError(null)
    if (!model.trim()) {
      setError('请填写 Model ID')
      return
    }
    if (preset.requires_api_key && !apiKey.trim()) {
      setError('请填写 API Key，或点击下方先逛 Playground')
      return
    }
    if (preset.protocol === 'openai_compatible' && !baseUrl.trim()) {
      setError('请填写 Base URL')
      return
    }
    setSaving(true)
    try {
      const payload = buildOnboardingSettingsPayload({
        config,
        presetId,
        apiKey,
        baseUrl,
        model,
      })
      const updated = await api.updateSettings(payload)
      onCompleted(updated)
    } catch (err) {
      setError(err instanceof Error ? err.message : '保存配置失败')
    } finally {
      setSaving(false)
    }
  }

  return (
    <div
      data-wd-modal="true"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-3 backdrop-blur-xs"
      onClick={onDismiss}
    >
      <div
        className="flex max-h-[92vh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl border shadow-2xl"
        style={{
          backgroundColor: 'var(--wd-surface)',
          borderColor: 'var(--wd-border)',
          color: 'var(--wd-ink)',
        }}
        onClick={(e) => e.stopPropagation()}
      >
        <div
          className="flex items-start justify-between gap-3 border-b px-5 py-4"
          style={{ borderColor: 'var(--wd-border)' }}
        >
          <div className="space-y-1">
            <div className="flex items-center gap-2 text-base font-bold">
              <Sparkles className="h-4 w-4 text-amber-500" />
              <span>欢迎使用 AI Desk · 配置 1 个模型即可开跑</span>
            </div>
            <p className="text-xs opacity-65">
              只需填入一个可用大模型，即可同步驱动知识库问答与隔离 Pi 投研 Agent；MinerU、GeminiDock、Magpie 等放大器可在设置中随时热开关。
            </p>
          </div>
          <button
            type="button"
            onClick={onDismiss}
            aria-label="稍后配置"
            className="rounded-lg p-1.5 opacity-60 hover:bg-black/5 hover:opacity-100"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 space-y-4 overflow-y-auto p-5 text-xs">
          {/* Preset Grid */}
          <div className="space-y-2">
            <div className="font-semibold opacity-75">1. 选择模型服务商</div>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
              {ONBOARDING_PRESETS.map((p) => {
                const active = p.id === preset.id
                return (
                  <button
                    key={p.id}
                    type="button"
                    onClick={() => handleSelectPreset(p.id)}
                    className="rounded-xl border px-3 py-2.5 text-left transition-colors"
                    style={{
                      borderColor: active ? 'var(--wd-accent)' : 'var(--wd-border)',
                      backgroundColor: active ? 'var(--wd-accent-soft)' : 'var(--wd-surface-soft)',
                    }}
                  >
                    <div className="font-semibold" style={active ? { color: 'var(--wd-accent)' } : undefined}>
                      {p.label}
                    </div>
                    <div className="mt-0.5 line-clamp-1 text-[10px] opacity-60">
                      {p.requires_api_key ? '需 API Key' : '免 Key / 可选'}
                    </div>
                  </button>
                )
              })}
            </div>
            <p className="text-[11px] opacity-60">{preset.hint}</p>
          </div>

          {/* Connection Fields */}
          <div
            className="space-y-3 rounded-xl border p-4"
            style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
          >
            <div className="font-semibold opacity-75">2. 填写连接参数</div>

            <div className="grid gap-3 sm:grid-cols-2">
              <label className="space-y-1">
                <span className="font-medium opacity-75">Model ID</span>
                <input
                  type="text"
                  value={model}
                  onChange={(e) => setModel(e.target.value)}
                  placeholder="例如 deepseek-chat / gpt-4o-mini"
                  className="w-full rounded-lg border px-2.5 py-1.5 font-mono text-xs outline-none"
                  style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                />
              </label>

              <label className="space-y-1">
                <span className="font-medium opacity-75">
                  API Key{preset.requires_api_key ? '' : '（可选）'}
                </span>
                <div className="flex items-center gap-1.5">
                  <input
                    type={showKey ? 'text' : 'password'}
                    value={apiKey}
                    onChange={(e) => setApiKey(e.target.value)}
                    placeholder={preset.requires_api_key ? '粘贴 API Key' : '免 Key 可留空'}
                    className="w-full rounded-lg border px-2.5 py-1.5 font-mono text-xs outline-none"
                    style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                  />
                  <button
                    type="button"
                    onClick={() => setShowKey((v) => !v)}
                    aria-label={showKey ? '隐藏 Key' : '显示 Key'}
                    className="shrink-0 rounded-lg border p-1.5 opacity-65 hover:opacity-100"
                    style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
                  >
                    {showKey ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
                  </button>
                </div>
              </label>
            </div>

            {preset.suggested_models.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[10px] opacity-55">常用模型：</span>
                {preset.suggested_models.map((m) => (
                  <button
                    key={m}
                    type="button"
                    onClick={() => setModel(m)}
                    className="rounded-md border px-2 py-0.5 font-mono text-[10px] hover:border-[var(--wd-accent)]"
                    style={{
                      borderColor: model === m ? 'var(--wd-accent)' : 'var(--wd-border)',
                      backgroundColor: model === m ? 'var(--wd-accent-soft)' : 'var(--wd-surface)',
                    }}
                  >
                    {m}
                  </button>
                ))}
              </div>
            )}

            <label className="block space-y-1">
              <span className="font-medium opacity-75">Base URL</span>
              <input
                type="text"
                value={baseUrl}
                onChange={(e) => setBaseUrl(e.target.value)}
                placeholder="https://api.example.com/v1"
                className="w-full rounded-lg border px-2.5 py-1.5 font-mono text-xs outline-none"
                style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
              />
            </label>

            <div className="flex flex-wrap items-center gap-2 pt-1">
              <button
                type="button"
                disabled={testing}
                onClick={() => void handleTest()}
                className="inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium hover:bg-black/5 disabled:opacity-50"
                style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
              >
                {testing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
                测试连接
              </button>
              {testResult && (
                <span
                  className={`inline-flex items-center gap-1 text-[11px] ${
                    testResult.ok ? 'text-emerald-600' : 'text-rose-500'
                  }`}
                >
                  {testResult.ok ? (
                    <>
                      <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
                      <span>
                        连接成功 · {testResult.latency_ms}ms
                        {testResult.reply_preview ? ` · ${testResult.reply_preview.slice(0, 40)}` : ''}
                      </span>
                    </>
                  ) : (
                    <>
                      <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                      <span>{testResult.error || '连接失败'}</span>
                    </>
                  )}
                </span>
              )}
            </div>
          </div>

          {error && (
            <div className="flex items-center gap-1.5 rounded-lg border border-rose-400/70 bg-rose-50 px-3 py-2 text-[11px] text-rose-700 dark:border-rose-800 dark:bg-rose-950/50 dark:text-rose-200">
              <AlertCircle className="h-3.5 w-3.5 shrink-0" />
              <span>{error}</span>
            </div>
          )}
        </div>

        <div
          className="flex flex-wrap items-center justify-between gap-2 border-t px-5 py-3.5"
          style={{ borderColor: 'var(--wd-border)' }}
        >
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => onOpenAdvanced('extensions')}
              className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-xs opacity-80 hover:opacity-100"
              style={{ borderColor: 'var(--wd-border)' }}
            >
              <Plug className="h-3.5 w-3.5" />
              连接放大器 / 高级设置
            </button>
            <button
              type="button"
              onClick={onDismiss}
              className="rounded-lg px-2.5 py-1.5 text-xs opacity-65 hover:opacity-100"
            >
              稍后配置，先逛 Playground
            </button>
          </div>

          <button
            type="button"
            disabled={saving}
            onClick={() => void handleSave()}
            className="inline-flex items-center gap-1.5 rounded-lg px-4 py-1.5 text-xs font-semibold text-white disabled:opacity-50"
            style={{ backgroundColor: 'var(--wd-accent)' }}
          >
            {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
            保存并进入工作台
          </button>
        </div>
      </div>
    </div>
  )
}
