"""Replay boundaries: synthetic inputs, missing data, reset and authenticated entry."""
from http.server import ThreadingHTTPServer
from pathlib import Path
import json
import shutil
import subprocess
import tempfile
import threading
import unittest
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from corridor_lifeline.mining_server import MiningService

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / 'corridor_lifeline/dashboard_assets'
NODE = shutil.which('node')

class ReplayRuleTests(unittest.TestCase):
    @unittest.skipUnless(NODE, 'Node required for browser state-machine verification')
    def test_gaps_no_lookahead_and_repeatable_reset(self):
        script = r'''
const assert = require('node:assert/strict');
const d = require(process.argv[1]);
assert.equal(d.stateAt(4).first, null);
assert.equal(d.stateAt(5).first, 5);
assert.equal(d.stateAt(5).current.total, 65);
assert.equal(d.stateAt(7).complete, true);
assert.equal(d.stateAt(0).first, null);
assert.deepEqual(d.stateAt(0), d.stateAt(0));
const missing = [10, null, 60];
assert.equal(d.stateAt(3, missing).current.status, 'unknown');
assert.equal(d.stateAt(3, missing).current.total, null);
assert.equal(d.stateAt(3, missing).first, null);
assert.equal(d.stateAt(2, [50, 50, 50]).first, null);
assert.equal(d.stateAt(3, [0, 0, 10000]).first, 3);
assert.equal(d.stateAt(2, [0, 0, 10000]).first, null);
assert.throws(() => d.stateAt(-1));
assert.equal(d.evaluate([1, NaN, 70], 3).status, 'unknown');
assert.equal(d.evaluate([1, -1, 70], 3).status, 'unknown');
assert.equal(d.evaluate([1, '50', 70], 3).status, 'unknown');
const a = Array.from({length:8}, (_,i) => d.stateAt(i));
const b = Array.from({length:8}, (_,i) => d.stateAt(i));
assert.deepEqual(a,b);
'''
        result = subprocess.run([NODE, '-e', script, str(ASSETS / 'sissingue-replay.js')], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(NODE, 'Node required for browser control verification')
    def test_controls_pause_reset_and_outcome_visibility(self):
        script = r'''
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const controls=new Map();
function element(){return {textContent:'',hidden:false,disabled:false,value:0,style:{},classList:{add(){}},children:[],handlers:{},append(...items){this.children.push(...items)},replaceChildren(){this.children=[]},addEventListener(k,fn){this.handlers[k]=fn}};}
const ids=['step','running','progress','rain-window','alert','decision','outcome','play','pause','next','reset','readings','mode','mode-notice','regional-details'];
ids.forEach(id=>controls.set(id,element()));
let callback=null;
const context={document:{getElementById:id=>controls.get(id),createElement:element},window:{addEventListener(){}},setInterval:fn=>{callback=fn;return 7},clearInterval:()=>{callback=null}};
vm.createContext(context);
vm.runInContext(fs.readFileSync(require('node:path').join(require('node:path').dirname(process.argv[1]),'sissingue-regional.js'),'utf8'),context);
vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),context);
const click=id=>controls.get(id).handlers.click();
assert.equal(controls.get('outcome').hidden,true);
click('play');assert.equal(controls.get('running').textContent,'Playing');
callback();callback();click('pause');assert.equal(callback,null);
assert.match(controls.get('step').textContent,/step 2 of 7/);
click('next');click('next');assert.match(controls.get('alert').textContent,/No sample trigger/);
click('next');assert.match(controls.get('alert').textContent,/step 5/);
assert.equal(controls.get('rain-window').textContent,'12 + 22 + 31 = 65 mm');
assert.equal(controls.get('outcome').hidden,true);
click('next');click('next');assert.equal(controls.get('outcome').hidden,false);
click('reset');assert.equal(controls.get('outcome').hidden,true);
assert.match(controls.get('step').textContent,/step 0 of 7/);
assert.equal(controls.get('play').disabled,false);
click('play');assert.equal(typeof callback,'function');click('reset');assert.equal(callback,null);
controls.get('mode').value='regional'; controls.get('mode').handlers.change();
assert.equal(controls.get('progress').max,122); assert.equal(controls.get('regional-details').hidden,false);
for(let i=0;i<122;i++)click('next');
assert.equal(controls.get('outcome').hidden,false);assert.match(controls.get('mode-notice').textContent,/Historical reconstruction/);
assert.match(controls.get('alert').textContent,/No threshold crossing/);
click('reset');assert.equal(controls.get('outcome').hidden,true);assert.match(controls.get('step').textContent,/day 0 of 122/);
controls.get('mode').value='illustrative'; controls.get('mode').handlers.change();
assert.equal(controls.get('progress').max,7);assert.equal(controls.get('regional-details').hidden,true);
vm.runInContext("globalThis.AtlasIQSissingueRegionalData=undefined",context);
vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),context);
controls.get('mode').value='regional';controls.get('mode').handlers.change();
assert.equal(controls.get('outcome').hidden,true);
assert.equal(controls.get('play').disabled,true);assert.equal(controls.get('next').disabled,true);
assert.match(controls.get('alert').textContent,/data unavailable/);
'''
        result = subprocess.run([NODE, '-e', script, str(ASSETS / 'sissingue-replay.js')], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(NODE, 'Node required for regional reconstruction verification')
    def test_regional_dataset_provenance_and_no_forced_alert(self):
        import csv
        with (ROOT / 'research/sissingue-acquisition/daily_rainfall_regional.csv').open() as source:
            rows = list(csv.DictReader(source))
        result = subprocess.run([NODE, '-e', "console.log(JSON.stringify(require(process.argv[1]).regionalData))", str(ASSETS / 'sissingue-replay.js')], capture_output=True, text=True, check=True)
        data = json.loads(result.stdout)
        self.assertEqual(len(data['rows']), 122)
        self.assertEqual(data['rows'][0]['date'], '2023-06-01')
        self.assertEqual(data['rows'][-1]['date'], '2023-09-30')
        self.assertEqual([r['rainfall_mm'] for r in data['rows']], [float(r['rainfall_mm']) for r in rows])
        self.assertIsNone(data['available_at'])
        self.assertFalse(data['replay_eligible'])
        values = [r['rainfall_mm'] for r in data['rows']]
        self.assertLess(max(sum(values[i-2:i+1]) for i in range(2,len(values))), 60)

    def test_outcomes_and_external_services_are_outside_rule(self):
        source = (ASSETS / 'sissingue-replay.js').read_text()
        for prohibited in ('fetch(', 'XMLHttpRequest', 'WebSocket', 'localStorage', '10570', '327', '766', '2023-10-24'):
            self.assertNotIn(prohibited, source)
        html = (ASSETS / 'sissingue-replay.html').read_text()
        self.assertIn('Illustrative walkthrough', html)
        self.assertIn('id="outcome" class="panel outcome" hidden', html)
        self.assertIn('Lead time against site response unknown.', html)
        self.assertIn('Steps are not historical dates.', (ASSETS / 'sissingue-replay.js').read_text())

class ReplayHTTPTests(unittest.TestCase):
    def test_authenticated_page_and_offline_assets(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = MiningService(tmp, 'x' * 32)
            server = ThreadingHTTPServer(('127.0.0.1', 0), service.handler())
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f'http://127.0.0.1:{server.server_port}'
            try:
                with self.assertRaises(HTTPError) as error:
                    urlopen(base + '/sissingue-replay', timeout=5)
                self.assertEqual(error.exception.code, 401)
                request = Request(base + '/api/login', data=json.dumps({'token':'x' * 32}).encode(), headers={'Origin':base,'X-AtlasIQ-Token':service.csrf,'Content-Type':'application/json'})
                response = urlopen(request, timeout=5)
                cookie = response.headers['Set-Cookie'].split(';')[0]
                request = Request(base + '/sissingue-replay', headers={'Cookie':cookie})
                html = urlopen(request, timeout=5).read().decode()
                self.assertIn('What earlier preparation', html)
                for name in ['sissingue-replay.js','sissingue-replay.css','sissingue-value.js','sissingue-regional.js','atlas-navigation.js','atlas-glass.css','mining-brand.svg']:
                    raw = urlopen(base + '/assets/' + name, timeout=5).read()
                    self.assertEqual(raw, (ASSETS / name).read_bytes())
                self.assertIn('/sissingue-replay', (ASSETS / 'atlas-navigation.js').read_text())
            finally:
                server.shutdown(); server.server_close(); thread.join(); service.close()

if __name__ == '__main__':
    unittest.main()
