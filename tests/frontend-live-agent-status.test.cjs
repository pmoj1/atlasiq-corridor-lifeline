'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('corridor_lifeline/dashboard_assets/live-agents.js', 'utf8');
const definition = source.split('\n').find(line => line.trim().startsWith('function attemptCount('));
const context = vm.createContext({}); vm.runInContext(definition, context);
test('a genuine zero attempt count remains zero', () => assert.equal(context.attemptCount(0), '0'));
test('a missing or invalid attempt count cannot become a zero budget metric', () => {
  for (const value of [null, undefined, NaN, Infinity, -1, 1.5, '0']) assert.equal(context.attemptCount(value), 'Unknown');
});
test('valid stored attempt counts remain visible', () => {
  assert.equal(context.attemptCount(1), '1'); assert.equal(context.attemptCount(24), '24');
});
