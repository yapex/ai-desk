import { useEffect, useState } from 'react'
import {
  AlertTriangle,
  ArrowLeft,
  Check,
  CheckCircle2,
  Clock,
  Loader2,
  Play,
  Square,
  XCircle,
  BookOpen,
} from 'lucide-react'
import { api } from '../api/client'
import type { ExistingAnalysisHint, ResearchDraftPlan, ResearchRunRecord } from '../types'
import {
  formatResearchEngineBadge,
  formatResearchEngineHint,
  inferResearchEngine,
  resolveAvailableEngines,
  type ResearchEngineOption,
} from '../utils/researchEngine'
import { resolveRiskGateDisplay } from '../utils/riskGateBadge'

interface ResearchFlowCardProps {
  query: string
  reason: string
  plan: ResearchDraftPlan
  activeRun: ResearchRunRecord | null
  starting: boolean
  error: string | null
  onCancelCard: () => void
  onConfirmStart: (steps: string[], engine: 'hybrid' | 'geminidock' | 'pi') => void
  onOpenExistingReport?: (hint: ExistingAnalysisHint) => void
  onRunUpdated: (run: ResearchRunRecord) => void
  onOpenReports: (run: ResearchRunRecord) => void
}

function formatDurationSec(totalSec: number): string {
  const s = Math.max(0, Math.floor(totalSec))
  if (s < 60) return `${s} 秒`
  const m = Math.floor(s / 60)
  const rem = s % 60
  return `${m} 分 ${rem} 秒`
}

