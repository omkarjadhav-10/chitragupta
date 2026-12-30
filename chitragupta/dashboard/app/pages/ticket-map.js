// A map of every ticket in your worklog, whatever its Jira status. Selection and the stage filter are in the URL so a
// debugging trail can be revisited.
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from '/vendor/hooks.module.js';
import { html } from '../lib/html.js';
import { copyText, fmtMin, href, setParams, toast, useApi } from '../lib/core.js';
import { pageKeys } from '../lib/shell.js';
import { Icon, Load } from '../lib/ui.js';
import { arrange, drawSky, GROUP_HEIGHT, GROUP_WIDTH, orbit } from '../lib/starfield.js';

const tracked = n => n.minutes > 0 ? fmtMin(n.minutes) + ' tracked' : 'No tracked time';

// The API's stages, in order: [id, chip label, header phrase, marker (shown beside the key, not colour alone), meaning].
const STAGES = [
  ['done', 'Done', 'done', '✓', 'in a done status'],
  ['in_release', 'Release/UAT', 'in release/UAT', '◆', 'finished on your side, not closed: release branch, QA, UAT, review'],
  ['in_progress', 'In progress', 'in progress', '◐', 'being worked on'],
  ['not_started', 'Not started', 'not started', '○', 'to do, draft or backlog'],
  ['unknown', 'Unknown', 'status unknown', '?', 'no Jira status read'],
];
const STAGE = Object.fromEntries(STAGES.map(([id, label, phrase, mark, meaning]) => [id, { id, label, phrase, mark, meaning }]));
const stageOf = n => Object.hasOwn(STAGE, n.stage) ? n.stage : 'unknown';
const mapLink = (key, peer, stage) => href('ticket-map', '', { ticket: key, peer, stage });
const groupLink = (key, stage) => href('ticket-map', '', { group: key, stage });
const isApi = group => group.kind === 'Shared endpoint';
const groupType = group => isApi(group) ? 'API' : 'Table';
const groupLabel = group => groupType(group) + ' · ' + group.text + ' · ' + group.tickets.length + ' tickets';
const labels = { root_cause: 'Recorded cause', fix: 'Recorded fix', repro_test: 'Reproduction / test note' };
const origins = { 'Jira card': 'from the Jira card', 'evening history': 'from evening Jira history', worklog: 'from your worklog' };
const origin = n => origins[n.source] || 'from evening Jira history';
// Why a ticket counts as yours (the API's `basis`), with the work evidence when that is the reason.
const reasons = {
  'assigned at Done': 'assigned to you at Done', 'assigned now': 'assigned to you now', 'was assigned': 'assigned to you before',
  included: 'included by you', 'in your worklog': 'in your worklog',
};
const why = n => n.basis === 'your work' ? 'your work' + ((n.evidence || []).length ? ': ' + n.evidence.join(', ') : '') : (reasons[n.basis] || 'yours');
// Where the map dates a ticket (the API's `day_kind`).
function when(n) {
  if (!n.day) return 'no date recorded';
  if (n.day_kind === 'reached status') return 'reached ' + (n.status || 'its status') + ' ' + n.day;
  if (n.day_kind === 'last worked') return 'last worked ' + n.day;
  return 'completed ' + n.day;
}
const statusLine = n => (n.status || 'No Jira status') + ' · ' + STAGE[stageOf(n)].label;

// An empty map says why: no ticket in the worklog yet, the last saved history, the evening job's last failure.
function Empty({ data }) {
  const e = data.empty || {};
  return html`<section class="ticket-empty" aria-label="Why the map is empty">
    <p>No tickets on your map yet. Every ticket in your worklog appears here, whatever its Jira status, once your sessions, commits or notes record work on it.</p>
    <ul>
      ${e.ticket_records ? html`<li>${e.ticket_records} ticket record${e.ticket_records === 1 ? '' : 's'} carry none of your own work, so they stay off.</li>` : null}
      <li>${e.last_history_day ? 'Evening Jira history last saved for ' + e.last_history_day + '.' : 'No evening Jira history has been saved yet.'}</li>
      ${e.evening_failure ? html`<li>The evening Jira job last failed: ${e.evening_failure.error}</li>` : null}
    </ul>
    <p class="muted small"><a href="#/health">Open health</a> · <a href="#/profile">Open profile</a></p>
  </section>`;
}

