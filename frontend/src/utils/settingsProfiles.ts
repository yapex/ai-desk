import type {
  AppConfig,
  LLMProfileInput,
  LLMProfilePublic,
  LLMProtocol,
  LLMProviderTemplate,
  LLMTaskRoutes,
} from '../types'

export interface DraftProfile extends LLMProfilePublic {
  api_key_input: string
  clear_api_key: boolean
  is_new?: boolean
}

export const SELECTABLE_PROTOCOLS: readonly LLMProtocol[] = [
  'pi',
  'gemini_dock',
  'openai_compatible',
  'anthropic',
  'gemini',
]

export function filterVisibleTemplates(
  templates: LLMProviderTemplate[] | undefined | null
): LLMProviderTemplate[] {
  return templates ? templates.filter((t) => t.protocol !== 't3') : []
}

function toDraftProfile(profile: LLMProfilePublic): DraftProfile {
  return {
    ...profile,
    reasoning_effort: profile.reasoning_effort ?? '',
    t3_options: { ...(profile.t3_options || {}) },
    api_key_input: '',
    clear_api_key: false,
  }
}

export function partitionSettingsProfiles(config: AppConfig): {
  profiles: DraftProfile[]
} {
  const drafts =
    config.llm_profiles && config.llm_profiles.length > 0
      ? config.llm_profiles.map(toDraftProfile)
      : []

  if (drafts.length === 0) {
    drafts.push({
      id: 'builtin-pi',
      name: '专属 Pi Agent（本机隔离）',
      protocol: 'pi',
      template_id: 'pi',
      provider: config.pi_agent_config?.provider || config.pi_provider || 'google-ai-ultra',
      model: config.pi_agent_config?.model || config.pi_model || 'gemini-helium',
      base_url: '',
      has_api_key: false,
      api_key_masked: '',
      requires_api_key: false,
      reasoning_effort: (config.pi_agent_config?.thinking || config.pi_thinking || 'xhigh') as DraftProfile['reasoning_effort'],
      t3_options: {},
      api_key_input: '',
      clear_api_key: false,
    })
  }
  return { profiles: drafts }
}

export function sanitizeTaskRoutes(
  routes: LLMTaskRoutes | undefined | null,
  profiles: DraftProfile[]
): LLMTaskRoutes {
  const ids = new Set(profiles.map((p) => p.id))
  const pick = (cand: string | null | undefined): string | null =>
    cand && ids.has(cand) ? cand : null
  return {
    overview: pick(routes?.overview),
    qa: pick(routes?.qa),
    research: pick(routes?.research),
    writeback: pick(routes?.writeback),
    annotate: pick(routes?.annotate),
  }
}

export function buildConfigSavePayload(args: {
  profiles: DraftProfile[]
  defaultProfileId: string
  taskRoutes: LLMTaskRoutes
}): {
  llm_profiles: LLMProfileInput[]
  default_profile_id: string
  task_routes: LLMTaskRoutes
} {
  const llm_profiles: LLMProfileInput[] = args.profiles.map((p) => ({
    id: p.id,
    name: p.name.trim() || p.id,
    protocol: p.protocol,
    template_id: p.template_id,
    provider: p.provider.trim(),
    model: p.model.trim(),
    base_url: p.base_url.trim(),
    api_key: p.api_key_input.trim() || undefined,
    clear_api_key: p.clear_api_key,
    requires_api_key: p.requires_api_key,
    reasoning_effort: p.reasoning_effort ?? '',
    t3_options: { ...(p.t3_options || {}) },
  }))
  const validIds = new Set(llm_profiles.map((p) => p.id))
  const default_profile_id = validIds.has(args.defaultProfileId)
    ? args.defaultProfileId
    : llm_profiles[0]?.id || ''
  return {
    llm_profiles,
    default_profile_id,
    task_routes: sanitizeTaskRoutes(args.taskRoutes, args.profiles),
  }
}
