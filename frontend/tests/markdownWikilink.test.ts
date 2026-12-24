import assert from 'node:assert/strict'
import test from 'node:test'
import { linkifyAiWikilinks } from '../src/utils/markdown.ts'

test('linkifyAiWikilinks converts plain and backtick-wrapped wikilinks and bare md paths', () => {
  assert.equal(
    linkifyAiWikilinks('参见 [[wiki/interviews/2017-CNBC采访.md]]'),
    '参见 [2017-CNBC采访](#wikilink-resolve/wiki%2Finterviews%2F2017-CNBC%E9%87%87%E8%AE%BF.md)'
  )

  assert.equal(
    linkifyAiWikilinks('出处：`[[raw/interviews/zh/2017年CNBC采访巴菲特.md]]`'),
    '出处：[2017年CNBC采访巴菲特](#wikilink-resolve/raw%2Finterviews%2Fzh%2F2017%E5%B9%B4CNBC%E9%87%87%E8%AE%BF%E5%B7%B4%E8%8F%B2%E7%89%B9.md)'
  )

  assert.equal(
    linkifyAiWikilinks('自 `[[wiki/letters/2016-letter.md]]`、`[[wiki/letters/2020-letter.md]]`）。'),
    '自 [2016-letter](#wikilink-resolve/wiki%2Fletters%2F2016-letter.md)、[2020-letter](#wikilink-resolve/wiki%2Fletters%2F2020-letter.md)）。'
  )

  assert.equal(
    linkifyAiWikilinks('见 `[[wiki/letters/2016-letter.md|2016年股东信]]`'),
    '见 [2016年股东信](#wikilink-resolve/wiki%2Fletters%2F2016-letter.md)'
  )

  assert.equal(
    linkifyAiWikilinks('参考 `wiki/letters/2016-letter.md` 披露'),
    '参考 [2016-letter](#wikilink-resolve/wiki%2Fletters%2F2016-letter.md) 披露'
  )

  assert.equal(
    linkifyAiWikilinks('估值 `PE = 15x`，文件 `positions.json`'),
    '估值 `PE = 15x`，文件 `positions.json`'
  )

  const fenced = '```md\n`[[wiki/letters/2016-letter.md]]`\n`wiki/letters/2017-letter.md`\n```'
  assert.equal(linkifyAiWikilinks(fenced), fenced)

  assert.equal(
    linkifyAiWikilinks('L1 出处 [[filing:usAAPL/AAPL_Apple_2016_an.txt]]'),
    'L1 出处 [📄 AAPL_Apple_2016_an](#filing-open/usAAPL%2FAAPL_Apple_2016_an.txt)'
  )

  assert.equal(
    linkifyAiWikilinks('详见 `[[filing:hk00700/00700_腾讯控股_2025_an.pdf|腾讯2025年报]]`'),
    '详见 [📄 腾讯2025年报](#filing-open/hk00700%2F00700_%E8%85%BE%E8%AE%AF%E6%8E%A7%E8%82%A1_2025_an.pdf)'
  )

  assert.equal(
    linkifyAiWikilinks('外部 [WSJ](https://blogs.wsj.com/test) 与 [[wiki:yapex_ob/entities/苹果.md|苹果3R]]'),
    '外部 [WSJ](https://blogs.wsj.com/test) 与 [↗ 苹果3R](#cross-wiki/yapex_ob/entities%2F%E8%8B%B9%E6%9E%9C.md)'
  )

  assert.equal(
    linkifyAiWikilinks('财报 [AAPL_2016.txt](file:///Users/Shared/workspace/ir-materials/usAAPL/AAPL_2016.txt)'),
    '财报 [📄 AAPL_2016.txt](#filing-open/usAAPL%2FAAPL_2016.txt)'
  )

  assert.equal(
    linkifyAiWikilinks('原文 `~/workspace/ir-materials/usAAPL/AAPL_2016.txt`'),
    '原文 [📄 AAPL_2016.txt](#filing-open/usAAPL%2FAAPL_2016.txt)'
  )

  assert.equal(
    linkifyAiWikilinks('跨库 [苹果3R](file:///Users/Shared/workspace/yapex_ob/entities/苹果.md)'),
    '跨库 [↗ 苹果3R](#cross-wiki/yapex_ob/entities%2F%E8%8B%B9%E6%9E%9C.md)'
  )
})
