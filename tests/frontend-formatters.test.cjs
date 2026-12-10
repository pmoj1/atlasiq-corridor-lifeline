const test = require('node:test');
const assert = require('node:assert/strict');
const {money} = require('../corridor_lifeline/dashboard_assets/formatters.js');

test('financial displays preserve cent exposure rather than presenting an all-zero loss', () => {
  assert.equal(money(0.49), '$0.49');
  assert.equal(money(0.01), '$0.01');
  assert.equal(money(240000.01), '$240,000.01');
});

test('unknown inputs cannot masquerade as a zero or valid exposure', () => {
  for (const value of [null, undefined, NaN, Infinity, -Infinity, '0', '', false]) {
    assert.equal(money(value), 'Unknown');
  }
});

test('zero and negative avoidance have unambiguous financial formatting', () => {
  assert.equal(money(0), '$0.00');
  assert.equal(money(-0), '$0.00');
  assert.equal(money(-35000.01), '-$35,000.01');
});
