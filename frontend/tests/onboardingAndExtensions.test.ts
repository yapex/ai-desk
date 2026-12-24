import assert from 'node:assert/strict'
import test from 'node:test'
import {
  buildOnboardingSettingsPayload,
  shouldShowOnboarding,
} from '../src/utils/onboarding.ts'
import type { AppConfig } from '../src/types/index.ts'

function makeBaseConfig(overrides: Partial<AppConfig> = {}): AppConfig {
  return {
    ai_mode: 'pi',
    has_gemini_api_key: false,
    gemini_api_key_masked: '',
    gemini_model: 'gemini-2.5-flash',
    gemini_base_url: 'https://generativelanguage.googleapis.com/v1beta',
    t3_provider: 'antigravity',
    t3_model: 'gemini-4-hydrogen',
    t3_options: {},
    needs_onboarding: true,
    llm_profiles: [
      {
        id: 'builtin-pi',
        name: '专属 Pi Agent（本机隔离）',
        protocol: 'pi',
        template_id: 'pi',
        provider: 'google-ai-ultra',
        model: 'gemini-helium',
        base_url: '',
        has_api_key: false,
        api_key_masked: '',
        requires_api_key: false,
        reasoning_effort: 'xhigh',
        t3_options: {},
      },
    ],
    default_profile_id: 'builtin-pi',
    task_routes: {
      overview: null,
      qa: null,
      research: 'builtin-pi',
      writeback: null,
      annotate: null,
    },
    active_qa_profile_needs_key: true,
    reader_prefs: {
      theme: 'warm',
      font_size: 16,
      font_family: 'sans',
      line_height: 1.75,
    },
    filing_prefs: {
      scan_mode: 'sliding_window',
      auto_prepass: true,
      lookahead_pages: 5,
      include_core_sections: true,
      concurrency: 4,
      max_annotations_per_page: 4,
      min_page_chars: 60,
      default_categories: ['corroborate', 'falsify', 'drift', 'risk'],
    },
    llm_provider_templates: [],
    gemini_model_options: [],
    t3_model_catalog: [],
    wiki_presets: [],
    inbox_history_limit: 20,
    inbox_retention_limit: 100,
    ...overrides,
  }
}

test('shouldShowOnboarding checks needs_onboarding and session dismissal', () => {
  assert.equal(shouldShowOnboarding(undefined, false), false)
  assert.equal(shouldShowOnboarding({ needs_onboarding: false }, false), false)
  assert.equal(shouldShowOnboarding({ needs_onboarding: true }, true), false)
  assert.equal(shouldShowOnboarding({ needs_onboarding: true }, false), true)
})

test('buildOnboardingSettingsPayload syncs DeepSeek custom base_url to Pi and keeps existing profiles', () => {
  const payload = buildOnboardingSettingsPayload({
    config: makeBaseConfig(),
    presetId: 'deepseek',
    apiKey: 'sk-deepseek-demo',
    baseUrl: 'https://api.deepseek.com/v1/',
    model: 'deepseek-chat',
  })

  assert.equal(payload.default_profile_id, 'onboarding-primary')
  assert.equal(payload.llm_profiles.length, 2)
  assert.equal(payload.llm_profiles[0].id, 'onboarding-primary')
  assert.equal(payload.llm_profiles[0].base_url, 'https://api.deepseek.com/v1')
  assert.equal(payload.llm_profiles[0].api_key, 'sk-deepseek-demo')
  assert.equal(payload.llm_profiles[1].id, 'builtin-pi')
  assert.equal(payload.llm_profiles[1].provider, 'deepseek')
  assert.equal(payload.llm_profiles[1].base_url, 'https://api.deepseek.com/v1')
  assert.equal(payload.task_routes.research, 'builtin-pi')
  assert.equal(payload.task_routes.qa, null)
  assert.equal(payload.pi_agent_config.provider, 'deepseek')
  assert.equal(payload.pi_agent_config.model, 'deepseek-chat')
  assert.equal(payload.pi_agent_config.api_style, 'openai-completions')
  assert.equal(payload.pi_agent_config.base_url, 'https://api.deepseek.com/v1')
  assert.equal(payload.pi_agent_config.api_key, 'sk-deepseek-demo')
})

test('buildOnboardingSettingsPayload handles OpenAI, Anthropic, Gemini, and Ollama presets cleanly', () => {
  const openai = buildOnboardingSettingsPayload({
    config: makeBaseConfig(),
    presetId: 'openai',
    apiKey: 'sk-openai-demo',
    baseUrl: 'https://api.openai.com/v1',
    model: 'gpt-4o-mini',
  })
  assert.equal(openai.pi_agent_config.provider, 'openai')
  assert.equal(openai.pi_agent_config.base_url, '')
  assert.equal(openai.pi_agent_config.api_style, 'openai-completions')

  const anthropic = buildOnboardingSettingsPayload({
    config: makeBaseConfig(),
    presetId: 'anthropic',
    apiKey: 'sk-ant-demo',
    baseUrl: 'https://api.anthropic.com',
    model: 'claude-sonnet-4-20250514',
  })
  assert.equal(anthropic.pi_agent_config.provider, 'anthropic')
  assert.equal(anthropic.pi_agent_config.api_style, 'anthropic-messages')
  assert.equal(anthropic.pi_agent_config.base_url, '')

  const gemini = buildOnboardingSettingsPayload({
    config: makeBaseConfig(),
    presetId: 'gemini',
    apiKey: 'AIza-demo',
    baseUrl: 'https://generativelanguage.googleapis.com/v1beta',
    model: 'gemini-2.5-flash',
  })
  assert.equal(gemini.pi_agent_config.provider, 'google')
  assert.equal(gemini.pi_agent_config.api_style, 'google-generative-ai')
  assert.equal(gemini.pi_agent_config.base_url, '')

  const ollama = buildOnboardingSettingsPayload({
    config: makeBaseConfig(),
    presetId: 'ollama',
    apiKey: '',
    baseUrl: 'http://host.docker.internal:11434/v1',
    model: 'qwen2.5:14b',
  })
  assert.equal(ollama.pi_agent_config.provider, 'ollama')
  assert.equal(ollama.pi_agent_config.base_url, 'http://host.docker.internal:11434/v1')
  assert.equal(ollama.pi_agent_config.api_key, undefined)
  assert.equal(ollama.llm_profiles[0].requires_api_key, false)
})
