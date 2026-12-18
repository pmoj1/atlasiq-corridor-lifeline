'use strict';
/* Shared across the React workspace and operational tools. No API requests. */
(() => {
  const isPilot = () => {
    try {
      if (window.AtlasIQPilotMode === true || document.documentElement.classList.contains('pilot-mode')) return true;
      const search = new URLSearchParams(location.search);
      const hash = new URLSearchParams(location.hash.split('?')[1] || '');
      if (search.get('pilot') === '0' || hash.get('pilot') === '0') return false;
      const meta = document.querySelector('meta[name="atlasiq-pilot-mode"]');
      return search.get('pilot') === '1' || hash.get('pilot') === '1' ||
        !!(meta && /^(on|1|true)$/i.test((meta.content || '').trim())) ||
        sessionStorage.getItem('atlasiq.pilotMode') === '1';
    } catch { return false; }
  };
  const pilot = [
    ['continuity','Runway','/?pilot=1#continuity?scope=mine'],
    ['readings','Readings','/?pilot=1#readings?scope=mine'],
    ['audit','Audit','/?pilot=1#audit?scope=mine']
  ];
  const primary = [
    ['overview','Overview','/office/#overview'], ['map','Map','/#command?scope=global'],
    ['investigations','Investigations','/office/#investigations'],
    ['operations','Operations','/#operations?scope=mine'], ['office','Office','/office/#office']
  ];
  const secondary = [
    ['evidence-replays','Historical replays','/evidence-replays'],
    ['sissingue-replay','Sissingué replay','/sissingue-replay'],
    ['reroute-demo','Rerouting demo','/reroute-demo'],
    ['intelligence','Sources','/#intelligence?scope=global'],
    ['continuity','Continuity','/#continuity?scope=mine'],
    ['resolve','Contingencies','/#resolve?scope=mine'],
    ['executive','Reports','/#executive?scope=mine'],
    ['workflows','Workflows','/#workflows?scope=global'],
    ['agents','Agent settings','/#agents?scope=global'],
    ['assessment','Assessment tools','/#investigations?scope=mine']
  ];
  const routeKey = () => {
    if (isPilot()) { const key = location.hash.slice(1).split('?')[0]; return ['continuity','readings','audit'].includes(key) ? key : 'continuity'; }
    if (location.pathname === '/evidence-replays') return 'evidence-replays';
    if (location.pathname === '/sissingue-replay') return 'sissingue-replay';
    if (location.pathname === '/reroute-demo') return 'reroute-demo';
    const key = location.hash.slice(1).split('?')[0];
    if (location.pathname.startsWith('/office')) return ['overview','investigations','office'].includes(key) ? key : 'overview';
    return ({command:'map',investigations:'assessment'})[key] || key || 'map';
  };
  class AtlasNavigation extends HTMLElement {
    static get observedAttributes() { return ['active','case-id']; }
    constructor() { super(); this.attachShadow({mode:'open'}); }
    connectedCallback() {
      if (this.shadowRoot.childNodes.length) return;
      const rows = entries => entries.map(([key,title,href]) => `<a class="atlas-nav-link" data-key="${key}" href="${href}">${title}</a>`).join('');
      if (isPilot()) {
        this.shadowRoot.innerHTML = `<link rel="stylesheet" href="/assets/atlas-glass.css"><header class="atlas-nav-frame pilot-nav-frame"><a class="atlas-nav-brand" href="/?pilot=1#continuity?scope=mine" aria-label="AtlasIQ pilot runway"><img src="/assets/mining-brand.svg" alt="AtlasIQ" width="120" height="32"></a><nav class="atlas-primary" aria-label="Pilot navigation">${rows(pilot)}</nav><span class="atlas-pilot-tag">Pilot view · prototype · unverified readings</span><a class="atlas-nav-link atlas-exit-pilot" href="/?pilot=0#continuity?scope=mine">Exit pilot view</a></header>`;
      } else {
        this.shadowRoot.innerHTML = `<link rel="stylesheet" href="/assets/atlas-glass.css"><header class="atlas-nav-frame"><a class="atlas-nav-brand" href="/office/#overview" aria-label="AtlasIQ overview"><img src="/assets/mining-brand.svg" alt="AtlasIQ" width="120" height="32"></a><nav class="atlas-primary" aria-label="Main navigation">${rows(primary)}</nav><details class="atlas-more"><summary>More<span aria-hidden="true">⌄</span></summary><nav aria-label="More tools">${rows(secondary)}<a class="atlas-nav-link" href="/">Workspace sign-in</a></nav></details><span class="atlas-current-location" aria-live="polite"></span></header>`;
      }
      this.shadowRoot.addEventListener('click', event => this.activate(event));
      this.addEventListener('keydown', event => { if (event.key === 'Escape') this.closeMenu(true); });
      this.outside = event => { if (!event.composedPath().includes(this)) this.closeMenu(false); };
      this.routeChanged = () => { this.setAttribute('active', routeKey()); this.closeMenu(false); };
      document.addEventListener('click', this.outside);
      window.addEventListener('popstate', this.routeChanged);
      window.addEventListener('hashchange', this.routeChanged);
      window.addEventListener('atlasiq:route', this.routeChanged);
      this.sync();
      if (typeof ResizeObserver !== 'undefined') {
        this.sizeObserver = new ResizeObserver(() => {
          const height = Math.ceil(this.shadowRoot.querySelector('header').getBoundingClientRect().height);
          document.documentElement.style.setProperty('--atlas-header-height', height + 'px');
        });
        this.sizeObserver.observe(this.shadowRoot.querySelector('header'));
      }
    }
    disconnectedCallback() {
      this.sizeObserver?.disconnect();
      document.removeEventListener('click', this.outside);
      window.removeEventListener('popstate', this.routeChanged);
      window.removeEventListener('hashchange', this.routeChanged);
      window.removeEventListener('atlasiq:route', this.routeChanged);
    }
    attributeChangedCallback() { this.sync(); }
    closeMenu(focus) {
      const menu = this.shadowRoot.querySelector('details');
      if (menu?.open) { menu.open = false; if (focus) menu.querySelector('summary').focus(); }
    }
    sync() {
      if (!this.shadowRoot.querySelector('header')) return;
      const pilotView = isPilot();
      const key = this.getAttribute('active') || routeKey();
      let savedCase = this.getAttribute('case-id');
      if (!savedCase) try { savedCase = sessionStorage.getItem('atlasiq.ui.selected-case'); } catch {}
      const validCase = typeof savedCase === 'string' && /^[a-zA-Z0-9_-]{1,128}$/.test(savedCase);
      const entries = pilotView ? pilot : [...primary,...secondary];
      for (const link of this.shadowRoot.querySelectorAll('[data-key]')) {
        const current = link.dataset.key === key;
        if (current) link.setAttribute('aria-current','page'); else link.removeAttribute('aria-current');
        link.toggleAttribute('data-parent-current', !pilotView && ['continuity','resolve'].includes(key) && link.dataset.key === 'operations');
        const entry = entries.find(row => row[0] === link.dataset.key);
        if (!pilotView && entry && entry[2].startsWith('/office/')) link.href = entry[2] + (validCase ? '?case=' + encodeURIComponent(savedCase) : '');
      }
      const extra = entries.find(row => row[0] === key);
      const locationLabel = this.shadowRoot.querySelector('.atlas-current-location');
      if (locationLabel) locationLabel.textContent = extra ? extra[1] : '';
      const more = this.shadowRoot.querySelector('.atlas-more');
      if (more) more.toggleAttribute('data-current', Boolean(extra && !pilotView));
    }
    activate(event) {
      const link = event.target.closest('a');
      if (!link || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      const target = new URL(link.href, location.href);
      this.closeMenu(false);
      if (isPilot() && target.origin === location.origin && target.pathname === '/' && target.hash && link.dataset.key && window.AtlasIQ?.pilotSection) {
        const view = target.hash.slice(1).split('?')[0];
        if (['continuity','readings','audit'].includes(view)) {
          event.preventDefault();
          history.replaceState(null, '', '/?pilot=1#' + view + '?scope=mine');
          window.AtlasIQ.pilotSection(view);
          this.setAttribute('active', view);
          document.getElementById('main')?.focus({preventScroll:true});
          return;
        }
      }
      // Preserve native page/Back behavior between entrypoints. Within the
      // operational runtime, retain its existing event handlers and state.
      if (target.origin === location.origin && target.pathname === '/' && target.hash && link.dataset.key && location.pathname === '/' && window.AtlasIQ) {
        const [view,query] = target.hash.slice(1).split('?');
        const hook = view === 'workflows' ? document.getElementById('wf-nav') :
          document.querySelector('#legacy-navigation-hooks [data-view="' + (view || 'command') + '"]');
        if (hook) {
          event.preventDefault();
          const scope = new URLSearchParams(query).get('scope') || 'global';
          if (scope === 'global') window.AtlasIQ.navigate('command', false);
          window.AtlasIQ.setScope(scope);
          hook.click();
          this.setAttribute('active', routeKey());
          document.getElementById('main')?.focus({preventScroll:true});
        }
      }
    }
  }
  if (!customElements.get('atlas-navigation')) customElements.define('atlas-navigation', AtlasNavigation);
})();
