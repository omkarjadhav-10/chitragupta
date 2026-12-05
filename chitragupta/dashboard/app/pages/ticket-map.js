// A map of personal completion history. Selection is in the URL so a debugging trail can be revisited.
import { useEffect, useMemo, useRef, useState } from '/vendor/hooks.module.js';
import { html } from '../lib/html.js';
import { copyText, href, toast, useApi } from '../lib/core.js';
import { Desk, pageKeys } from '../lib/shell.js';
import { Load, PageHead } from '../lib/ui.js';

const mapLink = (key, peer) => href('ticket-map', '', { ticket: key, peer });
const labels = { root_cause: 'Recorded cause', fix: 'Recorded fix', repro_test: 'Reproduction / test note' };
const origin = n => n.source === 'Jira card' ? 'from the Jira card' : 'from evening Jira history';
// Why a completed ticket counts as yours (the API's `basis`), with the work evidence when that is the reason.
const reasons = { 'assigned at Done': 'assigned to you at Done', 'was assigned': 'assigned to you before Done', 'included': 'included by you' };
const why = n => n.basis === 'your work' ? 'your work' + ((n.evidence || []).length ? ': ' + n.evidence.join(', ') : '') : (reasons[n.basis] || 'yours');

// An empty map says why: cards still to be read again, the last saved history, the evening job's last failure.
function Empty({ data }) {
  if (!data.account) return html`<p>Confirm your Jira account in Profile to see your completed tickets. <a href="#/profile">Open profile</a></p>`;
  const e = data.empty || {};
  return html`<section class="ticket-empty" aria-label="Why the map is empty">
    <p>No personal completions found yet. A ticket appears after a recorded Done transition, or a Done Jira card with a resolution date, when you contributed to it: assigned to you at or before Done, your commits or Jira worklogs on it, or enough of your session time.</p>
    <ul>
      ${e.waiting_for_reread ? html`<li>Waiting for ${e.waiting_for_reread} Jira card${e.waiting_for_reread === 1 ? '' : 's'} to be read again (a few each day, within the Jira budget).</li>` : null}
      ${e.no_date_in_jira ? html`<li>${e.no_date_in_jira} done card${e.no_date_in_jira === 1 ? '' : 's'} carry no resolution date in Jira.</li>` : null}
      ${e.not_yours ? html`<li>${e.not_yours} done ticket${e.not_yours === 1 ? '' : 's'} show no contribution of yours (never assigned to you before Done, no commits, Jira worklogs or enough session time).</li>` : null}
      ${e.outside_window ? html`<li>${e.outside_window} done ticket${e.outside_window === 1 ? '' : 's'} were completed before your tracking start.</li>` : null}
      <li>${e.last_history_day ? 'Evening Jira history last saved for ' + e.last_history_day + '.' : 'No evening Jira history has been saved yet.'}</li>
      ${e.evening_failure ? html`<li>The evening Jira job last failed: ${e.evening_failure.error}</li>` : null}
    </ul>
    <p class="muted small"><a href="#/health">Open health</a> · <a href="#/profile">Open profile</a></p>
  </section>`;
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
      points.set(key, { x, y, color: group.length > 1 ? 'var(--t' + (groupIndex % 6 + 1) + ')' : 'var(--ink-3)' });
    });
    left += blockWidth;
    rowHeight = Math.max(rowHeight, blockHeight);
  });
  return { points, height: Math.max(210, top + rowHeight) };
}

function Investigation({ selected, peer, edge, incident }) {
  const tickets = peer ? [selected, peer] : [selected];
  function copy() {
    const rows = ['Investigation brief', ...tickets.flatMap(n => [
      n.key + ' · ' + (n.title || 'Ticket') + ' · completed ' + n.day + ' (' + origin(n) + '; ' + why(n) + ')',
      n.summary, ...Object.entries(n.notes).map(([kind, text]) => labels[kind] + ': ' + text),
    ].filter(Boolean))];
    if (edge) rows.push('Connection evidence', ...edge.reasons.map(r => r.kind + ': ' + r.text));
    copyText(rows.join('\n')).then(() => toast('Investigation brief copied', 'ok'), () => toast('Could not copy the brief', 'bad'));
  }
  return html`<section class="ticket-inspector" aria-label="Ticket evidence">
    ${edge ? html`<h2>Why these tickets connect</h2><ul>${edge.reasons.map(r => html`<li><strong>${r.kind}</strong> · ${r.text}</li>`)}</ul>` : null}
    <div class="ticket-comparison">${tickets.map(n => html`<article key=${n.key}>
      <a href=${href('tickets', n.key)}>${n.key}</a><h2>${n.title || 'Ticket details'}</h2>
      <p class="muted small">Completed ${n.day} · ${origin(n)} · ${why(n)}</p>${n.summary ? html`<p>${n.summary}</p>` : null}
      ${Object.entries(n.notes).map(([kind, text]) => html`<p><strong>${labels[kind]}</strong> · ${text}</p>`)}
      <a href=${href('graph', '', { ticket: n.key })}>Trace requirement evidence</a>
    </article>`)}</div>
    ${!edge && incident.length ? html`<div class="ticket-neighbours">${incident.map(e => {
      const other = e.a === selected.key ? e.b : e.a;
      return html`<a href=${mapLink(selected.key, other)}>Compare ${other} · ${e.reasons[0].kind}</a>`;
    })}</div>` : null}
    ${!incident.length ? html`<p class="muted">No recorded connection to another completed ticket.</p>` : null}
    <button type="button" class="btn" onClick=${copy}>Copy investigation brief</button>
  </section>`;
}

