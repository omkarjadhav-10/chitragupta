// A map of every ticket in your worklog, whatever its Jira status. Selection and the stage filter are in the URL so a
// debugging trail can be revisited.
import { useEffect, useMemo, useRef, useState } from '/vendor/hooks.module.js';
import { html } from '../lib/html.js';
import { copyText, href, setParams, toast, useApi } from '../lib/core.js';
import { Desk, pageKeys } from '../lib/shell.js';
import { Load, PageHead } from '../lib/ui.js';

// The API's stages, in order: [id, chip label, header phrase, marker (shown beside the key, not colour alone), meaning].
const STAGES = [
  ['done', 'Done', 'done', '✓', 'in a done status'],
  ['in_release', 'Release/UAT', 'in release/UAT', '◆', 'finished on your side, not closed: release branch, QA, UAT, review'],
  ['in_progress', 'In progress', 'in progress', '◐', 'being worked on'],
  ['not_started', 'Not started', 'not started', '○', 'to do, draft or backlog'],
  ['unknown', 'Unknown', 'status unknown', '?', 'no Jira status read'],
];
const STAGE = Object.fromEntries(STAGES.map(([id, label, phrase, mark, meaning]) => [id, { id, label, phrase, mark, meaning }]));
const stageOf = n => STAGE[n.stage] ? n.stage : 'unknown';
const mapLink = (key, peer, stage) => href('ticket-map', '', { ticket: key, peer, stage });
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

function neighbourhoods(nodes, edges) {
  const adjacent = new Map(nodes.map(n => [n.key, []]));
  for (const e of edges) {
    adjacent.get(e.a).push(e.b);
    adjacent.get(e.b).push(e.a);
  }
  const groups = [], seen = new Set();
  for (const { key } of nodes) {
    if (seen.has(key)) continue;
    const group = [key];
    seen.add(key);
    for (let i = 0; i < group.length; i++) {
      for (const next of adjacent.get(group[i])) {
        if (!seen.has(next)) { seen.add(next); group.push(next); }
      }
    }
    group.sort((a, b) => adjacent.get(b).length - adjacent.get(a).length || a.localeCompare(b));
    groups.push(group);
  }
  return groups.sort((a, b) => b.length - a.length);
}

// Pack each connected component together. Slots reserve label space even for a graph with only isolates.
function arrange(groups, width) {
  const points = new Map();
  let left = 0, top = 0, rowHeight = 0;
  groups.forEach((group, groupIndex) => {
    const orbit = group.length >= 3 && group.length <= 8 && width >= 435;
    const cols = Math.min(Math.max(1, Math.floor(width / 158)), Math.ceil(Math.sqrt(group.length)));
    const blockWidth = orbit ? Math.min(width, group.length === 3 ? 435 : 520) : cols * 158;
    const blockHeight = orbit ? 340 : Math.ceil(group.length / cols) * 111 + 22;
    if (left && left + blockWidth > width) { left = 0; top += rowHeight; rowHeight = 0; }
    group.forEach((key, i) => {
      const col = i % cols, row = Math.floor(i / cols);
      let x = left + col * 158 + 79 + (row % 2 ? 7 : -7);
      let y = top + row * 111 + 48 + ((col + groupIndex) % 2 ? 20 : 0);
      if (orbit) {
        // A triangle needs three distinct positions on its perimeter so no edge hides under another.
        const onRing = group.length === 3 || i > 0;
        const angle = group.length === 3 ? Math.PI * 2 * i / 3 - .4 : Math.PI * 2 * (i - 1) / (group.length - 1) - .55;
        x = left + blockWidth / 2 + (onRing ? Math.cos(angle) * (blockWidth / 2 - 80) : 0);
        y = top + blockHeight / 2 - 12 + (onRing ? Math.sin(angle) * 115 : 0);
      } else if (group.length === 2 && cols === 2) {
        y += i * 32;
      }
      points.set(key, { x, y });
    });
    left += blockWidth;
    rowHeight = Math.max(rowHeight, blockHeight);
  });
  return { points, height: Math.max(210, top + rowHeight) };
}

