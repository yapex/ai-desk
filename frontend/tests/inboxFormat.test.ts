import assert from 'node:assert/strict'
import test from 'node:test'
import { stripFrontmatter, stripLeadingDuplicateH1 } from '../src/utils/markdown.ts'

test('stripLeadingDuplicateH1 removes only matching top H1 and preserves other content', () => {
  assert.equal(
    stripLeadingDuplicateH1('# 腾讯增资育碧分析\n\n正文段落\n\n## 次级标题\n', '腾讯增资育碧分析'),
    '正文段落\n\n## 次级标题\n'
  )

  assert.equal(
    stripLeadingDuplicateH1('  # 腾讯  增资育碧分析  \n\n正文内容', '腾讯 增资育碧分析'),
    '正文内容'
  )

  assert.equal(
    stripLeadingDuplicateH1('# 不同标题\n\n正文内容', '腾讯增资育碧分析'),
    '# 不同标题\n\n正文内容'
  )

  const withFrontmatter = '---\ntitle: 测试报告\n---\n\n# 测试报告\n\n## 第一节\n\n```sh\n# 注释不应被删\n```\n'
  assert.equal(
    stripLeadingDuplicateH1(stripFrontmatter(withFrontmatter), '测试报告'),
    '## 第一节\n\n```sh\n# 注释不应被删\n```\n'
  )

  assert.equal(
    stripLeadingDuplicateH1('## 标题\n\n正文', '标题'),
    '## 标题\n\n正文'
  )

  assert.equal(
    stripLeadingDuplicateH1('```md\n# 测试报告\n```\n', '测试报告'),
    '```md\n# 测试报告\n```\n'
  )
})
