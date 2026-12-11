import test from 'node:test'
import assert from 'node:assert/strict'
import Product from '../../src/product.js'

test('server verification controls tracker results and preserves known local stages', () => {
  const saved = '2026-12-12T10:00:00Z'
  const snapshot = {
    paired: true,
    local_match_tracker: [
      {match_id: '12', status: 'RECORDED', saved_at: saved, accepted_at: saved, xp: 9999},
      {match_id: '11', status: 'SENDING', observed_at: saved, xp: 9999},
    ],
    product: {match_tracker: {items: [
      {match_id: '12', status: 'PROCESSING', ended_at: saved, accepted_at: saved, xp: 9999},
      {match_id: '9', status: 'REWARDED', xp: 25, request_id: '0123456789abcdef01234567'},
      {match_id: '<img>', status: 'REWARDED', xp: 50},
    ]}},
  }
  const items = Product.matchTrackerRows(snapshot)
  assert.deepEqual(items.map(item => item.match_id).sort(), ['11', '12', '9'])
  const checking = items.find(item => item.match_id === '12')
  assert.equal(checking.status, 'PROCESSING')
  assert.equal(checking.saved_at, saved)
  assert.equal(checking.xp, null)
  assert.equal(items.find(item => item.match_id === '11').xp, null)
  assert.equal(items.find(item => item.match_id === '9').xp, 25)
  assert.deepEqual(Product.matchTrackerRows({...snapshot, paired: false}), [])
})
