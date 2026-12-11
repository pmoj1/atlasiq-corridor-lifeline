// ===== ASSET MANIFEST =====
// Maps logical asset names to actual file paths
// Sizes are display sizes (px) at 800x600 room resolution
// Source images are ~6x larger (4800x3584 room)

export interface SpriteAsset {
  path: string
  width: number     // display width in px
  height: number    // display height in px
  category: 'character' | 'furniture' | 'appliance' | 'decoration' | 'effect' | 'culture' | 'room'
}

// All available sprite assets — sizes derived from actual image dimensions / scale
export const ASSETS: Record<string, SpriteAsset> = {
  // === CHARACTERS (307x862 source → ~51x144 display... too tall, scale to fit ~65px height) ===
  'char-debugger':       { path: '/office/sprites/debugger.png', width: 24, height: 65, category: 'character' },
  'char-reviewer':       { path: '/office/sprites/reviewer.png', width: 24, height: 65, category: 'character' },
  'char-frontend':       { path: '/office/sprites/frontend.png', width: 24, height: 65, category: 'character' },
  'char-fullstack':      { path: '/office/sprites/fullstack.png', width: 24, height: 65, category: 'character' },
  'char-tester':         { path: '/office/sprites/tester.png', width: 24, height: 65, category: 'character' },
  'char-security':       { path: '/office/sprites/security.png', width: 24, height: 65, category: 'character' },
  'char-devops':         { path: '/office/sprites/devops.png', width: 24, height: 65, category: 'character' },
  'char-manager':        { path: '/office/sprites/manager.png', width: 24, height: 65, category: 'character' },

  // === FURNITURE ===
  // Standing desks: ~580x720 source → ~97x120 at 6x... scale to ~70px wide
  'desk-standing-left-front':  { path: '/office/sprites/furniture/standing-desk-left-front.png', width: 84, height: 106, category: 'furniture' },
  'desk-standing-left-rear':   { path: '/office/sprites/furniture/standing-desk-left-rear.png', width: 84, height: 102, category: 'furniture' },
  'desk-standing-right-front': { path: '/office/sprites/furniture/standing-desk-right-front.png', width: 84, height: 106, category: 'furniture' },
  'desk-standing-right-rear':  { path: '/office/sprites/furniture/standing-desk-right-rear.png', width: 84, height: 102, category: 'furniture' },
  // Filing cabinet: 312x422 → ~52x70, scaled 1.2x
  'filing-closed':             { path: '/office/sprites/furniture/filling-closed.png', width: 42, height: 56, category: 'furniture' },
  'filing-open':               { path: '/office/sprites/furniture/filling-open.png', width: 46, height: 60, category: 'furniture' },

  // === THE OTHER ROOMS' FURNITURE (src/rooms.ts) ===
  // Cut from ChatGPT sheets drawn in the office's style, saved at twice these
  // sizes. Why these heights: on the 754 px stage a character is 78 px and a
  // standing desk 106 px, so a rack stands well over a person and a chair
  // reaches about their waist; the meeting table seats four a side.
  'meeting-table':             { path: '/office/sprites/office/rooms/meeting-table.webp', width: 234, height: 160, category: 'furniture' },
  'meeting-chair-front-right': { path: '/office/sprites/office/rooms/meeting-chair-front-right.webp', width: 34, height: 52, category: 'furniture' },
  'meeting-chair-rear-left':   { path: '/office/sprites/office/rooms/meeting-chair-rear-left.webp', width: 36, height: 47, category: 'furniture' },
  'whiteboard-mobile':         { path: '/office/sprites/office/rooms/whiteboard-mobile.webp', width: 62, height: 90, category: 'furniture' },
  'server-rack-1':             { path: '/office/sprites/office/rooms/server-rack-1.webp', width: 66, height: 125, category: 'furniture' },
  'server-rack-2':             { path: '/office/sprites/office/rooms/server-rack-2.webp', width: 67, height: 125, category: 'furniture' },
  'server-rack-3':             { path: '/office/sprites/office/rooms/server-rack-3.webp', width: 68, height: 125, category: 'furniture' },
  'network-cabinet':           { path: '/office/sprites/office/rooms/network-cabinet.webp', width: 68, height: 100, category: 'furniture' },
  'crash-cart':                { path: '/office/sprites/office/rooms/crash-cart.webp', width: 55, height: 80, category: 'furniture' },
  'kitchen-counter':           { path: '/office/sprites/office/rooms/kitchen-counter.webp', width: 132, height: 81, category: 'furniture' },
  'fridge':                    { path: '/office/sprites/office/rooms/fridge.webp', width: 44, height: 82, category: 'appliance' },
  'vending-machine':           { path: '/office/sprites/office/rooms/vending-machine.webp', width: 56, height: 84, category: 'appliance' },
  'water-cooler':              { path: '/office/sprites/office/rooms/water-cooler.webp', width: 24, height: 62, category: 'appliance' },
  'cafe-table':                { path: '/office/sprites/office/rooms/cafe-table.webp', width: 64, height: 58, category: 'furniture' },
  'cafe-chair-front-left':     { path: '/office/sprites/office/rooms/cafe-chair-front-left.webp', width: 36, height: 53, category: 'furniture' },
  'cafe-chair-front-right':    { path: '/office/sprites/office/rooms/cafe-chair-front-right.webp', width: 36, height: 53, category: 'furniture' },
  'cafe-chair-rear-left':      { path: '/office/sprites/office/rooms/cafe-chair-rear-left.webp', width: 34, height: 47, category: 'furniture' },
  'cafe-chair-rear-right':     { path: '/office/sprites/office/rooms/cafe-chair-rear-right.webp', width: 34, height: 47, category: 'furniture' },

  // === APPLIANCES ===
  // Coffee machine: 296x378 → ~49x63
  'coffee-off':    { path: '/office/sprites/appliances/coffee-off.png', width: 40, height: 51, category: 'appliance' },
  'coffee-on':     { path: '/office/sprites/appliances/coffee-on.png', width: 40, height: 51, category: 'appliance' },

  // === DECORATION ===
  // Monstera: 394x563 → ~66x94
  'plant-monstera':  { path: '/office/sprites/decoration/monstera-plant.png', width: 50, height: 71, category: 'decoration' },
  // Snake plant: 347x543 → ~58x91
  'plant-snake':     { path: '/office/sprites/decoration/snake-plant.png', width: 40, height: 63, category: 'decoration' },
  // Money tree: 351x531 → ~59x89
  'plant-money':     { path: '/office/sprites/decoration/money-tree.png', width: 42, height: 63, category: 'decoration' },
  // Whiteboard: 750x996 → ~125x166
  'whiteboard':      { path: '/office/sprites/decoration/white-board.png', width: 65, height: 86, category: 'decoration' },
  // AC unit: 492x380 → ~82x63
  'ac-unit':         { path: '/office/sprites/decoration/ac-wall-unit.png', width: 50, height: 39, category: 'decoration' },
  // Printer: 450x563 → ~75x94
  'printer':         { path: '/office/sprites/decoration/printer.png', width: 55, height: 69, category: 'decoration' },
  'printer-working': { path: '/office/sprites/decoration/printer-working.png', width: 55, height: 69, category: 'decoration' },
  'printer-broken':  { path: '/office/sprites/decoration/printer-broken.png', width: 55, height: 69, category: 'decoration' },

  // === CULTURE ===
  // Bell: 167x331 → ~28x55
  'bell':              { path: '/office/sprites/culture/bell.png', width: 18, height: 36, category: 'culture' },
  // Days last incident: 1241x1024 → ~207x171
  'days-last-incident': { path: '/office/sprites/culture/days-last-incident.png', width: 80, height: 66, category: 'culture' },
  // Deploying screen: 852x991 → ~142x165
  'deploying-screen':  { path: '/office/sprites/culture/deploying-screen.png', width: 60, height: 70, category: 'culture' },
  // Todo board: 606x686 → ~101x114
  'todo-board':        { path: '/office/sprites/culture/todo-board.png', width: 55, height: 62, category: 'culture' },

  // === EFFECTS (small overlays — keep compact) ===
  'fx-build-failed':   { path: '/office/sprites/effects/build-failed.png', width: 24, height: 24, category: 'effect' },
  'fx-fire':           { path: '/office/sprites/effects/fire.png', width: 24, height: 24, category: 'effect' },
  'fx-pr-merge':       { path: '/office/sprites/effects/github-pr-merge.png', width: 24, height: 24, category: 'effect' },
  'fx-need-coffee':    { path: '/office/sprites/effects/need-coffee.png', width: 24, height: 24, category: 'effect' },
  'fx-rocket':         { path: '/office/sprites/effects/rocket.png', width: 24, height: 24, category: 'effect' },
  'fx-sleeping':       { path: '/office/sprites/effects/sleeping.png', width: 24, height: 24, category: 'effect' },
  'fx-star':           { path: '/office/sprites/effects/star.png', width: 24, height: 24, category: 'effect' },
  'fx-thumb-up':       { path: '/office/sprites/effects/thumb-up.png', width: 24, height: 24, category: 'effect' },
  'fx-typing':         { path: '/office/sprites/effects/typing.png', width: 24, height: 24, category: 'effect' },

  // === ROOMS ===
  'room-office-day':   { path: '/office/rooms/office-day.png', width: 800, height: 600, category: 'room' },
  'room-office-night': { path: '/office/rooms/office-night.png', width: 800, height: 600, category: 'room' },
}

// Helper: get asset by key, returns path or fallback
export function getAssetPath(key: string): string | null {
  return ASSETS[key]?.path ?? null
}

// Helper: get all assets by category
export function getAssetsByCategory(category: SpriteAsset['category']): Record<string, SpriteAsset> {
  return Object.fromEntries(
    Object.entries(ASSETS).filter(([, a]) => a.category === category)
  )
}

// Helper: check if an asset exists in the manifest
export function hasAsset(key: string): boolean {
  return key in ASSETS
}
