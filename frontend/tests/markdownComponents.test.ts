import assert from 'node:assert/strict'
import test from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { GFM_MARKDOWN_COMPONENTS } from '../src/utils/markdownComponents.ts'

test('GFM_MARKDOWN_COMPONENTS wraps multi-column financial tables in .wiki-table-scroll', () => {
  const md = [
    '| 指标 | 2025Q3 | 2026Q2 | 2026Q3 | 同比 | 环比 | 备注 |',
    '| --- | ---: | ---: | ---: | ---: | ---: | --- |',
    '| 净营收 | 15,873 | 14,820 | 18,340 | +15.5% | +23.8% | 住宿与交通共振 |',
  ].join('\n')

  const html = renderToStaticMarkup(
    createElement(
      ReactMarkdown,
      { remarkPlugins: [remarkGfm], components: GFM_MARKDOWN_COMPONENTS },
      md
    )
  )

  assert.match(html, /<div class="wiki-table-scroll"><table/)
  assert.match(html, /<\/table><\/div>/)
  assert.ok(html.includes('净营收'))
  assert.ok(html.includes('18,340'))
  assert.ok(html.includes('住宿与交通共振'))
})
