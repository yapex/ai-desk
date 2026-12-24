import assert from 'node:assert/strict'
import test from 'node:test'

import {
  formatResearchEngineBadge,
  formatResearchEngineHint,
  inferResearchEngine,
  resolveAvailableEngines,
} from '../src/utils/researchEngine.ts'

test('inferResearchEngine stays on pi when GeminiDock is disabled', () => {
  const plan = {
    recommended_engine: 'pi' as const,
    available_engines: ['pi' as const],
    gemini_dock_enabled: false,
  }
  assert.deepEqual(resolveAvailableEngines(plan), ['pi'])
  assert.equal(inferResearchEngine(['prep', '3r', 'risk', 'teardown'], plan), 'pi')
  assert.equal(
    formatResearchEngineBadge('pi', 'anthropic/claude-sonnet-4-20250514'),
    'Pi Agent (anthropic/claude-sonnet-4-20250514)'
  )
  const hint = formatResearchEngineHint('pi', 'anthropic/claude-sonnet-4-20250514')
  assert.ok(!hint.includes('GeminiDock'))
  assert.ok(!hint.includes('Helium'))
})

test('inferResearchEngine recommends hybrid for analysis steps when GeminiDock is enabled', () => {
  const plan = {
    recommended_engine: 'hybrid' as const,
    available_engines: ['hybrid' as const, 'geminidock' as const, 'pi' as const],
    gemini_dock_enabled: true,
  }
  assert.equal(inferResearchEngine(['prep', 'teardown'], plan), 'hybrid')
  assert.equal(inferResearchEngine(['prep'], plan), 'pi')
  assert.equal(
    formatResearchEngineBadge('hybrid', 'google/gemini-2.5-pro'),
    'Pi (google/gemini-2.5-pro) 备料 → GeminiDock 分析'
  )
})
