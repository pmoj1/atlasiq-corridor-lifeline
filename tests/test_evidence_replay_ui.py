"""Replay hub navigation, API failures and evidence/scenario separation."""
from pathlib import Path
import shutil
import subprocess
import unittest

ASSETS = Path(__file__).resolve().parents[1] / 'corridor_lifeline/dashboard_assets'
NODE = shutil.which('node')

@unittest.skipUnless(NODE, 'Node required for replay hub behavior')
class EvidenceReplayUITests(unittest.TestCase):
    def test_case_steps_and_unavailable_evidence(self):
        script = r'''
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const root=process.argv[1],html=fs.readFileSync(path.join(root,'evidence-replays.html'),'utf8'),code=fs.readFileSync(path.join(root,'evidence-replays.js'),'utf8');
class E {
 constructor(tag='div'){this.tag=tag;this.textContent='';this.hidden=false;this.disabled=false;this.children=[];this.attributes={};this.dataset={};this.handlers={};}
 get childNodes(){return this.children;}
 append(...x){this.children.push(...x)} replaceChildren(...x){this.children=x} setAttribute(k,v){this.attributes[k]=v} removeAttribute(k){delete this.attributes[k]}
 addEventListener(k,f){this.handlers[k]=f} focus(){this.focused=true} querySelectorAll(s){return s==='button'?this.children.filter(x=>x.tag==='button'):[]}
}
const sis={id:'sissingue',title:'Perseus · Sissingué',subtitle:'Historical',event:'Reported wet conditions',real_metrics:[{label:'Production',value:'10,570 oz'}],test:{verdict:'Early warning not demonstrated',summary:'Missing inputs',results:[{label:'As-of',value:'UNKNOWN · 0/100'}],limits:['No mine inventory']},sources:[{title:'Primary',url:'https://example.org/report'},{title:'Unsafe source',url:'javascript:alert(1)'}],scenario:{available:true,summary:'Retrospective quarterly contribution only',base_usd:149479,downside_usd:-51917,upside_usd:397813,link:'/sissingue-replay',assumptions:['Assumed 35,000 tonnes']}};
const bhp={...sis,id:'bhp',title:'BHP · Veronica',event:'Reported rail impacts',scenario:{available:false,summary:'No defensible estimate',assumptions:[]}};
const text=e=>[e.textContent,...e.children.map(text)].join(' ');
async function boot(response,search=''){
 const controls=new Map();for(const m of html.matchAll(/id="([^"]+)"/g))controls.set(m[1],new E());
 const steps=[0,1,2].map(x=>{const e=new E('button');e.dataset.step=String(x);return e});let calls=0;
 const context={URL,URLSearchParams,location:{origin:'https://app.example',href:'https://app.example/historical-replays'+search,search},history:{replaceState(...x){context.lastUrl=x[2]}},document:{getElementById:id=>controls.get(id),createElement:tag=>new E(tag),querySelectorAll:()=>steps},fetch:async(url,opts)=>{calls++;assert.equal(url,'/api/historical-replays');assert.equal(opts.credentials,'same-origin');return response}};
 vm.createContext(context);vm.runInContext(code,context);await new Promise(resolve=>setImmediate(resolve));
 return {e:id=>controls.get(id),steps,context,calls};
}
(async()=>{
 const app=await boot({ok:true,status:200,json:async()=>({cases:[sis,bhp]})});
 assert.equal(app.calls,1);assert.equal(app.e('replay-workspace').hidden,false);assert.match(text(app.e('replay-content')),/Documented facts/);assert.doesNotMatch(text(app.e('replay-content')),/149,479/);
 app.e('replay-next').handlers.click();assert.match(text(app.e('replay-content')),/Early warning not demonstrated/);assert.match(text(app.e('replay-content')),/UNKNOWN/);assert.doesNotMatch(text(app.e('replay-content')),/149,479/);
 app.e('replay-next').handlers.click();assert.match(text(app.e('replay-content')),/US\$149,479/);assert.match(text(app.e('replay-content')),/−US\$51,917/);assert.match(text(app.e('replay-content')),/not historical savings/);assert.match(text(app.e('replay-content')),/remain unknown/);
 assert.equal(app.e('replay-content').children.find(x=>x.tag==='a').href,'/sissingue-replay');
 assert.equal(app.e('replay-source-list').children[1].children[0].tag,'span');
 app.e('replay-next').handlers.click();assert.equal(app.e('replay-case-title').textContent,'BHP · Veronica');assert.match(text(app.e('replay-content')),/What happened/);
 app.steps[2].handlers.click();assert.match(text(app.e('replay-content')),/Not established/);assert.doesNotMatch(text(app.e('replay-content')),/US\$149/);assert.equal(app.e('replay-content').children.some(x=>x.tag==='a'),false);
 app.e('replay-cases').children[0].handlers.click();assert.match(text(app.e('replay-content')),/What happened/);assert.equal(app.e('replay-back').disabled,true);
 const deep=await boot({ok:true,status:200,json:async()=>({cases:[sis,bhp]})},'?case=bhp&step=2');assert.equal(deep.e('replay-case-title').textContent,'BHP · Veronica');assert.match(text(deep.e('replay-content')),/What AtlasIQ found/);
 for(const response of [{ok:false,status:401},{ok:false,status:500},{ok:true,status:200,json:async()=>({cases:[]})}]){
  const failed=await boot(response);assert.equal(failed.e('replay-workspace').hidden,true);assert.equal(failed.e('replay-error').hidden,false);assert.equal(failed.e('replay-content').children.length,0);
 }
 const auth=await boot({ok:false,status:401});assert.match(auth.e('replay-error-title').textContent,/Sign in/);assert.equal(auth.e('replay-retry').hidden,true);
})().catch(e=>{console.error(e);process.exitCode=1});
'''
        result = subprocess.run([NODE, '-e', script, str(ASSETS)], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)

if __name__ == '__main__':
    unittest.main()