export function ResearchFlowCard({
  query,
  reason,
  plan,
  activeRun,
  starting,
  error,
  onCancelCard,
  onConfirmStart,
  onOpenExistingReport,
  onRunUpdated,
  onOpenReports,
}: ResearchFlowCardProps) {
  const [selected, setSelected] = useState<string[]>(plan.selected_steps)
  const [engineOverride, setEngineOverride] = useState<ResearchEngineOption | null>(null)
  const [cancelling, setCancelling] = useState(false)
  const [gateNote, setGateNote] = useState('')
  const [gateSubmitting, setGateSubmitting] = useState(false)
  const [gateError, setGateError] = useState<string | null>(null)
  const [dqExpanded, setDqExpanded] = useState(false)
  const [dqDetail, setDqDetail] = useState<import('../types').DataQualitySummary | null>(null)

  const activeDqSnap = (activeRun?.l0_summary as Record<string, unknown> | undefined)?.data_quality as
    | import('../types').DataQualitySummary
    | undefined
  const activeRiskDisp = resolveRiskGateDisplay(activeRun?.risk_gate)
  const isDqGate = activeRun?.status === 'waiting_human' && activeRun?.current_step === 'waiting_human:data_quality_gate'

  useEffect(() => {
    setDqExpanded(false)
    setDqDetail(null)
    if (!activeRun?.id) return
    if (isDqGate || activeDqSnap?.badge) {
      let alive = true
      api.getResearchRunDataQuality(activeRun.id)
        .then((res) => {
          if (alive && res.available && res.data_quality) {
            setDqDetail(res.data_quality)
          }
        })
        .catch(() => {})
      return () => {
        alive = false
      }
    }
  }, [activeRun?.id, isDqGate, activeDqSnap?.badge])
  const [nowMs, setNowMs] = useState(() => Date.now())

  useEffect(() => {
    setSelected(plan.selected_steps)
    setEngineOverride(null)
  }, [plan.symbol, plan.period, plan.intent_kind, plan.selected_steps.join(',')])

  // Poll active run & tick heartbeat clock while running
  useEffect(() => {
    if (!activeRun || activeRun.status !== 'running') return
    const timer = window.setInterval(() => {
      void api
        .getResearchRun(activeRun.id)
        .then((res) => onRunUpdated(res.run))
        .catch(() => {})
    }, 2500)
    const tick = window.setInterval(() => setNowMs(Date.now()), 1000)
    return () => {
      window.clearInterval(timer)
      window.clearInterval(tick)
    }
  }, [activeRun?.id, activeRun?.status, onRunUpdated])

  const existingHint = plan.existing_analysis || null
  const elapsedSec =
    activeRun && activeRun.created_at
      ? Math.max(0, (nowMs - Date.parse(activeRun.created_at)) / 1000)
      : 0
  const heartbeatAgeSec =
    activeRun && activeRun.updated_at
      ? Math.max(0, (nowMs - Date.parse(activeRun.updated_at)) / 1000)
      : 0

  const availableEngines = resolveAvailableEngines(plan)
  const inferredEngine = inferResearchEngine(selected, plan)
  const effEngine: ResearchEngineOption =
    engineOverride && availableEngines.includes(engineOverride) ? engineOverride : inferredEngine
  const piModelLabel = plan.pi_model_label || ''
  const toggleStep = (key: string) => {
    setSelected((prev) =>
      prev.includes(key) ? prev.filter((k) => k !== key) : [...prev, key]
    )
  }

  const handleStop = async () => {
    if (!activeRun) return
    setCancelling(true)
    try {
      const res = await api.cancelResearchRun(activeRun.id)
      onRunUpdated(res.run)
    } catch {
      // ignore
    } finally {
      setCancelling(false)
    }
  }

  const handleGateDecision = async (
    action: 'continue' | 'continue_partial' | 'stop_and_archive' | 'retry_prepare' | 'continue_with_gaps',
    rings?: string[]
  ) => {
    if (!activeRun) return
    setGateSubmitting(true)
    setGateError(null)
    try {
      const res = await api.submitResearchGateDecision(activeRun.id, {
        action,
        rings,
        human_note: gateNote.trim(),
      })
      onRunUpdated(res.run)
      setGateNote('')
    } catch (err) {
      setGateError(err instanceof Error ? err.message : '提交闸门决策失败')
    } finally {
      setGateSubmitting(false)
    }
  }

  return (
    <div
      className="flex h-full min-h-0 flex-col overflow-y-auto px-4 py-6"
      style={{ backgroundColor: 'var(--wd-bg)', color: 'var(--wd-ink)' }}
    >
      <div className="mx-auto w-full max-w-2xl space-y-4">
        <div className="flex items-center justify-between gap-2">
          <button
            type="button"
            onClick={onCancelCard}
            className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-semibold hover:bg-black/5"
            style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface)' }}
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            返回案头
          </button>
        </div>

        {/* User Utterance Bubble */}
        <div className="flex justify-end">
          <div
            className="max-w-[90%] rounded-2xl rounded-tr-sm px-4 py-2.5 text-sm font-medium text-white shadow-sm"
            style={{ backgroundColor: 'var(--wd-accent)' }}
          >
            {query}
          </div>
        </div>

        {/* Configurable Flow Card or Live Progress */}
        <div
          className="rounded-2xl border p-5 shadow-sm space-y-4"
          style={{
            backgroundColor: 'var(--wd-surface)',
            borderColor: 'var(--wd-border)',
          }}
        >
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <h2 className="flex flex-wrap items-center gap-2 text-sm font-bold sm:text-base">
                <span>
                  {activeRun ? '投研流水线执行中' : '确认投研流程'} · {plan.company_name}
                  {plan.symbol ? `（${plan.symbol}${plan.period ? ` · ${plan.period}` : ''}）` : ''}
                </span>
                {(dqDetail || activeDqSnap)?.badge && (
                  <span
                    title={(dqDetail || activeDqSnap)?.headline || ''}
                    className="rounded-full border px-2 py-0.5 text-[11px] font-semibold"
                    style={{ borderColor: 'var(--wd-border)' }}
                  >
                    {(dqDetail || activeDqSnap)?.badge}
                  </span>
                )}
                {activeRiskDisp && (
                  <span
                    title={activeRiskDisp.tooltip}
                    className={`rounded-full border px-2 py-0.5 text-[11px] font-semibold ${activeRiskDisp.pillClass}`}
                  >
                    {activeRiskDisp.badge}
                  </span>
                )}
              </h2>
              <p className="mt-1 text-xs opacity-65">{reason}</p>
            </div>
            <span
              className={`rounded-full px-2.5 py-0.5 text-[11px] font-bold whitespace-nowrap ${
                (activeRun ? activeRun.engine : effEngine) === 'pi'
                  ? 'bg-blue-100 text-blue-800 dark:bg-blue-950/60 dark:text-blue-200'
                  : 'bg-emerald-100 text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200'
              }`}
            >
              {activeRun
                ? `引擎：${formatResearchEngineBadge(activeRun.engine, piModelLabel)}`
                : `执行引擎：${formatResearchEngineBadge(effEngine, piModelLabel)}`}
            </span>
          </div>

          {!activeRun && availableEngines.length > 1 && (
            <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
              <span className="opacity-60">切换执行引擎：</span>
              {availableEngines.map((eng) => {
                const isActive = effEngine === eng
                const label =
                  eng === 'hybrid'
                    ? '混合（Pi 备料 + GeminiDock）'
                    : eng === 'geminidock'
                      ? '仅 GeminiDock'
                      : `纯 Pi Agent${piModelLabel ? ` (${piModelLabel})` : ''}`
                return (
                  <button
                    key={eng}
                    type="button"
                    onClick={() => setEngineOverride(eng)}
                    className="rounded-lg border px-2 py-0.5 font-medium transition-colors"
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
                            opacity: 0.7,
                          }
                    }
                  >
                    {label}
                  </button>
                )
              })}
            </div>
          )}

          {!activeRun ? (
            <>
              {existingHint && (
                <div
                  className={`flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3.5 py-2.5 text-xs ${
                    existingHint.recommend_skip
                      ? 'border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-700/60 dark:bg-amber-950/40 dark:text-amber-100'
                      : 'border-sky-300 bg-sky-50 text-sky-900 dark:border-sky-700/60 dark:bg-sky-950/40 dark:text-sky-100'
                  }`}
                >
                  <div className="flex min-w-0 items-start gap-2">
                    <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                    <div className="min-w-0">
                      <div className="font-semibold">
                        {existingHint.recommend_skip ? '近期已有相同分析（可跳过重跑）' : 'Skill 版本已更新（建议重跑）'}
                      </div>
                      <div className="mt-0.5 text-[11px] opacity-85">{existingHint.message}</div>
                    </div>
                  </div>
                  {onOpenExistingReport && (
                    <button
                      type="button"
                      onClick={() => onOpenExistingReport(existingHint)}
                      className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-white/90 px-2.5 py-1 text-[11px] font-semibold text-stone-900 shadow-xs ring-1 ring-black/10 hover:bg-white"
                    >
                      <BookOpen className="h-3 w-3" />
                      直接查看已有报告
                    </button>
                  )}
                </div>
              )}

              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                {plan.available_steps.map((opt) => {
                  const isOn = selected.includes(opt.key)
                  return (
                    <button
                      key={opt.key}
                      type="button"
                      onClick={() => toggleStep(opt.key)}
                      className={`flex items-start justify-between gap-3 rounded-xl border p-3 text-left transition-colors ${
                        isOn ? 'border-[var(--wd-accent)]' : 'opacity-75 hover:opacity-100'
                      }`}
                      style={{
                        backgroundColor: isOn ? 'var(--wd-accent-soft)' : 'var(--wd-surface-soft)',
                        borderColor: isOn ? 'var(--wd-accent)' : 'var(--wd-border)',
                      }}
                    >
                      <div className="min-w-0">
                        <div className="text-xs font-bold">{opt.label}</div>
                        <div className="mt-0.5 text-[11px] opacity-65 leading-snug">{opt.desc}</div>
                      </div>
                      <span
                        className={`mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded border text-[10px] ${
                          isOn ? 'border-transparent text-white' : 'border-stone-400/60'
                        }`}
                        style={isOn ? { backgroundColor: 'var(--wd-accent)' } : undefined}
                      >
                        {isOn && <Check className="h-3 w-3" />}
                      </span>
                    </button>
                  )
                })}
              </div>

              {error && (
                <div className="rounded-xl border border-rose-300 bg-rose-50 px-3 py-2 text-xs text-rose-800">
                  {error}
                </div>
              )}

              <div
                className="flex flex-wrap items-center justify-between gap-2 border-t pt-3"
                style={{ borderColor: 'var(--wd-border)' }}
              >
                <span className="text-[11px] opacity-60">
                  {formatResearchEngineHint(effEngine, piModelLabel)}
                </span>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={onCancelCard}
                    className="rounded-xl border px-3 py-2 text-xs font-medium hover:bg-black/5"
                    style={{ borderColor: 'var(--wd-border)' }}
                  >
                    取消
                  </button>
                  <button
                    type="button"
                    disabled={starting || selected.length === 0}
                    onClick={() => onConfirmStart(selected, effEngine)}
                    className="inline-flex items-center gap-1.5 rounded-xl px-4 py-2 text-xs font-semibold text-white disabled:opacity-50"
                    style={{ backgroundColor: 'var(--wd-accent)' }}
                  >
                    {starting ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
                    {existingHint?.recommend_skip ? '仍要重新执行' : '一键确认，开始执行'}
                  </button>
                </div>
              </div>
            </>
          ) : (
            <div className="space-y-3">
              {activeRun.status === 'running' && (
                <div
                  className="flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3 py-2 text-[11px]"
                  style={{
                    backgroundColor: 'var(--wd-surface-soft)',
                    borderColor: 'var(--wd-border)',
                  }}
                >
                  <span className="inline-flex items-center gap-1.5 font-medium">
                    <Clock className="h-3.5 w-3.5 opacity-65" />
                    当前阶段：{activeRun.current_step || '初始化'} · 已用时 {formatDurationSec(elapsedSec)}
                  </span>
                  <span className="opacity-65">
                    最近活动 {formatDurationSec(heartbeatAgeSec)} 前
                  </span>
                </div>
              )}
              <div className="space-y-2">
                {(activeRun.step_records || []).map((st) => (
                  <div
                    key={st.id}
                    className="flex items-center justify-between gap-3 rounded-xl border px-3.5 py-2.5 text-xs"
                    style={{
                      backgroundColor:
                        st.status === 'running' ? 'var(--wd-accent-soft)' : 'var(--wd-surface-soft)',
                      borderColor: st.status === 'running' ? 'var(--wd-accent)' : 'var(--wd-border)',
                    }}
                  >
                    <div className="flex min-w-0 items-center gap-2.5">
                      {st.status === 'done' ? (
                        <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-600" />
                      ) : st.status === 'running' ? (
                        <Loader2 className="h-4 w-4 shrink-0 animate-spin" style={{ color: 'var(--wd-accent)' }} />
                      ) : st.status === 'error' || st.status === 'cancelled' ? (
                        <XCircle className="h-4 w-4 shrink-0 text-rose-500" />
                      ) : (
                        <span className="h-3.5 w-3.5 shrink-0 rounded-full border border-stone-400/50" />
                      )}
                      <div className="min-w-0">
                        <div className="truncate font-semibold">{st.label}</div>
                        {st.log_tail && (
                          <div className="truncate font-mono text-[10px] opacity-60">{st.log_tail}</div>
                        )}
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-1.5">
                      {st.step_key === 'risk' && st.status === 'done' && activeRiskDisp && (
                        <span
                          title={activeRiskDisp.tooltip}
                          className={`rounded-full border px-2 py-0.5 text-[10px] font-bold ${activeRiskDisp.pillClass}`}
                        >
                          {activeRiskDisp.badge}
                        </span>
                      )}
                      {st.l0_passed === true && (
                        <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-bold text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200">
                          L0 PASS
                        </span>
                      )}
                      {st.l0_passed === false && (
                        <span className="rounded-full bg-amber-100 px-2 py-0.5 text-[10px] font-bold text-amber-800">
                          L0 待核
                        </span>
                      )}
                      <span className="text-[11px] opacity-65">
                        {st.status === 'done'
                          ? '已完成'
                          : st.status === 'running'
                            ? '运行中'
                            : st.status === 'error'
                              ? '失败'
                              : st.status === 'cancelled'
                                ? '已取消'
                                : '排队'}
                      </span>
                    </div>
                  </div>
                ))}
              </div>

              {activeRun.status !== 'waiting_human' && activeRiskDisp?.needsAttention && (
                <div className={`space-y-1.5 rounded-xl border p-3 text-xs ${activeRiskDisp.bannerClass}`}>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 font-semibold">
                      <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
                      <span>排雷灯号提醒 · 后续流程已自动继续（无需人工审批）</span>
                    </div>
                    <span className={`rounded-full border px-2 py-0.5 text-[10px] font-bold ${activeRiskDisp.pillClass}`}>
                      {activeRiskDisp.badge}
                    </span>
                  </div>
                  {activeRun.risk_gate?.headline && (
                    <div className="leading-relaxed opacity-90">{activeRun.risk_gate.headline}</div>
                  )}
                  {(activeRun.risk_gate?.red_flags || []).length > 0 && (
                    <div className="text-[11px] font-medium">
                      命中红灯：{(activeRun.risk_gate?.red_flags || []).join('；')}
                    </div>
                  )}
                  {activeRun.risk_gate?.top_doubt && (
                    <div className="text-[11px] opacity-80">
                      最大未排除疑点：{activeRun.risk_gate.top_doubt}
                    </div>
                  )}
                </div>
              )}

              {activeRun.status === 'waiting_human' && isDqGate && (
                <div className="space-y-3 rounded-xl border border-rose-400/70 bg-rose-50/80 p-3.5 text-xs dark:border-rose-700 dark:bg-rose-950/30">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2 font-semibold text-rose-900 dark:text-rose-200">
                      <AlertTriangle className="h-4 w-4 shrink-0" />
                      <span>Wave 0 数据体检闸门已拦截（0 Token）· 等待人工决策</span>
                    </div>
                    <span className="rounded-full bg-rose-200/80 px-2.5 py-0.5 text-[11px] font-bold text-rose-950 dark:bg-rose-900/60 dark:text-rose-100">
                      {(dqDetail || activeDqSnap)?.badge || '🔴 数据阻断'}
                    </span>
                  </div>
                  {(dqDetail || activeDqSnap)?.headline && (
                    <div className="leading-relaxed opacity-90">{(dqDetail || activeDqSnap)?.headline}</div>
                  )}
                  {(dqDetail?.items || []).length > 0 && (
                    <div className="space-y-1.5">
                      <button
                        type="button"
                        onClick={() => setDqExpanded((v) => !v)}
                        className="text-[11px] font-semibold underline opacity-85 hover:opacity-100"
                      >
                        {dqExpanded ? '收起缺口明细' : `展开缺口与异常明细（${dqDetail?.items?.length || 0} 项）`}
                      </button>
                      {dqExpanded && (
                        <div className="max-h-48 space-y-1 overflow-y-auto rounded-lg border border-rose-300/60 bg-white/80 p-2 text-[11px] dark:border-rose-800 dark:bg-black/20">
                          {(dqDetail?.items || []).map((it, idx) => (
                            <div key={`${it.field}-${it.period}-${idx}`} className="leading-snug">
                              <span className="font-semibold">
                                [{it.severity}] {it.field_label || it.field}@{it.period || '当期'}
                              </span>
                              ：{it.reason_zh || it.reason_code}
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  )}
                  <textarea
                    rows={2}
                    value={gateNote}
                    onChange={(e) => setGateNote(e.target.value)}
                    placeholder="可选：填写人工确认备注（如确认带缺口放行，备注将透传给后续分析环）"
                    className="w-full rounded-lg border px-2.5 py-1.5 text-xs"
                    style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                  />
                  {gateError && <div className="text-[11px] text-rose-600">{gateError}</div>}
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      disabled={gateSubmitting}
                      onClick={() => void handleGateDecision('retry_prepare')}
                      className="inline-flex items-center gap-1 rounded-lg px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-50"
                      style={{ backgroundColor: 'var(--wd-accent)' }}
                    >
                      重抽数据并重试
                    </button>
                    {(() => {
                      const dqObj = dqDetail || activeDqSnap
                      const basisAnomalyCount = dqObj?.summary_counts?.by_reason?.basis_anomaly || 0
                      const hasBasisAnomaly =
                        basisAnomalyCount > 0 ||
                        (dqDetail?.items || []).some((it) => it.reason_code === 'basis_anomaly' && it.severity === 'blocking')
                      return (
                        <button
                          type="button"
                          disabled={gateSubmitting || hasBasisAnomaly}
                          title={hasBasisAnomaly ? '存在 S1–S4 口径异常/错数，禁止带错数继续跑' : undefined}
                          onClick={() => void handleGateDecision('continue_with_gaps')}
                          className="rounded-lg border px-2.5 py-1.5 text-xs font-semibold hover:bg-black/5 disabled:cursor-not-allowed disabled:opacity-45"
                          style={{ borderColor: 'var(--wd-border)' }}
                        >
                          {hasBasisAnomaly ? '错数禁放行（请先重抽）' : '确认带缺口继续跑'}
                        </button>
                      )
                    })()}
                    <button
                      type="button"
                      disabled={gateSubmitting}
                      onClick={() => void handleGateDecision('stop_and_archive')}
                      className="rounded-lg border border-rose-300 px-2.5 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-50 disabled:opacity-50"
                    >
                      中止并归档
                    </button>
                  </div>
                </div>
              )}

              {activeRun.status === 'waiting_human' && !isDqGate && (
                <div className="space-y-3 rounded-xl border border-amber-400/70 bg-amber-50/80 p-3.5 text-xs dark:border-amber-700 dark:bg-amber-950/30">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2 font-semibold text-amber-900 dark:text-amber-200">
                      <AlertTriangle className="h-4 w-4 shrink-0" />
                      <span>排雷闸门已拦截 · 等待人工决策</span>
                    </div>
                    <span className="rounded-full bg-amber-200/80 px-2.5 py-0.5 text-[11px] font-bold text-amber-950 dark:bg-amber-900/60 dark:text-amber-100">
                      {activeRun.risk_gate?.tier_label || activeRun.risk_gate?.tier_code || '待核验'}
                    </span>
                  </div>
                  {activeRun.risk_gate?.headline && (
                    <div className="leading-relaxed opacity-90">{activeRun.risk_gate.headline}</div>
                  )}
                  {(activeRun.risk_gate?.red_flags || []).length > 0 && (
                    <div className="text-[11px] text-rose-700 dark:text-rose-300">
                      命中红灯：{(activeRun.risk_gate?.red_flags || []).join('；')}
                    </div>
                  )}
                  {activeRun.risk_gate?.top_doubt && (
                    <div className="text-[11px] opacity-75">
                      最大未排除疑点：{activeRun.risk_gate.top_doubt}
                    </div>
                  )}
                  <textarea
                    rows={2}
                    value={gateNote}
                    onChange={(e) => setGateNote(e.target.value)}
                    placeholder="可选：填写人工关注指令（将透传给 3R 与拆解 Wave 2）"
                    className="w-full rounded-lg border px-2.5 py-1.5 text-xs"
                    style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                  />
                  {gateError && <div className="text-[11px] text-rose-600">{gateError}</div>}
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      disabled={gateSubmitting}
                      onClick={() => void handleGateDecision('continue', ['3r', 'teardown'])}
                      className="inline-flex items-center gap-1 rounded-lg px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-50"
                      style={{ backgroundColor: 'var(--wd-accent)' }}
                    >
                      继续并发跑 3R + 拆解
                    </button>
                    <button
                      type="button"
                      disabled={gateSubmitting}
                      onClick={() => void handleGateDecision('continue_partial', ['3r'])}
                      className="rounded-lg border px-2.5 py-1.5 text-xs font-semibold hover:bg-black/5 disabled:opacity-50"
                      style={{ borderColor: 'var(--wd-border)' }}
                    >
                      仅跑 3R
                    </button>
                    <button
                      type="button"
                      disabled={gateSubmitting}
                      onClick={() => void handleGateDecision('continue_partial', ['teardown'])}
                      className="rounded-lg border px-2.5 py-1.5 text-xs font-semibold hover:bg-black/5 disabled:opacity-50"
                      style={{ borderColor: 'var(--wd-border)' }}
                    >
                      仅跑拆解
                    </button>
                    <button
                      type="button"
                      disabled={gateSubmitting}
                      onClick={() => void handleGateDecision('stop_and_archive')}
                      className="rounded-lg border border-rose-300 px-2.5 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-50 disabled:opacity-50"
                    >
                      确认剔除并归档
                    </button>
                    <button
                      type="button"
                      onClick={() => onOpenReports(activeRun)}
                      className="ml-auto inline-flex items-center gap-1 text-[11px] underline opacity-80 hover:opacity-100"
                    >
                      <BookOpen className="h-3 w-3" />
                      先看排雷报告
                    </button>
                  </div>
                </div>
              )}

              {activeRun.error && (
                <div className="rounded-xl border border-rose-300 bg-rose-50 px-3 py-2 text-xs text-rose-800">
                  {activeRun.error}
                </div>
              )}

              <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                <span className="text-[11px] opacity-60">
                  状态：{activeRun.status} {activeRun.current_step ? `· ${activeRun.current_step}` : ''}
                </span>
                <div className="flex items-center gap-2">
                  {activeRun.status === 'running' && (
                    <button
                      type="button"
                      disabled={cancelling}
                      onClick={() => void handleStop()}
                      className="inline-flex items-center gap-1 rounded-xl border border-rose-300 px-3 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-50"
                    >
                      <Square className="h-3 w-3" />
                      停止
                    </button>
                  )}
                  {(activeRun.status === 'done' || activeRun.status === 'done_gated') && (
                    <button
                      type="button"
                      onClick={() => onOpenReports(activeRun)}
                      className="inline-flex items-center gap-1.5 rounded-xl px-4 py-2 text-xs font-semibold text-white"
                      style={{ backgroundColor: 'var(--wd-accent)' }}
                    >
                      <BookOpen className="h-3.5 w-3.5" />
                      {activeRun.status === 'done_gated' ? '查看排雷归档报告' : '进入全宽报告精读与问答'}
                    </button>
                  )}
                </div>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
