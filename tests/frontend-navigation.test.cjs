'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const source=fs.readFileSync('corridor_lifeline/dashboard_assets/atlas-navigation.js','utf8');
function setup(){
 const state={view:'continuity',scope:'mine'},history=[],calls=[];
 const location={origin:'https://atlas.example',pathname:'/',hash:'#continuity?scope=mine',href:'https://atlas.example/#continuity?scope=mine'};
 let Nav;
 const hooks={intelligence:{click(){state.view='intelligence';history.push('sources');location.hash='#intelligence?scope='+state.scope;}},workflows:{click(){history.push('workflows');location.hash='#workflows?scope='+state.scope;}}};
 class Element{attachShadow(){this.shadowRoot={querySelector:()=>({open:false}),querySelectorAll:()=>[]};}setAttribute(k,v){calls.push([k,v]);}}
 const app={navigate(view,write=true){state.view=view;if(write)history.push(view);},setScope(scope){state.scope=scope;if(scope==='global'&&state.view==='continuity')app.navigate('command');}};
 const document={querySelector:selector=>selector.includes('intelligence')?hooks.intelligence:null,getElementById:id=>id==='wf-nav'?hooks.workflows:{focus(){}}};
 vm.runInNewContext(source,{HTMLElement:Element,customElements:{get:()=>undefined,define:(name,cls)=>{Nav=cls;}},location,window:{AtlasIQ:app},document,URL,URLSearchParams,sessionStorage:{getItem:()=>null}});
 const nav=new Nav();
 function click(href,key,extra={}){let prevented=false;nav.activate({target:{closest:()=>({href,dataset:key?{key}:{}})},button:0,preventDefault(){prevented=true;},...extra});return prevented;}
 return {state,history,click,calls};
}
test('mine-to-global navigation adds only the requested destination to history',()=>{const q=setup();assert.equal(q.click('https://atlas.example/#intelligence?scope=global','intelligence'),true);assert.equal(q.state.scope,'global');assert.deepEqual(q.history,['sources']);});
test('workflow navigation receives global scope without intermediate navigation',()=>{const q=setup();assert.equal(q.click('https://atlas.example/#workflows?scope=global','workflows'),true);assert.deepEqual(q.history,['workflows']);assert.equal(q.state.scope,'global');});
test('normal workspace sign-in is not intercepted as a map command',()=>{const q=setup();assert.equal(q.click('https://atlas.example/'),false);assert.deepEqual(q.history,[]);});
test('modifier clicks keep native new-tab behavior',()=>{const q=setup();assert.equal(q.click('https://atlas.example/#intelligence?scope=global','intelligence',{ctrlKey:true}),false);assert.deepEqual(q.history,[]);});
test('cross-entrypoint and external links keep normal navigation',()=>{const q=setup();assert.equal(q.click('https://atlas.example/office/#office','office'),false);assert.equal(q.click('https://external.example/#intelligence?scope=global','intelligence'),false);assert.deepEqual(q.history,[]);});