function Legend() {
  return html`<ul class="map-legend" aria-label="Stages">${STAGES.map(([id, label, , mark, meaning]) => html`<li key=${id} class=${'stage-' + id}>
    <i aria-hidden="true"></i><span aria-hidden="true" class="map-mark">${mark}</span> <strong>${label}</strong> <span class="muted">${meaning}</span></li>`)}</ul>`;
}

function GroupNode({ group, point, expanded, activate, reveal, muted }) {
  const label = groupLabel(group);
  const short = isApi(group) ? group.text.slice(group.text.indexOf(' ') + 1) : group.text.split(' / ').pop();
  return html`<button type="button" class=${'map-group ' + (isApi(group) ? 'map-api' : 'map-table') + (muted ? ' subdued' : '')}
    aria-expanded=${String(expanded)} aria-controls=${expanded ? 'group-members' : null} aria-label=${label} title=${label}
    style=${{ left: point?.x, top: point?.y, width: GROUP_WIDTH, height: GROUP_HEIGHT }}
    onFocus=${e => { if (point && e.currentTarget.matches(':focus-visible')) reveal(point); }} onClick=${activate}>
    <span><${Icon} name=${isApi(group) ? 'api' : 'db'} size=${14} />${groupType(group)}
      <strong>${group.tickets.length}</strong><${Icon} name=${expanded ? 'dash' : 'plus'} size=${13} /></span>
    <b>${short}</b>
  </button>`;
}

function GroupMembers({ group, byKey, stage, close }) {
  const [limit, setLimit] = useState(25);
  const keys = group.tickets;
  return html`<section id="group-members" class="ticket-inspector" aria-label="Tickets sharing this resource">
    <button class="map-close" type="button" aria-label="Collapse group" onClick=${close}><${Icon} name="close" /></button>
    <div class="map-evidence">
      <div class="map-id">${isApi(group) ? 'Shared API' : 'Shared table'} · ${keys.length} tickets</div>
      <h2>${group.text}</h2>
      <div class="map-members">${keys.slice(0, limit).map(key => {
        const n = byKey.get(key);
        return html`<a key=${key} href=${mapLink(key, '', stage)} class=${'stage-' + stageOf(n)}>
          <strong>${key}</strong><span>${n.title || statusLine(n)}</span></a>`;
      })}</div>
      ${keys.length > limit ? html`<button type="button" onClick=${() => setLimit(limit + 25)}>Show more tickets</button>` : null}
    </div>
  </section>`;
}

function Investigation({ selected, peer, edge, incident, groups, stage, close }) {
  const tickets = peer ? [selected, peer] : [selected];
  function copy() {
    const rows = ['Investigation brief', ...tickets.flatMap(n => [
      n.key + ' · ' + (n.title || 'Ticket') + ' · ' + statusLine(n) + ' · ' + tracked(n) + ' · ' + when(n) + ' (' + origin(n) + '; ' + why(n) + ')',
      n.summary, ...Object.entries(n.notes || {}).map(([kind, text]) => labels[kind] + ': ' + text),
    ].filter(Boolean))];
    if (edge) rows.push('Connection evidence', ...edge.reasons.map(r => r.kind + ': ' + r.text));
    copyText(rows.join('\n')).then(() => toast('Investigation brief copied', 'ok'), () => toast('Could not copy the brief', 'bad'));
  }
  const next = incident[0];
  const other = next && (next.a === selected.key ? next.b : next.a);
  return html`<section class="ticket-inspector" aria-label="Ticket evidence">
    <button class="map-close" type="button" aria-label="Close details" onClick=${close}><${Icon} name="close" /></button>
    <div class="map-evidence">
    ${edge ? html`<h2>Why these tickets connect</h2><ul>${edge.reasons.map(r => html`<li><strong>${r.kind}</strong> · ${r.text}</li>`)}</ul>` : null}
    <div class="ticket-comparison">${tickets.map(n => html`<article key=${n.key}>
      <div class="map-id"><a href=${href('tickets', n.key)}>${n.key}</a> · ${tracked(n)}</div><h2>${n.title || 'Ticket details'}</h2>
      <p class=${'map-status stage-' + stageOf(n)}><span aria-hidden="true" class="map-mark">${STAGE[stageOf(n)].mark}</span> ${statusLine(n)}</p>
      <details class="map-notes"><summary>Work and evidence</summary><p>${when(n).replace(/^./, c => c.toUpperCase())} · ${origin(n)} · ${why(n)}</p>${n.summary ? html`<p>${n.summary}</p>` : null}
      ${Object.entries(n.notes || {}).map(([kind, text]) => html`<p><strong>${labels[kind]}</strong> · ${text}</p>`)}
      <a href=${href('graph', '', { ticket: n.key })}>Trace requirement evidence</a></details>
    </article>`)}</div>
    ${!edge && incident.length ? html`<details class="ticket-neighbours">
      <summary>${incident.length} connection${incident.length === 1 ? '' : 's'}</summary>${incident.map(e => {
      const other = e.a === selected.key ? e.b : e.a;
      return html`<a href=${mapLink(selected.key, other, stage)}>Compare ${other} · ${e.reasons[0].kind}</a>`;
    })}</details>` : null}
    ${!peer && groups.length ? html`<div class="ticket-neighbours">
      <h2>Shared APIs and tables</h2>
      ${groups.map(g => html`<a key=${g.key} href=${groupLink(g.key, stage)}>${groupLabel(g)}</a>`)}
    </div>` : null}
    ${!incident.length && !groups.length ? html`<p class="muted">No recorded connection to another ticket on the map.</p>` : null}
    </div>
    <div class="map-actions">
      <button type="button" title="Copy investigation brief" aria-label="Copy investigation brief" onClick=${copy}><${Icon} name="copy" size=${15} />Copy brief</button>
      ${peer ? html`<a href=${mapLink(selected.key, '', stage)}>Back to ${selected.key}</a>`
        : other ? html`<a href=${mapLink(other, '', stage)}>Follow ${other} →</a>` : null}
    </div>
  </section>`;
}

