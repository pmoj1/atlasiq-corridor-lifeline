/**
 * Compose the passive main-office layer at the existing 1000-CSS-pixel world
 * scale. Requires Node24 (native TypeScript stripping) and macOS Swift.
 *
 * node scripts/compose_office_scene.mjs          writes office-scene.jpg
 * node scripts/compose_office_scene.mjs --check  recomposes to temp and verifies
 * node scripts/compose_office_scene.mjs --recipe prints the source recipe
 *
 * Uses only pinned upstream MIT room/furniture artwork. No actors, branding,
 * live monitor state, DeskScreens SVGs, hotspots or decorative activity is baked.
 * Native JPEG encoder versions can differ across macOS releases; --check tests
 * exact reproducibility with the current platform encoder.
 */
import {createHash} from 'node:crypto';
import {readFile,writeFile,mkdtemp,copyFile,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {dirname,join,resolve,relative,sep} from 'node:path';
import {fileURLToPath} from 'node:url';
import {spawnSync} from 'node:child_process';
import {ROOMS} from '../integrations/claude-office/vendor/src/rooms.ts';
import {ASSETS} from '../integrations/claude-office/vendor/src/assets.ts';

const root=resolve(dirname(fileURLToPath(import.meta.url)),'..');
const publicRoot=join(root,'integrations/claude-office/public');
const target=join(publicRoot,'rooms/office-scene.jpg');
const args=process.argv.slice(2);
if(args.some(a=>!['--check','--recipe'].includes(a))||args.length>1)throw new Error('Use no arguments, --check or --recipe');
const assetPath=(url)=>{
 if(!url.startsWith('/office/'))throw new Error('Scene assets must belong to the pinned Office artwork');
 const path=resolve(publicRoot,url.slice('/office/'.length));
 if(!path.startsWith(publicRoot+sep))throw new Error('Scene asset path escapes public artwork');
 return path;
};
const room=ROOMS['main-office'];
const passive=room.furniture.filter(item=>item.type!=='hotspot').map((item,index)=>{
 const sprite=item.type==='coffee-machine'?'coffee-off':item.type==='filing-cabinet'?'filing-closed':item.type==='printer'?'printer-working':item.sprite;
 const asset=ASSETS[sprite];
 if(!asset||!(asset.height>0))throw new Error('Missing bounded furniture asset: '+sprite);
 return {id:item.id,type:item.type,sprite,path:assetPath(asset.path),x:item.x,y:item.y,height:asset.height,zIndex:item.zIndex??Math.round(item.y),sourceOrder:index};
}).sort((a,b)=>a.zIndex-b.zIndex||a.sourceOrder-b.sourceOrder);
if(passive.length!==18||passive.filter(item=>item.type==='desk-standing').length!==10)throw new Error('Expected exactly10desks and18passive furniture pieces; review the recipe before changing the scene');
for(const item of passive)if(!Number.isFinite(item.x)||!Number.isFinite(item.y)||item.x<0||item.x>100||item.y<0||item.y>100)throw new Error('Invalid furniture coordinate');
const recipe={width:1508,height:1126,worldWidth:1000,background:assetPath(room.background.day),items:passive};
const sha=(bytes)=>createHash('sha256').update(bytes).digest('hex');
const sourceFiles=[recipe.background,...new Set(passive.map(item=>item.path))];
const sources=Object.fromEntries(await Promise.all(sourceFiles.map(async path=>[relative(root,path),sha(await readFile(path))])));
if(args[0]==='--recipe'){
 console.log(JSON.stringify({...recipe,background:relative(root,recipe.background),items:passive.map(item=>({...item,path:relative(root,item.path)})),sources},null,2));
}else{
 if(process.platform!=='darwin')throw new Error('The reference compositor requires macOS CoreGraphics/Swift');
 const scratch=await mkdtemp(join(tmpdir(),'atlasiq-office-scene-'));
 try{
  const recipePath=join(scratch,'recipe.json'),output=join(scratch,'office-scene.jpg');
  await writeFile(recipePath,JSON.stringify(recipe));
  const result=spawnSync('/usr/bin/swift',[join(root,'scripts/compose_office_scene.swift'),recipePath,output],{encoding:'utf8',maxBuffer:1024*1024});
  if(result.error)throw result.error;
  if(result.status!==0)throw new Error(result.stderr||'Swift compositor failed');
  const bytes=await readFile(output),checksum=sha(bytes);
  if(args[0]==='--check'){
   const existing=await readFile(target);
   if(sha(existing)!==checksum)throw new Error('Scene differs from the deterministic compositor output');
  }else await copyFile(output,target);
  console.log(JSON.stringify({mode:args[0]==='--check'?'verified':'composed',output:relative(root,target),width:recipe.width,height:recipe.height,worldWidth:recipe.worldWidth,desks:10,passiveItems:passive.length,bytes:bytes.length,sha256:checksum,sources},null,2));
 }finally{await rm(scratch,{recursive:true,force:true});}
}
