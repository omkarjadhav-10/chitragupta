// The shell: top navigation, command palette, theme, page rail and content, routing, the command
// palette (Ctrl+K), keyboard shortcuts (?) and live updates.
import { render } from '/vendor/preact.module.js';
import { useEffect, useLayoutEffect, useState, useRef, useMemo } from '/vendor/hooks.module.js';
import { html } from './lib/html.js';
import { route, useStore, useApi, go, href, startLive, connection, api, EXPORT, toast } from './lib/core.js';
import { Icon, Toasts, Dialog, themeMode } from './lib/ui.js';
import { NAV, NAV_END, paletteOpen, keysOpen, morePagesOpen, pageKeys, railStep, loadStyle, setTheme, Desk } from './lib/shell.js';
import { TodayPage, copyToday } from './pages/today.js';
import { healthIssues } from './lib/health.js';

const InboxPage = lazyPage(() => import('./pages/inbox.js'), 'InboxPage', ['worklog']);
const ProgressPage = lazyPage(() => import('./pages/progress.js'), 'ProgressPage');
const ReviewPage = lazyPage(() => import('./pages/pbc.js'), 'ReviewPage', ['pbc']);
const HistoryPage = lazyPage(() => import('./pages/history.js'), 'HistoryPage');
const ProfilePage = lazyPage(() => import('./pages/profile.js'), 'ProfilePage', ['profile']);
const TicketPage = lazyPage(() => import('./pages/tickets.js'), 'TicketPage', EXPORT ? [] : ['ticket-sky', 'tickets']);
const TicketsPage = lazyPage(() => import('./pages/ticketlist.js'), 'TicketsPage', ['ticket-sky', 'tickets']);
const ReleasesPage = lazyPage(() => import('./pages/releases.js'), 'ReleasesPage', ['releases']);
const WorklogPage = lazyPage(() => import('./pages/worklog.js'), 'WorklogPage', ['worklog']);
const KnowledgePage = lazyPage(() => import('./pages/knowledge.js'), 'KnowledgePage', ['knowledge']);
const Database = lazyPage(() => import('./pages/db.js'), 'Database', ['db']);
const CompanionPage = lazyPage(() => import('./pages/companion.js'), 'CompanionPage', ['companion']);
const TicketMapPage = lazyPage(() => import('./pages/ticket-map.js'), 'TicketMapPage', ['ticket-map']);
const GraphPage = lazyPage(() => import('./pages/graph.js'), 'GraphPage', ['ticket-sky', 'graph', 'knowledge']);
const TeamPage = lazyPage(() => import('./pages/team.js'), 'TeamPage', ['team']);
const SearchPage = lazyPage(() => import('./pages/search.js'), 'SearchPage');
const HealthPage = lazyPage(() => import('./pages/health.js'), 'HealthPage');
const InsightsPage = lazyPage(() => import('./pages/insights.js'), 'InsightsPage', ['insights']);
const ContextBudgetPage = lazyPage(() => import('./pages/context-budget.js'), 'ContextBudgetPage', ['context-budget']);
const SetupPage = lazyPage(() => import('./pages/setup.js'), 'SetupPage');
const SettingsPage = lazyPage(() => import('./pages/settings.js'), 'SettingsPage');

function lazyPage(load, name, styles = []) {
  let cached;

  return function DeferredPage(props) {
    const [state, setState] = useState({ Page: cached, error: false });
    const [attempt, setAttempt] = useState(0);
    useEffect(() => {
      if (cached) {
        if (!state.Page) setState({ Page: cached, error: false });
        return;
      }
      let active = true;
      setState({ Page: null, error: false });
      Promise.all([load(), ...styles.map(loadStyle)]).then(([module]) => { cached = module[name]; if (active) setState({ Page: cached, error: false }); },
        () => { if (active) setState({ Page: null, error: true }); });
      return () => { active = false; };
    }, [attempt]);
    if (state.Page) return html`<${state.Page} ...${props} />`;
    const Frame = props.inline ? 'div' : Desk;
    return html`<${Frame}><div class="startup" role="status">
      ${state.error ? html`<p>This page could not load.</p><button class="btn" onClick=${() => setAttempt(attempt + 1)}>Retry</button>`
        : html`<span class="startup-book" aria-hidden="true"><span class="ledger-cover"></span><span class="ledger-page ledger-left"></span><span class="ledger-page ledger-right"></span><span class="ledger-page ledger-turn"></span><span class="ledger-ribbon"></span></span><p>Loading page…</p>`}
    </div></${Frame}>`;
  };
}

