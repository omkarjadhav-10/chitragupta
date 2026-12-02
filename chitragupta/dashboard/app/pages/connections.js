// A one-hop view of the records already returned by /api/knowledge.
import { useMemo, useState } from '/vendor/hooks.module.js';
import { html } from '../lib/html.js';
import { href, plural } from '../lib/core.js';
import { Empty, Icon } from '../lib/ui.js';

const ICON = { Ticket: 'tickets', Table: 'db', API: 'api', Integration: 'plug', Component: 'file', 'DB reference': 'db' };
const ORDER = Object.keys(ICON);
const PAGE = 6;

function address(id) {
  return href('knowledge', '', { tab: 'connections', node: id });
}

function catalogGraph(k) {
  const nodes = new Map();
  function node(kind, label, identity = [label], detail = '', link = '') {
    if (!label) return null;
    const id = JSON.stringify([kind, ...identity]);
    if (!nodes.has(id)) nodes.set(id, { id, kind, label, detail, link, links: new Map() });
    return nodes.get(id);
  }
  function connect(a, b, forward, reverse, note = '') {
    if (!a || !b) return;
    a.links.set(JSON.stringify([b.id, forward, note]), { to: b, verb: forward, note });
    if (a !== b) b.links.set(JSON.stringify([a.id, reverse, note]), { to: a, verb: reverse, note });
  }
  function mentions(item, tickets) {
    for (const key of tickets || []) {
      connect(node('Ticket', key, [key], '', href('tickets', key)), item, 'Mentions', 'Recorded in');
    }
  }

  // A short name can identify a table only if it is unique across the catalog.
  const names = new Map();
  for (const t of k.tables) {
    const item = node('Table', t.name, [t.db, t.name], [t.db, t.purpose].filter(Boolean).join(' · '),
      href('knowledge', '', { tab: 'db', table: t.name }));
    if (item) item.qualifier = t.db;
    mentions(item, t.tickets);
    if (!item) continue;
    const full = t.name.toLowerCase();
    for (const alias of new Set([full, full.split('.').pop()])) {
      const prev = names.get(alias);
      names.set(alias, prev === undefined || prev === item ? item : null);
    }
  }
  function endpoint(name) {
    if (!name) return null;
    const exact = names.get(name.toLowerCase());
    if (exact) return exact;
    const ref = node('DB reference', name);
    const dot = name.lastIndexOf('.');
    const owner = dot > 0 && names.get(name.slice(0, dot).toLowerCase());
    if (exact === undefined && owner) connect(ref, owner, 'Field of', 'Has field');
    return ref;
  }
  for (const r of k.relations) {
    const from = endpoint(r.from), to = endpoint(r.to);
    const label = r.kind ? ' · ' + r.kind : '';
    const note = [r.evidence, r.sample && r.sample.label].filter(Boolean).join(' · ');
    connect(from, to, 'Links to' + label, 'Linked from' + label, note);
    mentions(from, r.tickets);
    mentions(to, r.tickets);
  }
  for (const w of k.writers) {
    const table = names.get(w.table.toLowerCase()) || node('DB reference', w.table);
    for (const row of w.reads) {
      const part = node('Component', row.component);
      connect(part, table, 'Reads', 'Read by');
      mentions(part, row.tickets);
      mentions(table, row.tickets);
    }
    for (const row of w.writes) {
      const part = node('Component', row.component);
      connect(part, table, 'Writes', 'Written by', [row.column, row.change].filter(Boolean).join(' · '));
      mentions(part, row.tickets);
      mentions(table, row.tickets);
    }
  }
  for (const a of k.apis) {
    const label = [a.method, a.path].filter(Boolean).join(' ');
    const item = node('API', label, [a.method, a.host, a.path], [a.host, a.purpose].filter(Boolean).join(' · '),
      href('knowledge', '', { tab: 'apis', q: a.path }));
    if (item) item.qualifier = a.host;
    mentions(item, a.tickets);
  }
  for (const i of k.integrations) {
    mentions(node('Integration', i.system, [i.system, i.artifact], [i.artifact, i.notes].filter(Boolean).join(' · ')), i.tickets);
  }
  return nodes;
}

function byName(a, b) {
  return a.label.localeCompare(b.label) || a.id.localeCompare(b.id);
}

function TypeLabel({ item }) {
  return html`<span class="kn-type"><${Icon} name=${ICON[item.kind]} size=${15} />${item.kind}</span>`;
}

