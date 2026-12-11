const fs=require('fs'),vm=require('vm');
const code=fs.readFileSync('corridor_lifeline/dashboard_assets/live-agents.js','utf8');
const line=code.split('\n').find(l=>l.trim().startsWith('function modelRoleState('));
const fn=vm.runInNewContext('('+line.trim()+')');
const states=[{status:'worker_error',enabled:true,worker_alive:false,used_today:null},{status:'storage_error',enabled:true,worker_alive:true,used_today:null},{status:'disabled',enabled:false,checking:true,runs:[]}];
const result=states.map(state=>({state,projected:fn(state,[],'Sentinel')}));
console.log(JSON.stringify(result,null,2));