function Investigation({ selected, peer, edge, incident, stage }) {
  const tickets = peer ? [selected, peer] : [selected];
  function copy() {
    const rows = ['Investigation brief', ...tickets.flatMap(n => [
      n.key + ' · ' + (n.title || 'Ticket') + ' · ' + statusLine(n) + ' · ' + when(n) + ' (' + origin(n) + '; ' + why(n) + ')',
      n.summary, ...Object.entries(n.notes || {}).map(([kind, text]) => labels[kind] + ': ' + text),
    ].filter(Boolean))];
    if (edge) rows.push('Connection evidence', ...edge.reasons.map(r => r.kind + ': ' + r.text));
    copyText(rows.join('\n')).then(() => toast('Investigation brief copied', 'ok'), () => toast('Could not copy the brief', 'bad'));
  }
  return html`<section class="ticket-inspector" aria-label="Ticket evidence">
    ${edge ? html`<h2>Why these tickets connect</h2><ul>${edge.reasons.map(r => html`<li><strong>${r.kind}</strong> · ${r.text}</li>`)}</ul>` : null}
    <div class="ticket-comparison">${tickets.map(n => html`<article key=${n.key}>
      <a href=${href('tickets', n.key)}>${n.key}</a><h2>${n.title || 'Ticket details'}</h2>
      <p class=${'map-status stage-' + stageOf(n)}><span aria-hidden="true" class="map-mark">${STAGE[stageOf(n)].mark}</span> ${statusLine(n)}</p>
      <p class="muted small">${when(n).replace(/^./, c => c.toUpperCase())} · ${origin(n)} · ${why(n)}</p>${n.summary ? html`<p>${n.summary}</p>` : null}
      ${Object.entries(n.notes || {}).map(([kind, text]) => html`<p><strong>${labels[kind]}</strong> · ${text}</p>`)}
      <a href=${href('graph', '', { ticket: n.key })}>Trace requirement evidence</a>
    </article>`)}</div>
    ${!edge && incident.length ? html`<div class="ticket-neighbours">${incident.map(e => {
      const other = e.a === selected.key ? e.b : e.a;
      return html`<a href=${mapLink(selected.key, other, stage)}>Compare ${other} · ${e.reasons[0].kind}</a>`;
    })}</div>` : null}
    ${!incident.length ? html`<p class="muted">No recorded connection to another ticket on the map.</p>` : null}
    <button type="button" class="btn" onClick=${copy}>Copy investigation brief</button>
  </section>`;
}

