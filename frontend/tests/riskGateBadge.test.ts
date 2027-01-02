import test from 'node:test'
import assert from 'node:assert/strict'
import { resolveRiskGateDisplay } from '../src/utils/riskGateBadge.ts'

test('resolveRiskGateDisplay returns null for empty or missing risk_gate', () => {
  assert.equal(resolveRiskGateDisplay(null), null)
  assert.equal(resolveRiskGateDisplay(undefined), null)
  assert.equal(resolveRiskGateDisplay({}), null)
})

test('resolveRiskGateDisplay uses explicit signal and badge from backend', () => {
  const res = resolveRiskGateDisplay({
    signal: 'green',
    badge: '🟢 排雷低风险',
    tier_code: 'low',
    headline: '现金流与治理均健康',
    l0_passed: true,
  })
  assert.ok(res)
  assert.equal(res.signal, 'green')
  assert.equal(res.badge, '🟢 排雷低风险')
  assert.equal(res.needsAttention, false)
  assert.match(res.tooltip, /现金流与治理均健康/)
})

test('resolveRiskGateDisplay infers red signal for legacy high/exclude records without signal/badge', () => {
  const high = resolveRiskGateDisplay({
    tier_code: 'high',
    headline: '应收账款增速显著高于营收',
    red_flags: ['M5 现金流背离'],
    top_doubt: '关联交易定价',
    l0_passed: true,
  })
  assert.ok(high)
  assert.equal(high.signal, 'red')
  assert.equal(high.badge, '🔴 排雷高风险')
  assert.equal(high.needsAttention, true)
  assert.match(high.tooltip, /命中红灯：M5 现金流背离/)
  assert.match(high.tooltip, /最大疑点：关联交易定价/)

  const excl = resolveRiskGateDisplay({ tier_code: 'exclude', l0_passed: true })
  assert.ok(excl)
  assert.equal(excl.signal, 'red')
  assert.equal(excl.badge, '🔴 排雷排除')
})

test('resolveRiskGateDisplay maps L0 failure or unknown tier to yellow 待核, keeping red-tier precedence', () => {
  const res = resolveRiskGateDisplay({
    tier_code: 'low',
    l0_passed: false,
    headline: 'L0 校验未过',
  })
  assert.ok(res)
  assert.equal(res.signal, 'yellow')
  assert.equal(res.badge, '🟡 排雷待核')
  assert.equal(res.needsAttention, true)

  const highL0Fail = resolveRiskGateDisplay({
    tier_code: 'high',
    l0_passed: false,
  })
  assert.ok(highL0Fail)
  assert.equal(highL0Fail.signal, 'red')
  assert.equal(highL0Fail.badge, '🔴 排雷高风险')

  const bogus = resolveRiskGateDisplay({
    tier_code: 'corrupted_tier' as never,
    l0_passed: true,
  })
  assert.ok(bogus)
  assert.equal(bogus.signal, 'yellow')
  assert.equal(bogus.badge, '🟡 排雷待核')
})