// ------------------------------------------------------------------ top bar
// Ctrl K everywhere; on a Mac the label says Command K (both work on every system).
const MAC = /Mac|iPhone|iPad/.test((navigator.userAgentData && navigator.userAgentData.platform) || navigator.platform || '');
function TopBar({ r, more, problems }) {
  const conn = useStore(connection);
  const theme = useStore(themeMode);
  const next = { system: 'light', light: 'dark', dark: 'system' }[theme] || 'light';
  // Four destinations for daily work (Today, Tickets, Worklog, History); Search and Settings on the right, Settings carrying
  // the count of current problems (the details are on Health); every other page under More (and the palette, and the
  // g shortcuts), so nothing that existed before is out of reach. Below 860 px, Pages holds every destination.
  const [compact, setCompact] = useState(() => window.innerWidth <= 860);
  useEffect(() => {
    const resize = () => setCompact(window.innerWidth <= 860);
    window.addEventListener('resize', resize);
    return () => window.removeEventListener('resize', resize);
  }, []);
  const all = NAV.concat(NAV_END);
  const primary = ['today', 'tickets', 'worklog', 'history'].map((id) => all.find((n) => n.id === id));
  const side = ['search', 'settings'].map((id) => all.find((n) => n.id === id));
  const groups = [
    ['Work', ['companion', 'inbox', 'releases', 'handoff', 'team', 'timesheet', 'progress']],
    ['Explore', ['knowledge', 'database', 'ticket-map', 'graph', 'insights', 'context-budget', 'search']],
    ['Workspace', ['profile', 'settings', 'health', 'setup']],
  ];
  const destinations = {
    database: { id: 'knowledge?tab=db', label: 'Database', icon: 'db' },
    handoff: { id: 'companion?view=handoff', label: 'Handoffs', icon: 'tickets' },
    companion: { id: 'companion', label: 'Daily planner', icon: 'day' },
  };
  const closeMore = (focusTrigger) => {
    morePagesOpen.set(false);
    if (focusTrigger) { const b = document.querySelector('.more-pages'); if (b) b.focus(); }
  };
  useEffect(() => {
    if (!more) return undefined;
    const close = (e) => { if (!e.target.closest('.top')) morePagesOpen.set(false); };
    document.addEventListener('pointerdown', close);
    return () => document.removeEventListener('pointerdown', close);
  }, [more]);
  const count = (n) => (n.id === 'health' || n.id === 'settings') && problems.length
    ? html`<span class="health-count">${problems.length}<span class="cnt-word"> ${problems.length === 1 ? 'problem' : 'problems'}</span></span>` : null;
  const item = (n, cls = '') => html`<a key=${n.id} class=${cls} href=${'#/' + n.id}
    onClick=${() => morePagesOpen.set(false)} aria-current=${r.name === n.id ? 'page' : null}>
    <${Icon} name=${n.icon} size=${18} /><span class="nav-label">${n.label}</span>${count(n)}</a>`;
  return html`<header class="top" onKeyDown=${(e) => { if (more && e.key === 'Escape') { e.stopPropagation(); closeMore(true); } }}>
    <a class="brand" href="#/today"><img src="/app/icon.svg" alt="" width="32" height="32" />Chitragupta</a>
    <nav class="primary-nav" aria-label="Pages">${primary.map((n) => item(n))}</nav>
    <button type="button" class=${'btn quiet more-pages' + (more || !primary.concat(side).some(n => n.id === r.name) ? ' selected' : '')} aria-expanded=${more ? 'true' : 'false'} aria-controls=${more ? 'more-pages' : null}
      onClick=${() => morePagesOpen.set(!more)}><span class="desktop-more">More</span><span class="mobile-more">Pages</span><${Icon} name=${more ? 'up' : 'down'} size=${14} /></button>
    <div class="top-right">
      ${conn === 'offline' ? html`<a class="offline-status" href="#/health">Offline</a>` : null}
      <nav class="side-nav" aria-label="Search and settings">${side.map((n) => item(n, 'side'))}</nav>
      <button type="button" class="cmd" onClick=${() => paletteOpen.set(true)} aria-haspopup="dialog" aria-label="Go to a page, ticket, or command" aria-keyshortcuts="Control+K Meta+K">
        <${Icon} name="search" size=${18} /><span>Quick find</span><kbd>${MAC ? '⌘ K' : 'Ctrl K'}</kbd></button>
      <button type="button" class="btn quiet icon" title=${'Theme: ' + theme} onClick=${() => setTheme(next)} aria-label=${'Theme: ' + theme + '. Switch to ' + next}>
        <${Icon} name=${theme === 'dark' ? 'moon' : theme === 'light' ? 'sun' : 'system'} size=${16} /></button>
    </div>
    ${more ? html`<nav id="more-pages" class="more-nav" aria-label="More pages">
      <div class="more-landscape">More
        <button class="h-link" onClick=${() => { closeMore(false); paletteOpen.set(true); }}><${Icon} name="search" size=${16} />Quick find<${Icon} name="right" size=${16} /></button>
      </div>
      <div class="mobile-primary">${primary.concat(side).map((n) => item(n))}</div>${groups.map(([label, ids]) => html`<div key=${label}>
        <h2>${label}</h2>${ids.filter(id => !compact || !['database','handoff','search','settings'].includes(id)).map(id => item(destinations[id] || all.find(n => n.id === id)))}</div>`)}
      ${!compact && html`<a class="h-link back-today" href="#/today" onClick=${() => closeMore(false)}><${Icon} name="left" size=${16} />Return to Today</a>`}</nav>` : null}
  </header>`;
}

