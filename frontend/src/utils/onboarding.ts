import type {
  AppConfig,
  LLMProfileInput,
  LLMProtocol,
  LLMTaskRoutes,
  PiAgentConfig,
} from '../types/index.ts'

export interface OnboardingPreset {
  id: string
  label: string
  protocol: LLMProtocol
  base_url: string
  default_model: string
  suggested_models: string[]
  requires_api_key: boolean
  pi_provider: string
  pi_api_style: 'openai-completions' | 'openai-responses' | 'anthropic-messages' | 'google-generative-ai'
  pi_use_custom_base_url: boolean
  hint: string
}

export const ONBOARDING_PRESETS: readonly OnboardingPreset[] = [
  {
    id: 'deepseek',
    label: 'DeepSeek',
    protocol: 'openai_compatible',
    base_url: 'https://api.deepseek.com/v1',
    default_model: 'deepseek-chat',
    suggested_models: ['deepseek-chat', 'deepseek-reasoner'],
    requires_api_key: true,
    pi_provider: 'deepseek',
    pi_api_style: 'openai-completions',
    pi_use_custom_base_url: true,
    hint: '性价比高，中文财报与长文精读友好',
  },
  {
    id: 'openai',
    label: 'OpenAI',
    protocol: 'openai_compatible',
    base_url: 'https://api.openai.com/v1',
    default_model: 'gpt-4o-mini',
    suggested_models: ['gpt-4o-mini', 'gpt-4o', 'gpt-4.1'],
    requires_api_key: true,
    pi_provider: 'openai',
    pi_api_style: 'openai-completions',
    pi_use_custom_base_url: false,
    hint: 'OpenAI 官方接口',
  },
  {
    id: 'anthropic',
    label: 'Anthropic Claude',
    protocol: 'anthropic',
    base_url: 'https://api.anthropic.com',
    default_model: 'claude-sonnet-4-20250514',
    suggested_models: ['claude-sonnet-4-20250514', 'claude-3-5-haiku-latest'],
    requires_api_key: true,
    pi_provider: 'anthropic',
    pi_api_style: 'anthropic-messages',
    pi_use_custom_base_url: false,
    hint: '原生 Anthropic Messages 协议',
  },
  {
    id: 'gemini',
    label: 'Google Gemini',
    protocol: 'gemini',
    base_url: 'https://generativelanguage.googleapis.com/v1beta',
    default_model: 'gemini-2.5-flash',
    suggested_models: ['gemini-2.5-flash', 'gemini-2.5-pro'],
    requires_api_key: true,
    pi_provider: 'google',
    pi_api_style: 'google-generative-ai',
    pi_use_custom_base_url: false,
    hint: 'Google Gemini API Key 直连',
  },
  {
    id: 'openrouter',
    label: 'OpenRouter',
    protocol: 'openai_compatible',
    base_url: 'https://openrouter.ai/api/v1',
    default_model: 'google/gemini-2.5-flash',
    suggested_models: [
      'google/gemini-2.5-flash',
      'anthropic/claude-sonnet-4',
      'deepseek/deepseek-chat-v3-0324',
    ],
    requires_api_key: true,
    pi_provider: 'openrouter',
    pi_api_style: 'openai-completions',
    pi_use_custom_base_url: true,
    hint: '一个 Key 切换多家大模型',
  },
  {
    id: 'ollama',
    label: 'Ollama 本地模型',
    protocol: 'openai_compatible',
    base_url: 'http://host.docker.internal:11434/v1',
    default_model: 'qwen2.5:14b',
    suggested_models: ['qwen2.5:14b', 'deepseek-r1:14b', 'llama3.3'],
    requires_api_key: false,
    pi_provider: 'ollama',
    pi_api_style: 'openai-completions',
    pi_use_custom_base_url: true,
    hint: '免 Key 连接宿主机 Ollama',
  },
  {
    id: 'custom',
    label: '自定义 OpenAI 兼容',
    protocol: 'openai_compatible',
    base_url: '',
    default_model: '',
    suggested_models: [],
    requires_api_key: false,
    pi_provider: 'custom',
    pi_api_style: 'openai-completions',
    pi_use_custom_base_url: true,
    hint: '任意兼容 /v1/chat/completions 的网关或自建服务',
  },
]

