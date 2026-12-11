// AtlasIQ default-only adapter. Fan skin, quoted lines and simulated chatter omitted.
export function useTheme(){return 'default' as const;}
export function getSpritePath(_id:string,_role:string,base:string,direction:string){return `/office/sprites/characters/${base}-${direction}.png`;}
export function themedSpawn(){return '';}
export function themedWork(){return '';}
export function themedDone(){return '';}
export function themedCoffee(){return '';}
export function themedWater(){return '';}
export function getOfficePropForRole(_role:string){return null;}
