// Operational English labels only; no fabricated chatter catalogs.
export function t(key:string,vars?:Record<string,unknown>){return key.split('.').pop()?.replace(/([A-Z])/g,' $1')||key;}
export function useT(){return t;}
