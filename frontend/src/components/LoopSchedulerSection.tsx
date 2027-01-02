import { useCallback, useEffect, useState } from 'react'
import { Loader2, Play, RefreshCw } from 'lucide-react'
import { api } from '../api/client'
import type { LoopJobKey, LoopSchedulerStatusResponse, WikiProfile } from '../types'
import { formatLoopJobLabel } from '../utils/knowledgeLoop'

interface LoopSchedulerSectionProps {
  wikis: WikiProfile[]
  onMessage?: (msg: { text: string; isError?: boolean }) => void
}

const JOB_ORDER: LoopJobKey[] = [
  'daily_sprout',
  'nightly_curate',
  'cluster_mature',
  'conflict_scan',
  'primary_watch',
]

export function LoopSchedulerSection({ wikis, onMessage }: LoopSchedulerSectionProps) {
  const [status, setStatus] = useState<LoopSchedulerStatusResponse | null>(null)
  const [runningKey, setRunningKey] = useState<string>('')
  const [loading, setLoading] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const res = await api.getLoopScheduler()
      setStatus(res)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const handleToggleMaster = async (enabled: boolean) => {
    const res = await api.updateLoopScheduler({ enabled })
    setStatus(res)
    onMessage?.({ text: enabled ? '已开启夜班调度器总开关' : '已暂停夜班调度器总开关' })
  }

  const handleUpdateJob = async (
    key: LoopJobKey,
    patch: { enabled?: boolean; time?: string; max_items?: number }
  ) => {
    const res = await api.updateLoopScheduler({ jobs: { [key]: patch } })
    setStatus(res)
  }

  const handleRunNow = async (key: LoopJobKey) => {
    setRunningKey(key)
    try {
      const res = await api.runLoopJobNow(key)
      await load()
      const msg = res.run?.summary
        ? `${formatLoopJobLabel(key)}：${res.run.summary}`
        : `${formatLoopJobLabel(key)}：已入队后台执行（${res.status || 'queued'}），稍后刷新查看结果`
      onMessage?.({ text: msg })
    } catch (err) {
      onMessage?.({
        text: err instanceof Error ? err.message : '任务试跑失败',
        isError: true,
      })
    } finally {
      setRunningKey('')
    }
  }

  const prefs = status?.prefs

  return (
    <section
      className="rounded-xl border p-4 space-y-3"
      style={{ backgroundColor: 'var(--wd-surface-soft)', borderColor: 'var(--wd-border)' }}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="text-sm font-bold">知识闭环与夜班三舱调度控制台</div>
          <div className="text-[11px] opacity-65">
            默认全部关闭，开启后单线程串行运行，产出统一投递至收件箱；CLI：<code>ai-desk loop status --json</code>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => void load()}
            className="rounded-lg border p-1.5 hover:bg-black/5"
            style={{ borderColor: 'var(--wd-border)' }}
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
          </button>
          <label className="inline-flex items-center gap-1.5 text-xs font-semibold cursor-pointer">
            <input
              type="checkbox"
              checked={Boolean(prefs?.enabled)}
              onChange={(e) => void handleToggleMaster(e.target.checked)}
              className="accent-[var(--wd-accent)]"
            />
            总开关
          </label>
        </div>
      </div>

      {prefs && (
        <>
          <div className="grid gap-3 sm:grid-cols-2 text-xs">
            <label className="space-y-1">
              <span className="font-medium opacity-75">主知识库</span>
              <select
                value={prefs.target_wiki_id}
                onChange={(e) => {
                  void api.updateLoopScheduler({ target_wiki_id: e.target.value }).then(setStatus)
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
            <label className="space-y-1">
              <span className="font-medium opacity-75">发芽冷却天数</span>
              <input
                type="number"
                min={1}
                max={365}
                value={prefs.cooldown_days}
                onChange={(e) => {
                  const v = Math.max(1, Math.min(365, Number(e.target.value) || 90))
                  void api.updateLoopScheduler({ cooldown_days: v }).then(setStatus)
                }}
                className="w-full rounded-lg border px-2.5 py-1.5"
                style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
              />
            </label>
          </div>

          <div className="space-y-2">
            {JOB_ORDER.map((key) => {
              const jcfg = prefs.jobs[key]
              if (!jcfg) return null
              return (
                <div
                  key={key}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2 text-xs"
                  style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
                >
                  <label className="inline-flex items-center gap-2 font-semibold cursor-pointer min-w-[160px]">
                    <input
                      type="checkbox"
                      checked={jcfg.enabled}
                      onChange={(e) => void handleUpdateJob(key, { enabled: e.target.checked })}
                      className="accent-[var(--wd-accent)]"
                    />
                    <span>{formatLoopJobLabel(key)}</span>
                    {key === 'primary_watch' && (
                      <span
                        className="rounded px-1.5 py-0.5 text-[10px] font-medium border"
                        style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
                      >
                        {jcfg.scope === 'all' ? '全池' : '持仓'}
                      </span>
                    )}
                  </label>
                  <div className="flex flex-wrap items-center gap-2 text-[11px]">
                    <input
                      type="time"
                      value={jcfg.time}
                      onChange={(e) => void handleUpdateJob(key, { time: e.target.value })}
                      className="rounded border px-1.5 py-0.5 font-mono"
                      style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
                    />
                    <span className="opacity-65">上限</span>
                    <input
                      type="number"
                      min={1}
                      max={key === 'primary_watch' ? 50 : 20}
                      value={jcfg.max_items}
                      onChange={(e) => {
                        const cap = key === 'primary_watch' ? 50 : 20
                        void handleUpdateJob(key, {
                          max_items: Math.max(1, Math.min(cap, Number(e.target.value) || 1)),
                        })
                      }}
                      className="w-12 rounded border px-1.5 py-0.5 font-mono"
                      style={{ borderColor: 'var(--wd-border)', backgroundColor: 'var(--wd-surface-soft)' }}
                    />
                    <button
                      type="button"
                      disabled={runningKey === key}
                      onClick={() => void handleRunNow(key)}
                      className="inline-flex items-center gap-1 rounded-md px-2.5 py-1 font-semibold text-white disabled:opacity-50"
                      style={{ backgroundColor: 'var(--wd-accent)' }}
                    >
                      {runningKey === key ? <Loader2 className="h-3 w-3 animate-spin" /> : <Play className="h-3 w-3" />}
                      立即试跑一次
                    </button>
                  </div>
                </div>
              )
            })}
          </div>
        </>
      )}

      {status && status.recent_runs.length > 0 && (
        <div className="space-y-1 pt-1">
          <div className="text-[11px] font-semibold opacity-65">最近执行记录</div>
          {status.recent_runs.slice(0, 6).map((r) => (
            <div
              key={r.id}
              className="flex items-center justify-between gap-2 rounded-lg border px-2.5 py-1.5 text-[11px]"
              style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
            >
              <span className="truncate">
                <strong>{formatLoopJobLabel(r.job_key)}</strong> · {r.summary}
              </span>
              <span className="shrink-0 font-mono opacity-55">
                {r.run_date} · {r.status}
              </span>
            </div>
          ))}
        </div>
      )}
    </section>
  )
}
