// Network-first navigation + immutable asset cache + remote cache-purge support for macOS/iPadOS PWA
const CACHE_NAME = 'wiki-desk-shell-dev';

self.addEventListener('install', () => {
  // Activate immediately; do NOT pre-cache '/' on install so standalone PWAs never freeze on stale HTML.
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('message', (event) => {
  if (event.data?.type === 'PURGE_ALL_CACHES') {
    event.waitUntil(
      caches
        .keys()
        .then((keys) => Promise.all(keys.map((k) => caches.delete(k))))
        .then(() => self.skipWaiting())
    );
  }
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;

  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith('/api/')) return;
  if (url.pathname.startsWith('/d/') && (url.pathname.endsWith('/raw') || url.pathname.includes('/assets/'))) {
    return;
  }

  // Navigation requests (HTML shell): ALWAYS hit network with cache: 'no-store'; store in SW cache only as offline fallback.
  const isNavigation =
    req.mode === 'navigate' || url.pathname === '/' || /^\/d\/[^/]+$/.test(url.pathname);
  if (isNavigation) {
    event.respondWith(
      fetch(new Request(url.href, { cache: 'no-store', credentials: 'same-origin' }))
        .then((resp) => {
          if (resp && resp.status === 200) {
            const clone = resp.clone();
            caches.open(CACHE_NAME).then((c) => c.put(req, clone));
          }
          return resp;
        })
        .catch(() => caches.match(req).then((cached) => cached || caches.match('/')))
    );
    return;
  }

  // Content-hashed build bundles & bundled pdf.worker/cmaps under /assets/ or /pdfjs/: cache-first is safe and fast.
  if (url.pathname.startsWith('/assets/') || url.pathname.startsWith('/pdfjs/')) {
    event.respondWith(
      caches.match(req).then((cached) => {
        if (cached) return cached;
        return fetch(req).then((resp) => {
          if (resp && resp.status === 200) {
            const clone = resp.clone();
            caches.open(CACHE_NAME).then((c) => c.put(req, clone));
          }
          return resp;
        });
      })
    );
    return;
  }

  // Manifest, icons, and other unhashed shell files: network-first (no-cache) with offline cache fallback.
  event.respondWith(
    fetch(new Request(url.href, { cache: 'no-cache', credentials: 'same-origin' }))
      .then((resp) => {
        if (resp && resp.status === 200) {
          const clone = resp.clone();
          caches.open(CACHE_NAME).then((c) => c.put(req, clone));
        }
        return resp;
      })
      .catch(() => caches.match(req).then((r) => r || Response.error()))
  );
});
