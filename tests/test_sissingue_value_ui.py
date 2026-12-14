"""Behavioral checks for the value case's editable assumptions and decision replay."""
from pathlib import Path
import shutil
from html.parser import HTMLParser
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / 'corridor_lifeline/dashboard_assets'
NODE = shutil.which('node')


class SissingueValueUITests(unittest.TestCase):
    @unittest.skipUnless(NODE, 'Node required for value case controls')
    def test_financial_controls_and_replay_invalidation(self):
        script = r'''
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const root=process.argv[1],html=fs.readFileSync(path.join(root,'sissingue-replay.html'),'utf8');
const controls=new Map();
function element(){return {textContent:'',hidden:false,disabled:false,value:'',style:{},attributes:{},classList:{add(){},toggle(){}},children:[],handlers:{},append(...items){this.children.push(...items)},replaceChildren(){this.children=[]},addEventListener(k,fn){this.handlers[k]=fn},setAttribute(k,v){this.attributes[k]=v},removeAttribute(k){delete this.attributes[k]}};}
for(const match of html.matchAll(/id="([^"]+)"/g))controls.set(match[1],element());
let timerId=0;const timers=new Map();
const context={document:{getElementById:id=>controls.get(id),createElement:element},window:{addEventListener(){}},setInterval:fn=>{timers.set(++timerId,fn);return timerId},clearInterval:id=>timers.delete(id)};
vm.createContext(context);
for(const name of ['sissingue-regional.js','sissingue-value.js','sissingue-replay.js'])vm.runInContext(fs.readFileSync(path.join(root,name),'utf8'),context);
const e=id=>controls.get(id),click=id=>e(id).handlers.click(),input=(id,value)=>{e(id).value=value;e(id).handlers.input()};
assert.equal(e('net-benefit').textContent,'US$149,479');
assert.equal(e('net-value').textContent,'US$149,479');
assert.equal(e('gross-value').textContent,'US$301,541');
assert.equal(e('protected-ounces').textContent,'152.8 oz');
assert.equal(e('breakeven-tonnes').textContent,'6,641 t');
assert.equal(e('case-base').attributes['aria-pressed'],'true');
click('flow-play');assert.equal(timers.size,1);const tick=[...timers.values()][0];tick();tick();
assert.equal(e('flow-progress').value,2);click('flow-pause');assert.equal(timers.size,0);
click('flow-next');click('flow-next');click('flow-next');assert.equal(e('flow-progress').value,5);
assert.match(e('flow-copy').textContent,/US\$149,479/);assert.equal(e('flow-play').disabled,true);
click('case-downside');assert.equal(e('flow-progress').value,0);assert.equal(e('net-benefit').textContent,'−US$51,917');
assert.equal(e('benefit-title').textContent,'Potential net quarterly cost');
assert.match(e('net-value').textContent,/−US/);
click('flow-play');assert.equal(timers.size,1);
input('assume-tonnes','');assert.equal(timers.size,0);assert.equal(e('flow-progress').value,0);
assert.equal(e('net-benefit').textContent,'Unknown');assert.equal(e('net-value').textContent,'—');
assert.equal(e('value-error').hidden,false);assert.equal(e('flow-play').disabled,true);assert.equal(e('flow-next').disabled,true);
input('assume-tonnes','-1');assert.equal(e('net-benefit').textContent,'Unknown');
click('value-reset');assert.equal(e('net-benefit').textContent,'US$149,479');assert.equal(e('flow-progress').value,0);
click('case-upside');assert.equal(e('net-benefit').textContent,'US$397,813');
click('next');click('next');click('next');click('next');click('next');assert.equal(e('net-benefit').textContent,'US$397,813');
click('flow-next');assert.equal(e('flow-progress').value,1);click('flow-reset');assert.equal(e('flow-progress').value,0);
input('assume-grade','1.04');assert.equal(e('protected-ounces').textContent,'0 oz');assert.match(e('net-benefit').textContent,/−US/);
assert.equal(e('breakeven-tonnes').textContent,'Not achievable');
vm.runInContext('globalThis.AtlasIQSissingueValue=undefined',context);
vm.runInContext(fs.readFileSync(path.join(root,'sissingue-replay.js'),'utf8'),context);
assert.equal(e('net-benefit').textContent,'Unknown');assert.equal(e('net-value').textContent,'—');
assert.equal(e('flow-play').disabled,true);assert.match(e('value-error').textContent,/unavailable/);
'''
        result = subprocess.run([NODE, '-e', script, str(ASSETS)], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_customer_copy_and_local_script_contract(self):
        html = (ASSETS / 'sissingue-replay.html').read_text()
        class IDs(HTMLParser):
            def __init__(self):
                super().__init__(); self.ids = []
            def handle_starttag(self, tag, attrs):
                self.ids.extend(v for k, v in attrs if k == 'id')
        parser = IDs(); parser.feed(html)
        self.assertEqual(len(parser.ids), len(set(parser.ids)), 'Duplicate IDs break control targeting')
        self.assertNotIn('Ask Craig', html)
        self.assertIn('Potential net quarterly benefit', html)
        self.assertIn('Modeled contribution, not proven savings.', html)
        self.assertIn('same quarter', html)
        self.assertIn('not verified Fimbiasso ore grade', html)
        self.assertIn('grade-only mitigation', html)
        self.assertLess(html.index('id="net-benefit"'), html.index('Optional rainfall'))
        self.assertIn('/assets/sissingue-value.js', html)
        self.assertLess(html.index('/assets/sissingue-value.js'), html.index('/assets/sissingue-replay.js'))
        self.assertIn('lifetime savings', html)
        self.assertIn('not added to the benefit calculation', html)


if __name__ == '__main__':
    unittest.main()
