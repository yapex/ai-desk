import { createElement } from 'react'
import type { Components } from 'react-markdown'

/**
 * Shared GFM Markdown component overrides so wide tables scroll horizontally
 * inside their own container instead of stretching the mobile viewport.
 */
export const GFM_MARKDOWN_COMPONENTS: Components = {
  table: ({ children, ...props }) =>
    createElement(
      'div',
      { className: 'wiki-table-scroll' },
      createElement('table', props, children)
    ),
}
