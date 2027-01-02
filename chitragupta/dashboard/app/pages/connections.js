// A one-hop view of the records already returned by /api/knowledge.
import { useMemo, useState } from '/vendor/hooks.module.js';
import { html } from '../lib/html.js';
import { href, plural, useApi } from '../lib/core.js';
import { Empty, Icon } from '../lib/ui.js';

const ICON = { Ticket: 'tickets', Table: 'db', API: 'api', Handler: 'file', Integration: 'plug', Component: 'file', 'DB reference': 'db' };
const ORDER = Object.keys(ICON);
const PLURAL = { '': 'All', Ticket: 'Tickets', Table: 'Tables', API: 'APIs', Handler: 'Handlers', Integration: 'Integrations',
  Component: 'Components', 'DB reference': 'DB references' };
const PAGE = 6;
const ACCESS = {
  select: ['Reads', 'Read by'], insert: ['Inserts into', 'Inserted by'], update: ['Updates', 'Updated by'],
  delete: ['Deletes from', 'Deleted by'], upsert: ['Upserts into', 'Upserted by'], merge: ['Merges into', 'Merged by'],
  proc: ['Accesses via procedure', 'Accessed via procedure by']
};

function cite(source) {
  return source.at + (source.sha256 ? ' (SHA-256 ' + source.sha256 + ')' : '');
}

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
  const names = new Map(), dbTables = new Map();
  for (const t of k.tables) {
    const item = node('Table', t.name, [t.db, t.name], [t.db, t.purpose].filter(Boolean).join(' · '),
      href('knowledge', '', { tab: 'db', table: t.name }));
    if (item) item.qualifier = t.db;
    mentions(item, t.tickets);
    if (!item) continue;
    const full = t.name.toLowerCase();
    dbTables.set(JSON.stringify([t.db.toLowerCase(), full]), item);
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
  const apiByRoute = new Map();
  for (const a of k.apis) {
    const label = [a.method, a.path].filter(Boolean).join(' ');
    const item = node('API', label, [a.method, a.host, a.path], [a.host, a.purpose].filter(Boolean).join(' · '),
      href('knowledge', '', { tab: 'apis', q: a.path }));
    if (item) {
      item.qualifier = a.host;
      apiByRoute.set(JSON.stringify([a.method, a.host.toLowerCase(), a.path]), item);
    }
    mentions(item, a.tickets);
  }
  for (const trace of k.endpoint_traces || []) {
    const { method, host, path, handler, repo, revision, route_at, handler_at, ticket } = trace;
    const apiId = host ? [method, host, path] : [method, '', path, repo];
    const endpoint = apiByRoute.get(JSON.stringify(apiId)) || node('API', method + ' ' + path, apiId, host || repo);
    endpoint.qualifier = host || repo;
    const shortRev = revision === 'worktree' ? revision : revision.slice(0, 12);
    const part = node('Handler', handler, [apiId, repo, revision, handler, cite(route_at), cite(handler_at)],
      [method + ' ' + path, repo + ' @ ' + shortRev, handler_at.at].join(' · '));
    part.qualifier = repo + ' @ ' + shortRev + ' · ' + handler_at.at;
    const origin = [ticket, repo, revision === 'worktree' ? 'worktree at capture' : 'session-cited commit ' + revision].join(' · ');
    connect(endpoint, part, 'Handled by', 'Handles',
      [origin, 'Route registration · ' + cite(route_at), 'Handler definition · ' + cite(handler_at)].join('\n'));
    part.hasTable = part.hasTable || trace.accesses.length > 0;
    mentions(endpoint, [ticket]);
    mentions(part, [ticket]);
    for (const access of trace.accesses) {
      const name = access.table.toLowerCase(), db = access.db || '';
      const match = db ? dbTables.get(JSON.stringify([db.toLowerCase(), name])) : names.get(name);
      const known = match && match.label.toLowerCase() === name ? match : null;
      const table = known || node('Table', access.table, ['trace', db, access.table, db ? '' : repo], db || repo);
      if (!known) table.qualifier = db || repo;
      const notes = [origin, 'Handler definition · ' + cite(handler_at),
        ...access.via.map(site => 'Call site · ' + cite(site)), 'Table access · ' + cite(access.at)];
      if (access.mapping_at) notes.push('Table mapping · ' + cite(access.mapping_at));
      connect(part, table, ...ACCESS[access.operation], notes.join('\n'));
      mentions(table, [ticket]);
    }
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

function Neighborhood({ item, showTraceLink = true }) {
  const [page, setPage] = useState(0);
  const [kind, setKind] = useState('');
  const links = [...item.links.values()];
  const kinds = ORDER.map((name) => [name, links.filter((e) => e.to.kind === name).length]).filter(([, n]) => n);
  const choose = (name) => { setKind(name); setPage(0); };
  const edges = links.filter((e) => !kind || e.to.kind === kind).sort((a, b) => ORDER.indexOf(a.to.kind) - ORDER.indexOf(b.to.kind)
    || byName(a.to, b.to) || a.verb.localeCompare(b.verb));
  const last = Math.max(0, Math.ceil(edges.length / PAGE) - 1);
  const current = Math.min(page, last);
  const start = current * PAGE;
  return html`<section class="kn-map" aria-label="Direct connections">
    <div class="kn-map-head"><h2>Connection map</h2><span class="small muted">${plural(links.length, 'connection')}</span></div>
    ${kinds.length > 1 ? html`<div class="kn-kinds" role="group" aria-label="Show connections to">
      ${[['', links.length], ...kinds].map(([name, n]) => html`<button key=${name || 'all'} type="button" class="btn quiet" aria-pressed=${String(kind === name)}
        onClick=${() => choose(name)}>${name ? html`<${Icon} name=${ICON[name]} size=${15} />` : null}${PLURAL[name]}<span class="tabcount">${n}</span></button>`)}</div>` : null}
    <div class=${'kn-diagram' + (edges.length ? '' : ' kn-isolated')}>
      <div class="kn-origin">
        <${TypeLabel} item=${item} /><h3>${item.label}</h3>
        ${item.detail ? html`<p class="small">${item.detail}</p>` : null}
        ${item.kind === 'Handler' && !item.hasTable ? html`<p class="small muted">No table access cited.</p>` : null}
        ${item.link ? html`<a class="small" href=${item.link}>${{ Ticket: 'Open ticket', Table: 'View table', API: 'View API catalog' }[item.kind]}</a>` : null}
        ${showTraceLink && item.kind === 'Ticket' ? html`<a class="small" href=${href('graph', '', { ticket: item.label })}>Trace requirement evidence</a>` : null}
      </div>
      ${edges.length ? html`<ul class="kn-neighbors">${edges.slice(start, start + PAGE).map(({ to, verb, note }) =>
        html`<li key=${JSON.stringify([to.id, verb, note])}><div class="kn-edge"><span>${verb}</span></div>
          <div class="kn-neighbor"><a href=${address(to.id)}><${TypeLabel} item=${to} />
            <strong>${to.label}</strong>${['API', 'Handler'].includes(to.kind) && to.detail ? html`<small>${to.detail}</small>` : null}</a>
            ${note ? html`<details><summary>Link evidence</summary><p>${note}</p></details>` : null}
          </div></li>`)}</ul>` : html`<p class="muted small">No connections recorded for this item.</p>`}
    </div>
    ${last ? html`<div class="kn-pager"><button class="btn" disabled=${current === 0} onClick=${() => setPage(current - 1)}>Previous</button>
      <span class="small" aria-live="polite">${start + 1}–${Math.min(start + PAGE, edges.length)} of ${edges.length}</span>
      <button class="btn" disabled=${current === last} onClick=${() => setPage(current + 1)}>Next</button></div>` : null}
  </section>`;
}

export function TicketConnections({ ticket }) {
  const res = useApi('/api/knowledge');
  const item = useMemo(() => res.data && catalogGraph(res.data).get(JSON.stringify(['Ticket', ticket])), [res.data, ticket]);
  return item && !res.error ? html`<${Neighborhood} key=${item.id} item=${item} showTraceLink=${false} />` : null;
}

export function Connections({ catalog, id }) {
  const nodes = useMemo(() => catalogGraph(catalog), [catalog]);
  const items = useMemo(() => [...nodes.values()].sort(byName), [nodes]);
  const [query, setQuery] = useState('');
  const [limit, setLimit] = useState(8);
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
        onInput=${(e) => { setQuery(e.currentTarget.value); setLimit(8); }} />
      <label class="kn-unlinked"><input type="checkbox" checked=${unlinked}
        onChange=${(e) => { setUnlinked(e.currentTarget.checked); setLimit(8); }} />Only unlinked items</label>
      <ul>${found.slice(0, limit).map((n) => html`<li key=${n.id}><a href=${address(n.id)} aria-current=${selected === n ? 'true' : null}>
        <${TypeLabel} item=${n} /><span>${n.label}</span>${n.qualifier ? html`<small class="muted">${n.qualifier}</small>` : null}</a></li>`)}</ul>
      ${!found.length ? html`<p class="small muted">No matching items.</p>` : null}
      ${found.length > limit ? html`<button type="button" class="btn" onClick=${() => setLimit(limit + 8)}>Show more items</button>` : null}
    </section>
    ${selected ? html`<${Neighborhood} key=${selected.id} item=${selected} />` :
      html`<${Empty} title="Item unavailable">Choose another item from the catalog.</${Empty}>`}
  </div>`;
}