// Keep the camera transform outside the component render cycle. Wheel and pinch
// both preserve the world point under the cursor or midpoint of the fingers.
function useCamera(viewport, world, selection, stage) {
  const [percent, setPercent] = useState(100);
  const view = useRef({ x: 0, y: 0, z: 1 }), overview = useRef(null);
  const gestures = useRef({ pointers: new Map() }).current;
  function apply(x, y, z) {
    const el = viewport.current;
    if (!el) return;
    const limit = (offset, size) => Math.max(-size * z / 2, Math.min(size * z / 2, offset));
    x = limit(x, el.clientWidth);
    y = limit(y, el.clientHeight);
    view.current = { x, y, z };
    world.current.style.transform = 'translate(' + x + 'px,' + y + 'px) scale(' + z + ')';
    setPercent(Math.round(z * 100));
  }
  function zoom(factor, anchor, dx = 0, dy = 0) {
    const { x, y, z } = view.current, next = Math.max(.5, Math.min(6, z * factor));
    const rect = viewport.current.getBoundingClientRect();
    const ax = anchor ? anchor.x - rect.left - rect.width / 2 : 0;
    const ay = anchor ? anchor.y - rect.top - rect.height / 2 : 0;
    apply(x + (ax - x) * (1 - next / z) + dx, y + (ay - y) * (1 - next / z) + dy, next);
  }
  const reset = () => apply(0, 0, 1);
  useLayoutEffect(() => {
    overview.current = null;
    reset();
  }, [stage]);
  useLayoutEffect(() => {
    if (selection) {
      if (!overview.current) overview.current = view.current;
      reset();
    } else if (overview.current) {
      const { x, y, z } = overview.current;
      overview.current = null;
      apply(x, y, z);
    }
  }, [selection]);
  useEffect(() => {
    const el = viewport.current;
    const wheel = e => {
      e.preventDefault();
      const delta = e.deltaY * (e.deltaMode ? 16 : 1) * (e.ctrlKey ? .009 : .0018);
      zoom(Math.exp(-Math.max(-.46, Math.min(.46, delta))), { x: e.clientX, y: e.clientY });
    };
    el.addEventListener('wheel', wheel, { passive: false });
    return () => el.removeEventListener('wheel', wheel);
  }, []);

  const fingers = gestures.pointers;
  function pose() {
    const [a, b] = fingers.values();
    return b ? { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2, span: Math.hypot(a.x - b.x, a.y - b.y) } : a;
  }
  function down(e) {
    if (e.button !== 0) return;
    gestures.dragged = fingers.size > 0;
    fingers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    e.target.setPointerCapture(e.pointerId);
  }
  function move(e) {
    if (!fingers.has(e.pointerId)) return;
    const before = pose();
    if (!gestures.dragged && Math.hypot(e.clientX - before.x, e.clientY - before.y) < 4) return;
    gestures.dragged = true;
    viewport.current.classList.add('panning');
    fingers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const after = pose();
    zoom(before.span > 1 ? after.span / before.span : 1, before, after.x - before.x, after.y - before.y);
  }
  function up(e) {
    fingers.delete(e.pointerId);
    if (!fingers.size) viewport.current.classList.remove('panning');
  }
  function preventDragClick(e) {
    if (gestures.dragged && e.detail) {
      e.preventDefault();
      e.stopPropagation();
    }
  }
  function reveal(p) {
    const { x, y, z } = view.current, el = viewport.current;
    const dx = (el.clientWidth / 2 - p.x) * z, dy = (el.clientHeight / 2 - p.y) * z;
    if (Math.abs(x - dx) > el.clientWidth / 2 - 14 || Math.abs(y - dy) > el.clientHeight / 2 - 14) apply(dx, dy, z);
  }
  function fit() {
    overview.current = null;
    reset();
  }
  return { percent, fit, zoom, reveal, down, move, up, preventDragClick };
}

