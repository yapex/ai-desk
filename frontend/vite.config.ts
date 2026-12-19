import fs from 'node:fs'
import path from 'node:path'
import { defineConfig, type Plugin } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

function createBuildId(): string {
  const d = new Date()
  const pad = (n: number) => String(n).padStart(2, '0')
  const stamp = `${d.getUTCFullYear()}${pad(d.getUTCMonth() + 1)}${pad(d.getUTCDate())}${pad(
    d.getUTCHours()
  )}${pad(d.getUTCMinutes())}${pad(d.getUTCSeconds())}`
  const rand = Math.random().toString(36).slice(2, 6)
  return `${stamp}-${rand}`
}

const APP_BUILD_ID = createBuildId()

function wikiDeskBuildStamp(buildId: string): Plugin {
  let resolvedRoot = process.cwd()
  let resolvedOutDir = 'dist'
  return {
    name: 'wiki-desk-build-stamp',
    configResolved(config) {
      resolvedRoot = config.root || process.cwd()
      resolvedOutDir = config.build.outDir || 'dist'
    },
    transformIndexHtml(html) {
      const metaTag = `    <meta name="wiki-desk-build" content="${buildId}" />\n`
      if (html.includes('</head>')) {
        return html.replace('</head>', `${metaTag}  </head>`)
      }
      return html
    },
    closeBundle() {
      const swPath = path.resolve(resolvedRoot, resolvedOutDir, 'sw.js')
      if (fs.existsSync(swPath)) {
        const orig = fs.readFileSync(swPath, 'utf-8')
        const stamped = orig.replace(
          /const CACHE_NAME\s*=\s*['"][^'"]+['"];/,
          `const CACHE_NAME = 'wiki-desk-shell-${buildId}';`
        )
        fs.writeFileSync(swPath, stamped, 'utf-8')
      }

      const pdfjsBase = path.resolve(resolvedRoot, 'node_modules', 'pdfjs-dist')
      const pdfjsOut = path.resolve(resolvedRoot, resolvedOutDir, 'pdfjs')
      for (const sub of ['cmaps', 'standard_fonts', 'wasm', 'iccs']) {
        const srcDir = path.join(pdfjsBase, sub)
        const dstDir = path.join(pdfjsOut, sub)
        if (fs.existsSync(srcDir)) {
          fs.cpSync(srcDir, dstDir, { recursive: true })
        }
      }
    },
    configureServer(server) {
      const pdfjsBase = path.resolve(resolvedRoot, 'node_modules', 'pdfjs-dist')
      server.middlewares.use('/pdfjs', (req, res, next) => {
        const rel = decodeURIComponent((req.url || '').split('?')[0]).replace(/^\/+/, '')
        const allowedTop = ['cmaps/', 'standard_fonts/', 'wasm/', 'iccs/']
        if (!allowedTop.some((prefix) => rel.startsWith(prefix))) {
          next()
          return
        }
        const target = path.resolve(pdfjsBase, rel)
        if (!target.startsWith(pdfjsBase + path.sep) || !fs.existsSync(target) || !fs.statSync(target).isFile()) {
          next()
          return
        }
        if (target.endsWith('.wasm')) res.setHeader('Content-Type', 'application/wasm')
        else if (target.endsWith('.js') || target.endsWith('.mjs')) res.setHeader('Content-Type', 'application/javascript; charset=utf-8')
        else res.setHeader('Content-Type', 'application/octet-stream')
        fs.createReadStream(target).pipe(res)
      })
    },
  }
}

export default defineConfig({
  plugins: [react(), tailwindcss(), wikiDeskBuildStamp(APP_BUILD_ID)],
  define: {
    __APP_BUILD_ID__: JSON.stringify(APP_BUILD_ID),
  },
  server: {
    host: '127.0.0.1',
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8785',
        changeOrigin: true,
      },
      '^/d/[^/]+/(raw|assets)': {
        target: 'http://127.0.0.1:8785',
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (!id.includes('node_modules')) return undefined
          if (id.includes('pdfjs-dist')) return 'vendor-pdfjs'
          if (id.includes('lucide-react')) return 'vendor-icons'
          if (
            id.includes('react-markdown') ||
            id.includes('remark-') ||
            id.includes('rehype-') ||
            id.includes('mdast-') ||
            id.includes('micromark') ||
            id.includes('unist-') ||
            id.includes('hast-') ||
            id.includes('vfile')
          ) {
            return 'vendor-markdown'
          }
          if (
            id.includes('/react/') ||
            id.includes('/react-dom/') ||
            id.includes('/scheduler/')
          ) {
            return 'vendor-react'
          }
          return undefined
        },
      },
    },
  },
})
