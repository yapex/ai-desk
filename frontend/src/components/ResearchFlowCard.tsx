import { useEffect, useState } from 'react'
import {
  ArrowLeft,
  Check,
  CheckCircle2,
  Loader2,
  Play,
  Square,
  XCircle,
  BookOpen,
} from 'lucide-react'
import { api } from '../api/client'
import type { ResearchDraftPlan, ResearchRunRecord } from '../types'

interface ResearchFlowCardProps {
  query: string
  reason: string
  plan: ResearchDraftPlan
  activeRun: ResearchRunRecord | null
  starting: boolean
  error: string | null
  onCancelCard: () => void
  onConfirmStart: (steps: string[], engine: 'geminidock' | 'pi') => void
  onRunUpdated: (run: ResearchRunRecord) => void
  onOpenReports: (run: ResearchRunRecord) => void
}

function inferEngine(steps: string[]): 'geminidock' | 'pi' {
  const s = new Set(steps)
  if (s.has('3r') && s.has('risk') && s.has('teardown')) return 'geminidock'
  return 'pi'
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
  onRunUpdated,
  onOpenReports,
}: ResearchFlowCardProps) {
  const [selected, setSelected] = useState<string[]>(plan.selected_steps)
  const [cancelling, setCancelling] = useState(false)

  useEffect(() => {
    setSelected(plan.selected_steps)
  }, [plan.symbol, plan.period, plan.intent_kind, plan.selected_steps.join(',')])

  // Poll active run while running
  useEffect(() => {
    if (!activeRun || activeRun.status !== 'running') return
    const timer = window.setInterval(() => {
      void api
        .getResearchRun(activeRun.id)
        .then((res) => onRunUpdated(res.run))
        .catch(() => {})
    }, 1800)
    return () => window.clearInterval(timer)
  }, [activeRun?.id, activeRun?.status, onRunUpdated])

  const effEngine = inferEngine(selected)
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
              <h2 className="text-sm font-bold sm:text-base">
                {activeRun ? '投研流水线执行中' : '确认投研流程'} · {plan.company_name}
                {plan.symbol ? `（${plan.symbol}${plan.period ? ` · ${plan.period}` : ''}）` : ''}
              </h2>
              <p className="mt-1 text-xs opacity-65">{reason}</p>
            </div>
            <span
              className={`rounded-full px-2.5 py-0.5 text-[11px] font-bold whitespace-nowrap ${
                effEngine === 'geminidock'
                  ? 'bg-emerald-100 text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200'
                  : 'bg-blue-100 text-blue-800 dark:bg-blue-950/60 dark:text-blue-200'
              }`}
            >
              {activeRun
                ? activeRun.engine === 'geminidock'
                  ? '引擎：GeminiDock'
                  : '引擎：Pi Agent'
                : effEngine === 'geminidock'
                  ? '自动路由：GeminiDock（0 API费）'
                  : '自动路由：Pi 投研 Agent'}
            </span>
          </div>

          {!activeRun ? (
            <>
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
                  点击确认前不会启动下载或消耗算力；全三件套自动走 GeminiDock，单件走隔离 Pi Agent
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
                    一键确认，开始执行
                  </button>
                </div>
              </div>
            </>
          ) : (
            <div className="space-y-3">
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
                  {activeRun.status === 'done' && (
                    <button
                      type="button"
                      onClick={() => onOpenReports(activeRun)}
                      className="inline-flex items-center gap-1.5 rounded-xl px-4 py-2 text-xs font-semibold text-white"
                      style={{ backgroundColor: 'var(--wd-accent)' }}
                    >
                      <BookOpen className="h-3.5 w-3.5" />
                      进入全宽报告精读与问答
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