function Network({ data, params }) {
  const all = data.nodes;
  const stage = Object.hasOwn(STAGE, params.stage) ? params.stage : '';
  const counts = useMemo(() => {
    const c = Object.fromEntries(STAGES.map(([id]) => [id, 0]));
    for (const n of all) c[stageOf(n)]++;
    return c;
  }, [all]);
  const nodes = useMemo(() => stage ? all.filter(n => stageOf(n) === stage) : all, [all, stage]);
  const byKey = useMemo(() => new Map(nodes.map(n => [n.key, n])), [nodes]);
  const edges = useMemo(() => data.edges.filter(e => byKey.has(e.a) && byKey.has(e.b)), [data.edges, byKey]);
  // The server applies the threshold across the worklog. A stage only narrows each group's membership.
  const groups = useMemo(() => {
    const all = data.groups || [];
    if (!stage) return all;
    return all.map(g => ({ ...g, tickets: g.tickets.filter(key => byKey.has(key)) })).filter(g => g.tickets.length > 1);
  }, [data.groups, byKey, stage]);
  const [query, setQuery] = useState('');
  const selected = byKey.get(params.ticket);
  const expanded = !selected && groups.find(g => g.key === params.group);
  const focus = selected || expanded;
  const memberships = useMemo(() => selected ? groups.filter(g => g.tickets.includes(selected.key)) : [], [groups, selected]);
  const incident = useMemo(() => selected ? edges.filter(e => e.a === selected.key || e.b === selected.key) : [], [edges, selected]);
  const edge = incident.find(e => e.a === params.peer || e.b === params.peer);
  const peer = edge && params.peer !== params.ticket ? byKey.get(params.peer) : null;
  const needle = query.trim().toLowerCase();
  const matches = useMemo(() => needle ? nodes.filter(n => [n.key, n.title, n.summary, n.status, ...Object.values(n.notes || {})]
    .some(text => (text || '').toLowerCase().includes(needle)))
    .concat(groups.filter(g => groupLabel(g).toLowerCase().includes(needle))) : [], [nodes, groups, needle]);
  const others = useMemo(() => expanded ? expanded.tickets : incident.map(e => e.a === selected.key ? e.b : e.a),
    [expanded, incident, selected]);
  const neighbours = useMemo(() => new Set(others), [others]);
  const matching = new Set(matches.map(n => n.key));
  const viewport = useRef(null), world = useRef(null), canvas = useRef(null);
  const [size, setSize] = useState({ w: 0, h: 0, area: 0 });
  const { w, h, area } = size;
  const [fullscreen, setFullscreen] = useState(false);
  const [symbols, setSymbols] = useState(false);
  const guide = useRef(null);
  const camera = useCamera(viewport, world, focus?.key, stage);
  const peak = useMemo(() => all.reduce((m, n) => Math.max(m, n.minutes || 0), 1), [all]);
  // Keep at least four fifths of the map for tickets. Measure the whole body so adding a row cannot change the cut-off.
  const row = area > 0 && !focus && groups.length * GROUP_WIDTH * GROUP_HEIGHT > area / 5;
  const floating = groups.length > 0 && !focus && !row;
  const layout = useMemo(() => w && h ? arrange(nodes, edges, peak, w, h, floating ? groups : []) : new Map(),
    [nodes, edges, peak, w, h, groups, floating]);
  const points = useMemo(() => focus && layout.size ? orbit(layout, focus.key, others, w, h) : layout, [focus, layout, others, w, h]);
  // Only the open group has spokes. A single SVG path keeps the drawing cost linear in its membership.
  const spokes = useMemo(() => expanded && points.size ? expanded.tickets.map(key => {
    const p = points.get(key);
    return 'M' + w / 2 + ' ' + h / 2 + 'L' + p.x + ' ' + p.y;
  }).join('') : '', [expanded, points, w, h]);
  const waiting = data.counts?.waiting_for_reread || 0;
  const dates = useMemo(() => all.map(n => n.day).filter(Boolean).sort(), [all]);

  function close() { setParams({ ticket: '', peer: '', group: '' }); }
  function fit() {
    setQuery('');
    camera.fit();
    if (focus) close();
  }
  function pick(key) {
    if (!key) return;
    setQuery('');
    location.hash = byKey.has(key) ? mapLink(key, '', stage) : groupLink(key, stage);
  }
  function groupNode(g) {
    return html`<${GroupNode} key=${g.key} group=${g} point=${points.get(g.key)} expanded=${g === expanded}
      muted=${needle && !matching.has(g.key)} activate=${g === expanded ? close : () => pick(g.key)} reveal=${camera.reveal} />`;
  }
  function background(e) {
    if (!e.target.closest('.map-dot, .map-wire, .map-group') && focus) close();
    setQuery('');
  }
  async function full() {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await document.documentElement.requestFullscreen();
    } catch { toast('Full screen is unavailable in this window', 'bad'); }
  }
  useEffect(() => {
    const sync = () => setFullscreen(!!document.fullscreenElement);
    function outside(e) {
      if (!guide.current.contains(e.target)) guide.current.open = false;
    }
    document.addEventListener('pointerdown', outside);
    document.addEventListener('fullscreenchange', sync);
    return () => {
      document.removeEventListener('pointerdown', outside);
      document.removeEventListener('fullscreenchange', sync);
      if (document.fullscreenElement === document.documentElement) document.exitFullscreen().catch(() => {});
    };
  }, []);
  useLayoutEffect(() => {
    const el = viewport.current;
    const observer = new ResizeObserver(() => {
      const w = el.clientWidth, h = el.clientHeight, area = w * el.parentElement.clientHeight;
      setSize(prev => prev.w === w && prev.h === h && prev.area === area ? prev : { w, h, area });
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  useEffect(() => {
    if (w && h) drawSky(canvas.current, w, h);
  }, [w, h]);
  // The first Escape after selecting a star must see the visible inspector.
  useLayoutEffect(() => {
    function key(e) {
      if (e.defaultPrevented || e.altKey || e.metaKey || e.ctrlKey || document.querySelector('dialog[open]')) return;
      if (e.key === 'Escape') {
        if (guide.current.open) guide.current.open = false;
        else if (query) setQuery('');
        else if (focus) close();
        else return;
      } else if (e.target.closest('input, select, textarea, [contenteditable]')) return;
      else if (e.key === '+' || e.key === '=') camera.zoom(1.25);
      else if (e.key === '-') camera.zoom(.8);
      else if (e.key === '0') fit();
      else if (e.target.closest('.ticket-viewport') && e.key.startsWith('Arrow')) {
        const shift = { ArrowLeft: [40, 0], ArrowRight: [-40, 0], ArrowUp: [0, 40], ArrowDown: [0, -40] }[e.key];
        if (shift) camera.zoom(1, null, ...shift);
      } else return;
      e.preventDefault();
    }
    document.addEventListener('keydown', key);
    return () => document.removeEventListener('keydown', key);
  });

  return html`<header class="map-header">
    <a href="#/tickets" class="map-home" aria-label="Back to Tickets" title="Back to Tickets"><img src="/app/icon.svg" width="28" height="28" alt="" /></a>
    <h1 id="page-title" tabindex="-1">Chitragupta<span class="sr"> · My ticket map</span></h1>
    <span class="map-count">${nodes.length} ticket${nodes.length === 1 ? '' : 's'}</span>
    <div class="map-tools">
      <div class="map-search">
        <${Icon} name="search" />
        <input aria-label="Find a ticket, API or table" type="search" placeholder="Find a ticket, API or table" autocomplete="off" value=${query}
          onInput=${e => { setQuery(e.currentTarget.value); if (focus) close(); }}
          onKeyDown=${e => { if (e.key === 'Enter' && matches.length) pick(matches[0].key); }} />
        ${needle ? html`<div class="map-results">
          <span role="status">${matches.length} match${matches.length === 1 ? '' : 'es'}</span>
          ${matches.length ? html`<select aria-label="Go to match" value="" onChange=${e => pick(e.currentTarget.value)}>
            <option value="">Choose a match</option>${matches.map(n => html`<option value=${n.key}>${n.tickets ? groupLabel(n) : n.key + ' · ' + n.title}</option>`)}
          </select>` : null}</div>` : null}
      </div>
      ${document.fullscreenEnabled ? html`<button type="button" aria-label=${fullscreen ? 'Exit full screen' : 'Full screen'}
        title=${fullscreen ? 'Exit full screen' : 'Full screen'} onClick=${full}>
        <svg class="ic" width="18" height="18" viewBox="0 0 24 24" stroke="currentColor" fill="none" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d=${fullscreen ? 'M4 9h5V4m6 0v5h5M4 15h5v5m6 0v-5h5' : 'M4 9V4h5m6 0h5v5M4 15v5h5m6 0h5v-5'} /></svg></button>` : null}
    </div>
  </header>
  <div class=${'map-body' + (focus ? ' inspecting' : '')}>
    ${row ? html`<div class="map-group-row" role="group" aria-label="Shared APIs and tables">${groups.map(groupNode)}</div>` : null}
    <div class="ticket-viewport" ref=${viewport} role="region" aria-label="Ticket network" tabindex="0"
      onPointerDown=${camera.down} onPointerMove=${camera.move} onPointerUp=${camera.up} onPointerCancel=${camera.up}
      onLostPointerCapture=${camera.up} onClickCapture=${camera.preventDragClick} onClick=${background}
      onDragStart=${e => e.preventDefault()}>
      <div class="ticket-world" ref=${world}>
        <canvas ref=${canvas} aria-hidden="true"></canvas>
        ${points.size ? html`<svg aria-hidden="true" class="ticket-wires" width=${w} height=${h}>
          ${edges.map(e => {
            const a = points.get(e.a), b = points.get(e.b);
            const direct = e.reasons.some(r => r.kind === 'Jira link');
            const related = selected && (peer ? e === edge : e.a === selected.key || e.b === selected.key);
            const bend = .035;
            const cx = (a.x + b.x) * .5 * (1 - bend) + w * .5 * bend;
            const cy = (a.y + b.y) * .5 * (1 - bend) + h * .5 * bend;
            const d = 'M' + a.x + ' ' + a.y + ' Q' + cx + ' ' + cy + ' ' + b.x + ' ' + b.y;
            return html`<g key=${e.a + ':' + e.b} class=${'map-wire' + (direct ? '' : ' inferred') +
              (related ? ' active stage-' + stageOf(selected) : focus || needle ? ' faint' : '')}
              onClick=${() => { location.hash = mapLink(selected && selected.key === e.b ? e.b : e.a, selected && selected.key === e.b ? e.a : e.b, stage); }}>
              <path d=${d} /><path class="map-hit" d=${d} />${related ? html`<path class="map-flow" d=${d} />` : null}
            </g>`;
          })}
          ${spokes ? html`<path class=${'map-spokes ' + (isApi(expanded) ? 'map-api' : 'map-table')} d=${spokes} />` : null}
        </svg>` : null}
        ${points.size && expanded ? groupNode(expanded) : points.size && floating ? groups.map(groupNode) : null}
        ${points.size ? nodes.map(n => {
          const p = points.get(n.key), s = STAGE[stageOf(n)];
          const muted = focus ? n !== selected && !neighbours.has(n.key) : needle && !matching.has(n.key);
          return html`<a key=${n.key} href=${mapLink(n.key, '', stage)} draggable="false"
            tabindex=${focus && muted ? -1 : null}
            class=${'map-dot stage-' + s.id + (n === selected || n === peer ? ' chosen' : '') + (muted ? ' subdued' : '') +
              (needle && matching.has(n.key) ? ' found' : '')}
            style=${{ left: p.x, top: p.y, '--star': (p.r * 2) + 'px' }}
            aria-label=${n.key + ' ' + n.title + ' · ' + statusLine(n) + ' · ' + tracked(n)}
            aria-current=${n === selected ? 'true' : null} onFocus=${e => { if (e.currentTarget.matches(':focus-visible')) camera.reveal(p); }}>
            <i></i>${symbols ? html`<b aria-hidden="true">${s.mark}</b>` : null}</a>`;
        }) : null}
      </div>
      ${!nodes.length ? html`<div class="map-empty">${!all.length ? html`<${Empty} data=${data} />`
        : html`<p>No tickets in this stage. <a href="#/ticket-map">Show all</a></p>`}</div>` : null}
    </div>
    ${selected ? html`<${Investigation} key=${selected.key + ':' + (peer?.key || '')} selected=${selected} peer=${peer}
        edge=${peer ? edge : null} incident=${incident} groups=${memberships} stage=${stage} close=${close} />` : null}
    ${expanded ? html`<${GroupMembers} key=${expanded.key} group=${expanded} byKey=${byKey} stage=${stage} close=${close} />` : null}
  </div>
  <footer class="map-footer">
    <div class="map-stages" role="group" aria-label="Show stage">
      ${[['', 'All', all.length], ...STAGES.map(([id, label]) => [id, label, counts[id]])].map(([id, label, n]) => html`<button key=${id || 'all'}
        type="button" class=${id ? 'stage-' + id : ''} aria-pressed=${String(stage === id)}
        onClick=${() => { setQuery(''); setParams({ stage: id, ticket: '', peer: '', group: '' }); }}>
        ${id ? html`<i aria-hidden="true"></i>` : null}${label} <span>${n}</span></button>`)}
    </div>
    <div class="map-controls">
      <details class="map-key" ref=${guide}>
        <summary aria-label="Stages and connections" title="Stages and connections"><${Icon} name="info" /><span>Time spent</span></summary>
        <section>
          <h2>Reading the map</h2>
          <p>Larger stars mean more tracked session time. Small stars also include tickets without recorded time. Select a star to see its connections.</p>
          <${Legend} />
          <label><input type="checkbox" checked=${symbols} onChange=${e => setSymbols(e.currentTarget.checked)} /> Show status symbols</label>
          <p>Solid lines show Jira links. Dashed lines show a shared endpoint or table. Select a line to compare.</p>
          <p>When more than eight tickets share an API or table, select its group to see the tickets. Select it again to collapse it.</p>
          <p>Drag to pan. Zoom with the wheel, pinch or + and −. Press 0 to fit all and Esc to close a selection.</p>
          ${dates.length ? html`<p>${dates[0]} – ${dates[dates.length - 1]}</p>` : null}
          ${data.hint ? html`<p>${data.hint} <a href="#/profile">Open profile</a></p>` : null}
          ${waiting ? html`<p>${waiting} Jira card${waiting === 1 ? '' : 's'} waiting for a refresh. Ownership labels or dates may change.</p>` : null}
        </section>
      </details>
      <div class="map-zoom" role="group" aria-label="Map view">
        <button type="button" aria-label="Zoom out" disabled=${camera.percent <= 50} onClick=${() => camera.zoom(.8)}><${Icon} name="dash" /></button>
        <span>${camera.percent}%</span>
        <button type="button" aria-label="Zoom in" disabled=${camera.percent >= 600} onClick=${() => camera.zoom(1.25)}><${Icon} name="plus" /></button>
        <button type="button" aria-label="Fit all tickets" title="Fit all tickets" onClick=${fit}><${Icon} name="capture" /></button>
      </div>
    </div>
  </footer>`;
}

export function TicketMapPage({ route }) {
  const res = useApi('/api/ticket-map');
  useEffect(() => { document.title = 'My ticket map · Chitragupta'; pageKeys.set({}); }, []);
  return html`<main id="main" tabindex="-1" class="ticket-map">
    <${Load} res=${res.error ? { ...res, data: null } : res}>
      ${data => html`<${Network} data=${data} params=${route.params} />`}
    </${Load}>
  </main>`;
}
