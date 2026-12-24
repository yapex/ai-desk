import type { ResearchDraftPlan } from '../types'

export type ResearchEngineOption = 'hybrid' | 'geminidock' | 'pi'

export function resolveAvailableEngines(plan: Pick<ResearchDraftPlan, 'available_engines' | 'gemini_dock_enabled'>): ResearchEngineOption[] {
  if (Array.isArray(plan.available_engines) && plan.available_engines.length > 0) {
    return plan.available_engines
  }
  if (plan.gemini_dock_enabled === false) {
    return ['pi']
  }
  return ['hybrid', 'geminidock', 'pi']
}

export function inferResearchEngine(
  steps: string[],
  plan: Pick<ResearchDraftPlan, 'available_engines' | 'gemini_dock_enabled' | 'recommended_engine'>
): ResearchEngineOption {
  const allowed = resolveAvailableEngines(plan)
  if (!allowed.includes('hybrid') && !allowed.includes('geminidock')) {
    return 'pi'
  }
  const s = new Set(steps)
  if (s.has('3r') || s.has('risk') || s.has('teardown')) {
    if (allowed.includes('hybrid')) return 'hybrid'
    if (allowed.includes('geminidock')) return 'geminidock'
  }
  return 'pi'
}

export function formatResearchEngineBadge(engine: string, piModelLabel?: string): string {
  const piTag = (piModelLabel || '').trim() || 'Pi Agent'
  if (engine === 'hybrid') return `Pi (${piTag}) 备料 → GeminiDock 分析`
  if (engine === 'geminidock') return 'GeminiDock（复用 Gemini 额度）'
  return `Pi Agent (${piTag})`
}

export function formatResearchEngineHint(engine: string, piModelLabel?: string): string {
  const piTag = (piModelLabel || '').trim() || 'Pi Agent'
  if (engine === 'hybrid') {
    return `点击确认前不会启动下载或消耗算力；数据准备走 Pi Agent (${piTag})，分析交由 GeminiDock`
  }
  if (engine === 'geminidock') {
    return '点击确认前不会启动下载或消耗算力；全流程交由本机 GeminiDock 执行'
  }
  return `点击确认前不会启动下载或消耗算力；全流程由隔离 Pi Agent (${piTag}) 执行`
}