function Neighborhood({ item }) {
  const [page, setPage] = useState(0);
  const edges = [...item.links.values()].sort((a, b) => ORDER.indexOf(a.to.kind) - ORDER.indexOf(b.to.kind)
    || byName(a.to, b.to) || a.verb.localeCompare(b.verb));
  const last = Math.max(0, Math.ceil(edges.length / PAGE) - 1);
  const current = Math.min(page, last);
  const start = current * PAGE;
  return html`<section class="kn-map" aria-label="Direct connections">
    <div class="kn-map-head"><h2>Connection map</h2><span class="small muted">${plural(edges.length, 'connection')}</span></div>
    <div class=${'kn-diagram' + (edges.length ? '' : ' kn-isolated')}>
      <div class="kn-origin">
        <${TypeLabel} item=${item} /><h3>${item.label}</h3>
        ${item.detail ? html`<p class="small">${item.detail}</p>` : null}
        ${item.link ? html`<a class="small" href=${item.link}>${{ Ticket: 'Open ticket', Table: 'View table', API: 'View API catalog' }[item.kind]}</a>` : null}
        ${item.kind === 'Ticket' ? html`<a class="small" href=${href('graph', '', { ticket: item.label })}>Trace requirement evidence</a>` : null}
      </div>
      ${edges.length ? html`<ul class="kn-neighbors">${edges.slice(start, start + PAGE).map(({ to, verb, note }) =>
        html`<li key=${JSON.stringify([to.id, verb, note])}><div class="kn-edge"><span>${verb}</span></div>
          <div class="kn-neighbor"><a href=${address(to.id)}><${TypeLabel} item=${to} />
            <strong>${to.label}</strong>${to.kind === 'API' && to.detail ? html`<small>${to.detail}</small>` : null}</a>
            ${note ? html`<details><summary>Link evidence</summary><p>${note}</p></details>` : null}
          </div></li>`)}</ul>` : html`<p class="muted small">No connections recorded for this item.</p>`}
    </div>
    ${last ? html`<div class="kn-pager"><button class="btn" disabled=${current === 0} onClick=${() => setPage(current - 1)}>Previous</button>
      <span class="small" aria-live="polite">${start + 1}–${Math.min(start + PAGE, edges.length)} of ${edges.length}</span>
      <button class="btn" disabled=${current === last} onClick=${() => setPage(current + 1)}>Next</button></div>` : null}
  </section>`;
}

export function Connections({ catalog, id }) {
  const nodes = useMemo(() => catalogGraph(catalog), [catalog]);
  const items = useMemo(() => [...nodes.values()].sort(byName), [nodes]);
  const [query, setQuery] = useState('');
  const [limit, setLimit] = useState(20);
  const [unlinked, setUnlinked] = useState(false);
  if (!items.length) return html`<${Empty} title="No knowledge recorded yet">Tables, APIs and integrations will appear here as the catalog grows.</${Empty}>`;
  const tickets = items.filter((n) => n.kind === 'Ticket');
  const initial = (tickets.length ? tickets : items).reduce((a, b) => b.links.size > a.links.size ? b : a);
  const selected = id ? nodes.get(id) : initial;
  const search = query.trim().toLowerCase();
  const found = items.filter((n) => (!unlinked || !n.links.size)
    && [n.label, n.kind, n.detail].join(' ').toLowerCase().includes(search));
  return html`<div class="kn-explorer">
    <section class="kn-index" aria-label="Catalog items">
      <label for="kn-find">Find an item</label>
      <input id="kn-find" type="search" placeholder="Ticket, table, API…" value=${query}
        onInput=${(e) => { setQuery(e.currentTarget.value); setLimit(20); }} />
      <label class="kn-unlinked"><input type="checkbox" checked=${unlinked}
        onChange=${(e) => { setUnlinked(e.currentTarget.checked); setLimit(20); }} />Only unlinked items</label>
      <ul>${found.slice(0, limit).map((n) => html`<li key=${n.id}><a href=${address(n.id)} aria-current=${selected === n ? 'true' : null}>
        <${TypeLabel} item=${n} /><span>${n.label}</span>${n.qualifier ? html`<small class="muted">${n.qualifier}</small>` : null}</a></li>`)}</ul>
      ${!found.length ? html`<p class="small muted">No matching items.</p>` : null}
      ${found.length > limit ? html`<button type="button" class="btn" onClick=${() => setLimit(limit + 20)}>Show more items</button>` : null}
    </section>
    ${selected ? html`<${Neighborhood} key=${selected.id} item=${selected} />` :
      html`<${Empty} title="Item unavailable">Choose another item from the catalog.</${Empty}>`}
  </div>`;
}
