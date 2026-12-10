'use strict';
// Behavioral check of the actual layout controller, with a small DOM/storage adapter.
// This is not a browser/rendering/accessibility test.
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const source=fs.readFileSync('corridor_lifeline/dashboard_assets/workspace.js','utf8');
const start=source.indexOf('  function saveLayout()'),end=source.indexOf('  function clock()');
assert(start>=0&&end>start);
const controller=source.slice(start,end)+'\nglobalThis.testWidthControls=widthControls;';
class Element{
 constructor(tag){this.tagName=tag;this.dataset={};this.children=[];this.events={};this.attributes={};this.style={};this.value='';}
 append(...items){this.children.push(...items);} after(){} setAttribute(key,value){this.attributes[key]=value;}
 addEventListener(name,callback){this.events[name]=callback;}
}
function boot(hash,pref){
 const elements=new Map(['layout-preset','layout-reset'].map(id=>[id,new Element('button')]));elements.get('layout-preset').value='global';
 const panel=new Element('section'),properties=new Map(),store=new Map(pref?[['atlasiq.demo.layout.v1',JSON.stringify(pref)]]:[]),navigation=[];let resizeCallback;
 const style={setProperty:(key,value)=>properties.set(key,value),getPropertyValue:key=>properties.get(key)||'',removeProperty:key=>properties.delete(key)};
 const context={document:{documentElement:{style},body:{dataset:{}},querySelector:selector=>{assert.equal(selector,'.map-panel');return panel;}},$:id=>elements.get(id),node:(tag,value,cls)=>{const n=new Element(tag);n.textContent=value;n.className=cls;return n;},localStorage:{getItem:key=>store.get(key)||null,setItem:(key,value)=>store.set(key,value)},app:{setScope:value=>navigation.push(['scope',value]),navigate:value=>navigation.push(['view',value])},location:{hash},ResizeObserver:class{constructor(callback){resizeCallback=callback;}observe(){}}};
 vm.createContext(context);vm.runInContext(controller,context);
 return{context,elements,properties,panel,store,navigation,resize:()=>resizeCallback()};
}
const saved={preset:'weather',feed:'320px',inspector:'300px',height:'521.5px'};
const deep=boot('#operations?scope=mine&entity=retained',saved);
assert.equal(deep.context.testWidthControls.get('feed').input.value,'320');
assert.equal(deep.context.testWidthControls.get('inspector').input.value,'300');
assert.equal(deep.properties.get('--feed-width'),'320px');
assert.equal(deep.panel.style.height,'521.5px');assert.equal(deep.navigation.length,0);
const defaultRoute=boot('',saved);assert.equal(defaultRoute.navigation[0][1],'global');assert.equal(defaultRoute.navigation[1][1],'intelligence');assert.equal(defaultRoute.properties.get('--feed-width'),'320px');
defaultRoute.context.testWidthControls.get('feed').input.value='288';defaultRoute.context.testWidthControls.get('feed').input.events.input();assert.equal(defaultRoute.properties.get('--feed-width'),'288px');
defaultRoute.panel.style.height='608.5px';defaultRoute.resize();const persisted=JSON.parse(defaultRoute.store.get('atlasiq.demo.layout.v1'));assert.equal(persisted.feed,'288px');assert.equal(persisted.height,'608.5px');
const reloaded=boot('#command?scope=mine',persisted);assert.equal(reloaded.context.testWidthControls.get('feed').input.value,'288');assert.equal(reloaded.properties.get('--feed-width'),'288px');assert.equal(reloaded.panel.style.height,'608.5px');assert.equal(reloaded.navigation.length,0);
reloaded.elements.get('layout-reset').events.click();assert.equal(reloaded.context.testWidthControls.get('feed').input.value,'228');assert.equal(reloaded.context.testWidthControls.get('inspector').input.value,'272');assert.equal(reloaded.properties.has('--feed-width'),false);assert.equal(reloaded.panel.style.height,'');
console.log(JSON.stringify({scope:'Actual workspace layout-controller behavior using DOM/storage adapter; no browser claim',cases:['Restored width controls match stored CSS preferences','Explicit URL view/scope/entity is not overwritten','Saved perspective applies only to empty URL context','Width edits persist and restore','Native fractional map height persists and restores','Reset clears geometry and resets displayed width controls'],passed:6},null,2));