function Network({ data, params }) {
  const all = data.nodes;
  const stage = STAGE[params.stage] ? params.stage : '';
  const counts = useMemo(() => {
    const c = Object.fromEntries(STAGES.map(([id]) => [id, 0]));
    for (const n of all) c[stageOf(n)]++;
    return c;
  }, [all]);
  const nodes = useMemo(() => stage ? all.filter(n => stageOf(n) === stage) : all, [all, stage]);
  const edges = useMemo(() => {
    const shown = new Set(nodes.map(n => n.key));
    return data.edges.filter(e => shown.has(e.a) && shown.has(e.b));
  }, [data.edges, nodes]);
  const viewport = useRef(null);
  const [width, setWidth] = useState(640), [zoom, setZoom] = useState(1), [query, setQuery] = useState('');
  const groups = useMemo(() => neighbourhoods(nodes, edges), [nodes, edges]);
  const worldWidth = Math.max(220, Math.floor(width / zoom));
  const { points, height } = useMemo(() => arrange(groups, worldWidth), [groups, worldWidth]);
  const byKey = useMemo(() => new Map(nodes.map(n => [n.key, n])), [nodes]);
  const selected = byKey.get(params.ticket);
  const incident = selected ? edges.filter(e => e.a === selected.key || e.b === selected.key) : [];
  const edge = incident.find(e => e.a === params.peer || e.b === params.peer);
  const peer = edge && params.peer !== params.ticket ? byKey.get(params.peer) : null;
  const needle = query.trim().toLowerCase();
  const matches = useMemo(() => needle ? nodes.filter(n => [n.key, n.title, n.summary, n.status, ...Object.values(n.notes || {})]
    .some(text => (text || '').toLowerCase().includes(needle))) : [], [nodes, needle]);
  const neighbours = new Set(incident.flatMap(e => [e.a, e.b]));
  const matching = new Set(matches.map(n => n.key));
  useEffect(() => {
    const el = viewport.current;
    if (!el) return;
    const observer = new ResizeObserver(() => setWidth(el.clientWidth));
    observer.observe(el);
    return () => observer.disconnect();
  }, [!!nodes.length]);
  useEffect(() => {
    const point = points.get(params.peer) || points.get(params.ticket);
    const el = viewport.current;
    if (el && point) {
      el.scrollTop = point.y * zoom - el.clientHeight / 2;
      el.scrollLeft = point.x * zoom - el.clientWidth / 2;
    }
  }, [points, params.ticket, params.peer, zoom]);
  if (!all.length) return html`<${Empty} data=${data} />`;
  const dates = all.map(n => n.day).filter(Boolean).sort();
  const span = !dates.length ? '' : dates[0] === dates[dates.length - 1] ? dates[0] : dates[0] + ' – ' + dates[dates.length - 1];
  const summary = [all.length + ' ticket' + (all.length === 1 ? '' : 's'),
    ...STAGES.filter(([id]) => counts[id]).map(([id, , phrase]) => counts[id] + ' ' + phrase), span].filter(Boolean).join(' · ');
  const waiting = (data.counts || {}).waiting_for_reread || 0;
  return html`<p class="muted small">${summary}</p>
    ${data.hint ? html`<p class="muted small">${data.hint} <a href="#/profile">Open profile</a></p>` : null}
    ${waiting ? html`<p class="muted small">${waiting} Jira card${waiting === 1 ? '' : 's'} wait to be read again (a few each day, within the Jira budget); their ownership labels or days may change.</p>` : null}
    <div class="map-tools">
      <div class="seg map-stages" role="group" aria-label="Show stage">${[['', 'All', all.length], ...STAGES.map(([id, label]) => [id, label, counts[id]])].map(([id, label, n]) => html`<button key=${id || 'all'} type="button"
        aria-pressed=${stage === id ? 'true' : 'false'} onClick=${() => setParams({ stage: id })}>${label} <span class="muted">${n}</span></button>`)}</div>
    </div>
    <details class="more map-key"><summary>Stages and connections</summary>
      <${Legend} /><p class="small">Solid lines are Jira links. Dashed lines share technical evidence.</p></details>
    <div class="map-tools"><label>Find a ticket <input type="search" placeholder="Key, status, symptom or fix" value=${query}
      onInput=${e => setQuery(e.currentTarget.value)} /></label>
      <button class="btn" aria-label="Zoom out" disabled=${zoom <= .8} onClick=${() => setZoom(z => Math.max(.8, z - .25))}>−</button>
      <button class="btn" aria-label="Zoom in" disabled=${zoom >= 2} onClick=${() => setZoom(z => Math.min(2, z + .25))}>+</button>
      ${selected ? html`<a href=${href('ticket-map', '', { stage })}>Show whole map</a>` : null}</div>
    ${needle ? html`<label>${matches.length} matches <select aria-label="Go to matching ticket" value="" onChange=${e => { if (e.currentTarget.value) location.hash = mapLink(e.currentTarget.value, '', stage); }}>
      <option value="">Choose a ticket</option>${matches.map(n => html`<option value=${n.key}>${n.key} · ${n.title}</option>`)}
    </select></label>` : null}
    ${!nodes.length ? html`<p class="muted">No ticket on your map is ${STAGE[stage].phrase}. <a href=${href('ticket-map', '', {})}>Show all</a></p>` : html`
    <div class="ticket-viewport" ref=${viewport} role="region" aria-label="Ticket network" tabindex="0">
      <div class="ticket-space" style=${{ width: worldWidth * zoom, height: height * zoom }}>
        <div class="ticket-world" style=${{ width: worldWidth, height, transform: 'scale(' + zoom + ')' }}>
          <svg aria-hidden="true" class="ticket-wires" width=${worldWidth} height=${height}>${edges.map(e => {
            const a = points.get(e.a), b = points.get(e.b);
            const direct = e.reasons.some(r => r.kind === 'Jira link');
            return html`<g class=${'map-wire' + (direct ? '' : ' inferred') + (e === edge ? ' active' : '')}
              onClick=${() => { location.hash = mapLink(e.a, e.b, stage); }}>
              <line x1=${a.x} y1=${a.y} x2=${b.x} y2=${b.y} />
              <line class="map-hit" x1=${a.x} y1=${a.y} x2=${b.x} y2=${b.y} />
            </g>`;
          })}</svg>
          ${nodes.map(n => {
            const p = points.get(n.key), s = STAGE[stageOf(n)];
            return html`<a key=${n.key} href=${mapLink(n.key, '', stage)} class=${'map-dot stage-' + s.id + (n === selected || n === peer ? ' chosen' : '') + ((needle && !matching.has(n.key)) || (selected && n !== selected && !neighbours.has(n.key)) ? ' subdued' : '')}
              style=${{ left: p.x, top: p.y }} aria-label=${n.key + ' ' + n.title + ' · ' + statusLine(n)}
              aria-current=${n === selected ? 'true' : null} title=${(n.title || n.key) + ' · ' + statusLine(n)}><i></i><span><b aria-hidden="true" class="map-mark">${s.mark}</b> ${n.key}<small>${n.title}</small></span></a>`;
          })}
        </div>
      </div>
    </div>`}
    <p class="muted small">Choose a ticket to see its work or a line to compare tickets.</p>
    ${selected ? html`<${Investigation} selected=${selected} peer=${peer} edge=${peer ? edge : null} incident=${incident} stage=${stage} />` : null}`;
}

export function TicketMapPage({ route }) {
  const res = useApi('/api/ticket-map');
  useEffect(() => { document.title = 'My ticket map · Chitragupta'; pageKeys.set({}); }, []);
  return html`<${Desk}><${PageHead} title="My ticket map" /><${Load} res=${res.error ? { ...res, data: null } : res}>
    ${data => html`<${Network} data=${data} params=${route.params} />`}
  </${Load}></${Desk}>`;
}
