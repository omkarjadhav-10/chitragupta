// Knowledge → Database. Browse recorded tables, SQL and saved investigations locally. A record
// journey can contact the database only after plan review and an explicit protected action.
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from '/vendor/hooks.module.js';
import { html } from '../lib/html.js';
import { useApi, setParams, go, href, fmtDay, fmtTs, plural, api, runAction, toast } from '../lib/core.js';
import { Icon, Status, Empty, Load, TicketLink, DataTable, Diagram, Scroll, CodeBlock, Tabs, TabPanel, Dialog, Chip, CopyButton } from '../lib/ui.js';
import { EnvBar, FocusHeader, ContextActions, objRef, LiveRegion, announce } from '../lib/dbx.js';

function short(k) { return String(k || '').split('.').slice(-1)[0]; }
function col(ref) { return short(ref); }
// One pass to Mermaid entity codes (cut first, so no code is split); labels render as plain SVG text (strict, no HTML).
function lbl(s) { return '"' + String(s).replace(/[\u0000-\u001f\u007f]/g, ' ').slice(0, 80).replace(/["\[\]{}<>|#;]/g, (c) => '#' + c.charCodeAt(0) + ';') + '"'; }
// line style as well as colour: thick = sample matched, plain = partly matched, dotted = weak or not sampled
const ARROW = { sample_matched: ' ==>|', sample_partial: ' -->|', sample_weak: ' -.->|', not_sampled: ' -.->|' };

function graphSource(nodes, edges, focus) {
  const ids = new Map(nodes.map((key, index) => [key, 'n' + index]));
  const lines = ['flowchart LR'];
  ids.forEach((id, k) => lines.push('  ' + id + '[' + lbl(k) + ']'));
  edges.forEach((e) => lines.push('  ' + ids.get(e.from) + (ARROW[e.status] || ARROW.not_sampled) + lbl(col(e.from_col) + ' → ' + col(e.to_col)) + '| ' + ids.get(e.to)));
  if (focus) lines.push('  style ' + ids.get(focus) + ' stroke-width:3px');
  return lines.join('\n');
}

function LinkStatus({ l }) {
  const kind = { sample_matched: 'ok', sample_partial: 'warn' }[l.status] || 'off';
  const word = l.ratio != null ? l.label : 'Not sampled';
  return html`<${Status} kind=${kind}>${word}</${Status}>`;
}

function TableRef({ k }) {
  return html`<a class="mono small wrapname" title=${k} href=${dbHref({ table: k })}>${k}</a>`;
}

function LinksTable({ links, focus }) {
  if (!links.length) return html`<${Empty} title="No links recorded for this table yet" icon="db">Links appear when the QA link map samples them or when a session or code shows two tables joined.</${Empty}>`;
  return html`<${Scroll} label="Links"><table><caption class="sr">Links of ${focus}</caption>
    <thead><tr><th scope="col">From</th><th scope="col">To</th><th scope="col">QA sample</th><th scope="col">Tickets</th><th scope="col" class="hide-sm">Evidence</th></tr></thead>
    <tbody>${links.map((l, i) => html`<tr key=${i}>
      <td><${TableRef} k=${l.from} /><div class="muted small mono">${col(l.from_col)}</div></td>
      <td><${TableRef} k=${l.to} /><div class="muted small mono">${col(l.to_col)}</div></td>
      <td><${LinkStatus} l=${l} /><div class="muted small">${l.kind} · ${l.basis_label}</div></td>
      <td>${(l.tickets || []).map((k) => html`<${TicketLink} key=${k} k=${k} /> `)}</td><td class="hide-sm small">${l.evidence || ''}</td></tr>`)}</tbody></table></${Scroll}>`;
}

const COLS = [
  { id: 'name', label: 'Column', value: (c) => c.name, render: (c) => html`<span class="mono wrapname" title=${c.name}>${c.name}</span>` },
  { id: 'type', label: 'Type', value: (c) => c.type || '', render: (c) => html`<span class="mono small">${c.type || '—'}</span>` },
  { id: 'flags', label: 'Key', render: (c) => [c.pk || c.primary_key ? 'primary key' : '', c.fk || c.foreign_key ? 'foreign key' : '', c.phi || c.sensitive ? 'personal data' : ''].filter(Boolean).join(', ') || '—' },
  { id: 'null', label: 'Nullable', hideSm: true, render: (c) => (c.nullable == null ? '—' : c.nullable ? 'yes' : 'no') },
];

function dbHref(params) {
  return href('knowledge', '', { tab: 'db', ...params });
}

function QueryList({ table }) {
  return html`<section class="db-library-section">
    <h3>Saved queries <span class="muted small">${table.query_count}</span></h3>
    ${table.query_count > table.queries.length ? html`<p class="small muted">Showing the ${table.queries.length} most recent queries.</p>` : null}
    ${table.queries.map((q, i) => html`<details class="db-query" key=${q.ticket + q.id} open=${i === 0}>
      <summary><strong>${q.purpose || q.dialect || 'SQL query'}</strong> · ${q.ticket}${q.date ? ' · ' + fmtDay(q.date, true) : ''}</summary>
      <p class="small"><a href=${href('tickets', q.ticket, { tab: 'evidence', open: 'queries', item: 'q-' + q.id })}>Open query in ${q.ticket}</a></p>
      <${CodeBlock} code=${q.text} label=${q.dialect || 'SQL'} what="the query" />
    </details>`)}
  </section>`;
}

function Readers({ writers }) {
  const rows = [...writers.writes.map(w => ({ ...w, action: 'Writes' })), ...writers.reads.map(r => ({ ...r, action: 'Reads' }))];
  return html`<section class="db-library-section db-access"><h3>Who reads and writes it</h3>
    <${Scroll} label="Readers and writers"><table><caption class="sr">Readers and writers</caption>
      <thead><tr><th scope="col">Component</th><th scope="col">Access</th><th scope="col">Column</th><th scope="col">Tickets</th></tr></thead>
      <tbody>${rows.map((r, i) => html`<tr key=${i}><td class="mono small wrapname">${r.component || '—'}</td>
        <td>${r.action}${r.change ? ' (' + r.change + ')' : ''}</td><td class="mono small">${r.column || '—'}</td>
        <td>${r.tickets.map(k => html`<${TicketLink} key=${k} k=${k} /> `)}</td></tr>`)}</tbody>
    </table></${Scroll}>
  </section>`;
}

function Neighbourhood({ t, hops, show, setShow }) {
  return html`<section class="db-library-section">
    <div class="sec-head"><h3>Table links</h3><span class="grow"></span>
      <button type="button" class="btn" aria-expanded=${show} onClick=${() => { if (show && hops === 2) setParams({ hops: '' }); setShow(!show); }}>${show ? 'Hide diagram' : 'Show diagram'}</button>
    </div>
    ${show ? html`<div role="group" aria-label="How far to draw" class="seg">${[1, 2].map(n => html`
      <button key=${n} type="button" aria-pressed=${hops === n} onClick=${() => setParams({ hops: n === 2 ? '2' : '' })}>${n === 1 ? 'Direct links' : 'Two hops'}</button>`)}</div>
      <${Diagram} code=${graphSource(t.graph.nodes, t.graph.edges, t.key)} label=${'Links around ' + t.key}
        alt=${html`<${LinksTable} links=${t.graph.edges} focus=${t.key} />`} />
      <p class="muted small">Thick arrows indicate at least 80% of a QA sample matched. Plain arrows indicate 30% or more. Dotted links are weak or unsampled. Samples do not establish constraints.</p>` : null}
    <${LinksTable} links=${t.links} focus=${t.key} />
  </section>`;
}

function TablePanel({ p }) {
  const hops = p.hops === '2' ? 2 : 1;
  const [show, setShow] = useState(hops === 2);
  const res = useApi('/api/db/table?key=' + encodeURIComponent(p.table) + (hops === 2 ? '&hops=2' : ''));
  if (res.error?.status === 404) return html`<p>This table is unavailable or needs a schema name.
    <a href=${dbHref({ q: p.table, kind: 'table' })}>Find matching tables</a></p>`;
  return html`<${Load} res=${res} lines=${8}>${t => html`<div class="db-detail">
    <div class="sec-head"><h2 class="mono wrapname">${t.key}</h2>
      <span class="muted small">${[t.database === '?' ? '' : t.database, t.last_seen && 'Last seen ' + fmtDay(t.last_seen, true)].filter(Boolean).join(' · ')}</span><span class="grow"></span>
      <a class="btn" href=${dbHref({ q: t.key, kind: 'table' })}>Find related flows</a></div>
    ${t.purpose ? html`<p>${t.purpose} <span class="muted small">(Session summary)</span></p>` : null}
    ${t.tickets.length ? html`<div class="dbx-actions"><strong>Tickets</strong>${t.tickets.map(x => html`<${TicketLink} key=${x} k=${x} />`)}</div>` : null}
    ${t.writers.writes.length || t.writers.reads.length ? html`<${Readers} writers=${t.writers} />` : null}
    ${t.queries.length ? html`<${QueryList} table=${t} />` : null}
    ${t.links.length ? html`<${Neighbourhood} t=${t} hops=${hops} show=${show} setShow=${setShow} />` : null}
    ${t.key_columns.length || t.columns.length ? html`<section class="db-library-section"><h3>Columns</h3>
      ${t.connection ? html`<p class="muted small">${t.connection}${t.fetched_at ? ', read ' + fmtDay(String(t.fetched_at).slice(0, 10), true) : ''}</p>` : null}
      ${t.key_columns.length ? html`<div class="dbx-actions">Key columns ${t.key_columns.map(c => html`<code key=${c}>${c}</code>`)}</div>` : null}
      ${t.columns.length ? html`<${DataTable} columns=${COLS} rows=${t.columns} rowKey=${c => c.name} caption=${'Columns of ' + t.key} />` : null}
    </section>` : null}
    <p class="muted small">Only recorded evidence is shown. Dynamic SQL and other accesses may be missing.</p>
  </div>`}</${Load}>`;
}

// ------------------------------------------------------------------ the investigation workspace

const BASIS_KIND = { declared_metadata: 'ok', code_supported: 'ok', user_confirmed: 'info', observed_sample: 'info', inferred: 'off' };
function Basis({ b, label }) {
  return html`<span class=${'basis b-' + (b || 'inferred')}><${Status} kind=${BASIS_KIND[b] || 'off'} quiet=${true}>${label || 'Inferred'}</${Status}></span>`;
}

function States({ states }) {
  if (!states || !states.length) return null;
  return html`<ul class="dbx-states" aria-label="What needs attention">${states.map((s) => html`<li key=${s.id + s.text}>
    <details open=${s.id === 'permission_denied' || s.id === 'disconnected_source'}><summary><${Status} kind=${s.id === 'permission_denied' || s.id === 'disconnected_source' ? 'bad' : 'warn'}>${s.title}</${Status}></summary>
    <span>${s.text !== s.title ? String(s.text).replace(/[.]$/, '') + '. ' : ''}<strong>Next:</strong> ${s.next}</span></details></li>`)}</ul>`;
}

function ScopeDialog({ open, onClose, ws, states }) {
  return html`<${Dialog} open=${open} title="Environment and scope" onClose=${onClose}>
    <p class="small dbx-cov">${ws.coverage_line}</p>
    <${States} states=${states} />
    <p>Views read only the approved scope: connections with an explicit environment that the safety guard allows. ${ws.scope_note}</p>
    ${ws.connections.length ? html`<${Scroll} label="Approved connections"><table><caption class="sr">Approved connections</caption>
      <thead><tr><th scope="col">Connection</th><th scope="col">Environment</th><th scope="col">Engine</th><th scope="col">Schemas</th><th scope="col">Access</th></tr></thead>
      <tbody>${ws.connections.map((c) => html`<tr key=${c.id}><td class="mono">${c.id}</td><td>${c.env.toUpperCase()}</td><td>${c.engine || 'unknown'}</td>
        <td class="mono small wrapname">${c.schemas.join(', ') || 'unknown'}</td><td class="small">${c.authorization}</td></tr>`)}</tbody></table></${Scroll}>`
      : html`<p class="muted">No connection is approved.</p>`}
    ${ws.blocked.length ? html`<h3>Not in scope</h3><ul>${ws.blocked.map((b) => html`<li key=${b.id}><span class="mono">${b.id}</span>: ${b.reason}</li>`)}</ul>` : null}
    <p class="muted small">Scope comes from ${ws.scope_provenance}. Repositories: ${ws.repos.join(', ') || 'none selected'}.</p>
    <p><a class="btn" href=${href('settings', '', { group: 'connections' })}>Open settings</a></p></${Dialog}>`;
}

function Candidates({ p, matched }) {
  const res = useApi('/api/db/resolve?q=' + encodeURIComponent(p.q) + (p.kind ? '&kind=' + p.kind : ''), { live: false });
  const pick = c => go(dbHref({ start: c.kind === 'ticket' ? 'ticket:' + c.key : 'node:' + c.id }));
  return html`<${Load} res=${res} lines=${2}>${r => r.items.length ? html`<section class="dbx-cands" aria-live="polite">
    <h3>Start a flow</h3>
    ${r.page.total > 1 ? html`<p class="small muted">${plural(r.page.total, 'candidate')} · pick one (nothing is chosen for you).</p>` : null}
    <ul class="rlist">${r.items.map(c => html`<li key=${c.id || c.key}>
      <button type="button" class="btn quiet wrapname" title=${c.label} onClick=${() => pick(c)}>
        <span class="mono">${c.label}</span> <span class="muted small">${c.detail || ''}</span></button></li>`)}</ul>
    ${r.more_available ? html`<p>Showing the first ${r.items.length}. Narrow your search for more precise results.</p>` : null}
    </section>` : html`<p class="small muted" role="status">${matched ? 'No matching flow start. Recorded tables are available below.' : 'No matching flow start. Try a ticket key, table or API path.'}</p>`}</${Load}>`;
}

function TableList({ rows, total, links }) {
  const [limit, setLimit] = useState(8);
  return html`<section class="db-library-section">
    <div class="sec-head"><h3>Tables <span class="small muted">${rows.length === total ? total : rows.length + ' of ' + total}</span></h3>
      <span class="grow"></span>${links ? html`<a class="small" href=${dbHref({ view: 'map' })}>View relationship map</a>` : null}</div>
    ${rows.length ? html`<ul class="db-list">${rows.slice(0, limit).map(t => html`<li key=${t.key}>
      <a href=${dbHref({ table: t.key })}>
        <span><strong class="mono">${t.key}</strong>${t.db ? html`<small>${t.db}</small>` : null}</span>
        <span class="db-stats">
          ${t.queries ? html`<b>${plural(t.queries, 'query', 'queries')}</b>` : null}
          ${t.accesses ? html`<span>${plural(t.accesses, 'code reference')}</span>` : null}
          ${t.links ? html`<span>${plural(t.links, 'link')}</span>` : null}
          ${t.columns ? html`<span>Columns</span>` : null}
        </span>
      </a></li>`)}</ul>` : html`<p class="muted">${total ? 'No matching tables.' : 'No tables recorded yet. Tables appear as you work on tickets.'}</p>`}
    ${rows.length > limit ? html`<button type="button" class="btn quiet" onClick=${() => setLimit(limit + 30)}>Show more tables (${limit} of ${rows.length})</button>` : null}
  </section>`;
}

function FlowRows({ items }) {
  return html`<ul class="db-list">${items.map(x => html`<li key=${x.id}>
    <a href=${dbHref({ flow: x.id })}><span><strong>${x.title || x.id}</strong>
      <small>${[x.environment, x.updated_at && fmtDay(x.updated_at.slice(0, 10), true)].filter(Boolean).join(' · ')}</small></span>
      <span class="db-stats">${x.stale ? 'May be stale' : ''} ${x.version ? 'v' + x.version : ''}</span></a></li>`)}</ul>`;
}

function Saved({ p }) {
  const investigations = p.kind === 'investigations';
  const [history, setHistory] = useState([]);
  const cursor = history.at(-1) || '';
  const res = useApi((investigations ? '/api/db/investigations?' : '/api/db/flows?') +
    new URLSearchParams({ q: p.q || '', cursor }), { live: false });
  return html`<section class="db-library-section">
    <div class="sec-head"><h3>${investigations ? 'My investigations' : 'Saved flows'}</h3>
      <span class="grow"></span><a href=${dbHref()}>All tables</a></div>
    <${Load} res=${res} lines=${4}>${r => html`
      ${r.items.length ? html`<div class="dbx-actions">
        <span class="small muted" role="status">${r.page.offset + 1}–${r.page.offset + r.items.length} of ${r.page.total}</span>
        ${history.length ? html`<button type="button" class="btn" onClick=${() => setHistory(history.slice(0, -1))}>Previous</button>` : null}
        ${r.cursor ? html`<button type="button" class="btn" onClick=${() => setHistory([...history, r.cursor])}>Next</button>` : null}
      </div>` : html`<p class="muted">${p.q ? 'No matches. Try a shorter name or ticket key.' : 'Nothing saved here yet.'}</p>`}
      ${investigations ? html`<ul class="db-list">${r.items.map(x => html`<li key=${x.id}>
        <a href=${dbHref({ investigation: x.id })}><span><strong>${x.objective || x.flow || x.id}</strong>
          <small>${[x.ticket, x.flow, x.environment].filter(Boolean).join(' · ')}</small></span>
          <span class="db-stats">${x.last_state}</span></a></li>`)}</ul>` : html`<${FlowRows} items=${r.items} />`}
    `}</${Load}>
  </section>`;
}

function Library({ p, ws }) {
  const [text, setText] = useState(p.q || '');
  const kind = ['table', 'ticket', 'api', 'symbol', 'text', 'flows', 'investigations'].includes(p.kind) ? p.kind : '';
  // Restore a URL query before the field is interactive. A passive effect can erase the first input.
  useLayoutEffect(() => setText(p.q || ''), [p.q]);
  const saved = kind === 'flows' || kind === 'investigations';
  const tables = kind === '' || kind === 'table' || kind === 'text';
  const res = useApi(tables ? '/api/db?view=library' : null);
  const all = useMemo(() => {
    if (!res.data) return [];
    return res.data.databases.flatMap(db => db.schemas.flatMap(sc => sc.tables.map(t =>
      ({ ...t, db: db.name === '?' || db.name === 'Seen in code or sessions' ? '' : db.name }))))
      .sort((a, b) => b.queries - a.queries || b.accesses - a.accesses || b.links - a.links || a.key.localeCompare(b.key));
  }, [res.data]);
  const q = text.trim();
  const term = q.toLowerCase();
  const rows = !q ? all : all.filter(t => [t.key, t.db, t.label, t.purpose].some(v => v && v.toLowerCase().includes(term)))
    .sort((a, b) => Number(b.key === term) - Number(a.key === term));
  const submitted = p.q === q;
  const label = saved ? kind === 'flows' ? 'Find a saved flow by name or ticket' : 'Find an investigation by objective, flow, ticket or notes'
    : 'Find a table, ticket, API, symbol or file';
  const changeKind = e => {
    const next = e.currentTarget.value;
    setParams({ q, kind: next });
  };
  return html`<div class="dbx db-library">
    <form class="dbx-start" role="search" onSubmit=${e => { e.preventDefault(); setParams({ q, kind }); }}>
      <label for="dbx-q">${label}</label>
      <div class="dbx-row"><input id="dbx-q" type="search" value=${text} maxLength="200" onInput=${e => setText(e.currentTarget.value)}
        placeholder=${saved ? 'Name or ticket key' : 'shop.orders, ABC-1001, POST /orders'} autocomplete="off" />
        <label class="sr" for="dbx-kind">Kind</label>
        <select id="dbx-kind" value=${kind} onChange=${changeKind}>
          <option value="">All types</option><option value="table">Table</option><option value="ticket">Ticket</option>
          <option value="api">API operation</option><option value="symbol">Code symbol or file</option><option value="text">Words</option>
          <option value="flows">Saved flows</option><option value="investigations">My investigations</option>
        </select>
        <button type="submit" class="btn primary">Find</button>
      </div>
    </form>
    ${saved ? html`<${Saved} key=${kind + (p.q || '')} p=${p} />` : html`
      ${submitted && q ? html`<${Candidates} key=${kind + q} p=${p} matched=${tables && rows.length > 0} />` : null}
      <div class=${tables ? 'db-library-grid' : ''}>
        ${tables ? html`<${Load} res=${res} lines=${5}>${m => html`<${TableList} key=${q} rows=${rows} total=${all.length} links=${m.counts.links} />`}</${Load}>` : null}
        <${Load} res=${ws} lines=${3}>${({ data: w }) => html`<section class="db-library-section">
          <div class="sec-head"><h3>Saved flows <span class="muted small">${w.flow_count}</span></h3>
            <span class="grow"></span><a class="small" href=${dbHref({ kind: 'flows', q })}>${q ? 'Search flows' : 'View all'}</a></div>
          ${w.flows.length ? html`<${FlowRows} items=${w.flows.slice(0, 6)} />` : html`<p class="muted">Search for a ticket or API to explore its recorded flow.</p>`}
          <p><a href=${dbHref({ kind: 'investigations' })}>My investigations</a></p>
        </section>`}</${Load}>
      </div>`}
  </div>`;
}

function RelationshipMap() {
  const res = useApi('/api/db/graph');
  return html`<${Load} res=${res}>${({ graph }) => html`<h2>Table relationships</h2>
    <${Diagram} code=${graphSource(graph.nodes, graph.edges)} label="Map of linked tables"
      alt=${html`<${LinksTable} links=${graph.edges} focus="all tables" />`} />`}</${Load}>`;
}

// A step's place: its stage within its group (main path, a separate path restarting at 1, or unordered). Steps that
// share a stage have no evidenced order between them; the list index is never shown as a sequence.
function stageWord(s) {
  if (s.stage == null) return 'Unordered: ' + s.order_basis;
  return 'Stage ' + s.stage + ' of ' + (s.group_label || 'the flow') + (s.stage_shared ? ' (same stage, no order between them)' : '') + ' · ' + s.order_basis;
}
function edgeStage(e) { return e.stage == null ? 'unordered' : (e.group_label && e.group_label !== 'Main path' ? 'separate path, ' : '') + 'stage ' + e.stage; }

// The graph's rows: exactly the page's step edges (DBT-33) plus one "not recorded" row per unknown boundary step, each
// with its meaning, direction, basis, async flag and the database / service boundary it crosses.
const ASYNC_KINDS = { publishes: 1, consumes: 1 };
function graphRows(g, steps) {
  const node = (id) => g.nodes.find((n) => n.id === id) || { id, label: id, kind: '' };
  const side = (n) => (n.connection ? n.connection + ' (' + String(n.environment || '').toUpperCase() + ')' : n.kind === 'event' ? 'event' : 'service or code');
  const rows = g.edges.map((e) => {
    const s = steps.find((x) => x.id === e.step) || {};
    const a = node(e.source), b = node(e.target);
    const async = !!(s.async || ASYNC_KINDS[e.kind] || /event/i.test(e.transport || ''));
    const boundary = side(a) === side(b) ? 'within ' + side(a) : side(a) + ' → ' + side(b);
    return { id: e.id, step: e.step, stage: edgeStage(e), from: a, to: b, label: e.label, basis: e.basis, basis_label: e.basis_label || 'Inferred', async, boundary };
  });
  steps.filter((s) => s.kind === 'unknown_boundary' && !s.edge).forEach((s) => {
    const a = node((s.nodes || [])[0]);
    rows.push({ id: 'u-' + s.id, step: s.id, stage: 'unknown', from: a, to: { id: 'u-' + s.id, label: '? (not recorded)', kind: 'unknown' }, label: 'what happens next is not recorded', basis: 'inferred', basis_label: s.basis_label || 'Inferred', async: false, boundary: 'unknown boundary', unknown: true });
  });
  return rows;
}

// Mermaid source: nodes grouped by database connection / services / events (boundaries as boxes), line style as well
// as colour and a text label on every edge: solid = cited, thick = cited and asynchronous, dotted = inferred or unknown.
function stepGraph(g, rows) {
  const ids = {}, back = {};
  g.nodes.forEach((n, i) => { ids[n.id] = 'n' + i; back['n' + i] = n.id; });
  const short = (n) => String(n.label).replace(/\s*\([^)]*\)\s*$/, '');
  const shape = (n) => (n.kind === 'table' || n.kind === 'view' ? '[(' + lbl(short(n)) + ')]' : n.kind === 'event' ? '>' + lbl(n.label) + ']' : n.kind === 'api_operation' ? '([' + lbl(n.label) + '])' : '[' + lbl(n.label) + ']');
  const groups = {};
  g.nodes.forEach((n) => { const k = n.connection ? n.connection + ' · ' + String(n.environment || '').toUpperCase() + ' database' : n.kind === 'event' ? 'Events (asynchronous)' : 'Services and code'; (groups[k] = groups[k] || []).push(n); });
  const lines = ['flowchart LR'];
  Object.keys(groups).forEach((k, i) => { lines.push('  subgraph b' + i + '[' + lbl(k) + ']'); groups[k].forEach((n) => lines.push('    ' + ids[n.id] + shape(n))); lines.push('  end'); });
  rows.forEach((r, i) => {
    if (!ids[r.from.id]) return;
    if (r.unknown) { lines.push('  u' + i + '{{"?"}}'); lines.push('  ' + ids[r.from.id] + ' -.->|' + lbl('unknown: not recorded') + '| u' + i); return; }
    if (!ids[r.to.id]) return;
    const arrow = r.basis === 'inferred' ? ' -.->|' : r.async ? ' ==>|' : ' -->|';
    lines.push('  ' + ids[r.from.id] + arrow + lbl(r.stage + ': ' + r.label + ' · ' + (r.basis === 'inferred' ? 'inferred' : r.basis_label) + (r.async ? ' · async' : '')) + '| ' + ids[r.to.id]);
  });
  return { code: lines.join('\n'), back };
}

function GraphTable({ rows, onPick }) {
  return html`<${Scroll} label="Graph edges"><table><caption class="sr">The same edges as the step list, with direction, basis and boundary</caption>
    <thead><tr><th scope="col">Stage</th><th scope="col">From</th><th scope="col">Edge (opens its detail)</th><th scope="col">To</th><th scope="col">Basis</th><th scope="col">Boundary</th></tr></thead>
    <tbody>${rows.map((r) => html`<tr key=${r.id}><td class="small">${r.stage}</td><td class="wrapname" title=${r.from.label}>${r.from.label}</td>
      <td><button type="button" class="btn quiet wrapname" onClick=${() => onPick(r.step)}>${r.label}${r.async ? ' (async)' : ''}</button></td>
      <td class="wrapname" title=${r.to.label}>${r.to.label}</td><td>${r.basis === 'inferred' ? html`<em>${r.basis_label}</em>` : r.basis_label}</td>
      <td class="small wrapname">${r.boundary}</td></tr>`)}</tbody></table></${Scroll}>`;
}

// Confirm a column mapping the flow could not resolve: the protected db-mapping-confirm action (the same as
// `cli db map-confirm`). Self-reported evidence; every name must resolve to one object now or nothing is saved.
function MappingConfirm({ lineage }) {
  const first = (lineage || []).find((l) => l.transform_known === false) || (lineage || [])[0] || {};
  const [from, setFrom] = useState((first.from || []).join(', '));
  const [to, setTo] = useState((first.to || []).join(', '));
  const [via, setVia] = useState('');
  const [busy, setBusy] = useState(false);
  const list = (v) => v.split(',').map((x) => x.trim()).filter(Boolean);
  const save = (e) => {
    e.preventDefault();
    setBusy(true);
    runAction('db-mapping-confirm', { from: list(from), to: list(to), via: via.trim() }).then(
      (r) => { toast('Mapping recorded (' + r.basis + '): review a new plan to use it.', 'ok'); announce('Mapping recorded'); },
      (x) => { toast(x.message, 'bad'); announce('Not recorded: ' + x.message); }).finally(() => setBusy(false));
  };
  return html`<form class="dbx-mapform" onSubmit=${save}><h4>Confirm the mapping</h4>
    <p class="muted small">Name the columns as schema.table.column, comma-separated (1 to 8 each side). This records what you confirm; nothing is queried.</p>
    <p><label for="dbx-map-from">From</label> <input id="dbx-map-from" value=${from} onInput=${(x) => setFrom(x.currentTarget.value)} /></p>
    <p><label for="dbx-map-to">To</label> <input id="dbx-map-to" value=${to} onInput=${(x) => setTo(x.currentTarget.value)} /></p>
    <p><label for="dbx-map-via">Via event field (optional)</label> <input id="dbx-map-via" value=${via} placeholder="OrderCancelled.orderRef" onInput=${(x) => setVia(x.currentTarget.value)} /></p>
    <p><button type="submit" class="btn" disabled=${busy || !list(from).length || !list(to).length}>${busy ? 'Saving…' : 'Confirm mapping'}</button></p></form>`;
}

function StepDetail({ s, gaps, onClose, nodes, conns, focus }) {
  const ref = useRef(null);
  useEffect(() => { if (s && focus && ref.current) ref.current.focus(); }, [s && s.id, focus]);
  if (!s) return null;
  const mine = gaps.filter((g) => (s.gaps || []).indexOf(g.id) >= 0);
  const objs = (s.nodes || []).map((id) => (nodes || []).find((n) => n.id === id)).filter((n) => n && /^o_/.test(n.id) && n.connection);
  return html`<aside class="dbx-detail" aria-label=${'Step detail: ' + s.label} tabindex="-1" id="dbx-detail" ref=${ref}>
    <div class="sec-head"><h3>${s.kind_label}</h3><span class="grow"></span><button type="button" class="btn quiet" onClick=${onClose}>Close</button></div>
    <p class="wrapname">${s.label}</p>
    ${objs.map((n) => html`<div key=${n.id} class="dbx-actions"><span class="mono small wrapname" title=${n.label}>${n.label}</span>
      <${ContextActions} obj=${objRef(n)} conns=${conns} /></div>`)}
    <dl class="kv"><dt>Basis</dt><dd><${Basis} b=${s.basis} label=${s.basis_label} /></dd>
      <dt>Order</dt><dd>${stageWord(s)}</dd>
      <dt>Path</dt><dd>${s.path_known ? s.path : 'not distinguished (main path assumed)'}${s.async ? ' · asynchronous' : ''}</dd>
      ${s.columns && s.columns.length ? html`<dt>Columns</dt><dd class="mono small">${s.columns.join(', ')}</dd>` : null}
      ${s.edge ? html`<dt>Edge</dt><dd class="mono small">${s.edge}</dd>` : null}</dl>
    <h4>Citations</h4>
    ${s.evidence.length ? html`<ul class="dbx-ev">${s.evidence.map((v) => html`<li key=${v.id}><span class="wrapname">${v.text}</span>
      <div class="muted small">${v.basis_label} · ${v.validation === 'validated' ? 'references checked' : 'not checked'}${v.content_hash ? ' · file ' + v.content_hash : ''}</div></li>`)}</ul>`
      : html`<p class="muted">No citation: this step is inferred.</p>`}
    ${s.lineage.length ? html`<h4>Column lineage</h4><ul>${s.lineage.map((l, i) => html`<li key=${i} class="small"><span class="mono">${l.from.join(', ')}</span> → <span class="mono">${l.to.join(', ')}</span>: ${l.transform} (${l.transport}, ${l.basis_label})</li>`)}</ul>` : null}
    ${mine.length ? html`<h4>Gaps</h4><ul>${mine.map((g) => html`<li key=${g.id} class="small"><strong>${g.label}</strong>: ${g.text} <em>Next:</em> ${g.next}</li>`)}</ul>` : null}
    ${mine.some((g) => g.kind === 'mapping_unresolved') ? html`<${MappingConfirm} key=${s.id} lineage=${s.lineage} />` : null}
  </aside>`;
}

function groupsOf(steps) {
  const out = [];
  steps.forEach((s) => { const g = s.group_label || 'Steps'; if (!out.length || out[out.length - 1].label !== g) out.push({ label: g, steps: [] }); out[out.length - 1].steps.push(s); });
  return out;
}

function ExplainFlow({ f, sel, setSel, conns, setTab }) {
  const [graph, setGraph] = useState(false);
  const [jump, setJump] = useState(0);  // bumps when the graph or its table opens a step: focus moves to its detail
  const steps = f.items;
  const d = f.data;
  const cur = steps.find((s) => s.id === sel);
  const rows = useMemo(() => graphRows(d.graph, steps), [f]);
  const gsrc = useMemo(() => stepGraph(d.graph, rows), [rows]);
  const pick = (id) => { setSel(id); setJump((n) => n + 1); };
  const nodeClick = (ev) => {  // a click on a drawn node opens the first step that stands on it
    const g = ev.target.closest && ev.target.closest('g.node');
    const m = g && /(?:^|-)(n\d+)(?:-|$)/.exec(g.id || '');
    const nid = m && gsrc.back[m[1]];
    const s = nid && steps.find((x) => (x.nodes || []).indexOf(nid) >= 0);
    if (s) pick(s.id);
  };
  return html`<div class="dbx-flow">
    <${FocusHeader} f=${f} onEvidence=${() => setTab('evidence')} onPlan=${() => setTab('journey')} />
    <p class="dbx-scope"><strong>Scope:</strong> ${d.scope_line} · <span class="muted">${d.label}</span></p>
    <${States} states=${f.states} />
    <p class="muted small">Numbers are stages ordered by evidence: steps sharing a number have no order between them, and a separate path starts again at 1.</p>
    ${groupsOf(steps).map((g) => html`<section key=${g.label} aria-label=${g.label}><h3 class="small">${g.label}</h3>
    <ol class="dbx-steps" aria-label=${'Steps: ' + g.label}>${g.steps.map((s) => html`<li key=${s.id} class=${'dbx-step k-' + s.kind + (s.id === sel ? ' on' : '')}>
      <button type="button" class="dbx-stepbtn" aria-expanded=${s.id === sel ? 'true' : 'false'} aria-controls="dbx-detail" onClick=${() => setSel(s.id === sel ? '' : s.id)}>
        <span class="dbx-n" title=${stageWord(s)}>${s.stage != null ? s.stage + '.' : '–'}</span>
        <span class="dbx-what"><span class="dbx-kind">${s.kind_label}</span><span class="wrapname" title=${s.label}>${s.label}</span>
          ${s.async ? html`<${Chip}>async</${Chip}>` : null}${s.path_known ? html`<${Chip}>${s.path}</${Chip}>` : null}${s.stage_shared ? html`<${Chip}>same stage</${Chip}>` : null}${s.stage == null ? html`<${Chip}>unordered</${Chip}>` : null}</span>
        <${Basis} b=${s.basis} label=${s.basis_label} /></button></li>`)}</ol></section>`)}
    ${f.more_available ? html`<p class="muted small">More steps are available: open the flow with the CLI (cli db flow) or narrow the start.</p>` : null}
    <${StepDetail} s=${cur} gaps=${d.gaps} onClose=${() => setSel('')} nodes=${d.graph.nodes} conns=${conns} focus=${jump} />
    <h3>Gaps and next evidence</h3>
    ${d.gaps.length ? html`<ul class="dbx-gaps">${d.gaps.map((g) => html`<li key=${g.id}><strong>${g.label}</strong>: ${g.text} <span class="muted"><strong>Next:</strong> ${g.next}</span></li>`)}</ul>` : html`<p class="muted">No gap recorded for these steps; static analysis may still miss dynamic SQL.</p>`}
    <div class="sec-head"><h3>Graph</h3><span class="grow"></span>
      <button type="button" class="btn" aria-expanded=${graph ? 'true' : 'false'} aria-controls="dbx-graph" onClick=${() => setGraph(!graph)}>${graph ? 'Hide graph' : 'Expand relevant graph'}</button></div>
    <div id="dbx-graph">${graph ? (rows.length ? html`<div onClick=${nodeClick}><${Diagram} code=${gsrc.code} label="The flow's objects and edges, grouped by database connection and service"
        alt=${html`<${GraphTable} rows=${rows} onPick=${pick} />`} /></div>
      <p class="muted small">Boxes group objects by database connection, services and events. Solid arrow: cited (catalog, code, sample or your confirmation) · thick: cited and asynchronous (an event) · dotted: inferred or not recorded (?). Every arrow is labelled with its stage, meaning and basis; "Show as text" lists the same edges as a table whose buttons open each step's detail. Clicking a box opens its first step.</p>`
      : html`<p class="muted">This page of steps stands on no recorded edge (entry points and unknown boundaries only): the step list above is the whole recorded story. Next: open the Evidence tab or widen the start.</p>`) : null}</div></div>`;
}

// ------------------------------------------------------------------ record journey (D2)

const OBS_KIND = { observed: 'ok', truncated: 'warn', not_observed_in_scope: 'info', mapping_unresolved: 'warn', not_queried: 'off', permission_denied: 'bad', failed: 'bad' };
const JOB_KIND = { completed: 'ok', partial: 'warn', cancelled: 'off', timed_out: 'warn', revoked: 'bad', failed: 'bad' };
// The specific next step of each job state and observation status (DB-23): shown when the record names none.
const JOB_NEXT = {
  queued: 'Wait for the runner to pick it up; this page only reads the job record. You can cancel it.',
  running: 'Wait: reads go out within the reviewed plan only. Cancel stops further reads.',
  cancel_requested: 'Wait for the runner to stop; a read already sent may still finish at the provider.',
  cancelled: 'Answered steps are kept. Review a new plan to trace again.',
  timed_out: 'The overall deadline passed; the provider query may still have finished. Review a new plan, with fewer steps if needed.',
  completed: 'Read the observations below; steps not observed are not data loss.',
  partial: 'Some steps were answered; see each step for why the others were not.',
  failed: 'Nothing was answered; see the reason, then review a new plan.',
  revoked: 'The access scope changed during the run: nothing was published. Check the scope, then review a new plan.',
};
const OBS_NEXT = {
  observed: 'A bounded observation (at most the plan\'s row limit): compare it with the other steps and their times.',
  not_observed_in_scope: 'No matching record within this query scope and time: check again later (eventual consistency) or inspect the consumer\'s evidence.',
  mapping_unresolved: 'The mapping to this step is incomplete: confirm the column mapping, then review a new plan.',
  not_queried: 'Not part of what ran: review a new plan for this step.',
  permission_denied: 'Ask for read access on this connection; it is checked again at the next refresh.',
  failed: 'The read failed; review a new plan to try again.',
  truncated: 'More rows matched than the limit: narrow the key.',
};

// The key form: environment (approved connections only, blocked ones with their reason), start object, every key
// field. Typed values stay in component state through errors and refreshes; they go only into the POST body.
function TraceForm({ src, onPlan, formFocus }) {
  const spec = useApi('/api/db/plan?' + (src.flow ? 'flow=' + encodeURIComponent(src.flow) : 'start=' + encodeURIComponent(src.start)), { live: false });
  useEffect(() => {  // "Review trace plan" from the focus header: focus the form's first control once it is there
    if (!formFocus || !spec.data) return;
    const el = document.getElementById('dbx-env') || document.getElementById('dbx-obj');
    if (el) el.focus();
  }, [formFocus, !!spec.data]);
  const [env, setEnv] = useState('');
  const [obj, setObj] = useState('');
  const [keyVals, setKeyVals] = useState({});
  const [objective, setObjective] = useState('');
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);
  return html`<${Load} res=${spec} lines=${3}>${(e) => {
    const d = e.data;
    const envs = d.environments;
    const curEnv = env || (envs.length === 1 ? envs[0].env : '');
    const objs = d.objects.filter((o) => !curEnv || o.environment === curEnv);
    const cur = objs.find((o) => o.id === obj) || (objs.length === 1 ? objs[0] : null);
    const review = (ev) => {
      ev.preventDefault();
      if (!cur || !curEnv) { setErr({ error: 'Pick the environment and the start object.' }); return; }
      setBusy(true); setErr(null);
      const body = { env: curEnv, object: cur.id, key: keyVals, objective: objective || undefined };
      if (src.flow) body.flow = src.flow; else body.start = src.start;
      runAction('db-plan', body).then((plan) => { setBusy(false); onPlan(plan); announce('Trace plan ready for review: nothing has been queried.'); }, (x) => {
        setBusy(false);
        setErr({ error: x.message, field: x.fields || null });
        announce('Not planned: ' + x.message);
        const m = x.message.match(/missing (\w+)|^(\w+) is a /) || [];
        const el = (m[1] || m[2]) && document.getElementById('dbx-key-' + (m[1] || m[2]));
        if (el) el.focus();  // the typed values stay as they are: nothing in the form is reset by an error
      });
    };
    return html`<form class="dbx-start" onSubmit=${review} aria-describedby="dbx-trace-note">
      <p id="dbx-trace-note" class="muted small">${d.history_note} ${d.capabilities.text}</p>
      ${envs.length ? html`<label for="dbx-env">Environment</label>
        <select id="dbx-env" value=${curEnv} onChange=${(x) => { setEnv(x.currentTarget.value); setObj(''); }}>
          ${envs.length > 1 ? html`<option value="">Choose…</option>` : null}
          ${envs.map((x) => html`<option key=${x.env} value=${x.env}>${x.env.toUpperCase()} (${x.connections.join(', ')})</option>`)}</select>`
        : html`<p><${Status} kind="warn">No approved connection</${Status}> This flow touches no connection you may read.</p>`}
      ${d.blocked.length ? html`<details class="small"><summary>Not available (${d.blocked.length})</summary><ul>${d.blocked.map((b) => html`<li key=${b.id}><span class="mono">${b.id}</span>: ${b.reason}</li>`)}</ul></details>` : null}
      <label for="dbx-obj">Start object</label>
      <select id="dbx-obj" value=${cur ? cur.id : ''} onChange=${(x) => setObj(x.currentTarget.value)}>
        ${objs.length !== 1 ? html`<option value="">Choose…</option>` : null}
        ${objs.map((o) => html`<option key=${o.id} value=${o.id} disabled=${!o.fields.length}>${o.label}${o.fields.length ? '' : ' (' + o.reason + ')'}</option>`)}</select>
      ${cur ? html`<fieldset><legend>Key of ${cur.label} (every field, tenant included)</legend>
        ${cur.fields.map((fl) => html`<div key=${fl.name} class="dbx-row"><label for=${'dbx-key-' + fl.name}>${fl.name} <span class="muted small">${fl.type}</span></label>
          <input type="text" id=${'dbx-key-' + fl.name} autocomplete="off" spellcheck="false" value=${keyVals[fl.name] || ''}
            onInput=${(x) => { const v = x.currentTarget.value; setKeyVals((k) => ({ ...k, [fl.name]: v })); }} /></div>`)}</fieldset>` : null}
      <label for="dbx-objective">Objective (optional)</label>
      <input type="text" id="dbx-objective" value=${objective} onInput=${(x) => setObjective(x.currentTarget.value)} placeholder="What should this trace answer?" />
      ${err ? html`<p role="alert"><${Status} kind="bad">Not planned</${Status}> ${err.error}</p>` : null}
      <p><button type="submit" class="btn primary" disabled=${busy || !cur}>${busy ? 'Reviewing…' : 'Review trace plan'}</button></p></form>`;
  }}</${Load}>`;
}

// The reviewed plan: targets, columns, predicates (values masked), limits, coverage, data handling, transport.
function PlanReview({ plan, onRun, busy }) {
  const d = plan.data;
  const l = d.limits;
  return html`<section class="card" aria-labelledby="dbx-plan-h"><h3 id="dbx-plan-h">Review trace plan</h3>
    <p>${d.flow.title} · ${plan.environment} · ${d.connections.join(', ')} · start ${d.start.object_label} by ${d.start.fields.join(', ')} (values not shown)</p>
    <${Scroll} label="Planned reads"><table><caption class="sr">Planned reads</caption>
      <thead><tr><th scope="col">#</th><th scope="col">Target</th><th scope="col">Columns</th><th scope="col">Where</th><th scope="col">Limit</th><th scope="col">Status</th></tr></thead>
      <tbody>${plan.items.map((s) => html`<tr key=${s.id}><td>${s.n}</td><td class="wrapname">${s.object_label}<div class="muted small">${s.mapping || ''}${s.basis_label ? ' · ' + s.basis_label : ''}</div></td>
        <td class="mono small wrapname">${(s.columns || []).join(', ') || '—'}</td><td class="mono small">${s.predicate_shape || '—'}</td><td>${s.limit || '—'}</td>
        <td><${Status} kind=${s.status === 'planned' ? 'ok' : 'warn'}>${s.status_label}</${Status}>${s.reason ? html`<div class="small">${s.reason}</div>` : null}</td></tr>`)}</tbody></table></${Scroll}>
    <dl class="kv"><dt>Limits</dt><dd>${l.rows_per_step} rows per step · ${l.queries} queries · ${l.concurrent} at a time · ${l.statement_timeout_s} s per statement · ${l.deadline_s} s overall · ${Math.round(l.value_bytes / 1024)} KiB of values</dd>
      <dt>Coverage estimate</dt><dd>${d.coverage_estimate}</dd>
      <dt>Provider limits</dt><dd>${d.capabilities.text}</dd>
      <dt>Data handling</dt><dd>${d.data_handling.text}${d.data_handling.retained.length ? ' Kept: ' + d.data_handling.retained.map((x) => x.step + ' (' + x.columns.join(', ') + ')').join('; ') + '.' : ''}</dd>
      <dt>Retention</dt><dd>${d.retention} ${d.key_note}</dd>
      <dt>Transport</dt><dd>${d.transport_disclosure}</dd>
      <dt>Fingerprint</dt><dd class="mono small">${d.fingerprint}</dd></dl>
    ${d.runnable ? html`<p><button type="button" class="btn primary" disabled=${busy} onClick=${() => onRun(plan)}>${busy ? 'Starting…' : 'Run trace'}</button>
        <span class="muted small"> Uses AI tokens for ${plural(d.queries_planned, 'planned read')}. Changes require a new review.</span></p>`
      : html`<p class="muted">${d.key_kept ? 'Nothing in this plan can be queried; see each step.' : 'The key is no longer kept: review the plan again with the key.'}</p>`}</section>`;
}

// One poller per job: reads /api/db/job (a read: it never enqueues) until the job reaches a terminal state.
function JobProgress({ jobId, onDone }) {
  const [job, setJob] = useState(null);
  const [cancelling, setCancelling] = useState(false);
  useEffect(() => {
    let stop = false, timer = 0;
    const tick = () => api('/api/db/job?id=' + encodeURIComponent(jobId)).then((j) => {
      if (stop) return;
      setJob(j);
      if (j.data.terminal) onDone(j); else timer = setTimeout(tick, 1500);
    }, () => { if (!stop) timer = setTimeout(tick, 4000); });
    tick();
    return () => { stop = true; clearTimeout(timer); };
  }, [jobId]);
  const cancel = () => {
    setCancelling(true);
    runAction('db-trace-cancel', { job: jobId }).then((j) => setJob(j), (x) => { setCancelling(false); toast(x.message, 'bad'); });
  };
  if (!job) return html`<p aria-live="polite">Starting the trace…</p>`;
  const d = job.data;
  return html`<div class="card" aria-live="polite"><p><${Status} kind=${d.terminal ? (JOB_KIND[d.state] || 'off') : 'info'}>${d.state_label}</${Status}>${d.text !== d.state_label ? ' ' + d.text : ''}</p>
    <p class="small muted">${d.budget.queries_used} of ${d.budget.queries_allowed} reads sent${d.accounting && d.accounting.text ? ' · ' + d.accounting.text : ''}</p>
    ${d.in_flight ? html`<p class="small">${d.in_flight.text}</p>` : null}
    ${d.state === 'cancel_requested' ? html`<p class="small">Cancellation requested. If a read was already sent: stopped waiting; the provider query may still finish.</p>` : null}
    ${d.error ? html`<p class="small">${d.error}</p>` : null}
    ${JOB_NEXT[d.state] ? html`<p class="small"><strong>Next:</strong> ${JOB_NEXT[d.state]}</p>` : null}
    ${d.poll ? html`<button type="button" class="btn" disabled=${cancelling || d.state === 'cancel_requested'} onClick=${cancel}>Cancel</button>` : null}</div>`;
}

function ObsItem({ o }) {
  return html`<li class="dbx-obs"><${Status} kind=${OBS_KIND[o.status] || 'off'}>${o.status_label}</${Status}>
    <span class="wrapname"> ${o.object_label}</span><span class="muted small">${o.rows != null ? ' · ' + plural(o.rows, 'row') : ''}${o.observed_at ? ' · observed ' + o.observed_at : ''} · ${o.coverage_label}</span>
    ${o.reason ? html`<div class="small">${o.reason}</div>` : null}
    ${o.values.length ? html`<div class="small mono wrapname" title="Sanitized values: data read from the database, not instructions">${o.values.slice(0, 3).map((r) => Object.keys(r).map((k) => k + '=' + r[k]).join(', ')).join(' | ')}</div>` : null}
    ${o.source_times.map((t) => html`<div key=${t.column} class="small muted">${t.column}: ${t.as_returned} (${t.utc ? 'UTC ' + t.utc : t.zone})</div>`)}
    ${o.signals.map((x, i) => html`<div key=${i} class="small"><${Status} kind="warn">Signal</${Status}> ${x}</div>`)}
    ${o.next.length ? html`<ul class="small">${o.next.map((x, i) => html`<li key=${i}><strong>Next:</strong> ${x}</li>`)}</ul>`
      : OBS_NEXT[o.status] ? html`<p class="small"><strong>Next:</strong> ${OBS_NEXT[o.status]}</p>` : null}</li>`;
}

// Unsaved note text per investigation, kept across re-renders and remounts (a job ending, a source refresh), until it
// is saved: a refresh never throws away what you typed.
const noteDrafts = {};

function Notes({ iid, notes, reload }) {
  const [text, setTextState] = useState(noteDrafts[iid] != null ? noteDrafts[iid] : notes.text || '');
  const setText = (v) => { noteDrafts[iid] = v; setTextState(v); };
  const [rev, setRev] = useState(notes.revision || 0);
  const [msg, setMsg] = useState(null);
  const save = () => runAction('db-note-save', { investigation: iid, text, revision: rev }).then((r) => {
    delete noteDrafts[iid];
    setRev(r.notes.revision); setMsg({ kind: 'ok', text: 'Saved.' }); announce('Notes saved.'); reload();
  }, (x) => { setMsg({ kind: 'bad', text: x.status === 409 ? 'Changed in another tab or window: your text is kept here. Save again to replace the newer notes, or reload the page to see them.' : x.message, conflict: x.status === 409 }); announce('Notes not saved.'); });
  return html`<section aria-labelledby="dbx-notes-h"><h3 id="dbx-notes-h">Your notes</h3>
    <label class="sr" for="dbx-notes">Notes</label>
    <textarea id="dbx-notes" rows="4" style="width:100%" value=${text} onInput=${(e) => setText(e.currentTarget.value)}></textarea>
    <p><button type="button" class="btn" onClick=${() => (msg && msg.conflict ? api('/api/db/investigation?id=' + iid).then((v) => { setRev(v.data.notes.revision); setMsg(null); }) : save())}>${msg && msg.conflict ? 'Keep my text, take the new revision' : 'Save notes'}</button>
      ${msg ? html`<span role="status"> <${Status} kind=${msg.kind}>${msg.kind === 'ok' ? 'Saved' : 'Not saved'}</${Status}> ${msg.text}</span>` : null}</p></section>`;
}

function Handoff({ iid }) {
  const res = useApi('/api/db/handoff?id=' + encodeURIComponent(iid), { live: false });
  const [draft, setDraft] = useState(null);
  const [err, setErr] = useState('');
  const act = (body) => runAction('db-handoff-save', { investigation: iid, ...body }).then(() => { setErr(''); res.reload(); }, (x) => setErr(x.message));
  return html`<section aria-labelledby="dbx-ho-h"><h3 id="dbx-ho-h">Handoff draft</h3><${Load} res=${res} lines=${3}>${(e) => {
    const d = e.data;
    const ed = d.edited || { text: '', revision: 0 };
    const shown = draft != null ? draft : (ed.text || (d.generated ? d.generated.text : d.preview));
    return html`<p class="muted small">${d.notice}</p>
      ${d.source_changed ? html`<p><${Status} kind="warn">Source evidence changed</${Status}> ${d.source_changed_text}; your text is kept.</p>` : null}
      <label class="sr" for="dbx-ho">Handoff text</label>
      <textarea id="dbx-ho" rows="10" style="width:100%" value=${shown} onInput=${(x) => setDraft(x.currentTarget.value)}></textarea>
      ${err ? html`<p role="alert"><${Status} kind="bad">Not saved</${Status}> ${err}</p>` : null}
      <p><button type="button" class="btn" onClick=${() => act({ regenerate: true })}>Regenerate from evidence</button>
        <button type="button" class="btn" disabled=${draft == null} onClick=${() => act({ text: draft, revision: ed.revision || 0 }).then(() => setDraft(null))}>Save my edit</button>
        <${CopyButton} text=${d.copy_text} label="Copy (redacted)" what="the handoff draft" /></p>`;
  }}</${Load}></section>`;
}

// Link the investigation to one of your tickets, or unlink it: the protected db-investigation-attach action.
function TicketAttach({ iid, ticket, reload }) {
  const [key, setKey] = useState('');
  const [busy, setBusy] = useState(false);
  const save = (t) => {
    setBusy(true);
    runAction('db-investigation-attach', { investigation: iid, ticket: t }).then((r) => {
      toast(r.ticket ? 'Linked to ' + r.ticket : 'Unlinked from its ticket', 'ok'); setKey(''); reload();
    }, (x) => toast(x.message, 'bad')).finally(() => setBusy(false));
  };
  return html`<form class="dbx-attach" onSubmit=${(e) => { e.preventDefault(); if (key.trim()) save(key.trim().toUpperCase()); }}>
    <p><strong>Ticket:</strong> ${ticket ? html`<${TicketLink} k=${ticket} />` : html`<span class="muted">not linked</span>`}
      ${ticket ? html` <button type="button" class="btn quiet" disabled=${busy} onClick=${() => save(null)}>Unlink</button>` : null}</p>
    <p><label for=${'dbx-att-' + iid}>${ticket ? 'Link to another ticket' : 'Link to one of your tickets'}</label>
      <input id=${'dbx-att-' + iid} value=${key} placeholder="ABC-1234" maxlength="40" onInput=${(e) => setKey(e.currentTarget.value)} />
      <button type="submit" class="btn" disabled=${busy || !key.trim()}>Link</button></p></form>`;
}

function Investigation({ iid }) {
  const res = useApi('/api/db/investigation?id=' + encodeURIComponent(iid));
  return html`<${Load} res=${res} lines=${5}>${(v) => {
    const d = v.data;
    const byRun = {};
    v.items.forEach((o) => { (byRun[o.run] = byRun[o.run] || []).push(o); });
    return html`<section aria-labelledby="dbx-inv-h"><h3 id="dbx-inv-h" class="wrapname">${d.objective}</h3>
      <div class="dbx-focus" aria-label="Focus"><p><strong>Last observed:</strong> ${d.focus.last_observed}</p>
        <p><strong>Unresolved:</strong> ${d.focus.unresolved}</p><p><strong>Next:</strong> ${d.focus.next}</p></div>
      ${d.runs.slice().reverse().map((r) => html`<div key=${r.n} class="card"><p><${Status} kind=${JOB_KIND[r.state] || 'off'}>Run ${r.n}: ${r.state_label}</${Status}>
          <span class="small muted"> window ${r.window.from || '—'} to ${r.window.to || '—'}</span></p>
        ${r.in_flight ? html`<p class="small">${r.in_flight.text}</p>` : null}
        <ul class="rlist">${(byRun[r.n] || []).map((o) => html`<${ObsItem} key=${o.id} o=${o} />`)}</ul></div>`)}
      ${v.more_available ? html`<p class="muted small">Older runs: cli db investigation ${iid} --cursor …</p>` : null}
      ${d.runs.length ? html`<p class="muted small">${d.runs[d.runs.length - 1].window.note}</p>` : html`<p class="muted">No run yet.</p>`}
      ${d.changes.length ? html`<h4>Between real observations</h4><ul class="small">${d.changes.map((c, i) => html`<li key=${i}>${c.kind === 'first_observed' ? c.text : c.object_label + '.' + c.column + ': ' + c.before.value + ' (run ' + c.before.run + ') → ' + c.after.value + ' (run ' + c.after.run + ')'}</li>`)}</ul>` : null}
      <${TicketAttach} key=${'t' + iid} iid=${iid} ticket=${d.ticket} reload=${res.reload} />
      <${Notes} key=${iid} iid=${iid} notes=${d.notes} reload=${res.reload} />
      <${Handoff} key=${'h' + iid} iid=${iid} /></section>`;
  }}</${Load}>`;
}

function RecordJourney({ f, p, formFocus }) {
  const src = p.flow ? { flow: p.flow } : { start: p.start };
  const [plan, setPlan] = useState(null);
  const [job, setJob] = useState('');
  const [busy, setBusy] = useState(false);
  const [iid, setIid] = useState('');
  const [ended, setEnded] = useState(0);  // bumps when a job ends: the investigation is read again (once)
  const mine = useApi('/api/db/investigations');
  const ctx = useApi(iid ? '/api/db/context?investigation=' + iid : null, { live: false });
  const run = (pl) => {
    setBusy(true);
    runAction('db-trace-run', { plan: pl.id, fingerprint: pl.data.fingerprint }).then((j) => { setBusy(false); setJob(j.id); setIid(j.data.investigation || ''); announce('Trace started: ' + j.data.state_label); }, (x) => { setBusy(false); toast(x.message, 'bad'); announce('Not started: ' + x.message); });
  };
  const list = mine.data ? mine.data.items.filter((x) => (x.flow_id ? x.flow_id === f.id : x.flow === f.data.title)) : [];
  return html`<div>
    <p class="lede">Review a plan for one record. Only Run trace contacts the database and may use AI tokens.</p>
    ${ctx.data && ctx.data.data.database_context ? html`<div class="dbx-focus" aria-live="polite"><p><strong>Last observed:</strong> ${ctx.data.data.database_context.last_evidenced_step || 'nothing yet'}</p>
      <p><strong>Unresolved:</strong> ${ctx.data.data.database_context.largest_gap || 'none recorded'}</p><p><strong>Next:</strong> ${ctx.data.data.database_context.next_action || '—'}</p></div>` : null}
    ${list.length ? html`<label for="dbx-inv">Your investigations of this flow</label> <select id="dbx-inv" value=${iid} onChange=${(e) => setIid(e.currentTarget.value)}>
      <option value="">New trace</option>${list.map((x) => html`<option key=${x.id} value=${x.id}>${x.objective} (${x.runs} run${x.runs === 1 ? '' : 's'}, ${x.last_state})</option>`)}</select>` : null}
    <${TraceForm} key=${src.flow || src.start} src=${src} formFocus=${formFocus} onPlan=${(pl) => { setPlan(pl); setJob(''); }} />
    ${plan ? html`<${PlanReview} plan=${plan} busy=${busy} onRun=${run} />` : null}
    ${job ? html`<${JobProgress} key=${job} jobId=${job} onDone=${(j) => { announce('Trace ended: ' + j.data.state_label); mine.reload(); setIid(j.data.investigation || iid); setEnded((n) => n + 1); ctx.reload(); }} />` : null}
    ${iid ? html`<${Investigation} key=${iid + job + ended} iid=${iid} />` : null}</div>`;
}

function Passport({ id, conns }) {
  const res = useApi('/api/db/passport?id=' + encodeURIComponent(id));
  return html`<${Load} res=${res} lines=${6}>${(e) => { const p = e.data;
    const obj = { id: e.id || id, connection: p.display.connection, environment: p.display.environment, qualified: p.display.schema + '.' + p.display.name };
    const pcols = COLS.concat([{ id: 'act', label: 'Change impact', render: (c) => html`<${ContextActions} obj=${obj} column=${c} conns=${conns} small=${true} />` }]);
    return html`<section class="card dbx-passport" aria-label=${'Passport of ' + p.name}>
    <h3 class="mono wrapname" title=${p.name}>${p.name} <span class="muted small">${p.kind_label} · ${p.display.connection} · ${e.environment}</span></h3>
    <div class="dbx-actions"><${ContextActions} obj=${obj} conns=${conns} /></div>
    <p><strong>Purpose:</strong> ${p.purpose.text ? p.purpose.text + ' ' : ''}<em>${p.purpose.label}</em></p>
    <${States} states=${e.states} />
    <dl class="kv"><dt>Writers</dt><dd>${p.writers_text}</dd><dt>Owner</dt><dd>${p.owner.text}</dd>
      ${p.authorization ? html`<dt>Access</dt><dd>${p.authorization.label}</dd>` : null}</dl>
    ${p.writers.length || p.readers.length ? html`<ul class="small">${p.writers.map((w) => html`<li key=${'w' + w.id}>writes: <span class="mono wrapname">${w.name}</span> · ${w.basis_label}</li>`)}
      ${p.readers.map((r) => html`<li key=${'r' + r.id}>reads: <span class="mono wrapname">${r.name}</span> · ${r.basis_label}</li>`)}</ul>` : null}
    ${p.routines.length ? html`<p class="small">Routines: ${p.routines.map((r) => r.name + (r.definition === 'unavailable' ? ' (definition unavailable)' : '')).join(', ')}</p>` : null}
    <h4>Columns (${p.columns_count})</h4>
    <${DataTable} columns=${pcols} rows=${e.items} rowKey=${(c) => c.id} caption=${'Columns of ' + p.name} />
    <h4>Sources</h4>
    <${Scroll} label="Sources"><table><caption class="sr">Source state of ${p.name}</caption>
      <thead><tr><th scope="col">What</th><th scope="col">State</th><th scope="col">Coverage</th><th scope="col">Freshness</th><th scope="col">Last success</th></tr></thead>
      <tbody>${Object.keys(p.sources).map((k) => { const s = p.sources[k]; return html`<tr key=${k}><td>${s.what}</td><td>${s.text}${s.error ? ' (' + s.error + ')' : ''}</td>
        <td>${s.coverage_label}</td><td>${s.freshness_label}</td><td>${s.last_success ? fmtTs(s.last_success) : '—'}</td></tr>`; })}</tbody></table></${Scroll}>
    <p class="muted small">${p.disclaimer}</p></section>`; }}</${Load}>`;
}

function Evidence({ f, conns }) {
  const [obj, setObj] = useState('');
  const d = f.data;
  const objs = d.graph.nodes.filter((n) => n.kind === 'table' || n.kind === 'view' || n.kind === 'procedure');
  const ev = {};
  f.items.forEach((s) => s.evidence.forEach((v) => { ev[v.id] = v; }));
  const open = d.gaps.filter((g) => g.kind === 'unknown_boundary' || g.kind === 'mapping_unresolved');
  return html`<div>
    <h3>Passports</h3>
    ${objs.length ? html`<ul class="rlist">${objs.map((n) => html`<li key=${n.id}><button type="button" class="btn quiet wrapname" title=${n.label} aria-pressed=${obj === n.id ? 'true' : 'false'} onClick=${() => setObj(obj === n.id ? '' : n.id)}>${n.label}</button></li>`)}</ul>` : html`<p class="muted">No database object in this page of steps.</p>`}
    ${obj ? html`<${Passport} id=${obj} conns=${conns} />` : null}
    <h3>Sources</h3>
    ${Object.keys(ev).length ? html`<ul class="dbx-ev">${Object.values(ev).map((v) => html`<li key=${v.id}><span class="wrapname">${v.text}</span> <span class="muted small">· ${v.basis_label} · ${v.validation === 'validated' ? 'references checked' : 'not checked'}</span></li>`)}</ul>` : html`<p class="muted">No cited source on this page of steps: every step here is inferred. Next: open a passport above or cite the code in a ticket's DB flow.</p>`}
    <h3>Applicability</h3>
    <p>${d.label}. Environment ${f.environment || 'unknown'}; connections ${(d.connections || []).join(', ') || 'none'}; code read as the working tree of the selected repositories.</p>
    <h3>Unresolved claims</h3>
    ${open.length ? html`<ul>${open.map((g) => html`<li key=${g.id}>${g.text} <span class="muted">Next: ${g.next}</span></li>`)}</ul>` : html`<p class="muted">None recorded.</p>`}</div>`;
}

const TABS = [{ id: 'explain', label: 'Explain flow' }, { id: 'journey', label: 'Record journey' }, { id: 'evidence', label: 'Evidence' }];

function FlowPanel({ p, conns }) {
  const path = p.flow ? '/api/db/flow?id=' + encodeURIComponent(p.flow) : p.start ? '/api/db/flow?start=' + encodeURIComponent(p.start) : null;
  const res = useApi(path);
  const [sel, setSel] = useState('');
  const [formFocus, setFormFocus] = useState(0);  // "Review trace plan" from the focus header moves focus to the form
  useEffect(() => setSel(''), [path]);
  const tab = TABS.some((t) => t.id === p.view) ? p.view : 'explain';
  const setTab = (t) => {
    setParams({ view: t === 'explain' ? '' : t });
    if (t === 'journey') setFormFocus((n) => n + 1);
    else setTimeout(() => { const el = document.getElementById('dbx-tab-' + t); if (el) el.focus(); }, 0);
  };
  if (!path) return html`<p class="small muted">Nothing is queried until you review and run a trace plan.</p>`;
  return html`<${Load} res=${res} lines=${8}>${(f) => html`<div class="dbx-flowpanel">
    <div class="sec-head"><h2 class="wrapname" title=${f.data.title}>${f.data.title}</h2><span class="grow"></span>
      <span class="muted small">${f.data.saved ? 'Saved flow v' + f.data.version : 'Not saved (computed from cached records)'} · ${f.environment || 'environment unknown'}</span></div>
    <${Tabs} tabs=${TABS} active=${tab} onChange=${setTab} label="Flow views" idBase="dbx" />
    <${TabPanel} idBase="dbx" active=${tab}>
      ${tab === 'explain' ? html`<${ExplainFlow} f=${f} sel=${sel} setSel=${setSel} conns=${conns} setTab=${setTab} />`
        : tab === 'journey' ? html`<${RecordJourney} f=${f} p=${p} formFocus=${formFocus} />` : html`<${Evidence} f=${f} conns=${conns} />`}
    </${TabPanel}></div>`}</${Load}>`;
}

export function Database({ p }) {
  const ws = useApi('/api/db/workspace');
  const [scopeOpen, setScopeOpen] = useState(false);
  const detail = p.table || p.flow || p.start || p.investigation || p.view === 'map';
  const focus = useRef(null);
  useEffect(() => {
    if (detail && focus.current) focus.current.focus();
  }, [detail]);
  return html`<div class="dbx dbx-top">
    <${LiveRegion} />
    <div class="db-library-top" ref=${focus} tabindex="-1">
      ${detail ? html`<a href=${dbHref()}><${Icon} name="left" size=${15} /> Database</a>`
        : html`<span class="muted small">Browsing saved data uses no AI tokens and runs no live queries.</span>`}
      ${ws.data ? html`<${EnvBar} ws=${ws.data} onChange=${() => setScopeOpen(true)} />
        <${ScopeDialog} open=${scopeOpen} onClose=${() => setScopeOpen(false)} ws=${ws.data.data} states=${ws.data.states} />` : null}
    </div>
    ${p.table ? html`<${TablePanel} key=${p.table} p=${p} />`
      : p.investigation ? html`<${Investigation} key=${p.investigation} iid=${p.investigation} />`
      : p.view === 'map' ? html`<${RelationshipMap} />`
      : p.flow || p.start ? html`<${Load} res=${ws} lines=${3}>${w => html`
        <${FlowPanel} key=${p.flow || p.start} p=${p} conns=${w.data.connections.concat(w.data.blocked.map(b => ({ id: b.id, env: '', blocked: b.reason })))} />`}</${Load}>`
      : html`<${Library} p=${p} ws=${ws} />`}
  </div>`;
}