function Network({ data, params }) {
  const { nodes, edges } = data;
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
  const matches = useMemo(() => needle ? nodes.filter(n => [n.key, n.title, n.summary, ...Object.values(n.notes)]
    .some(text => text.toLowerCase().includes(needle))) : [], [nodes, needle]);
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
  if (!nodes.length) return html`<${Empty} data=${data} />`;
  const dates = nodes.map(n => n.day).sort();
  const fromCards = nodes.filter(n => n.source === 'Jira card').length;
  const sources = fromCards === nodes.length ? 'Jira cards' : fromCards ? 'Saved Jira history and ' + fromCards + ' from Jira cards' : 'Saved Jira history';
  return html`<p class="muted small">${nodes.length} completed · ${dates[0] === dates[dates.length - 1] ? dates[0] : dates[0] + ' – ' + dates[dates.length - 1]} · ${sources}</p>
    <div class="map-tools"><label>Find a ticket <input type="search" placeholder="Key, symptom or fix" value=${query}
      onInput=${e => setQuery(e.currentTarget.value)} /></label>
      <button class="btn" aria-label="Zoom out" disabled=${zoom <= .8} onClick=${() => setZoom(z => Math.max(.8, z - .25))}>−</button>
      <button class="btn" aria-label="Zoom in" disabled=${zoom >= 2} onClick=${() => setZoom(z => Math.min(2, z + .25))}>+</button>
      ${selected ? html`<a href="#/ticket-map">Show whole map</a>` : null}</div>
    ${needle ? html`<label>${matches.length} matches <select aria-label="Go to matching ticket" value="" onChange=${e => { if (e.currentTarget.value) location.hash = mapLink(e.currentTarget.value); }}>
      <option value="">Choose a ticket</option>${matches.map(n => html`<option value=${n.key}>${n.key} · ${n.title}</option>`)}
    </select></label>` : null}
    <div class="ticket-viewport" ref=${viewport} role="region" aria-label="Completed ticket network" tabindex="0">
      <div class="ticket-space" style=${{ width: worldWidth * zoom, height: height * zoom }}>
        <div class="ticket-world" style=${{ width: worldWidth, height, transform: 'scale(' + zoom + ')' }}>
          <svg aria-hidden="true" class="ticket-wires" width=${worldWidth} height=${height}>${edges.map(e => {
            const a = points.get(e.a), b = points.get(e.b);
            const direct = e.reasons.some(r => r.kind === 'Jira link');
            return html`<g class=${'map-wire' + (direct ? '' : ' inferred') + (e === edge ? ' active' : '')}
              onClick=${() => { location.hash = mapLink(e.a, e.b); }}>
              <line x1=${a.x} y1=${a.y} x2=${b.x} y2=${b.y} />
              <line class="map-hit" x1=${a.x} y1=${a.y} x2=${b.x} y2=${b.y} />
            </g>`;
          })}</svg>
          ${nodes.map(n => {
            const p = points.get(n.key);
            return html`<a key=${n.key} href=${mapLink(n.key)} class=${'map-dot' + (n === selected || n === peer ? ' chosen' : '') + ((needle && !matching.has(n.key)) || (selected && n !== selected && !neighbours.has(n.key)) ? ' subdued' : '')}
              style=${{ left: p.x, top: p.y, '--dot': p.color }} aria-label=${n.key + ' ' + n.title}
              aria-current=${n === selected ? 'true' : null} title=${n.title || n.key}><i></i><span>${n.key}<small>${n.title}</small></span></a>`;
          })}
        </div>
      </div>
    </div>
    <p class="muted small">Select a dot to recall the work or a line to compare tickets. Solid lines are Jira links. Dashed lines share technical evidence.</p>
    ${selected ? html`<${Investigation} selected=${selected} peer=${peer} edge=${peer ? edge : null} incident=${incident} />` : null}`;
}

export function TicketMapPage({ route }) {
  const res = useApi('/api/ticket-map');
  useEffect(() => { document.title = 'My ticket map · Chitragupta'; pageKeys.set({}); }, []);
  return html`<${Desk}><link rel="stylesheet" href="/app/ticket-map.css" /><${PageHead} title="My ticket map" /><${Load} res=${res.error ? { ...res, data: null } : res}>
    ${data => html`<${Network} data=${data} params=${route.params} />`}
  </${Load}></${Desk}>`;
}
