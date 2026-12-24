import assert from 'node:assert/strict'
import test from 'node:test'
import {
  extractSubmissionUrl,
  getDocSourceUrl,
  isStandaloneUrlText,
} from '../src/utils/inboxUrl.ts'

test('extractSubmissionUrl handles raw URLs, share text, trailing punctuation, and invalid input', () => {
  assert.equal(
    extractSubmissionUrl('https://mp.weixin.qq.com/s/XtP6j2ug0xa60issf9ylVw'),
    'https://mp.weixin.qq.com/s/XtP6j2ug0xa60issf9ylVw'
  )
  assert.equal(
    extractSubmissionUrl('泡泡玛特：下一个百亿利润 https://mp.weixin.qq.com/s/XtP6j2ug0xa60issf9ylVw。'),
    'https://mp.weixin.qq.com/s/XtP6j2ug0xa60issf9ylVw'
  )
  assert.equal(
    extractSubmissionUrl('看这篇文章（https://blog.example.org/post?a=1&b=2），挺有意思'),
    'https://blog.example.org/post?a=1&b=2'
  )
  assert.equal(extractSubmissionUrl('just plain text'), null)
  assert.equal(extractSubmissionUrl('ftp://example.com/file'), null)
  assert.equal(extractSubmissionUrl('javascript:alert(1)'), null)
})

test('isStandaloneUrlText matches only single http(s) URL input', () => {
  assert.equal(isStandaloneUrlText('https://mp.weixin.qq.com/s/XtP6j2ug0xa60issf9ylVw'), true)
  assert.equal(isStandaloneUrlText('  http://example.org/article  '), true)
  assert.equal(isStandaloneUrlText('标题 https://mp.weixin.qq.com/s/abc'), false)
  assert.equal(isStandaloneUrlText('https://a.com\nhttps://b.com'), false)
  assert.equal(isStandaloneUrlText(''), false)
})

test('getDocSourceUrl extracts valid http(s) source_url from ingest_meta', () => {
  assert.equal(
    getDocSourceUrl({ ingest_meta: { source_url: 'https://mp.weixin.qq.com/s/abc' } }),
    'https://mp.weixin.qq.com/s/abc'
  )
  assert.equal(
    getDocSourceUrl({ ingest_meta: { source_url: 'javascript:alert(1)' } }),
    null
  )
  assert.equal(getDocSourceUrl({ ingest_meta: null }), null)
  assert.equal(getDocSourceUrl({}), null)
})