export function getOnboardingPreset(presetId: string): OnboardingPreset {
  return ONBOARDING_PRESETS.find((p) => p.id === presetId) || ONBOARDING_PRESETS[0]
}

export function shouldShowOnboarding(
  config: Pick<AppConfig, 'needs_onboarding'> | null | undefined,
  dismissedInSession: boolean
): boolean {
  return Boolean(config?.needs_onboarding) && !dismissedInSession
}

export interface BuildOnboardingPayloadInput {
  config: AppConfig
  presetId: string
  apiKey: string
  baseUrl: string
  model: string
  profileName?: string
}

export function buildOnboardingSettingsPayload(input: BuildOnboardingPayloadInput): {
  llm_profiles: LLMProfileInput[]
  default_profile_id: string
  task_routes: LLMTaskRoutes
  pi_agent_config: Partial<PiAgentConfig>
} {
  const preset = getOnboardingPreset(input.presetId)
  const cleanModel = input.model.trim() || preset.default_model
  const cleanBaseUrl = input.baseUrl.trim().replace(/\/+$/, '') || preset.base_url.replace(/\/+$/, '')
  const cleanKey = input.apiKey.trim()
  const cleanName = (input.profileName || '').trim() || `${preset.label}（主模型）`
  const piBaseUrl =
    preset.pi_use_custom_base_url || cleanBaseUrl !== preset.base_url.replace(/\/+$/, '')
      ? cleanBaseUrl
      : ''

  const existingProfiles: LLMProfileInput[] = (input.config.llm_profiles || []).map((p) => ({
    id: p.id,
    name: p.name,
    protocol: p.protocol,
    template_id: p.template_id,
    provider: p.provider,
    model: p.model,
    base_url: p.base_url,
    requires_api_key: p.requires_api_key,
    reasoning_effort: p.reasoning_effort ?? '',
    t3_options: { ...(p.t3_options || {}) },
  }))

  const primaryProfile: LLMProfileInput = {
    id: 'onboarding-primary',
    name: cleanName,
    protocol: preset.protocol,
    template_id: preset.id,
    provider: preset.pi_provider,
    model: cleanModel,
    base_url: cleanBaseUrl,
    ...(cleanKey ? { api_key: cleanKey } : {}),
    requires_api_key: preset.requires_api_key,
    reasoning_effort: '',
    t3_options: {},
  }

  let hasPrimary = false
  let hasBuiltinPi = false
  const nextProfiles = existingProfiles.map((p) => {
    if (p.id === 'onboarding-primary') {
      hasPrimary = true
      return primaryProfile
    }
    if (p.id === 'builtin-pi') {
      hasBuiltinPi = true
      return {
        ...p,
        provider: preset.pi_provider,
        model: cleanModel,
        base_url: piBaseUrl,
      }
    }
    return p
  })
  if (!hasPrimary) {
    nextProfiles.unshift(primaryProfile)
  }

  const piPatch: Partial<PiAgentConfig> = {
    provider: preset.pi_provider,
    model: cleanModel,
    api_style: preset.pi_api_style,
    base_url: piBaseUrl,
  }
  if (cleanKey) {
    piPatch.api_key = cleanKey
  }

  const taskRoutes: LLMTaskRoutes = {
    overview: null,
    qa: null,
    research: hasBuiltinPi ? 'builtin-pi' : null,
    writeback: null,
    annotate: null,
  }

  return {
    llm_profiles: nextProfiles,
    default_profile_id: 'onboarding-primary',
    task_routes: taskRoutes,
    pi_agent_config: piPatch,
  }
}
