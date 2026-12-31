// Layout and shared UI state used by every page: navigation, the Desk (page rail and content), appearance and the stores
// the palette and shortcuts read. Kept apart from main.js so pages never import the entry module.
import { useState } from '/vendor/hooks.module.js';
import { html } from './html.js';
import { store, prefs } from './core.js';
import { Icon, themeMode, effectiveDark } from './ui.js';

// Feature styles load alongside their modules. Share an in-flight request across routes and allow a retry on failure.
const styles = new Map();
export function loadStyle(name) {
  if (!styles.has(name)) {
    const link = document.createElement('link');
    link.rel = 'stylesheet';
    link.href = '/app/' + name + '.css';
    styles.set(name, new Promise((resolve, reject) => {
      link.onload = () => resolve();
      link.onerror = () => {
        link.remove();
        styles.delete(name);
        reject(new Error('Could not load ' + name + ' styles'));
      };
      document.head.appendChild(link);
    }));
  }
  return styles.get(name);
}

export const NAV = [
  { id: 'today', label: 'Today', icon: 'today', key: 't' },
  { id: 'tickets', label: 'Tickets', icon: 'tickets', key: 'k' },
  { id: 'worklog', label: 'Worklog', icon: 'day', key: 'w' },
  { id: 'releases', label: 'Releases', icon: 'release', key: 'r' },
  { id: 'history', label: 'History', icon: 'history', key: 'y' },
  { id: 'inbox', label: 'Task inbox', icon: 'inbox', key: 'b' },
  { id: 'progress', label: 'My progress', icon: 'progress', key: 'p' },
  { id: 'timesheet', label: 'Timesheet', icon: 'timesheet', key: 's' },
  { id: 'knowledge', label: 'Knowledge', icon: 'knowledge', key: 'n' },
  { id: 'companion', label: 'Companion', icon: 'tickets', key: 'c' },
  { id: 'ticket-map', label: 'My ticket map', icon: 'branch', key: 'a' },
  { id: 'graph', label: 'Evidence graph', icon: 'branch', key: 'v' },
  { id: 'search', label: 'Search', icon: 'search', key: 'f' },
  { id: 'team', label: 'Team notes', icon: 'chat', key: 'm' },
  { id: 'insights', label: 'Engineering insights', icon: 'insights', key: 'd' },
  { id: 'context-budget', label: 'Context budget', icon: 'budget', key: 'o' },
  { id: 'health', label: 'Health', icon: 'health', key: 'h' },
];
export const NAV_END = [
  { id: 'profile', label: 'Profile', icon: 'profile', key: 'i' },
  { id: 'setup', label: 'Setup', icon: 'setup', key: 'u' },
  { id: 'settings', label: 'Settings', icon: 'settings', key: 'e' },
];

// ------------------------------------------------------------------ shared UI state
export const paletteOpen = store(false);
export const keysOpen = store(false);
export const morePagesOpen = store(false); // More pages menu; also opened with the existing [ shortcut.
// Page-level shortcuts: pages register {key: {label, run}} while mounted.
export const pageKeys = store({});

export function setTheme(t) {
  const root = document.documentElement;
  t = t === 'light' || t === 'dark' ? t : 'system';
  root.setAttribute('data-theme', t);
  prefs.set('theme', t);
  themeMode.set(t === 'light' || t === 'dark' ? t : 'system');
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute('content', effectiveDark() ? '#17161C' : '#F8F6F2');
}
export const appearance = {
  setTheme,
  setLandscape(v) { document.documentElement.dataset.landscape = v; prefs.set('landscape', v); },
  setDensity(d) { if (d === 'compact') document.documentElement.setAttribute('data-density', d); else document.documentElement.removeAttribute('data-density'); prefs.set('density', d === 'compact' ? d : null); },
  setMotion(m) { if (m === 'reduce' || m === 'full') document.documentElement.setAttribute('data-motion', m); else document.documentElement.removeAttribute('data-motion'); prefs.set('motion', m === 'reduce' || m === 'full' ? m : null); },
};

// ------------------------------------------------------------------ Desk: page rail and content
export function Desk({ rail, railLabel, children, className = '' }) {
  const [railOpen, setRailOpen] = useState(false);
  return html`<div class=${'desk ' + className + (rail ? '' : ' no-rail')}>
    ${rail ? html`<aside class=${'rail' + (railOpen ? '' : ' collapsed')} aria-label=${railLabel || 'Page list'}>
      <button type="button" class="btn rail-toggle" aria-expanded=${railOpen ? 'true' : 'false'} onClick=${() => setRailOpen(!railOpen)}>
        <${Icon} name=${railOpen ? 'up' : 'down'} size=${16} />${railOpen ? 'Hide ' : 'Show '}${(railLabel || 'list').toLowerCase()}</button>
      <div class="rail-content" onClick=${e => {
        if (railOpen && e.target.closest('a[href]')) setRailOpen(false);
      }}>${rail}</div></aside>` : null}
    <main class="pane" id="main" tabindex="-1">${children}
</main>
  </div>`;
}

export function railStep(dir) {
  const switcher = document.querySelector('details.ticket-switcher');
  if (switcher) {
    switcher.open = true;
    if (!switcher.querySelector('.rlist')) {
      // Finish this keystroke after the on-demand list arrives, unless focus has moved on.
      switcher.dataset.step = String(dir);
      switcher.querySelector('summary').focus();
      return;
    }
  }
  const links = Array.from((switcher || document).querySelectorAll('.rlist a')).filter((a) => a.getClientRects().length > 0);
  if (!links.length) return;
  let i = links.indexOf(document.activeElement);
  if (i < 0) i = links.findIndex((a) => a.getAttribute('aria-current'));
  i = Math.max(0, Math.min(links.length - 1, i + dir));
  links[i].focus();
}
