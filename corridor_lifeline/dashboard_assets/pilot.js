(function(root){
  'use strict';
  const PREFIX='/api/pilot/';
  const FIELDS=['site_id','measured_at','tank_capacity_l','fuel_level_l','burn_lph','reserve_l','next_delivery_at','next_delivery_l'];
  class Obsolete extends Error {}
  function instant(value){
    if(typeof value!=='string'||!value.trim()||!/(Z|[+-]\d{2}:\d{2})$/i.test(value))return null;
    const ms=Date.parse(value);return Number.isFinite(ms)?ms:null;
  }
  function reserveTime(measured,hours){
    const ms=instant(measured);
    if(ms===null||!Number.isFinite(hours)||hours<0)return null;
    const end=new Date(ms+hours*3600000);
    return Number.isFinite(end.getTime())?end.toISOString():null;
  }
  function stamp(value){
    const ms=instant(value);
    return ms===null?'Unavailable':new Date(ms).toLocaleString('en-AU',{timeZone:'Australia/Perth',year:'numeric',month:'short',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false})+' AWST';
  }
  const number=value=>Number.isFinite(value)?value.toLocaleString('en-AU',{maximumFractionDigits:2}):'Unavailable';
  function createPortal({document,fetch,now=Date.now,download,timeoutMs=20000}){
    const $=id=>document.getElementById(id);
    const state={principal:null,sites:[],site:'',reading:null,generation:0,selection:0,busy:false};
    const pending=new Set();
    let staleTimer,operation=0;
    const text=(id,value)=>{$(id).textContent=String(value);};
    const FIELD_INPUTS={site_id:'field-site_id',measured_at:'field-measured_at',tank_capacity_l:'field-tank_capacity_l',fuel_level_l:'field-fuel_level_l',burn_lph:'field-burn_lph',reserve_l:'field-reserve_l',next_delivery_at:'field-next_delivery_at',next_delivery_l:'field-next_delivery_l',delivery_confirmed:'field-delivery_confirmed'};
    const FIELD_IDS=Object.values(FIELD_INPUTS);
    function setAttr(id,name,value){
      const el=$(id);if(!el)return;
      if(value===null){if(typeof el.removeAttribute==='function')el.removeAttribute(name);}
      else if(typeof el.setAttribute==='function')el.setAttribute(name,String(value));
    }
    function focusOn(el){
      if(!el||typeof el.focus!=='function')return;
      try{el.focus({preventScroll:false});}catch{el.focus();}
    }
    function focusMain(){focusOn($('main-title')||$('main'));}
    function focusRunway(){focusOn($('runway-title'));}
    function clearFieldErrors(){FIELD_IDS.forEach(id=>{setAttr(id,'aria-invalid',null);setAttr(id,'aria-describedby',null);});}
    function fieldsForError(message){
      // Server field errors name their subject first, e.g. "burn_lph must be positive"
      // or "next_delivery_at and next_delivery_l must be given together". Do not mark
      // other fields merely referenced later in the sentence (such as tank_capacity_l).
      const lead=String(message).split(/\s+(?:must|is|cannot|can)\b/i)[0];
      return Object.keys(FIELD_INPUTS).filter(field=>new RegExp(`(^|[^a-z_])${field}(?![a-z_])`).test(lead)).map(field=>FIELD_INPUTS[field]);
    }
    function errors(items=[],{focus=false,fieldErrors=false}={}){
      const list=$('portal-errors');clearFieldErrors();list.replaceChildren();
      items.slice(0,100).forEach(value=>{const li=document.createElement('li');li.textContent=String(value);list.append(li);});
      list.hidden=!items.length;
      if(!items.length)return;
      let invalid=[];
      if(fieldErrors){
        const found=new Set();
        items.forEach(item=>fieldsForError(item).forEach(id=>found.add(id)));
        invalid=FIELD_IDS.filter(id=>found.has(id));
        invalid.forEach(id=>{setAttr(id,'aria-invalid','true');setAttr(id,'aria-describedby','portal-errors');});
      }
      if(focus)focusOn(invalid.length?$(invalid[0]):list);
    }
    function controls(){
      const signed=!!state.principal;
      $('login-submit').disabled=state.busy;
      $('retry-logout').disabled=state.busy;
      ['manual-submit','csv-submit','refresh-sites'].forEach(id=>$(id).disabled=!signed||state.busy);
      $('site-select').disabled=!signed||state.busy||!state.sites.length;
      $('export-site').disabled=!signed||state.busy||!state.reading;
    }
    function clearReading(){
      state.reading=null;
      clearTimeout(staleTimer);
      $('runway-panel').hidden=true;
      ['runway-site','measured-at','runway-sr-summary','stale-badge','runway-hours','runway-headline','reserve-at','delivery-extension','runway-options-parameters','reading-source','imported-at'].forEach(id=>text(id,''));
      $('runway-assumptions').replaceChildren();
      $('runway-options-list').replaceChildren();
      $('runway-headline').hidden=true;
      $('runway-options').hidden=true;
      $('export-site').disabled=true;
    }
    function clearTenant(){
      state.generation++;state.selection++;
      pending.forEach(controller=>controller.abort());pending.clear();
      state.principal=null;state.sites=[];state.site='';
      $('retry-logout').hidden=true;
      clearReading();
      text('principal-label','');
      $('site-select').replaceChildren();
      $('manual-form').reset();$('csv-form').reset();$('login-form').reset();
      $('tenant-panel').hidden=true;$('login-panel').hidden=false;
      text('sites-empty','No readings imported. Add a manual test reading or upload a test CSV below.');
      $('sites-empty').hidden=false;
      errors();controls();
    }
    function guard(generation,selection){
      if(generation!==state.generation||(selection!==undefined&&selection!==state.selection))throw new Obsolete();
    }
    async function request(suffix,{body,csv=false,blob=false,signedOutOK=false,generation=state.generation,selection}={}){
      guard(generation,selection);
      const controller=new AbortController();pending.add(controller);
      const timer=setTimeout(()=>controller.abort(),timeoutMs);
      try{
        const headers={};
        if(body!==undefined){
          const token=document.querySelector('meta[name="atlasiq-token"]')?.content;
          if(!token||token==='__MINING_TOKEN__')throw new Error('Pilot page CSRF configuration unavailable. Reload after server configuration is checked.');
          headers['X-AtlasIQ-Token']=token;headers['Content-Type']=csv?'text/csv; charset=utf-8':'application/json';
        }
        const response=await fetch(PREFIX+suffix,{method:body===undefined?'GET':'POST',credentials:'same-origin',headers,signal:controller.signal,body:body===undefined?undefined:csv?body:JSON.stringify(body)});
        guard(generation,selection);
        if(response.status===401){
          clearTenant();
          if(signedOutOK)return null;
          const error=new Error('Pilot session unavailable. Sign in with your pilot account.');
          error.sessionLost=true;throw error;
        }
        if(blob&&response.ok){
          if(!/^text\/csv\b/i.test(response.headers.get('Content-Type')||''))throw new Error('Export unavailable: server did not return CSV.');
          const result=await response.blob();guard(generation,selection);return result;
        }
        const data=await response.json().catch(()=>({}));
        guard(generation,selection);
        if(!response.ok){
          const details=[];
          if(Array.isArray(data.errors))data.errors.forEach(value=>details.push(String(value)));
          if(Array.isArray(data.row_errors))data.row_errors.forEach(row=>{
            (Array.isArray(row.errors)?row.errors:['Invalid row']).forEach(value=>details.push(`Row ${row.row}: ${value}`));
          });
          const error=new Error(typeof data.error==='string'?data.error:`Pilot request failed (${response.status}).`);
          error.details=details;throw error;
        }
        return data;
      }catch(error){
        if(error instanceof Obsolete)throw error;
        // An old aborted response must never clear or display data in a new account.
        if((generation!==state.generation||(selection!==undefined&&selection!==state.selection))&&!error.sessionLost)throw new Obsolete();
        if(error.name==='AbortError')throw new Error('Request timed out or was cancelled. Refresh before retrying; a submitted import may already have been saved.');
        throw error;
      }finally{clearTimeout(timer);pending.delete(controller);}
    }
    async function action(work,{focusFailure=false,fieldErrors=false}={}){
      if(state.busy)return;
      const currentOperation=++operation;
      state.busy=true;controls();errors();
      try{await work();}
      catch(error){if(!(error instanceof Obsolete)){errors([error.message,...(error.details||[])],{focus:focusFailure,fieldErrors});text('portal-status',error.saved
        ?'Test reading saved, but loading failed. Sign in if needed and reload stored sites; do not resubmit the saved reading.'
        :'Request not completed. Review the error before retrying.');}}
      finally{if(currentOperation===operation){state.busy=false;controls();}}
    }
    function acceptPrincipal(data){
      const principal=data?.principal;
      if(!principal||typeof principal.tenant_id!=='string'||typeof principal.user_id!=='string')throw new Error('Invalid pilot session response.');
      state.principal=principal;
      text('principal-label',`Tenant: ${principal.tenant_id} · Account: ${principal.email||principal.user_id}`);
      $('login-panel').hidden=true;$('tenant-panel').hidden=false;
    }
    function renderReading(data){
      state.reading=data;
      text('runway-site',data.site_id);
      text('measured-at',`${stamp(data.measured_at)} · ${data.measured_at||'timestamp unavailable'}`);
      const runway=data.runway||{},value=runway.hours_to_reserve,absolute=reserveTime(data.measured_at,value);
      const hoursText=Number.isFinite(value)&&value>=0?`${number(value)} hours`:'Unavailable';
      text('runway-hours',hoursText);
      const headline=typeof data.headline==='string'?data.headline:'';
      text('runway-headline',headline);
      $('runway-headline').hidden=!headline;
      const options=data.options&&typeof data.options==='object'?data.options:null;
      const optionItems=options&&Array.isArray(options.items)?options.items:[];
      const optionsList=$('runway-options-list');optionsList.replaceChildren();
      optionItems.forEach(item=>{
        if(!item||typeof item!=='object')return;
        const li=document.createElement('li');
        const needed=Array.isArray(item.data_still_needed)?item.data_still_needed.filter(value=>typeof value==='string'&&value):[];
        li.textContent=String(item.summary||item.label||item.id||'Option')+(needed.length?` Data still needed: ${needed.join('; ')}`:'');
        optionsList.append(li);
      });
      const parameters=options&&options.parameters&&typeof options.parameters==='object'?options.parameters:{};
      const parameterParts=[];
      if(Number.isFinite(parameters.delivery_advance_hours))parameterParts.push(`delivery advance ${number(parameters.delivery_advance_hours)} h`);
      if(Number.isFinite(parameters.safety_buffer_hours))parameterParts.push(`safety buffer ${number(parameters.safety_buffer_hours)} h`);
      if(Number.isFinite(parameters.topup_litres))parameterParts.push(`top-up ${number(parameters.topup_litres)} L`);
      if(Number.isFinite(parameters.target_runway_hours))parameterParts.push(`target ${number(parameters.target_runway_hours)} h`);
      if(Number.isFinite(parameters.burn_reduction_pct))parameterParts.push(`burn reduction ${number(parameters.burn_reduction_pct)}%`);
      const optionNote=options&&typeof options.cost_feasibility_note==='string'?options.cost_feasibility_note:'';
      text('runway-options-parameters',optionItems.length?[parameterParts.length?`Parameters: ${parameterParts.join(' · ')}`:'',optionNote].filter(Boolean).join(' · '):'');
      $('runway-options').hidden=!optionItems.length;
      const reserveText=absolute?`Modelled reserve threshold: ${stamp(absolute)} (${absolute}), from measured_at — not the current clock.`:'Reserve time unavailable: missing or invalid reading timestamp/result.';
      text('reserve-at',reserveText);
      const measuredForSr=typeof data.measured_at==='string'&&data.measured_at.trim()?data.measured_at:'unavailable';
      text('runway-sr-summary',`${hoursText} from the measured reading (measured_at ${measuredForSr}, displayed as ${stamp(data.measured_at)}). ${reserveText} This is not remaining now; no elapsed-time decrement is applied.`);
      $('below-reserve').hidden=runway.already_below_reserve!==true;
      const assumptions=runway.assumptions||{};
      const dl=$('runway-assumptions');dl.replaceChildren();
      [['Stock at measurement',`${number(assumptions.fuel_level_l)} L`],['Constant burn assumption',`${number(assumptions.burn_lph)} L/h`],['Minimum reserve',`${number(assumptions.reserve_l)} L`],['Calculation basis','Supplied reading and constant burn; no real-time telemetry or independent input verification']].forEach(([label,value])=>{
        const dt=document.createElement('dt'),dd=document.createElement('dd');dt.textContent=label;dd.textContent=value;dl.append(dt,dd);
      });
      const extension=runway.hours_to_reserve_with_confirmed_delivery;
      text('delivery-extension',Number.isFinite(extension)&&extension>=0
        ?`With supplied confirmed delivery: ${number(extension)} hours from measurement; reserve threshold ${stamp(reserveTime(data.measured_at,extension))}. Confirmation is an input flag, not independently verified. Capacity limits apply.`
        :'No confirmed-delivery extension returned. Unconfirmed deliveries are not counted; a delivery at or after reserve breach does not remove the initial breach.');
      text('reading-source',`Input source: ${data.source||'Unavailable'} · Reading ID: ${data.reading_id||'Unavailable'}`);
      text('imported-at',`Imported at: ${stamp(data.imported_at)} · Import time does not renew the measurement.`);
      $('runway-panel').hidden=false;
      updateStale();controls();
    }
    function updateStale(){
      clearTimeout(staleTimer);
      if(!state.reading)return;
      const measured=instant(state.reading.measured_at),age=measured===null?null:now()-measured;
      const stale=state.reading.stale===true||age===null||age>24*3600000||age<0;
      $('stale-badge').hidden=!stale;
      text('stale-badge',age===null?'Measurement timestamp unavailable — do not treat this as a current runway.':age<0?'Measurement is future-dated — verify the timestamp; not a current runway.':'Stale measurement (>24 h) or server-marked stale — not a current runway. Verify or add a new reading.');
      // Refresh freshness only; never decrement the reading-based runway.
      staleTimer=setTimeout(updateStale,60000);
      if(staleTimer&&typeof staleTimer.unref==='function')staleTimer.unref();
    }
    async function selectSite(site){
      state.selection++;state.site=site;clearReading();errors();controls();
      const generation=state.generation,selection=state.selection;
      if(!site)return {loaded:false};
      text('portal-status','Loading stored reading…');
      try{
        const data=await request(`sites/${encodeURIComponent(site)}/runway`,{generation,selection});
        guard(generation,selection);
        if(data.tenant_id!==state.principal?.tenant_id||data.site_id!==site)throw new Error('Reading scope mismatch. No reading displayed.');
        renderReading(data);text('portal-status','Stored reading loaded. Calculation is as of measurement, not remaining time now.');focusRunway();
        return {loaded:true};
      }catch(error){
        if(error instanceof Obsolete)return;
        clearReading();errors([error.message],{focus:true});text('portal-status','Reading unavailable. No substitute or demo data shown.');
        return {loaded:false,sessionLost:error.sessionLost===true};
      }
    }
    async function loadSites(preferred=''){
      state.selection++;state.site='';clearReading();state.sites=[];$('site-select').replaceChildren();controls();
      const generation=state.generation;
      const data=await request('sites',{generation});
      guard(generation);
      if(!Array.isArray(data.items))throw new Error('Invalid sites response.');
      state.sites=data.items.filter(item=>typeof item.site_id==='string');
      const select=$('site-select'),placeholder=document.createElement('option');
      placeholder.value='';placeholder.textContent='Choose a site';select.append(placeholder);
      state.sites.forEach(site=>{const option=document.createElement('option');option.value=site.site_id;option.textContent=site.site_id;select.append(option);});
      $('sites-empty').hidden=!!state.sites.length;
      text('portal-status',state.sites.length?'Choose a stored site to review its reading.':'No readings imported. No runway available.');
      controls();
      if(preferred&&state.sites.some(site=>site.site_id===preferred)){select.value=preferred;return await selectSite(preferred);}
      return {loaded:false};
    }
    async function start(){
      await action(async()=>{
        clearTenant();text('portal-status','Checking pilot session…');
        const data=await request('session',{signedOutOK:true});
        if(!data){text('portal-status','Sign in with your pilot account to review stored readings.');return;}
        acceptPrincipal(data);await loadSites();
        if(state.principal)focusMain();
      });
    }
    async function login(email,password){
      await action(async()=>{
        clearTenant();text('portal-status','Signing in…');
        try{const data=await request('login',{body:{email,password}});acceptPrincipal(data);await loadSites();focusMain();}
        finally{$('login-password').value='';}
      },{focusFailure:true});
    }
    async function logout(){
      // Invalidate immediately, including any pending site, file or export response.
      const currentOperation=++operation;
      clearTenant();state.busy=true;controls();text('portal-status','Signing out…');
      let failed=false;
      try{await request('logout',{body:{}});text('portal-status','Signed out. Tenant data cleared.');}
      catch(error){failed=true;errors([error.message]);$('retry-logout').hidden=false;text('portal-status','Local data cleared. Server sign-out could not be confirmed; retry sign-out or close this browser session.');}
      finally{if(currentOperation===operation){state.busy=false;controls();focusOn(failed?$('portal-errors'):($('main-title')||$('main')));}}
    }
    async function saveManual(body){
      if(!state.principal)return;
      await action(async()=>{
        state.selection++;clearReading();
        await request('readings',{body});
        const generation=state.generation;
        $('manual-form').reset();
        let result;
        try{result=await loadSites(body.site_id);}
        catch(error){
          if(error instanceof Obsolete)throw error;
          error.saved=true;throw error;
        }
        if(generation!==state.generation&&!result?.sessionLost)return;
        text('portal-status',result?.loaded
          ?'Test reading saved. Review the measured-time calculation.'
          :'Test reading saved, but loading failed. Sign in if needed and reload stored sites before reviewing the calculation; do not resubmit the saved reading.');
      },{focusFailure:true,fieldErrors:true});
    }
    async function importFile(file){
      if(!state.principal)return;
      await action(async()=>{
        state.selection++;clearReading();
        if(!file||!Number.isFinite(file.size)||file.size<=0||file.size>1000000)throw new Error('Choose a non-empty UTF-8 CSV of at most 1,000,000 bytes.');
        const generation=state.generation;
        let csv;
        try{csv=new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer());}
        catch{guard(generation);throw new Error('CSV must be valid UTF-8 text. No rows submitted.');}
        guard(generation);
        const result=await request('readings/import',{body:csv,csv:true,generation});
        $('csv-form').reset();await loadSites();
        text('portal-status',`Imported ${number(result.imported)} test reading(s). Select a site to review. No operational action taken.`);
      },{focusFailure:true});
    }
    async function exportSite(){
      if(!state.principal||!state.reading||!state.site)return;
      await action(async()=>{
        const generation=state.generation,selection=state.selection,site=state.site;
        const blob=await request(`sites/${encodeURIComponent(site)}/export.csv`,{blob:true,generation,selection});
        guard(generation,selection);download(blob);
        text('portal-status','Site readings CSV downloaded. Export is scoped to the signed-in tenant.');
      },{focusFailure:true});
    }
    $('login-form').addEventListener('submit',event=>{event.preventDefault();const email=$('login-email').value.trim(),password=$('login-password').value;$('login-password').value='';void login(email,password);});
    $('logout').addEventListener('click',()=>void logout());
    $('retry-logout').addEventListener('click',()=>void logout());
    $('refresh-sites').addEventListener('click',()=>void action(()=>loadSites(),{focusFailure:true}));
    $('site-select').addEventListener('change',()=>void selectSite($('site-select').value));
    $('manual-form').addEventListener('submit',event=>{
      event.preventDefault();const body={};FIELDS.forEach(field=>{body[field]=$(`field-${field}`).value.trim();});
      body.delivery_confirmed=$('field-delivery_confirmed').checked?'yes':'no';void saveManual(body);
    });
    $('csv-form').addEventListener('submit',event=>{event.preventDefault();void importFile($('csv-file').files?.[0]);});
    $('export-site').addEventListener('click',()=>void exportSite());
    return {start,login,logout,selectSite,saveManual,importFile,exportSite};
  }
  const api={createPortal,reserveTime,instant};
  if(typeof module!=='undefined'&&module.exports)module.exports=api;
  else{
    const download=blob=>{
      const url=URL.createObjectURL(blob);
      let a;
      try{
        a=document.createElement('a');a.href=url;a.download='atlasiq-site-readings.csv';
        document.body.append(a);a.click();
      }finally{
        try{if(a)a.remove();}
        finally{setTimeout(()=>URL.revokeObjectURL(url),1000);}
      }
    };
    const portal=createPortal({document:root.document,fetch:root.fetch.bind(root),download});
    void portal.start();
  }
})(typeof window==='undefined'?globalThis:window);
