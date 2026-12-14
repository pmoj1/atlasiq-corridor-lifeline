"""State-machine checks for the deliberately fictional browser rerouting workflow."""
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which('node') or '/Users/a111/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node'
JS = ROOT / 'corridor_lifeline/dashboard_assets/reroute-demo.js'

class RerouteDemoTests(unittest.TestCase):
    def test_approval_guards_and_vehicle_change_invalidation(self):
        code = r'''
const assert=require('node:assert/strict');const d=require(process.argv[1]);
let s=d.initial();assert.throws(()=>d.transition(s,'notify'));
assert.throws(()=>d.transition(s,'select','ridge'));s=d.transition(s,'block');
assert.throws(()=>d.transition(s,'select','bridge'));s=d.transition(s,'select','ridge');
assert.throws(()=>d.transition(s,'approve'));assert.throws(()=>d.transition(s,'notify'));
s=d.transition(s,'draft');assert.match(s.document,/NOT A PERMIT/);
const refused=d.transition(s,'reject');assert.throws(()=>d.transition(refused,'notify'));
s=d.transition(s,'approve');s=d.transition(s,'notify');assert.match(s.document,/NOT SENT/);
assert.throws(()=>d.transition(s,'notify'));
s=d.transition(s,'vehicle',{weight:50,height:4.5});assert.equal(s.selected,null);
assert.equal(s.document,'');assert.throws(()=>d.transition(s,'select','ridge'));
s=d.transition(s,'vehicle',{weight:'bad',height:4.5});assert.throws(()=>d.transition(s,'select','ridge'));
assert.equal(d.initial().events.length,0);
'''
        result = subprocess.run([NODE, '-e', code, str(JS)], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_no_external_delivery_or_model_calls(self):
        source=JS.read_text()
        for prohibited in ('fetch(', 'XMLHttpRequest', 'WebSocket', 'localStorage', 'innerHTML'):
            self.assertNotIn(prohibited, source)
        self.assertIn('No valid permit was issued.', source)
        self.assertIn('No message sent.', source)

if __name__ == '__main__':
    unittest.main()