// ------------------------------------------------------------------ command palette (combobox + listbox)
function words(s) { return String(s || '').toLowerCase(); }
function matches(q, text) { const t = words(text); return words(q).split(/\s+/).filter(Boolean).every((w) => t.indexOf(w) >= 0); }
const ACTIONS = [
  { id: 'theme-system', title: 'Use the system theme', sub: 'Appearance', run: () => setTheme('system') },
  { id: 'theme-light', title: 'Use the light theme', sub: 'Appearance', run: () => setTheme('light') },
  { id: 'theme-dark', title: 'Use the dark theme', sub: 'Appearance', run: () => setTheme('dark') },
  { id: 'labels', title: 'Show or hide more pages', sub: 'Shortcut [', run: () => morePagesOpen.set(!morePagesOpen.get()) },
  { id: 'copy-worklog', title: "Copy tonight's Jira message", sub: "Today's Jira entries, as the Worklog shows them", run: copyToday },
  { id: 'csv', title: 'Download the timesheet as CSV', sub: 'Hours per ticket per week', run: () => { location.href = '/api/timesheet.csv?period=week'; } },
  { id: 'keys', title: 'Show keyboard shortcuts', sub: 'Shortcut ?', run: () => keysOpen.set(true) },
];
const NO_ANSWER = { seq: -1, data: null };
function Palette() {
  const open = useStore(paletteOpen);
  // Invalidate both lookups synchronously on input, including A → B → A before the next paint.
  const sequence = useRef(0);
  const [{ q, seq }, setQuery] = useState({ q: '', seq: 0 });
  const [active, setActive] = useState(0);
  const [tickets, setTickets] = useState(NO_ANSWER);
  const [found, setFound] = useState(NO_ANSWER);
  const input = useRef(null);
  const entered = useRef(false);  // Enter was pressed before the ticket lookup answered
  const changeQuery = value => {
    entered.current = false;
    setActive(0);
    setQuery({ q: value, seq: ++sequence.current });
  };
  useLayoutEffect(() => {
    if (open) {
      changeQuery('');
      input.current?.focus();
    }
    return () => { ++sequence.current; };
  }, [open]);
  useEffect(() => {
    if (!open || seq !== sequence.current) return;
    const term = encodeURIComponent(q.trim().slice(0, 200));
    const accept = (set, data) => { if (seq === sequence.current) set({ seq, data }); };
    const lookup = setTimeout(() => {
      api('/api/tickets?view=palette&q=' + term, { fresh: true }).then(
        d => accept(setTickets, d.tickets), () => accept(setTickets, []));
    }, term ? 100 : 0);
    const search = q.trim().length < 2 ? null : setTimeout(() => {
      api('/api/search?limit=8&q=' + term, { fresh: true }).then(
        d => accept(setFound, d), () => accept(setFound, null));
    }, 150);
    return () => { clearTimeout(lookup); clearTimeout(search); };
  }, [seq, open]);
  const looking = tickets.seq !== seq;
  const hits = found.seq === seq ? found.data : null;
  const items = useMemo(() => {
    const out = [];
    const pages = NAV.concat(NAV_END).filter((n) => !q || matches(q, n.label + ' page go'));
    pages.forEach((n) => out.push({ group: 'Pages', id: 'p-' + n.id, title: 'Go to ' + n.label, sub: 'g then ' + n.key, icon: n.icon, run: () => go('#/' + n.id) }));
    if (q && matches(q, 'Knowledge Database tables SQL flows')) out.push({ group: 'Knowledge', id: 'kn-db',
      title: 'Knowledge · Database', sub: 'g then b', icon: 'db', run: () => go('#/knowledge?tab=db') });
    (looking ? [] : tickets.data).forEach((t) => out.push({ group: 'Tickets', id: 't-' + t.key, title: t.key, sub: t.title, icon: 'tickets', run: () => go('#/tickets/' + encodeURIComponent(t.key)) }));
    ACTIONS.filter((a) => !q || matches(q, a.title + ' ' + a.sub)).forEach((a) => out.push({ group: 'Actions', id: 'a-' + a.id, title: a.title, sub: a.sub, icon: 'keyboard', run: a.run }));
    const seen = {};
    out.forEach((o) => { seen[o.id] = 1; });
    ((hits && hits.groups) || []).forEach((g) => g.results.forEach((r) => {
      if (r.type === 'ticket' && seen['t-' + r.ref]) return;
      out.push({ group: 'Found in your worklog', id: 's-' + r.type + '-' + r.ref, title: r.title, sub: g.label + (r.ticket && r.type !== 'ticket' ? ' · ' + r.ticket : ''), icon: 'search', run: () => go(r.href) });
    }));
    if (q.trim()) out.push({ group: 'Search', id: 'search-all', title: 'Search everything for “' + q.trim() + '”', sub: 'Open the Search page', icon: 'search', run: () => go(href('search', '', { q: q.trim() })) });
    return out;
  }, [q, seq, tickets, hits]);
  const pick = (it) => { paletteOpen.set(false); setTimeout(() => Promise.resolve(it.run()).catch((e) => toast(e.message || String(e), 'bad')), 0); };
  const key = (e) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); setActive((a) => Math.min(items.length - 1, a + 1)); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); setActive((a) => Math.max(0, a - 1)); }
    else if (e.key === 'Home' && e.ctrlKey) { e.preventDefault(); setActive(0); }
    else if (e.key === 'End' && e.ctrlKey) { e.preventDefault(); setActive(items.length - 1); }
    else if (e.key === 'Enter') {
      e.preventDefault();
      const it = items[active];
      // only search results so far: the ticket that was typed may still be on its way, and it comes before them
      if (it && looking && !active && /^(Search|Found)/.test(it.group)) entered.current = true;
      else if (it) pick(it);
    }
  };
  useEffect(() => {
    if (!open || looking || seq !== sequence.current || !entered.current) return;
    entered.current = false;
    if (items.length) pick(items[Math.min(active, items.length - 1)]);
  }, [tickets]);
  useEffect(() => { const el = document.getElementById('pal-' + active); if (el) el.scrollIntoView({ block: 'nearest' }); }, [active]);
  let lastGroup = null;
  const act = items[Math.min(active, items.length - 1)];
  return html`<${Dialog} open=${open} title="Go to or run" onClose=${() => paletteOpen.set(false)} className="palette">
    <div class="pal-in">
      <div class="pal-input landscape"><img alt="" class="scene" src="/app/scenes/quick.svg" /><${Icon} name="search" size=${18} />
        <input ref=${input} autofocus type="text" role="combobox" aria-expanded="true" aria-controls="pal-list" aria-autocomplete="list"
          aria-activedescendant=${act ? 'pal-' + Math.min(active, items.length - 1) : null} aria-label="Go to a page or ticket, run an action, or search"
          placeholder="Jump to a ticket or page" value=${q} onInput=${(e) => changeQuery(e.currentTarget.value)} onKeyDown=${key} autocomplete="off" spellcheck="false" /></div>
      <ul class="pal-list" id="pal-list" role="listbox" aria-label="Results">
        ${items.map((it, i) => {
          const head = it.group !== lastGroup ? html`<li role="presentation" class="pal-group">${it.group}</li>` : null;
          lastGroup = it.group;
          return [head, html`<li key=${it.id} id=${'pal-' + i} role="option" class="pal-opt" aria-selected=${i === active ? 'true' : 'false'}
            onClick=${() => pick(it)} onMouseMove=${() => setActive(i)}><${Icon} name=${it.icon} size=${16} /><span class="pt">${it.title}</span><span class="ps">${it.sub || ''}</span></li>`];
        })}
        ${!items.length ? html`<li role="presentation" class="pal-group">Nothing matches. Try fewer words.</li>` : null}
      </ul>
      <div class="pal-foot"><span><kbd>↑</kbd> <kbd>↓</kbd> move</span><span><kbd>Enter</kbd> open</span><span><kbd>Esc</kbd> close</span>
        ${hits ? html`<span>Search: ${hits.engine === 'fts5' ? 'full-text index' : 'simple scan'}, ${hits.took_ms} ms</span>` : null}</div>
    </div></${Dialog}>`;
}

