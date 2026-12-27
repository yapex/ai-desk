import assert from 'node:assert/strict'
import test from 'node:test'
import { formatStaleBadge, formatTrustTierBadge } from '../src/utils/okfMetadata.ts'

test('formatTrustTierBadge hides badge when page has no trust metadata', () => {
  assert.equal(
    formatTrustTierBadge({
      trust_tier: 'unverified',
      has_trust_metadata: false,
      verified_stale_after_edit: false,
    }),
    null
  )
})

test('formatTrustTierBadge maps human, machine, downgraded, and unverified states', () => {
  const human = formatTrustTierBadge({
    trust_tier: 'human-reviewed',
    has_trust_metadata: true,
    verified_stale_after_edit: false,
  })
  assert.equal(human?.label, '✓ 人工已核')

  const machine = formatTrustTierBadge({
    trust_tier: 'machine-confirmed',
    has_trust_metadata: true,
    verified_stale_after_edit: false,
  })
  assert.equal(machine?.label, '⚙ 机器核验')

  const downgraded = formatTrustTierBadge({
    trust_tier: 'unverified',
    has_trust_metadata: true,
    verified_stale_after_edit: true,
  })
  assert.equal(downgraded?.label, '⚠ 编辑后待复核')

  const unverified = formatTrustTierBadge({
    trust_tier: 'unverified',
    has_trust_metadata: true,
    verified_stale_after_edit: false,
  })
  assert.equal(unverified?.label, '待复核')
})

test('formatStaleBadge handles unset, malformed, stale, soon, and fresh states', () => {
  assert.equal(
    formatStaleBadge({ stale_state: 'unset', stale_after: '', days_until_stale: null }),
    null
  )

  const malformed = formatStaleBadge({
    stale_state: 'malformed',
    stale_after: 'invalid',
    days_until_stale: null,
  })
  assert.equal(malformed?.label, '⏰ 复审日期异常')

  const stale = formatStaleBadge({
    stale_state: 'stale',
    stale_after: '2026-12-20',
    days_until_stale: -7,
  })
  assert.ok(stale?.label.includes('到期复审'))
  assert.ok(stale?.label.includes('2026-12-20'))

  const soon = formatStaleBadge({
    stale_state: 'fresh',
    stale_after: '2026-12-30',
    days_until_stale: 3,
  })
  assert.ok(soon?.label.includes('临近复审'))

  const fresh = formatStaleBadge({
    stale_state: 'fresh',
    stale_after: '2027-06-30',
    days_until_stale: 185,
  })
  assert.equal(fresh?.label, '复审 2027-06-30')
})
