const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const code=fs.readFileSync('corridor_lifeline/dashboard_assets/map-controls.js','utf8');
const fn=code.match(/function stamp\(v\)\{[^\n]+\}/)[0];
const stamp=vm.runInNewContext('('+fn+')');
test('provider dates without offset never acquire the browser local timezone',()=>{
  assert.equal(stamp('2026-12-08T01:00:00'),'2026-12-08T01:00:00 (timezone not supplied)');
});
test('explicit provider timezone converts accurately and missing dates stay unknown',()=>{
  assert.equal(stamp('2026-12-08T01:00:00+08:00'),'2026-12-07T17:00:00.000Z');
  assert.equal(stamp(null),'Unknown');assert.equal(stamp('not a date'),'Unknown');
});
