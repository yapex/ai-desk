import { useEffect, useState } from 'react'
import { ExternalLink, KeyRound, Loader2, RefreshCw, ShieldAlert, ShieldCheck, X, Zap } from 'lucide-react'
import { api } from '../api/client'
import type { AgentAuthStatus, AgentReauthJob } from '../types'

interface AuthGuardModalProps {
  open: boolean
  status: AgentAuthStatus | null
  onClose: () => void
  onStatusUpdated: (next: AgentAuthStatus) => void
  onUseFallbackOnce?: () => void
}

export function AuthGuardModal({
  open,
  status,
  onClose,
  onStatusUpdated,
  onUseFallbackOnce,
}: AuthGuardModalProps) {
  const [busy, setBusy] = useState(false)
  const [job, setJob] = useState<AgentReauthJob | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!open || !job || job.status === 'done' || job.status === 'error') return
    const timer = window.setInterval(() => {
      void api
        .getAgentReauthJob(job.job_id)
        .then(async (nextJob) => {
          setJob(nextJob)
          if (nextJob.status === 'done') {
            const fresh = await api.getAgentAuthStatus()
            onStatusUpdated(fresh)
          }
        })
        .catch(() => {})
    }, 2000)
    return () => window.clearInterval(timer)
  }, [open, job, onStatusUpdated])

  if (!open) return null

  const isLocal =
    typeof window !== 'undefined' &&
    ['127.0.0.1', 'localhost', '[::1]'].includes(window.location.hostname)

  const st = status?.status || 'unconfigured'
  const badgeTone =
    st === 'ok'
      ? 'border-emerald-300 bg-emerald-50 text-emerald-800 dark:border-emerald-800 dark:bg-emerald-950/50 dark:text-emerald-200'
      : st === 'expiring_soon'
        ? 'border-amber-300 bg-amber-50 text-amber-800 dark:border-amber-800 dark:bg-amber-950/50 dark:text-amber-200'
        : 'border-rose-300 bg-rose-50 text-rose-800 dark:border-rose-800 dark:bg-rose-950/50 dark:text-rose-200'

  const handleReauth = async (remoteMode: boolean) => {
    setBusy(true)
    setError(null)
    try {
      const nextJob = await api.startAgentReauth(remoteMode)
      setJob(nextJob)
      if (nextJob.status === 'done') {
        const fresh = await api.getAgentAuthStatus()
        onStatusUpdated(fresh)
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : '启动授权失败')
    } finally {
      setBusy(false)
    }
  }

  const handleRefresh = async () => {
    setBusy(true)
    setError(null)
    try {
      const fresh = await api.getAgentAuthStatus()
      onStatusUpdated(fresh)
    } catch (err) {
      setError(err instanceof Error ? err.message : '状态检查失败')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div
      className="fixed inset-0 z-[90] flex items-center justify-center bg-black/45 p-4 backdrop-blur-[2px]"
      onClick={onClose}
    >
      <div
        className="w-full max-w-md rounded-2xl border p-5 shadow-2xl space-y-4"
        style={{
          backgroundColor: 'var(--wd-surface)',
          borderColor: 'var(--wd-border)',
          color: 'var(--wd-ink)',
        }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2">
            {st === 'ok' ? (
              <ShieldCheck className="h-5 w-5 text-emerald-600" />
            ) : (
              <ShieldAlert className={`h-5 w-5 ${st === 'expiring_soon' ? 'text-amber-500' : 'text-rose-500'}`} />
            )}
            <div>
              <div className="text-sm font-bold">Pi 投研 Agent · Google 7 天授权守卫</div>
              <div className="text-[11px] opacity-65">无法后台静默续期，临期提醒并支持一键重授权</div>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1 opacity-60 hover:bg-black/5 hover:opacity-100"
            aria-label="关闭授权弹窗"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className={`rounded-xl border px-3.5 py-2.5 text-xs leading-relaxed ${badgeTone}`}>
          <div className="font-semibold">
            {status?.message || '尚未检测到授权状态'}
          </div>
          {status?.remaining_hours !== null && status?.remaining_hours !== undefined && (
            <div className="mt-1 opacity-80">
              预计剩余：{status.remaining_hours <= 0 ? '已到期' : `${status.remaining_hours.toFixed(1)} 小时`}
              {status.expires_at ? ` · 到期时间 ${status.expires_at.replace('T', ' ').slice(0, 16)} UTC` : ''}
            </div>
          )}
        </div>

        {job && (
          <div
            className="rounded-xl border px-3.5 py-2.5 text-xs space-y-2"
            style={{
              backgroundColor: 'var(--wd-surface-soft)',
              borderColor: 'var(--wd-border)',
            }}
          >
            <div className="flex items-center gap-2 font-medium">
              {job.status !== 'done' && job.status !== 'error' && (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              )}
              <span>{job.message}</span>
            </div>
            {job.auth_url && (
              <a
                href={job.auth_url}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold text-white"
                style={{ backgroundColor: 'var(--wd-accent)' }}
              >
                <ExternalLink className="h-3.5 w-3.5" />
                打开 Google 授权页面
              </a>
            )}
            {job.user_code && (
              <div className="font-mono text-xs">
                确认码：<strong className="tracking-wider">{job.user_code}</strong>
              </div>
            )}
            {job.error && <div className="text-rose-600">{job.error}</div>}
          </div>
        )}

        {error && <div className="text-xs text-rose-600">{error}</div>}

        <div className="flex flex-wrap items-center gap-2 pt-1">
          <button
            type="button"
            disabled={busy}
            onClick={() => void handleReauth(!isLocal)}
            className="inline-flex items-center gap-1.5 rounded-xl px-3.5 py-2 text-xs font-semibold text-white disabled:opacity-60"
            style={{ backgroundColor: 'var(--wd-accent)' }}
          >
            {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <KeyRound className="h-3.5 w-3.5" />}
            {isLocal ? '一键本机浏览器续签' : '生成远程授权链接'}
          </button>

          {isLocal && (
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleReauth(true)}
              className="inline-flex items-center gap-1.5 rounded-xl border px-3 py-2 text-xs font-medium hover:bg-black/5"
              style={{ borderColor: 'var(--wd-border)' }}
            >
              远程链接模式
            </button>
          )}

          {onUseFallbackOnce && st !== 'ok' && st !== 'expiring_soon' && (
            <button
              type="button"
              onClick={() => {
                onUseFallbackOnce()
                onClose()
              }}
              className="inline-flex items-center gap-1.5 rounded-xl border border-amber-400 bg-amber-50 px-3 py-2 text-xs font-semibold text-amber-900 hover:bg-amber-100"
            >
              <Zap className="h-3.5 w-3.5" />
              临时切 {status?.fallback_provider || 'magpie'}/{status?.fallback_model || 'group/senior'}
            </button>
          )}

          <button
            type="button"
            disabled={busy}
            onClick={() => void handleRefresh()}
            className="ml-auto inline-flex items-center gap-1 rounded-xl border px-2.5 py-2 text-xs opacity-75 hover:opacity-100"
            style={{ borderColor: 'var(--wd-border)' }}
            title="重新检查授权状态"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            刷新
          </button>
        </div>
      </div>
    </div>
  )
}
