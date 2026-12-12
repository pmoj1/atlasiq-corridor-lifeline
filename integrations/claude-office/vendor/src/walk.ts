// Original default-skin walking frames, prepackaged rather than probed.
export function useWalkFrames(){return 0;}
export function walkFrame(src:string,stepping:boolean,now:number){
 if(!stepping||/rear-right/.test(src))return src;
 return src.replace(/\.png$/,`-walk${Math.floor(now/140)%4+1}.webp`);
}
