const RELOADED_BUILD_KEY = 'ai_desk_reloaded_build'
const LEGACY_RELOADED_BUILD_KEY = 'wiki_desk_reloaded_build'
const MIN_CHECK_INTERVAL_MS = 8000
const POLL_INTERVAL_MS = 180000

export const CURRENT_APP_BUILD =
  typeof __APP_BUILD_ID__ !== 'undefined' ? __APP_BUILD_ID__ : 'dev'

export function stripReloadQueryParam(): void {
  if (typeof window === 'undefined') return
  try {
    const url = new URL(window.location.href)
    if (url.searchParams.has('_v')) {
      url.searchParams.delete('_v')
      const clean = url.pathname + (url.search ? url.search : '') + (url.hash || '')
      window.history.replaceState(window.history.state, '', clean || '/')
    }
  } catch {
    // ignore URL edge cases
  }
}

export async function purgeCachesAndReload(targetBuild?: string): Promise<void> {
  if (typeof window === 'undefined') return
  try {
    if (targetBuild) {
      window.sessionStorage.setItem(RELOADED_BUILD_KEY, targetBuild)
    }
  } catch {
    // ignore storage errors in private mode
  }

  try {
    if ('caches' in window) {
      const keys = await window.caches.keys()
      await Promise.all(keys.map((k) => window.caches.delete(k)))
    }
  } catch {
    // ignore CacheStorage errors
  }

  try {
    if ('serviceWorker' in navigator) {
      const regs = await navigator.serviceWorker.getRegistrations()
      for (const reg of regs) {
        reg.active?.postMessage({ type: 'PURGE_ALL_CACHES' })
        reg.waiting?.postMessage({ type: 'PURGE_ALL_CACHES' })
        reg.update().catch(() => {})
      }
    }
  } catch {
    // ignore SW errors
  }

  try {
    const url = new URL(window.location.href)
    url.searchParams.set('_v', targetBuild || String(Date.now()))
    window.location.replace(url.toString())
  } catch {
    window.location.reload()
  }
}

export interface CheckUpdateOptions {
  force?: boolean
  autoReload?: boolean
  onStatus?: (msg: string | null) => void
}

export async function checkForAppUpdate(
  options?: CheckUpdateOptions
): Promise<{ hasUpdate: boolean; remoteBuild: string | null }> {
  const { force = false, autoReload = true, onStatus } = options || {}

  try {
    if ('serviceWorker' in navigator && import.meta.env.PROD) {
      const regs = await navigator.serviceWorker.getRegistrations()
      for (const reg of regs) {
        reg.update().catch(() => {})
      }
    }
  } catch {
    // ignore SW update check errors
  }

  let remoteBuild: string | null = null
  try {
    const res = await fetch(`/api/health?_t=${Date.now()}`, {
      cache: 'no-store',
      credentials: 'same-origin',
    })
    if (!res.ok) return { hasUpdate: false, remoteBuild: null }
    const data = await res.json()
    remoteBuild =
      typeof data?.frontend_build === 'string' && data.frontend_build
        ? data.frontend_build
        : null
  } catch {
    return { hasUpdate: false, remoteBuild: null }
  }

  if (
    !import.meta.env.DEV &&
    remoteBuild &&
    CURRENT_APP_BUILD !== 'dev' &&
    remoteBuild !== CURRENT_APP_BUILD
  ) {
    let alreadyReloadedForBuild = false
    try {
      alreadyReloadedForBuild =
        window.sessionStorage.getItem(RELOADED_BUILD_KEY) === remoteBuild ||
        window.sessionStorage.getItem(LEGACY_RELOADED_BUILD_KEY) === remoteBuild
    } catch {
      alreadyReloadedForBuild = false
    }

    if (autoReload && (force || !alreadyReloadedForBuild)) {
      onStatus?.('✨ 发现新版本，正在自动更新…')
      window.setTimeout(() => {
        void purgeCachesAndReload(remoteBuild!)
      }, 350)
    }
    return { hasUpdate: true, remoteBuild }
  }

  return { hasUpdate: false, remoteBuild }
}

export function initPwaAutoUpdate(onStatus?: (msg: string | null) => void): () => void {
  if (typeof window === 'undefined') return () => {}

  stripReloadQueryParam()

  let lastCheckAt = 0
  let inFlight = false
  let controllerListenerAttached = false

  const triggerCheck = (bypassThrottle = false) => {
    const now = Date.now()
    if (!bypassThrottle && now - lastCheckAt < MIN_CHECK_INTERVAL_MS) return
    if (inFlight) return
    lastCheckAt = now
    inFlight = true
    void checkForAppUpdate({ autoReload: true, onStatus }).finally(() => {
      inFlight = false
    })
  }

  const onControllerChange = () => {
    triggerCheck(true)
  }

  if ('serviceWorker' in navigator && import.meta.env.PROD) {
    navigator.serviceWorker
      .register('/sw.js', { updateViaCache: 'none' })
      .then((reg) => {
        reg.update().catch(() => {})
      })
      .catch(() => {})
    navigator.serviceWorker.addEventListener('controllerchange', onControllerChange)
    controllerListenerAttached = true
  }

  triggerCheck(true)

  const onVisibilityChange = () => {
    if (document.visibilityState === 'visible') {
      triggerCheck(false)
    }
  }
  const onPageShow = (e: PageTransitionEvent) => {
    if (e.persisted) {
      triggerCheck(true)
    }
  }
  const onOnline = () => {
    triggerCheck(false)
  }

  document.addEventListener('visibilitychange', onVisibilityChange)
  window.addEventListener('pageshow', onPageShow)
  window.addEventListener('online', onOnline)

  const pollId = window.setInterval(() => {
    if (document.visibilityState === 'visible') {
      triggerCheck(false)
    }
  }, POLL_INTERVAL_MS)

  return () => {
    if (controllerListenerAttached && 'serviceWorker' in navigator) {
      navigator.serviceWorker.removeEventListener('controllerchange', onControllerChange)
    }
    document.removeEventListener('visibilitychange', onVisibilityChange)
    window.removeEventListener('pageshow', onPageShow)
    window.removeEventListener('online', onOnline)
    window.clearInterval(pollId)
  }
}