// ------------------------------------------------------------------ keyboard shortcuts
const GLOBAL_KEYS = [
  ['Ctrl K or ⌘ K', 'Open the command palette'], ['/', 'Open the command palette'], ['?', 'Show this list'],
  ['g then t', 'Today'], ['g then k', 'Tickets'], ['g then w', 'Worklog'], ['g then r', 'Releases'], ['g then y', 'History'], ['g then p', 'My progress'], ['g then s', 'Timesheet (Worklog month)'], ['g then n', 'Knowledge'], ['g then b', 'Knowledge · Database'], ['g then c', 'Companion'], ['g then a', 'My ticket map'], ['g then v', 'Evidence graph'], ['g then f', 'Search'], ['g then m', 'Team notes'],
  ['g then d', 'Engineering insights'], ['g then o', 'Context budget'], ['g then h', 'Health'], ['g then i', 'Profile'], ['g then u', 'Setup'], ['g then e', 'Settings'],
  ['j / k', 'Next / previous item in the side list'], ['[', 'Show or hide more pages'], ['Esc', 'Close a dialog'],
];
function KeysDialog() {
  const open = useStore(keysOpen);
  const pk = useStore(pageKeys);
  const rows = GLOBAL_KEYS.concat(Object.keys(pk).map((k) => [k, pk[k].label]));
  return html`<${Dialog} open=${open} title="Keyboard shortcuts" onClose=${() => keysOpen.set(false)}>
    <table class="keys-table"><caption class="sr">Keyboard shortcuts</caption><thead><tr><th scope="col">Keys</th><th scope="col">Does</th></tr></thead>
    <tbody>${rows.map((r) => html`<tr key=${r[0]}><td>${r[0].split(' ').map((p) => (p === 'then' || p === 'or' || p === '/' && r[0] !== '/' ? html`<span class="muted"> ${p} </span>` : html`<kbd>${p}</kbd>`))}</td><td>${r[1]}</td></tr>`)}</tbody></table>
    <p class="muted small" style="margin-top:12px">Shortcuts are off while you type in a field. Ctrl K (⌘ K on a Mac) always works.</p></${Dialog}>`;
}
function typing(t) { return t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName)); }
function useShortcuts() {
  useEffect(() => {
    let pendingG = 0;
    const onKey = (e) => {
      // Native dialog close events arrive later. A quick reopen must see the current state.
      if (e.key === 'Escape' && paletteOpen.get()) { e.preventDefault(); paletteOpen.set(false); return; }
      if ((e.ctrlKey || e.metaKey) && (e.key === 'k' || e.key === 'K')) { e.preventDefault(); paletteOpen.set(!paletteOpen.get()); return; }
      if (e.ctrlKey || e.metaKey || e.altKey || typing(e.target) || document.querySelector('dialog[open]')) return;
      if (pendingG && Date.now() - pendingG < 1200) {
        pendingG = 0;
        if (e.key === 'b') { e.preventDefault(); go('#/knowledge?tab=db'); return; }
        const n = NAV.concat(NAV_END).find((x) => x.key === e.key);
        if (n) { e.preventDefault(); go('#/' + n.id); }
        return;
      }
      if (e.key === 'g') { pendingG = Date.now(); return; }
      if (e.key === '/') { e.preventDefault(); paletteOpen.set(true); return; }
      if (e.key === '?') { e.preventDefault(); keysOpen.set(true); return; }
      if (e.key === '[') { morePagesOpen.set(!morePagesOpen.get()); return; }
      if (e.key === 'j') { e.preventDefault(); railStep(1); return; }
      if (e.key === 'k') { e.preventDefault(); railStep(-1); return; }
      const pk = pageKeys.get()[e.key];
      if (pk) { e.preventDefault(); pk.run(); }
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, []);
}

// ------------------------------------------------------------------ router
function Missing() {
  return html`<${Desk}><h1 id="page-title" tabindex="-1">Page not found</h1><p>There's no page at this address. <a href="#/today">Go to Today</a> or press <kbd>Ctrl K</kbd> to find something.</p></${Desk}>`;
}
function Page({ r, status }) {
  const last = useRef(null);
  useLayoutEffect(() => {
    const k = r.name + '/' + r.arg;
    const changed = last.current !== null && last.current !== k;
    last.current = k;
    if (!changed) return;
    window.scrollTo({ top: 0, behavior: 'instant' });
    // Announce route changes without a delayed focus jump after someone has opened a menu
    // or started typing. Deferred pages may render their heading after the route changes.
    const focusHeading = () => {
      const h = document.getElementById('page-title');
      if (h) h.focus({ preventScroll: true });
      return !!h;
    };
    if (focusHeading()) return;
    const stop = () => {
      observer.disconnect();
      document.removeEventListener('pointerdown', stop, true);
      document.removeEventListener('keydown', stop, true);
    };
    const observer = new MutationObserver(() => { if (focusHeading()) stop(); });
    observer.observe(document.getElementById('app'), { childList: true, subtree: true });
    document.addEventListener('pointerdown', stop, true);
    document.addEventListener('keydown', stop, true);
    return stop;
  }, [r.name, r.arg]);
  switch (r.name) {
    case 'inbox': return html`<${InboxPage} />`;
    case 'today': return html`<${TodayPage} route=${r} />`;
    case 'worklog': return html`<${WorklogPage} route=${r} />`;
    case 'tickets': return r.arg ? html`<${TicketPage} key=${'t-' + r.arg} route=${r} />` : html`<${TicketsPage} route=${r} />`;
    case 'releases': return html`<${ReleasesPage} route=${r} />`;
    case 'progress': return r.params.view === 'pbc' ? html`<${ReviewPage} route=${r} />` : html`<${ProgressPage} route=${r} />`;
    case 'history': return html`<${HistoryPage} route=${r} />`;
    case 'profile': return html`<${ProfilePage} route=${r} />`;
    case 'knowledge': return html`<${KnowledgePage} route=${r} Database=${Database} />`;
    case 'companion': return html`<${CompanionPage} />`;
    case 'ticket-map': return html`<${TicketMapPage} route=${r} />`;
    case 'graph': return html`<${GraphPage} route=${r} />`;
    case 'team': return html`<${TeamPage} route=${r} />`;
    case 'search': return html`<${SearchPage} route=${r} />`;
    case 'health': return html`<${HealthPage} route=${r} status=${status} />`;
    case 'insights': return html`<${InsightsPage} route=${r} />`;
    case 'context-budget': return html`<${ContextBudgetPage} route=${r} />`;
    case 'setup': return html`<${SetupPage} route=${r} />`;
    case 'settings': return html`<${SettingsPage} route=${r} status=${status} />`;
    default: return html`<${Missing} />`;
  }
}

// A lazily loaded page can mount after the header's request has finished. Share the result and
// its refresh subscription with Settings and Health. Other routes read diagnostics only inside More.
function Dashboard() {
  const r = useStore(route);
  const more = useStore(morePagesOpen);
  const showStatus = more || r.name === 'settings' || r.name === 'health';
  const status = useApi(showStatus ? '/api/status' : null);
  return html`<${TopBar} r=${r} more=${more} problems=${healthIssues(showStatus ? status.data : null)} />
    <${Page} r=${r} status=${status} /><${Palette} /><${KeysDialog} /><${Toasts} />`;
}

function App() {
  useShortcuts();
  if (EXPORT) {
    return html`<div class="desk no-rail exported"><main class="pane" id="main" tabindex="-1" style="grid-column:1/-1">
      <${TicketPage} route=${{ name: 'tickets', arg: EXPORT.key, params: {} }} />
      <p class="foot">Exported ${String((EXPORT.export || {}).at || '').replace('T', ' ').slice(0, 16)} · ${(EXPORT.export || {}).mode || 'full'} · a snapshot of the local worklog; this file makes no requests.</p></main></div><${Toasts} />`;
  }
  return html`<${Dashboard} />`;
}

if (!EXPORT && !location.hash) { try { history.replaceState(null, '', '#/today'); } catch (e) { /* ignore */ } }
startLive();
render(html`<${App} />`, document.getElementById('app'));
