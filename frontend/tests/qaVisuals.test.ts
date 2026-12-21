import assert from 'node:assert/strict'
import test from 'node:test'
import {
  VISUAL_DEFAULT_HEIGHT,
  VISUAL_MAX_HEIGHT,
  VISUAL_MIN_HEIGHT,
  buildVisualIframeUrl,
  buildVisualThemePayload,
  clampVisualFrameHeight,
  extractMessageVisuals,
  isSafeVisualUrl,
} from '../src/utils/qaVisuals.ts'

test('clampVisualFrameHeight clamps bounds and falls back on invalid inputs', () => {
  assert.equal(clampVisualFrameHeight(40), VISUAL_MIN_HEIGHT)
  assert.equal(clampVisualFrameHeight(0), VISUAL_MIN_HEIGHT)
  assert.equal(clampVisualFrameHeight(160), 160)
  assert.equal(clampVisualFrameHeight(825.4), 826)
  assert.equal(clampVisualFrameHeight(2000), VISUAL_MAX_HEIGHT)
  assert.equal(clampVisualFrameHeight(5000), VISUAL_MAX_HEIGHT)
  assert.equal(clampVisualFrameHeight(Number.NaN), VISUAL_DEFAULT_HEIGHT)
  assert.equal(clampVisualFrameHeight(undefined, 500), 500)
  assert.equal(clampVisualFrameHeight('bad', 380), 380)
})

test('buildVisualThemePayload maps warm, clean, and dark wiki-desk themes to T3 vars', () => {
  const warm = buildVisualThemePayload('warm')
  assert.equal(warm.appearance, 'light')
  assert.equal(warm.variables['--background'], '#FAF7F2')
  assert.equal(warm.variables['--card'], '#FFFFFF')
  assert.equal(warm.variables['--foreground'], '#1B1F24')
  assert.equal(warm.variables['--border'], '#E5DDD0')
  for (let i = 1; i <= 6; i += 1) {
    assert.ok(warm.variables[`--chart-${i}`], `warm missing --chart-${i}`)
  }

  const clean = buildVisualThemePayload('clean')
  assert.equal(clean.appearance, 'light')
  assert.equal(clean.variables['--background'], '#F8FAFC')
  assert.equal(clean.variables['--primary'], '#1D4ED8')

  const dark = buildVisualThemePayload('dark')
  assert.equal(dark.appearance, 'dark')
  assert.equal(dark.variables['--background'], '#141413')
  assert.equal(dark.variables['--card'], '#1F1F1D')
  assert.equal(dark.variables['--foreground'], '#ECEAE4')
  assert.equal(dark.variables['--border'], '#32322E')
})

test('buildVisualIframeUrl appends encoded t3-theme hash and replaces existing hash', () => {
  const url = buildVisualIframeUrl('/api/qa/visuals/vis_abc123#old=1', 'warm')
  assert.ok(url.startsWith('/api/qa/visuals/vis_abc123#t3-theme='))
  assert.ok(!url.includes('#old=1'))
  const encoded = url.slice('/api/qa/visuals/vis_abc123#t3-theme='.length)
  const parsed = JSON.parse(decodeURIComponent(encoded))
  assert.equal(parsed.appearance, 'light')
  assert.equal(parsed.variables['--background'], '#FAF7F2')
})

test('extractMessageVisuals filters valid html visuals and rejects unsafe URLs', () => {
  assert.deepEqual(extractMessageVisuals(undefined), [])
  assert.deepEqual(extractMessageVisuals(null), [])
  assert.deepEqual(extractMessageVisuals({}), [])

  const extracted = extractMessageVisuals({
    visuals: [
      {
        id: 'vis_ok1',
        kind: 'html',
        title: '巴菲特苹果仓位对照',
        url: '/api/qa/visuals/vis_ok1',
        source_name: 'mcp-1-html.html',
      },
      {
        id: 'vis_bad_url',
        kind: 'html',
        title: 'XSS',
        url: 'javascript:alert(1)',
      },
      {
        id: 'vis_external',
        kind: 'html',
        title: 'External',
        url: 'https://evil.example/x.html',
      },
      {
        id: 'vis_wrong_kind',
        kind: 'png' as 'html',
        title: 'Image',
        url: '/api/qa/visuals/vis_img',
      },
      {
        id: '',
        kind: 'html',
        title: 'Missing ID',
        url: '/api/qa/visuals/vis_missing',
      },
    ],
  })

  assert.equal(extracted.length, 1)
  assert.equal(extracted[0].id, 'vis_ok1')
  assert.equal(extracted[0].title, '巴菲特苹果仓位对照')
  assert.equal(extracted[0].url, '/api/qa/visuals/vis_ok1')
})

test('isSafeVisualUrl allows QA visual snapshots and Wiki HTML assets while blocking unsafe URLs', () => {
  assert.equal(isSafeVisualUrl('/api/qa/visuals/vis_abc123'), true)
  assert.equal(
    isSafeVisualUrl('/api/wikis/warren_buffett_wiki/asset?path=wiki/assets/qa-visuals/chart-vis_1.html'),
    true
  )
  assert.equal(isSafeVisualUrl('/api/wikis/warren_buffett_wiki/asset?path=../../secret.html'), false)
  assert.equal(isSafeVisualUrl('/api/wikis/warren_buffett_wiki/page?path=index.md'), false)
  assert.equal(isSafeVisualUrl('javascript:alert(1)'), false)
  assert.equal(isSafeVisualUrl('https://evil.example/x.html'), false)
})
