'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const {createPortal,reserveTime,instant}=require('../corridor_lifeline/dashboard_assets/pilot.js');
const html=fs.readFileSync('corridor_lifeline/dashboard_assets/pilot.html','utf8');
const source=fs.readFileSync('corridor_lifeline/dashboard_assets/pilot.js','utf8');
const principal={tenant_id:'tenant-a',user_id:'user-a',email:'test@example.invalid'};
const deferred=()=>{let resolve;const promise=new Promise(r=>resolve=r);return {promise,resolve};};
const response=(status,data)=>({status,ok:status>=200&&status<300,json:async()=>data,headers:{get:()=> 'application/json'}});
function reading(site='site-a',tenant='tenant-a',extra={}){
  return {site_id:site,tenant_id:tenant,reading_id:'reading-1',measured_at:'2026-12-18T00:00:00+08:00',
    imported_at:'2026-12-18T06:00:00+08:00',source:'manual',stale:false,
    runway:{hours_to_reserve:10,hours_to_empty:12,already_below_reserve:false,
      assumptions:{fuel_level_l:1200,burn_lph:100,reserve_l:200}},...extra};
}
function dom(){
  class Node{
    constructor(){this.textContent='';this.value='';this.hidden=false;this.disabled=false;this.children=[];this.handlers={};this.files=[];this.checked=false;this.attributes={};}
    set innerHTML(value){throw new Error('innerHTML is prohibited');}
    append(...nodes){this.children.push(...nodes);}
    replaceChildren(...nodes){this.children=nodes;}
    addEventListener(event,handler){this.handlers[event]=handler;}
    reset(){this.resets=(this.resets||0)+1;this.value='';}
    setAttribute(name,value){this.attributes[name]=String(value);}
    getAttribute(name){return Object.prototype.hasOwnProperty.call(this.attributes,name)?this.attributes[name]:null;}
    removeAttribute(name){delete this.attributes[name];}
    focus(){document.activeElement=this;}
  }
  const nodes=new Map([...html.matchAll(/\bid="([^"]+)"/g)].map(m=>[m[1],new Node()]));
  for(const [form,ids] of [
    ['login-form',['login-email','login-password']],
    ['manual-form',[...html.matchAll(/\bid="(field-[^"]+)"/g)].map(m=>m[1])],
    ['csv-form',['csv-file']],
  ])nodes.get(form).reset=function(){this.resets=(this.resets||0)+1;ids.forEach(id=>{nodes.get(id).value='';nodes.get(id).checked=false;nodes.get(id).files=[];});};
  const document={getElementById:id=>{assert.ok(nodes.has(id),`unknown DOM id ${id}`);return nodes.get(id);},
    createElement:()=>new Node(),querySelector:()=>({content:'test-csrf-not-auth'}),activeElement:null};
  return {document,$:id=>nodes.get(id)};
}
function harness(handler){
  const {document,$}=dom(),calls=[],downloads=[];
  const fetch=async(url,options)=>{
    assert.ok(url.startsWith('/api/pilot/'),`unexpected namespace ${url}`);
    assert.equal(options.credentials,'same-origin');
    if(options.method==='POST')assert.equal(options.headers['X-AtlasIQ-Token'],'test-csrf-not-auth');
    calls.push({url,options});
    return handler(url,options,calls.length);
  };
  const portal=createPortal({document,fetch,now:()=>Date.parse('2026-12-18T12:00:00+08:00'),download:blob=>downloads.push(blob)});
  return {portal,$,calls,downloads,document};
}
function signedHandler(handler=()=>response(404,{error:'missing'}),sites=['site-a','site-b'],who=principal){
  return (url,options)=>{
    if(url==='/api/pilot/session'||url==='/api/pilot/login')return response(200,{principal:who});
    if(url==='/api/pilot/sites')return response(200,{items:sites.map(site_id=>({site_id}))});
    return handler(url,options);
  };
}
const errorText=$=>$('portal-errors').children.map(n=>n.textContent).join('\n');

test('unauthenticated bootstrap shows per-user sign-in, clears inputs and makes only session request',async()=>{
  const h=harness(()=>response(401,{error:'no session'}));
  await h.portal.start();
  assert.deepEqual(h.calls.map(c=>c.url),['/api/pilot/session']);
  assert.equal(h.$('login-panel').hidden,false);
  assert.equal(h.$('tenant-panel').hidden,true);
  assert.equal(h.$('runway-panel').hidden,true);
  assert.equal(h.$('export-site').disabled,true);
  assert.match(h.$('portal-status').textContent,/Sign in with your pilot account/);
  assert.equal(h.$('portal-errors').hidden,true,'normal signed-out bootstrap is not an error');
});

test('session network failure cannot reveal any reading or prevent retry via sign-in',async()=>{
  const h=harness(()=>{throw new Error('offline');});
  await h.portal.start();
  assert.equal(h.$('login-panel').hidden,false);
  assert.equal(h.$('login-submit').disabled,false);
  assert.equal(h.$('tenant-panel').hidden,true);
  assert.match(errorText(h.$),/offline/);
});

test('login uses isolated cookie endpoint and CSRF, empty sites show no invented runway',async()=>{
  const h=harness(signedHandler(undefined,[]));
  await h.portal.login('test@example.invalid','test-only-password');
  assert.deepEqual(h.calls.map(c=>c.url),['/api/pilot/login','/api/pilot/sites']);
  assert.deepEqual(JSON.parse(h.calls[0].options.body),{email:'test@example.invalid',password:'test-only-password'});
  assert.equal(h.$('sites-empty').hidden,false);
  assert.equal(h.$('runway-panel').hidden,true);
  assert.equal(h.$('site-select').disabled,true);
  assert.equal(h.$('login-password').value,'');
});

test('lockout errors remain visible, password cleared and no sites requested',async()=>{
  const h=harness(()=>response(429,{error:'Try again later'}));
  h.$('login-password').value='must clear';
  await h.portal.login('test@example.invalid','test-only-password');
  assert.equal(h.calls.length,1);
  assert.equal(h.$('login-password').value,'');
  assert.match(errorText(h.$),/Try again later/);
  assert.equal(h.$('tenant-panel').hidden,true);
});

test('reading clock uses measured_at, not import/current time; missing extension is not invented',async()=>{
  const h=harness(signedHandler(()=>response(200,reading())));
  await h.portal.start();await h.portal.selectSite('site-a');
  assert.equal(reserveTime('2026-12-18T00:00:00+08:00',10),'2026-12-18T02:00:00.000Z');
  assert.equal(h.$('runway-hours').textContent,'10 hours','does not subtract elapsed time');
  assert.match(h.$('reserve-at').textContent,/10:00 AWST/);
  assert.match(h.$('measured-at').textContent,/2026-12-18T00:00:00\+08:00/);
  assert.match(h.$('delivery-extension').textContent,/No confirmed-delivery extension returned/);
  assert.equal(h.$('stale-badge').hidden,true);
  assert.equal(h.$('runway-panel').hidden,false);
  assert.equal(h.$('export-site').disabled,false);
});

test('invalid, stale and future measurement timestamps remain warnings; zero reserve hours are valid',async()=>{
  for(const measured_at of [null,'bad','2000-01-01T00:00:00Z','2099-01-01T00:00:00Z']){
    const h=harness(signedHandler(()=>response(200,reading('site-a','tenant-a',{measured_at}))));
    await h.portal.start();await h.portal.selectSite('site-a');
    assert.equal(h.$('stale-badge').hidden,false);
    if(!instant(measured_at))assert.match(h.$('reserve-at').textContent,/unavailable/);
  }
  for(const value of [null,'','2026-12-18T00:00:00',undefined])assert.equal(reserveTime(value,10),null);
  assert.equal(reserveTime('2026-12-18T00:00:00Z',null),null);
  assert.equal(reserveTime('2026-12-18T00:00:00Z',Number.MAX_VALUE),null);
  assert.equal(reserveTime('2026-12-18T00:00:00Z',0),'2026-12-18T00:00:00.000Z');
});

test('out-of-order site responses and old 401s never replace/clear the selected site',async()=>{
  const slow=deferred();
  const h=harness(signedHandler(url=>url.includes('/site-a/')?slow.promise:response(200,reading('site-b'))));
  await h.portal.start();
  const first=h.portal.selectSite('site-a');
  const second=h.portal.selectSite('site-b');await second;
  assert.equal(h.$('runway-site').textContent,'site-b');
  slow.resolve(response(401,{error:'expired old request'}));await first;
  assert.equal(h.$('runway-site').textContent,'site-b');
  assert.equal(h.$('tenant-panel').hidden,false);
  assert.equal(h.$('portal-errors').hidden,true);
});

test('a scope mismatch or site failure clears previous runway and export, never reuses another site',async()=>{
  let mismatch=false;
  const h=harness(signedHandler(()=>response(200,reading('site-a',mismatch?'tenant-b':'tenant-a'))));
  await h.portal.start();await h.portal.selectSite('site-a');
  mismatch=true;await h.portal.selectSite('site-a');
  assert.equal(h.$('runway-panel').hidden,true);
  assert.equal(h.$('runway-hours').textContent,'');
  assert.equal(h.$('export-site').disabled,true);
  assert.match(errorText(h.$),/scope mismatch/);
});

test('manual validation errors clear the old calculation and render server field errors as text',async()=>{
  const h=harness(signedHandler(url=>url.endsWith('/readings')
    ?response(422,{error:'Reading validation failed',errors:['burn_lph must be positive','<img src=x onerror=bad>']})
    :response(200,reading())));
  await h.portal.start();await h.portal.selectSite('site-a');
  await h.portal.saveManual({site_id:'site-a',burn_lph:'0'});
  assert.match(errorText(h.$),/burn_lph must be positive/);
  assert.match(errorText(h.$),/<img src=x onerror=bad>/);
  assert.equal(h.$('runway-panel').hidden,true);
  assert.equal(h.$('export-site').disabled,true);
  assert.equal(h.calls.filter(c=>c.url==='/api/pilot/sites').length,1);
});

test('successful manual save reloads own sites and selected reading using only documented fields',async()=>{
  const h=harness(signedHandler(url=>url.endsWith('/readings')?response(201,{reading:{id:'r'}}):response(200,reading())));
  await h.portal.start();
  const body={site_id:'site-a',measured_at:'2026-12-18T00:00:00+08:00',tank_capacity_l:'2000',fuel_level_l:'1200',burn_lph:'100',reserve_l:'200',next_delivery_at:'',next_delivery_l:'',delivery_confirmed:'no'};
  await h.portal.saveManual(body);
  assert.deepEqual(JSON.parse(h.calls.find(c=>c.url.endsWith('/readings')).options.body),body);
  assert.equal(h.$('runway-panel').hidden,false);
  assert.equal(h.$('manual-form').resets,2);
});

test('saved manual reading with failed follow-up sites/runway retrieval never claims a calculation is ready',async()=>{
  for(const failureStage of ['sites','runway']){
    let siteCalls=0;
    const h=harness((url)=>{
      if(url.endsWith('/session'))return response(200,{principal});
      if(url.endsWith('/sites')){
        siteCalls++;
        return siteCalls>1&&failureStage==='sites'?response(503,{error:'Sites unavailable'}):response(200,{items:[{site_id:'site-a'}]});
      }
      if(url.endsWith('/readings'))return response(201,{reading:{id:'saved'}});
      return response(503,{error:'Runway unavailable'});
    });
    await h.portal.start();await h.portal.saveManual({site_id:'site-a'});
    assert.match(h.$('portal-status').textContent,/saved, but loading failed/);
    assert.match(h.$('portal-status').textContent,/do not resubmit/);
    assert.equal(h.$('portal-status').textContent.includes('Review the measured-time calculation'),false);
    assert.equal(h.$('runway-panel').hidden,true);
    assert.equal(h.$('export-site').disabled,true);
    assert.match(errorText(h.$),/unavailable/);
    assert.equal(h.calls.filter(call=>call.url==='/api/pilot/readings').length,1);
  }
});

test('saved reading followed by 401 clears account, reports saved but not loaded, never retries the write',async()=>{
  for(const failureStage of ['sites','runway']){
    let siteCalls=0;
    const h=harness(url=>{
      if(url.endsWith('/session'))return response(200,{principal});
      if(url.endsWith('/sites')){
        siteCalls++;
        return siteCalls>1&&failureStage==='sites'?response(401,{}):response(200,{items:[{site_id:'site-a'}]});
      }
      if(url.endsWith('/readings'))return response(201,{reading:{id:'saved'}});
      return response(401,{});
    });
    await h.portal.start();await h.portal.saveManual({site_id:'site-a'});
    assert.match(h.$('portal-status').textContent,/saved, but loading failed/);
    assert.equal(h.$('login-panel').hidden,false);
    assert.equal(h.$('tenant-panel').hidden,true);
    assert.equal(h.$('runway-hours').textContent,'');
    assert.equal(h.$('export-site').disabled,true);
    assert.equal(h.calls.filter(call=>call.url==='/api/pilot/readings').length,1);
  }
});

test('browser download helper cleans anchor and schedules URL revocation even when click/removal throws',()=>{
  const helper=source.slice(source.indexOf('    const download=blob=>'),source.indexOf('    const portal=createPortal'));
  assert.ok(helper.includes('finally'));
  for(const failure of ['none','click','remove']){
    const events=[],timers=[];
    const a={click(){events.push('click');if(failure==='click')throw new Error('click failed');},
      remove(){events.push('remove');if(failure==='remove')throw new Error('remove failed');}};
    const download=vm.runInNewContext(helper+'\ndownload;',{
      document:{createElement:()=>a,body:{append:()=>events.push('append')}},
      URL:{createObjectURL:()=> 'blob:test-export',revokeObjectURL:url=>events.push(`revoke:${url}`)},
      setTimeout:(callback,delay)=>{assert.equal(delay,1000);timers.push(callback);},
    });
    if(failure==='none')download(new Blob(['test']));
    else assert.throws(()=>download(new Blob(['test'])),new RegExp(`${failure} failed`));
    assert.deepEqual(events,['append','click','remove']);
    assert.equal(timers.length,1);
    timers[0]();
    assert.equal(events.at(-1),'revoke:blob:test-export');
    assert.equal(a.download,'atlasiq-site-readings.csv');
  }
});

test('CSV file is bounded and strict UTF-8 decoded before any import request',async()=>{
  const h=harness(signedHandler());
  await h.portal.start();
  for(const file of [null,{size:0},{size:1000001},{size:2,arrayBuffer:async()=>new Uint8Array([255,255]).buffer}]){
    await h.portal.importFile(file);
    assert.equal(h.calls.some(c=>c.url.endsWith('/import')),false);
    assert.equal(h.$('portal-errors').hidden,false);
  }
});

test('CSV row errors show atomic failure and row numbers, without refreshing sites',async()=>{
  const h=harness(signedHandler(()=>response(422,{error:'CSV contains row errors; no rows imported',imported:0,row_errors:[{row:3,errors:['invalid timezone','<script>test</script>']}]})));
  await h.portal.start();
  const bytes=new TextEncoder().encode('test,csv\n');
  await h.portal.importFile({size:bytes.length,arrayBuffer:async()=>bytes.buffer});
  const call=h.calls.at(-1);
  assert.equal(call.url,'/api/pilot/readings/import');
  assert.equal(call.options.body,'test,csv\n');
  assert.equal(call.options.headers['Content-Type'],'text/csv; charset=utf-8');
  assert.match(errorText(h.$),/no rows imported/);
  assert.match(errorText(h.$),/Row 3: invalid timezone/);
  assert.match(errorText(h.$),/<script>test<\/script>/);
  assert.equal(h.calls.filter(c=>c.url==='/api/pilot/sites').length,1);
});

test('successful CSV import refreshes sites without auto-generating a reading, non-CSV export is refused',async()=>{
  const h=harness(signedHandler(url=>{
    if(url.endsWith('/import'))return response(201,{imported:2,row_errors:[]});
    if(url.endsWith('/export.csv'))return response(200,{error:'not a CSV attachment'});
    return response(200,reading());
  }));
  await h.portal.start();
  const bytes=new TextEncoder().encode('test,csv\n');
  await h.portal.importFile({size:bytes.length,arrayBuffer:async()=>bytes.buffer});
  assert.equal(h.calls.filter(c=>c.url==='/api/pilot/sites').length,2);
  assert.equal(h.$('runway-panel').hidden,true);
  assert.match(h.$('portal-status').textContent,/Imported 2 test reading/);
  await h.portal.selectSite('site-a');await h.portal.exportSite();
  assert.equal(h.downloads.length,0);
  assert.match(errorText(h.$),/did not return CSV/);
});

test('file read completed after logout never submits CSV under another account',async()=>{
  const slow=deferred();
  const h=harness(signedHandler(url=>url.endsWith('/logout')?response(200,{}):response(404,{})));
  await h.portal.start();
  const upload=h.portal.importFile({size:3,arrayBuffer:()=>slow.promise});
  await h.portal.logout();
  slow.resolve(new TextEncoder().encode('csv').buffer);await upload;
  assert.equal(h.calls.some(c=>c.url.endsWith('/import')),false);
  assert.equal(h.$('tenant-panel').hidden,true);
  assert.equal(h.$('principal-label').textContent,'');
});

test('current-session 401 clears all tenant inputs and reading; next login cannot retain previous state',async()=>{
  let expired=false,tenantB=false;
  const h=harness((url,options)=>{
    if(url.endsWith('/session')||url.endsWith('/login'))return response(200,{principal:tenantB?{tenant_id:'tenant-b',user_id:'user-b'}:principal});
    if(url.endsWith('/sites'))return response(200,{items:tenantB?[]:[{site_id:'site-a'}]});
    return expired?response(401,{}):response(200,reading());
  });
  await h.portal.start();await h.portal.selectSite('site-a');
  h.$('field-site_id').value='old site';h.$('csv-file').files=[{name:'old.csv'}];
  expired=true;await h.portal.selectSite('site-a');
  assert.equal(h.$('tenant-panel').hidden,true);
  assert.equal(h.$('runway-panel').hidden,true);
  assert.equal(h.$('principal-label').textContent,'');
  assert.equal(h.$('field-site_id').value,'');
  assert.deepEqual(h.$('csv-file').files,[]);
  tenantB=true;await h.portal.login('b@example.invalid','test-only');
  assert.equal(h.$('runway-hours').textContent,'');
  assert.equal(h.$('sites-empty').hidden,false);
  assert.match(h.$('principal-label').textContent,/tenant-b/);
});

test('site export uses encoded fixed endpoint, downloads only CSV and rejects a stale download race',async()=>{
  const slow=deferred(),site='site /?#';
  const h=harness(signedHandler(url=>url.endsWith('/export.csv')?slow.promise:response(200,reading(site)),[site]));
  await h.portal.start();await h.portal.selectSite(site);
  const exporting=h.portal.exportSite();
  assert.equal(h.calls.at(-1).url,`/api/pilot/sites/${encodeURIComponent(site)}/export.csv`);
  await h.portal.selectSite('');
  slow.resolve({ok:true,status:200,headers:{get:()=> 'text/csv'},blob:async()=>new Blob(['test'])});
  await exporting;
  assert.equal(h.downloads.length,0);
  assert.equal(h.$('export-site').disabled,true);
});

test('successful export produces a downloaded blob and logout revocation failure remains retryable',async()=>{
  const h=harness(signedHandler(url=>{
    if(url.endsWith('/export.csv'))return {ok:true,status:200,headers:{get:()=> 'text/csv; charset=utf-8'},blob:async()=>new Blob(['site_id\nsite-a\n'])};
    if(url.endsWith('/logout'))throw new Error('offline');
    return response(200,reading());
  }));
  await h.portal.start();await h.portal.selectSite('site-a');await h.portal.exportSite();
  assert.equal(h.downloads.length,1);
  await h.portal.logout();
  assert.equal(h.$('retry-logout').hidden,false);
  assert.equal(h.$('tenant-panel').hidden,true);
  assert.equal(h.$('runway-hours').textContent,'');
  assert.match(h.$('portal-status').textContent,/could not be confirmed/);
});

test('old pending mutation cannot unlock login while server logout is still pending',async()=>{
  const mutation=deferred(),logout=deferred();
  const h=harness(signedHandler(url=>url.endsWith('/logout')?logout.promise:mutation.promise));
  await h.portal.start();
  const saving=h.portal.saveManual({site_id:'site-a'});
  const signingOut=h.portal.logout();
  mutation.resolve(response(201,{}));await saving;
  assert.equal(h.$('login-submit').disabled,true);
  logout.resolve(response(200,{}));await signingOut;
  assert.equal(h.$('login-submit').disabled,false);
});

test('late network rejection from an old account cannot leak its error after logout',async()=>{
  let reject;
  const failed=new Promise((resolve,no)=>{reject=no;});
  const h=harness(signedHandler(url=>url.endsWith('/logout')?response(200,{}):failed));
  await h.portal.start();
  const loading=h.portal.selectSite('site-a');
  await h.portal.logout();
  reject(new Error('Old site private failure detail'));await loading;
  assert.equal(h.$('portal-errors').hidden,true);
  assert.match(h.$('portal-status').textContent,/Signed out/);
  assert.equal(h.$('runway-panel').hidden,true);
});

test('late network rejection from a previous site cannot hide the newly selected reading',async()=>{
  let reject;
  const failed=new Promise((resolve,no)=>{reject=no;});
  const h=harness(signedHandler(url=>url.includes('/site-a/')?failed:response(200,reading('site-b'))));
  await h.portal.start();
  const loading=h.portal.selectSite('site-a');
  await h.portal.selectSite('site-b');
  reject(new Error('Old site failure'));await loading;
  assert.equal(h.$('portal-errors').hidden,true);
  assert.equal(h.$('runway-site').textContent,'site-b');
  assert.equal(h.$('runway-panel').hidden,false);
});

test('portal assets are isolated, use safe text rendering, and disclose the measured-time/prototype boundary',()=>{
  assert.equal(/innerHTML|insertAdjacentHTML|localStorage|sessionStorage|\/api\/mining|\/api\/v1|\/api\/login/.test(source),false);
  assert.match(html,/Do not enter real customer data/);
  assert.match(html,/Not remaining fuel time now/);
  assert.match(html,/No elapsed-time decrement/);
  assert.match(html,/Hours from measured reading/);
  assert.equal((html.match(/<script\b/g)||[]).length,1);
  assert.match(html,/<script src="\/assets\/pilot.js" defer>/);
  assert.match(html,/__MINING_TOKEN__/);
  assert.match(html,/no cross-upload duplicate protection/);
  assert.equal(html.includes('Existing duplicate readings are rejected'),false);
});

const css=fs.readFileSync('corridor_lifeline/dashboard_assets/pilot.css','utf8');
const manualInputIds=['field-site_id','field-measured_at','field-tank_capacity_l','field-fuel_level_l','field-burn_lph','field-reserve_l','field-next_delivery_at','field-next_delivery_l','field-delivery_confirmed'];

test('portal markup exposes landmarks, heading targets, labels, fieldsets and live regions',()=>{
  assert.match(html,/<a class="skip" href="#main">Skip to main content<\/a>/);
  assert.match(html,/<main id="main" tabindex="-1">/);
  assert.match(html,/<header class="site-header">/);
  assert.ok(html.indexOf('</main>')<html.indexOf('<footer>'),'footer landmark is outside main');
  assert.equal((html.match(/<h1\b/g)||[]).length,1);
  assert.match(html,/<h1 id="main-title" tabindex="-1">Fuel reading runway<\/h1>/);
  assert.match(html,/<h2 id="runway-title" tabindex="-1">Reading-based calculation<\/h2>/);
  for(const id of ['login-email','login-password','site-select','csv-file',...manualInputIds]){
    assert.ok(html.includes(`for="${id}"`),`label for ${id}`);
  }
  for(const input of html.matchAll(/<(?:input|select)\b[^>]*\bid="([^"]+)"/g)){
    assert.ok(html.includes(`for="${input[1]}"`),`control ${input[1]} has a label association`);
  }
  assert.match(html,/<label for="login-email">Email<input id="login-email"[^>]*autocomplete="email"/);
  assert.match(html,/<label for="login-password">Password<input id="login-password"[^>]*autocomplete="current-password"/);
  assert.ok((html.match(/<fieldset>/g)||[]).length>=4,'forms group controls with fieldsets');
  for(const legend of ['Pilot account credentials','Reading details','Optional next delivery','CSV file'])assert.ok(html.includes(`<legend>${legend}</legend>`));
  assert.match(html,/<p id="portal-status" role="status" aria-live="polite" aria-atomic="true">/);
  assert.match(html,/<ul id="portal-errors" role="alert" aria-live="assertive" aria-atomic="true" tabindex="-1" hidden><\/ul>/);
  assert.match(html,/<p id="runway-sr-summary" class="sr-only"><\/p>/);
  assert.match(html,/<p class="runway-number" id="runway-hours" aria-describedby="runway-sr-summary"><\/p>/);
  assert.match(html,/<section id="login-panel" class="card" hidden aria-labelledby="login-title">/);
  assert.match(html,/<section id="runway-panel" class="card hero" hidden aria-labelledby="runway-title">/);
});

test('login and logout place focus on main heading; site load places focus on runway heading',async()=>{
  const h=harness(signedHandler(url=>url.endsWith('/logout')?response(200,{}):response(200,reading())));
  await h.portal.start();
  assert.equal(h.document.activeElement,h.$('main-title'),'session restore moves focus to main heading');
  await h.portal.login('test@example.invalid','test-only-password');
  assert.equal(h.document.activeElement,h.$('main-title'),'login moves focus to main heading');
  await h.portal.selectSite('site-a');
  assert.equal(h.document.activeElement,h.$('runway-title'),'site load moves focus to result heading');
  assert.match(h.$('runway-sr-summary').textContent,/10 hours/);
  assert.match(h.$('runway-sr-summary').textContent,/measured_at 2026-12-18T00:00:00\+08:00/);
  assert.match(h.$('runway-sr-summary').textContent,/not remaining now/);
  assert.match(h.$('runway-hours').textContent,/10 hours/);
  await h.portal.logout();
  assert.equal(h.document.activeElement,h.$('main-title'),'logout moves focus to main heading');
  assert.equal(h.$('runway-sr-summary').textContent,'','logout clears the screen-reader runway summary from the DOM');
});

test('submit failure focuses error summary or first invalid field and associates errors to inputs',async()=>{
  let fail=true;
  const h=harness(signedHandler(url=>{
    if(url.endsWith('/readings'))return fail?response(422,{error:'Reading validation failed',errors:['burn_lph must be positive','reserve_l must be less than tank_capacity_l']}):response(201,{reading:{id:'r'}});
    return response(200,reading());
  }));
  await h.portal.start();
  await h.portal.saveManual({site_id:'site-a',burn_lph:'0'});
  assert.equal(h.$('portal-errors').hidden,false);
  assert.equal(h.document.activeElement,h.$('field-burn_lph'),'first invalid field receives focus');
  for(const id of ['field-burn_lph','field-reserve_l']){
    assert.equal(h.$(id).getAttribute('aria-invalid'),'true');
    assert.equal(h.$(id).getAttribute('aria-describedby'),'portal-errors');
  }
  assert.equal(h.$('field-site_id').getAttribute('aria-invalid'),null);
  assert.equal(h.$('field-tank_capacity_l').getAttribute('aria-invalid'),null,'fields only mentioned as limits are not marked invalid');
  assert.match(errorText(h.$),/burn_lph must be positive/);
  fail=false;
  await h.portal.saveManual({site_id:'site-a',burn_lph:'100'});
  for(const id of ['field-burn_lph','field-reserve_l']){
    assert.equal(h.$(id).getAttribute('aria-invalid'),null,'successful submit clears invalid state');
    assert.equal(h.$(id).getAttribute('aria-describedby'),null);
  }
  assert.equal(h.$('portal-errors').hidden,true);
  assert.equal(h.document.activeElement,h.$('runway-title'));
});

test('combined delivery error associates both fields; non-field and login errors focus the summary',async()=>{
  const loginFail=harness(()=>response(429,{error:'Try again later'}));
  loginFail.$('login-password').value='must clear';
  await loginFail.portal.login('test@example.invalid','test-only-password');
  assert.equal(loginFail.$('login-password').value,'');
  assert.equal(loginFail.$('portal-errors').hidden,false);
  assert.equal(loginFail.document.activeElement,loginFail.$('portal-errors'));
  assert.match(errorText(loginFail.$),/Try again later/);

  const h=harness(signedHandler(url=>url.endsWith('/readings')
    ?response(422,{error:'Reading validation failed',errors:['next_delivery_at and next_delivery_l must be given together']})
    :response(200,reading())));
  await h.portal.start();
  await h.portal.saveManual({site_id:'site-a',next_delivery_at:'2026-12-19T06:00:00+08:00',next_delivery_l:''});
  assert.equal(h.document.activeElement,h.$('field-next_delivery_at'));
  for(const id of ['field-next_delivery_at','field-next_delivery_l']){
    assert.equal(h.$(id).getAttribute('aria-invalid'),'true');
    assert.equal(h.$(id).getAttribute('aria-describedby'),'portal-errors');
  }
});

test('CSV row failure and server logout failure focus the assertive error summary',async()=>{
  const csv=harness(signedHandler(()=>response(422,{error:'CSV contains row errors; no rows imported',row_errors:[{row:2,errors:['burn_lph must be positive']}]})));
  await csv.portal.start();
  const bytes=new TextEncoder().encode('test,csv\n');
  await csv.portal.importFile({size:bytes.length,arrayBuffer:async()=>bytes.buffer});
  assert.equal(csv.document.activeElement,csv.$('portal-errors'));
  assert.match(errorText(csv.$),/Row 2: burn_lph must be positive/);
  assert.equal(csv.$('field-burn_lph').getAttribute('aria-invalid'),null,'CSV rows are not tied to a manual field');

  const logout=harness(signedHandler(url=>{
    if(url.endsWith('/logout'))throw new Error('offline');
    return response(200,reading());
  }));
  await logout.portal.start();
  await logout.portal.logout();
  assert.equal(logout.$('tenant-panel').hidden,true);
  assert.equal(logout.$('retry-logout').hidden,false);
  assert.equal(logout.document.activeElement,logout.$('portal-errors'));
  assert.match(errorText(logout.$),/offline/);
});

test('portal CSS keeps responsive wrapping, 44px targets, reduced motion and AA contrast tokens',()=>{
  assert.match(css,/@media\(max-width:700px\)\{[\s\S]*?\.input-grid\{grid-template-columns:minmax\(0,1fr\)/);
  assert.match(css,/\.input-grid\{display:grid;grid-template-columns:minmax\(0,1fr\) minmax\(0,1fr\)/);
  assert.match(css,/min-height:44px/);
  assert.match(css,/overflow-wrap:anywhere/);
  assert.match(css,/\.sr-only\{/);
  assert.equal(css.includes('min-width:160px'),false,'site picker has no rigid minimum width');
  assert.match(css,/@media\(prefers-reduced-motion:reduce\)\{[\s\S]*?animation:none!important;transition:none!important/);
  const token=name=>{
    const match=css.match(new RegExp(`--${name}:#([0-9a-f]{6})`));
    assert.ok(match,`CSS token --${name}`);
    return match[1];
  };
  const luminance=hex=>{
    const channels=hex.match(/../g).map(part=>parseInt(part,16)/255).map(value=>value<=0.03928?value/12.92:((value+0.055)/1.055)**2.4);
    return 0.2126*channels[0]+0.7152*channels[1]+0.0722*channels[2];
  };
  const contrast=(a,b)=>{
    const first=luminance(token(a)),second=luminance(token(b));
    return (Math.max(first,second)+0.05)/(Math.min(first,second)+0.05);
  };
  for(const [foreground,background,minimum] of [
    ['ink','bg',7],['ink','surface',7],['surface','brand',7],['surface','brand-strong',4.5],
    ['ink','notice-bg',7],['error-ink','error-bg',4.5],['muted','bg',4.5],['muted','surface',4.5],
    ['placeholder','surface',4.5],['disabled-ink','disabled-bg',4.5],['line','surface',3],['focus','surface',3],['focus','bg',3],
  ])assert.ok(contrast(foreground,background)>=minimum,`${foreground} on ${background} meets ${minimum}:1`);
});

test('runway headline and options from the reading render under the hero and clear on logout',async()=>{
  const optionsPayload={
    engine:'pilot_runway_options_v1',unknown:false,
    parameters:{delivery_advance_hours:12,safety_buffer_hours:6,topup_litres:50000,target_runway_hours:48,burn_reduction_pct:20},
    cost_feasibility_note:'cost/feasibility not modelled — operator to confirm',
    items:[
      {id:'do_nothing',summary:'do nothing: reserve breach in 10.0 h from measurement',data_still_needed:['None for this baseline']},
      {id:'emergency_topup',summary:'top up 50000 L: reserve breach 20.0 h (+10.0 h)',data_still_needed:['Confirm a supplier, price and delivery lead time (cost/feasibility not modelled — operator to confirm)']},
    ],
  };
  const headline='10.0 hours of fuel left before reserve (from reading at 2026-12-18T00:00:00+08:00). Options: do nothing: reserve breach in 10.0 h from measurement; top up 50000 L: reserve breach 20.0 h (+10.0 h).';
  const h=harness(signedHandler(url=>{
    if(url==='/api/pilot/logout')return response(200,{status:'signed_out'});
    if(url.endsWith('/runway'))return response(200,reading('site-a','tenant-a',{headline,options:optionsPayload}));
    return response(404,{error:'missing'});
  }));
  await h.portal.start();await h.portal.selectSite('site-a');
  assert.equal(h.$('runway-headline').textContent,headline);
  assert.equal(h.$('runway-headline').hidden,false);
  assert.equal(h.$('runway-options').hidden,false);
  assert.equal(h.$('runway-options-list').children.length,2);
  assert.match(h.$('runway-options-list').children[0].textContent,/do nothing: reserve breach in 10.0 h/);
  assert.match(h.$('runway-options-list').children[1].textContent,/top up 50000 L/);
  assert.match(h.$('runway-options-list').children[1].textContent,/Data still needed: Confirm a supplier/);
  assert.match(h.$('runway-options-parameters').textContent,/delivery advance 12 h/);
  assert.match(h.$('runway-options-parameters').textContent,/burn reduction 20%/);
  assert.match(h.$('runway-options-parameters').textContent,/cost\/feasibility not modelled/);
  await h.portal.logout();
  assert.equal(h.$('runway-headline').textContent,'');
  assert.equal(h.$('runway-headline').hidden,true);
  assert.equal(h.$('runway-options').hidden,true);
  assert.equal(h.$('runway-options-list').children.length,0);
  assert.equal(h.$('runway-options-parameters').textContent,'');
});

test('legacy reading without headline or options keeps the new hero sections hidden',async()=>{
  const h=harness(signedHandler(()=>response(200,reading())));
  await h.portal.start();await h.portal.selectSite('site-a');
  assert.equal(h.$('runway-headline').textContent,'');
  assert.equal(h.$('runway-headline').hidden,true);
  assert.equal(h.$('runway-options').hidden,true);
  assert.equal(h.$('runway-options-list').children.length,0);
  assert.equal(h.$('runway-hours').textContent,'10 hours');
});
