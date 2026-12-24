import { BookOpen, FileText, History, Inbox, Settings } from 'lucide-react'
import type { AgentAuthStatus } from '../types'

interface DeskTopBarProps {
  activeTab: 'home' | 'wiki' | 'inbox' | 'filings'
  inboxPendingCount: number
  authStatus: AgentAuthStatus | null
  onGoHome: () => void
  onOpenWikiTab: () => void
  onOpenInboxTab: () => void
  onOpenFilingsTab: () => void
  onOpenWritebackHistory: () => void
  onOpenAuthModal: () => void
  onOpenSettings: () => void
}

export function DeskTopBar({
  activeTab,
  inboxPendingCount,
  authStatus,
  onGoHome,
  onOpenWikiTab,
  onOpenInboxTab,
  onOpenFilingsTab,
  onOpenWritebackHistory,
  onOpenAuthModal,
  onOpenSettings,
}: DeskTopBarProps) {
  const authState = authStatus?.status || 'unconfigured'
  const requiresOAuth = authStatus?.requires_oauth ?? authStatus?.provider === 'google-ai-ultra'
  const showAuthWarn = requiresOAuth && (authState === 'expiring_soon' || authState === 'expired')
  const authPillLabel =
    requiresOAuth && authState === 'expired'
      ? 'Google 已过期'
      : requiresOAuth && authState === 'expiring_soon'
        ? `Google 剩 ${Math.max(1, Math.round(authStatus?.remaining_hours ?? 1))}h`
        : authState === 'unconfigured' && !requiresOAuth && authStatus?.provider
          ? `${authStatus.provider} 待配 Key`
          : '系统就绪'

  const isHome = activeTab === 'home'

  const tabClass = (active: boolean) =>
    active
      ? 'inline-flex shrink-0 items-center gap-1 rounded-full px-2.5 py-0.5 font-semibold text-white whitespace-nowrap'
      : 'inline-flex shrink-0 items-center gap-1 rounded-full px-2.5 py-0.5 font-semibold opacity-65 transition-colors hover:opacity-100 whitespace-nowrap'

  const activeStyle = { backgroundColor: 'var(--wd-accent)' }

  return (
    <header
      className={`flex shrink-0 items-center justify-between gap-2 px-4 py-2.5 sm:px-6 ${
        isHome ? '' : 'border-b'
      }`}
      style={{
        backgroundColor: isHome ? 'var(--wd-bg)' : 'var(--wd-surface)',
        borderColor: 'var(--wd-border)',
        color: 'var(--wd-ink)',
      }}
    >
      <div className="flex min-w-0 items-center gap-2.5">
        <button
          type="button"
          onClick={onGoHome}
          title="返回 AI Desk 首页"
          className="text-sm font-bold tracking-tight whitespace-nowrap hover:opacity-80"
        >
          ✦ AI Desk
        </button>
        <nav
          aria-label="主工作区切换"
          className="wd-no-scrollbar inline-flex max-w-full overflow-x-auto rounded-full border p-0.5 text-[11px]"
          style={{
            backgroundColor: 'var(--wd-surface)',
            borderColor: 'var(--wd-border)',
          }}
        >
          <button
            type="button"
            onClick={onGoHome}
            aria-current={activeTab === 'home' ? 'page' : undefined}
            className={tabClass(activeTab === 'home')}
            style={activeTab === 'home' ? activeStyle : undefined}
          >
            案头
          </button>
          <button
            type="button"
            onClick={onOpenWikiTab}
            aria-current={activeTab === 'wiki' ? 'page' : undefined}
            className={tabClass(activeTab === 'wiki')}
            style={activeTab === 'wiki' ? activeStyle : undefined}
          >
            <BookOpen className="h-3 w-3" />
            知识库
          </button>
          <button
            type="button"
            onClick={onOpenInboxTab}
            aria-current={activeTab === 'inbox' ? 'page' : undefined}
            className={tabClass(activeTab === 'inbox')}
            style={activeTab === 'inbox' ? activeStyle : undefined}
          >
            <Inbox className="h-3 w-3" />
            收件箱
            {inboxPendingCount > 0 && (
              <span
                className={`rounded-full px-1.5 py-0 text-[10px] font-bold tabular-nums ${
                  activeTab === 'inbox'
                    ? 'bg-white/25 text-white'
                    : 'bg-amber-500/20 text-amber-800 dark:text-amber-200'
                }`}
              >
                {inboxPendingCount}
              </span>
            )}
          </button>
          <button
            type="button"
            onClick={onOpenFilingsTab}
            aria-current={activeTab === 'filings' ? 'page' : undefined}
            className={tabClass(activeTab === 'filings')}
            style={activeTab === 'filings' ? activeStyle : undefined}
          >
            <FileText className="h-3 w-3" />
            原始财报
          </button>
        </nav>
      </div>

      <div className="flex shrink-0 items-center gap-1.5 sm:gap-2">
        <button
          type="button"
          onClick={onOpenWritebackHistory}
          title="沉淀写回记录 · Diff/Lint 审计与 Git 回滚"
          aria-label="沉淀写回记录"
          className="rounded-full border p-1.5 opacity-65 hover:opacity-100"
          style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
        >
          <History className="h-3.5 w-3.5" />
        </button>
        <button
          type="button"
          onClick={onOpenAuthModal}
          className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-semibold transition-colors whitespace-nowrap ${
            authState === 'expired'
              ? 'border-rose-400 bg-rose-50 text-rose-800 dark:border-rose-800 dark:bg-rose-950/60 dark:text-rose-200'
              : showAuthWarn
                ? 'border-amber-400 bg-amber-50 text-amber-900 dark:border-amber-800 dark:bg-amber-950/60 dark:text-amber-200'
                : 'opacity-70 hover:opacity-100'
          }`}
          style={
            !showAuthWarn
              ? { backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }
              : undefined
          }
          title={authStatus?.message || '查看 Pi Agent 授权与系统状态'}
        >
          <span
            className={`h-1.5 w-1.5 rounded-full ${
              authState === 'expired'
                ? 'bg-rose-500'
                : showAuthWarn
                  ? 'bg-amber-500'
                  : 'bg-emerald-500'
            }`}
          />
          {authPillLabel}
        </button>
        <button
          type="button"
          onClick={onOpenSettings}
          className="rounded-full border p-1.5 opacity-65 hover:opacity-100"
          style={{ backgroundColor: 'var(--wd-surface)', borderColor: 'var(--wd-border)' }}
          aria-label="设置"
          title="设置"
        >
          <Settings className="h-3.5 w-3.5" />
        </button>
      </div>
    </header>
  )
}
