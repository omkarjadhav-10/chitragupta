// Ask across personal tickets. Load the full catalog only on its own tabs.
import { useEffect, useMemo, useState } from '/vendor/hooks.module.js';
import { html } from '../lib/html.js';
import { useApi, setParams, fmtDay, plural, go, href } from '../lib/core.js';
import { Icon, Status, Empty, Load, PageHead, TicketLink, Chip, Tabs, TabPanel, DataTable, Diagram, Scroll } from '../lib/ui.js';
import { Connections } from './connections.js';
import { Desk, pageKeys } from '../lib/shell.js';

const TABS = [{ id: 'ask', label: 'Ask' }, { id: 'db', label: 'DB map' }, { id: 'apis', label: 'APIs' }, { id: 'integrations', label: 'Integrations' },
  { id: 'connections', label: 'Connections' }];

function AnswerRow({ row }) {
  const tab = ['Endpoint trace', 'DB flow', 'Ticket relation'].includes(row.kind) ? 'dbflow'
    : ['SQL join', 'Sent SQL'].includes(row.kind) ? 'queries' : 'evidence';
  return html`<li>
    <div class="kn-byline"><strong>${row.kind}</strong>
      <span class=${row.check === 'Cited files unchanged' ? 'kn-ok' : row.check === 'Source changed' ? 'kn-changed' : ''}>${row.check}</span>
      ${row.query ? html`<span>Table also named in sent SQL</span>` : null}</div>
    <div class="kn-statement">${row.text ? html`<span>${row.text}</span>` : null}
      ${row.operation ? html`<span class="kn-operation">${row.operation}</span>` : null}
      ${row.db || null}${row.table ? html`<a class="mono" href=${href('db', row.table)}>${row.table}</a>` : null}</div>
    ${row.cite ? html`<div class="small muted">${row.cite}</div>` : null}
    <div class="kn-links">${row.tickets.map(k => html`<a key=${k} class="tkey" href=${href('tickets', k, { tab })}>${k}</a>`)}
      ${row.count > row.tickets.length ? '+' + (row.count - row.tickets.length) + ' more' : null}</div>
  </li>`;
}

function Citation({ ticket, tab = 'dbflow' }) {
  return html`<a class="tkey" href=${href('tickets', ticket, { tab })}>${ticket}</a>`;
}

function ServiceGuide({ guide, sections }) {
  const [active, choose] = useState(0);
  const flow = guide.flows[active] || guide.flows[0];
  const notes = sections.find(s => s.name === 'How it works')?.rows || [];
  const activities = [...new Set(guide.flows.map(f => f.activity))];
  return html`<section class="kn-guide">
    ${notes.length ? html`<ul class="kn-overview">${notes.slice(0, 3).map(n => {
      const [title, detail] = n.text.split(' — ');
      const first = detail?.match(/^(.{30,230}?[.!?])(?:\s|$)/)?.[1];
      return html`<li>${first || title} <${Citation} ticket=${n.tickets[0]} tab="evidence" />
        <span class="small muted">${n.check}</span></li>`;
    })}</ul>` : null}
    ${flow ? html`<h3>Service paths</h3>
      ${activities.length > 1 ? html`<div class="kn-filters" role="group" aria-label="Choose an activity">
        ${activities.map(label => html`<button type="button" class="btn" aria-pressed=${String(flow.activity === label)}
          onClick=${() => choose(guide.flows.findIndex(f => f.activity === label))}>${label}</button>`)}
      </div>` : null}
      <div class="kn-path">
        ${guide.flows.filter(f => f.activity === flow.activity).length > 1 ? html`<select aria-label="Recorded scenario" value=${String(guide.flows.indexOf(flow))}
          onChange=${e => choose(Number(e.target.value))}>
          ${guide.flows.map((f, i) => f.activity === flow.activity
            ? html`<option value=${i}>${f.ticket} · ${f.title}</option>` : null)}
        </select>` : null}
        <div class="kn-byline"><strong>${flow.title}</strong> <${Citation} ticket=${flow.ticket} />
          ${flow.revision || null}</div>
        <ol>${flow.steps.map((s, i) => html`<li>
          ${s.trigger && s.trigger !== flow.steps[i - 1]?.trigger ? html`<div class="mono small muted">${s.trigger}</div>` : null}
          <div class="kn-chain"><strong>${s.actor}</strong>${s.via.map(x => html` → <span class="mono small">${x}</span>`)}
            → <span class="kn-operation">${s.operation.toUpperCase()}</span> ${s.db || null}
            <a class="mono" href=${href('db', s.table)}>${s.table}</a></div>
          <details><summary class=${s.check === 'Source changed' ? 'kn-changed' : ''}>${s.check}</summary>
            ${s.cite || 'No line citation saved.'} <${Citation} ticket=${flow.ticket} /></details>
        </li>`)}</ol>
        ${flow.total > flow.steps.length ? html`<p>Showing ${flow.steps.length} of ${flow.total} steps. Open the ticket for the full path.</p>` : null}
      </div>
      <p class="small muted">Each path comes from one scenario or endpoint. Only recorded steps are shown.
        ${guide.total > guide.flows.length ? 'Showing ' + guide.flows.length + ' of ' + guide.total + ' paths.' : ''}</p>` : null}
    ${guide.tables.length ? html`<h3>Tables and collections</h3>
      <p class="small muted">Operations come from saved paths. A query confirms the table name only. File checks cover cited local files.</p>
      <ul class="kn-tables">${guide.tables.map(t => html`<li>
        <a href=${href('db', t.name)} class="mono">${t.db} ${t.name}</a>
        <span class="kn-operation">${t.operations.join(' · ')}</span>
        <div class="kn-links">
          ${t.changed.length ? html`<span class="kn-changed">Source changed</span>` : null}
          ${t.checked.length ? html`<span class="kn-ok">Cited files unchanged</span>` : null}
          ${t.sql.length ? html`<span>Named in sent query</span> <${Citation} ticket=${t.sql[0]} tab="queries" />`
            : html`<span>Flow evidence</span> <${Citation} ticket=${t.tickets[0]} />`}
        </div>
      </li>`)}</ul>
      ${guide.tableTotal > guide.tables.length ? html`<p>Showing ${guide.tables.length} of ${guide.tableTotal} tables.</p>` : null}` : null}
  </section>`;
}

function JoinMap({ section }) {
  const [focus, setFocus] = useState('');
  const [sqlOnly, setSqlOnly] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const tables = [...new Set(section.rows.flatMap(r => r.pair.map(end => end[0])))].sort();
  const visible = section.rows.filter(r => (!focus || r.pair.some(end => end[0] === focus))
    && (!sqlOnly || r.kind === 'SQL join'));
  return html`<section class="kn-joins"><h3>Table relationships</h3>
    <p class="small muted">Solid links have an exact column match in saved SQL. Dotted links come from ticket notes.
      Neither establishes a database constraint or proves that the service ran the query.</p>
    <div class="kn-filters">
      <select aria-label="Focus on a table" value=${focus} onChange=${e => setFocus(e.target.value)}>
        <option value="">All tables</option>${tables.map(t => html`<option value=${t}>${t}</option>`)}
      </select>
      <label><input type="checkbox" checked=${sqlOnly} onChange=${e => setSqlOnly(e.target.checked)} /> SQL evidence only</label>
      <span role="status" class="small muted">${visible.length} of ${section.total} links</span>
    </div>
    <ul class="kn-facts">${visible.slice(0, expanded ? undefined : 6).map(r => html`<li key=${r.text}>
      <div class=${'kn-pair' + (r.kind === 'SQL join' ? ' kn-observed' : '')}>
        ${r.text.split(' → ').map(ref => {
          const dot = ref.lastIndexOf('.');
          const owner = ref.slice(0, dot);
          return html`<button type="button" class="mono" onClick=${() => setFocus(owner === focus ? '' : owner)}
            aria-pressed=${String(owner === focus)}><span>${owner}</span><strong>${ref.slice(dot + 1)}</strong></button>`;
        })}
      </div>
      <details><summary>${r.check} · ${plural(r.proofs.length, 'citation')}</summary>
        ${r.proofs.map(p => html`<div class="kn-links"><${Citation} ticket=${p.ticket} tab=${p.kind === 'SQL join' ? 'queries' : 'dbflow'} />
          ${p.check} ${p.cite || ''}</div>`)}
      </details>
    </li>`)}</ul>
    ${!visible.length ? html`<p>No links match these filters.</p>` : null}
    ${visible.length > 6 ? html`<button type="button" class="btn" aria-expanded=${String(expanded)}
      onClick=${() => setExpanded(!expanded)}>${expanded ? 'Show fewer' : 'Show all ' + visible.length + ' matches'}</button>` : null}
  </section>`;
}

function Ask({ question }) {
  const res = useApi('/api/knowledge/ask?q=' + encodeURIComponent(question));
  const [draft, setDraft] = useState(question);
  const ask = q => q === question ? res.reload({ fresh: true }) : go(href('knowledge', '', { q }));
  return html`<div class="kn-ask">
    <form onSubmit=${e => { e.preventDefault(); ask(draft.trim()); }}>
      <h2><label for="kn-ask">Ask about your work</label></h2>
      <div class="kn-input"><input id="kn-ask" type="search" maxlength="240" autocomplete="off"
        placeholder="How does a service work? Which tables does it use?" value=${draft} onInput=${e => setDraft(e.currentTarget.value)} />
        <button class="btn primary" type="submit"><${Icon} name="search" size=${16} />Ask</button></div>
    </form>
    <${Load} res=${res.error ? { ...res, data: null } : res} lines=${5}>${a => html`
      <div class="kn-scope small muted"><a href="#/profile">${a.name || 'Developer profile'}</a>
        <span>${plural(a.total, 'ticket')} · ${a.current} current · ${a.total - a.current} from your history</span></div>
      ${question ? html`<div class="kn-summary" role="status">
        <strong>${a.guide ? a.guide.name + ' · ' + plural(a.matched, 'matching ticket')
          : plural(a.matched, 'matching ticket') + ' for “' + a.question + '”'}</strong>
        <p>${a.message}</p>
        ${a.matched ? html`<div class="small muted">Saved evidence only. File checks compare local content with saved citations.
          Deployment and live data are unverified.</div>` : null}
      </div>` : null}
      ${a.total && !question ? html`<p class="muted">Enter a service, endpoint, table or ticket key. Answers use saved findings, HTTP traces and database flows. No live queries run.</p>` : null}
      ${a.topics?.length ? html`<h3>Explore by topic</h3>
        <div class="kn-topics">${a.topics.map(t => html`<a key=${t.kind + t.name} href=${href('knowledge', '', { q: t.name })}>
          <span class="small muted">${t.kind}</span><strong>${t.name}</strong><span class="small">${plural(t.count, 'ticket')} →</span>
        </a>`)}</div>` : null}
      ${!a.total ? html`<${Empty} title="No personal tickets yet">Check your <a href="#/profile">profile</a> or start recording work on a ticket.</${Empty}>` : null}
      ${a.recent?.length ? html`<h3>Findings from recent tickets</h3>
        <ul class="kn-sources">${a.recent.map(r => html`<li key=${r.key}>
          <a class="tkey" href=${href('knowledge', '', { q: r.key })}>${r.key}</a>
          <span><span class="small muted">${r.kind} · </span>${r.text}</span>
          <span class="small muted">${r.date}</span></li>`)}</ul>` : null}
      ${a.guide ? html`<${ServiceGuide} key=${a.question} guide=${a.guide} sections=${a.sections} />` : null}
      ${a.guide && a.sections.some(s => s.name === 'Table relationships') ? html`<${JoinMap} key=${'map-' + a.question}
        section=${a.sections.find(s => s.name === 'Table relationships')} />` : null}
      ${a.sections.filter(s => !a.guide || s.name !== 'Table relationships').map(s => {
        const list = html`<section key=${s.name}>
        ${!a.guide ? html`<h3>${s.name}</h3>` : null}
        ${s.name === 'Table relationships' ? html`<p class="small muted">These columns were linked in a saved flow or query. A join alone cannot establish a foreign key or a service call.</p>` : null}
        ${s.name === 'Other tables on these tickets' ? html`<p class="small muted">These tables appeared on matching tickets. Their connection to your question is unconfirmed.</p>` : null}
        <ul class="kn-facts">${s.rows.map((r, i) => html`<${AnswerRow} key=${i} row=${r} />`)}</ul>
        ${s.total > s.rows.length ? html`<p class="small muted">Showing ${s.rows.length} of ${s.total}. Narrow the question to see more detail.</p>` : null}
      </section>`;
        return a.guide ? html`<details class="kn-more" key=${s.name}>
          <summary>${s.name} · ${s.total}</summary>${list}</details>` : list;
      })}
      ${a.matched ? html`<h3>Source tickets (${a.sources.length} of ${a.matched})</h3>
        <ul class="kn-sources">${a.sources.map(t => html`<li key=${t.key}><${TicketLink} k=${t.key} />
          <span>${t.title}</span><span class="small muted">${t.basis} ${t.last}</span></li>`)}</ul>` : null}
    `}</${Load}>
  </div>`;
}

function short(name) { return String(name || '').split('.').slice(-1)[0]; }
// Relation ends can name a table or a column. Only resolve a short table name when it is unique.
function tableResolver(tables) {
  const full = new Map(), bare = new Map();
  for (const t of tables) {
    const key = t.name.toLowerCase(), alias = short(key);
    full.set(key, t.name);
    bare.set(alias, bare.has(alias) && bare.get(alias) !== t.name ? null : t.name);
  }
  return ref => {
    const key = ref.toLowerCase(), dot = key.lastIndexOf('.');
    const owner = dot >= 0 ? key.slice(0, dot) : '';
    return full.get(key) || full.get(owner) || bare.get(owner) || bare.get(key) || ref;
  };
}
function lbl(s) { return '"' + String(s).replace(/"/g, '#quot;') + '"'; }
function mapSource(tables, rels, focus) {
  const names = [];
  const id = (n) => { let i = names.findIndex((x) => x === n); if (i < 0) { names.push(n); i = names.length - 1; } return 'n' + i; };
  const lines = ['flowchart LR'];
  const resolve = tableResolver(tables);
  if (focus) id(focus);
  else tables.forEach((t) => id(t.name));
  rels.forEach((r) => { lines.push('  ' + id(resolve(r.from)) + (r.sample_matched ? ' -->|' : ' -.->|') + lbl(r.kind || 'link') + '| ' + id(resolve(r.to))); });
  names.forEach((n, i) => lines.splice(1 + i, 0, '  n' + i + '[' + lbl(n) + ']'));
  if (focus) lines.push('  style n0 stroke-width:3px');
  return lines.join('\n');
}

function RelTable({ rels, focus }) {
  if (!rels.length) return html`<${Empty} title="No links recorded for this table yet" icon="db" />`;
  return html`<${Scroll} label="Links"><table><caption class="sr">Links of ${focus || 'all tables'}</caption>
    <thead><tr><th scope="col">From</th><th scope="col">To</th><th scope="col">Kind</th><th scope="col">Checked</th><th scope="col" class="hide-sm">Evidence</th><th scope="col">Tickets</th></tr></thead>
    <tbody>${rels.map((r, i) => html`<tr key=${i}><td class="mono small">${r.from}</td><td class="mono small">${r.to}</td><td>${r.kind || '—'}</td>
      <td>${r.sample_matched ? html`<${Status} kind="ok">${r.sample.label}</${Status}><div class="muted small">${r.sample.basis_label}</div>` : html`<${Status} kind="off">Not sampled</${Status}>`}</td>
      <td class="hide-sm small">${r.evidence || ''}</td><td>${(r.tickets || []).map((k) => html`<${TicketLink} key=${k} k=${k} /> `)}</td></tr>`)}</tbody></table></${Scroll}>`;
}

function DbTab({ k, table }) {
  const t = table ? k.tables.find((x) => x.name === table) : null;
  if (!k.tables.length) return html`<${Empty} title="No tables recorded yet" icon="db">Tables, columns and links appear as you investigate with the database MCP or read schema code.</${Empty}>`;
  const matched = k.relations.filter((r) => r.sample_matched).length;
  if (!t) {
    return html`<p class="small muted">${plural(k.relations.length, 'link')} · ${matched} matched in a QA sample${k.linkmap ? ' (' + (k.linkmap.env || 'QA') + (k.linkmap.fetched_at ? ', ' + fmtDay(String(k.linkmap.fetched_at).slice(0, 10), true) : '') + ')' : ''}. <a href="#/db">Open database investigation</a></p>
      <${Diagram} code=${mapSource(k.tables, k.relations, null)} label="Map of all tables" alt=${html`<${RelTable} rels=${k.relations} />`} />`;
  }
  const resolve = tableResolver(k.tables);
  const rels = k.relations.filter((r) => resolve(r.from) === t.name || resolve(r.to) === t.name);
  return html`<div class="sec-head"><h2>${t.name}</h2><span class="muted small">${t.db || ''}</span><span class="grow"></span><a class="btn quiet" href=${'#/db/' + encodeURIComponent(t.name.toLowerCase())}><${Icon} name="db" size=${15} />In the DB map</a><button type="button" class="btn quiet" onClick=${() => setParams({ table: '' })}><${Icon} name="left" size=${15} />Whole map</button></div>
    ${t.purpose ? html`<p class="lede">${t.purpose}</p>` : null}
    <dl class="kv" style="margin-bottom:16px">
      ${(t.key_columns || []).length ? html`<dt>Key columns</dt><dd>${t.key_columns.map((c) => html`<code key=${c}>${c}</code> `)}</dd>` : null}
      ${(t.columns || []).length ? html`<dt>Columns</dt><dd><div class="chips">${t.columns.map((c) => html`<${Chip} key=${c}>${c}</${Chip}>`)}</div></dd>` : null}
      ${(t.tickets || []).length ? html`<dt>Tickets</dt><dd>${t.tickets.map((x) => html`<${TicketLink} key=${x} k=${x} /> `)}</dd>` : null}
      ${t.last_seen ? html`<dt>Last seen</dt><dd>${fmtDay(t.last_seen, true)}</dd>` : null}
    </dl>
    ${rels.length ? html`<${Diagram} code=${mapSource(k.tables, rels, t.name)} label=${'Links of ' + t.name} alt=${html`<${RelTable} rels=${rels} focus=${t.name} />`} />` : null}
    <h3 style="margin:8px 0">Links</h3><${RelTable} rels=${rels} focus=${t.name} />`;
}

function ApisTab({ k, p }) {
  const [method, setMethod] = useState('');
  const [dir, setDir] = useState('');
  const q = (p.q || '').toLowerCase();
  const methods = [...new Set(k.apis.map((a) => a.method).filter(Boolean))].sort();
  const dirs = [...new Set(k.apis.map((a) => a.direction).filter(Boolean))].sort();
  const rows = k.apis.filter((a) => (!method || a.method === method) && (!dir || a.direction === dir)
    && (!q || [a.method, a.path, a.host, a.purpose].join(' ').toLowerCase().indexOf(q) >= 0));
  const cols = [
    { id: 'm', label: 'Method', value: (a) => a.method || '', render: (a) => html`<span class="method">${a.method}</span>` },
    { id: 'p', label: 'Path', value: (a) => a.path || '', render: (a) => html`<span class="url">${a.path}</span><div class="muted small">${a.host || ''}</div>` },
    { id: 'd', label: 'Direction', hideSm: true, value: (a) => a.direction || '', render: (a) => a.direction || '—' },
    { id: 'u', label: 'Purpose', render: (a) => html`${a.purpose || ''}${(a.request_fields || []).length ? html`<details class="more"><summary>Request fields (${a.request_fields.length})</summary><span class="small">${a.request_fields.join(', ')}</span></details>` : null}` },
    { id: 't', label: 'Tickets', render: (a) => (a.tickets || []).map((x) => html`<${TicketLink} key=${x} k=${x} /> `) },
    { id: 'l', label: 'Last seen', hideSm: true, value: (a) => a.last_seen || '', render: (a) => html`<span class="nowrap">${a.last_seen ? fmtDay(a.last_seen, true) : ''}</span>` },
  ];
  if (!k.apis.length) return html`<${Empty} title="No APIs recorded yet" icon="api">Endpoints you call or read about while working on tickets are catalogued here.</${Empty}>`;
  return html`<div class="pagehead-act" style="margin-bottom:12px">
      <label class="sr" for="api-q">Filter APIs</label><input id="api-q" type="search" placeholder="Filter by path, host or purpose" value=${p.q || ''} onInput=${(e) => setParams({ q: e.currentTarget.value })} autocomplete="off" />
      <label class="sr" for="api-m">Method</label><select id="api-m" value=${method} onChange=${(e) => setMethod(e.currentTarget.value)}><option value="">Any method</option>${methods.map((m) => html`<option key=${m} value=${m}>${m}</option>`)}</select>
      <label class="sr" for="api-d">Direction</label><select id="api-d" value=${dir} onChange=${(e) => setDir(e.currentTarget.value)}><option value="">Any direction</option>${dirs.map((m) => html`<option key=${m} value=${m}>${m}</option>`)}</select>
      <span class="muted small" aria-live="polite">${rows.length} of ${k.apis.length}</span></div>
    <div class="api-catalog"><${DataTable} columns=${cols} rows=${rows} rowKey=${(a) => (a.method || '') + ' ' + a.path + ' ' + (a.host || '')} caption="API catalog" virtual sort=${{ id: 'l', dir: 'desc' }}
      empty=${html`<${Empty} title="No API matches these filters" />`} /></div>`;
}

function IntegrationsTab({ k }) {
  if (!k.integrations.length) return html`<${Empty} title="No integrations recorded yet" icon="plug" />`;
  return html`<div>${k.integrations.map((x, i) => html`<details class="reveal" key=${i}>
    <summary><span>${x.system || 'Integration'}</span>${x.last_seen ? html`<span class="muted small">Last seen ${fmtDay(x.last_seen, true)}</span>` : null}</summary>
    ${x.artifact ? html`<p>${x.artifact}</p>` : null}${x.notes ? html`<p>${x.notes}</p>` : null}
    <p>${(x.tickets || []).map((t) => html`<${TicketLink} key=${t} k=${t} /> `)}</p></details>`)}</div>`;
}

export function KnowledgePage({ route }) {
  const p = route.params;
  const tab = TABS.some(t => t.id === p.tab) ? p.tab : p.table ? 'db' : 'ask';
  const res = useApi(tab === 'ask' ? null : '/api/knowledge');
  const [tq, setTq] = useState('');
  useEffect(() => { document.title = 'Knowledge · Chitragupta'; pageKeys.set({}); }, []);
  const k = res.data;
  const tables = useMemo(() => (k ? k.tables.slice().sort((a, b) => a.name.localeCompare(b.name)) : []), [k]);
  const resolve = useMemo(() => tableResolver(tables), [tables]);
  const rail = tab === 'db' && k ? html`<div class="rail-tools"><label class="sr" for="kn-q">Find a table</label>
      <input id="kn-q" type="search" placeholder="Find a table" value=${tq} onInput=${(e) => setTq(e.currentTarget.value)} autocomplete="off" /></div>
    <ul class="rlist">${tables.filter((t) => !tq || (t.name + ' ' + (t.db || '') + ' ' + (t.purpose || '')).toLowerCase().indexOf(tq.toLowerCase()) >= 0).map((t) => {
      const n = k.relations.filter((r) => resolve(r.from) === t.name || resolve(r.to) === t.name);
      const v = n.filter((r) => r.sample_matched).length;
      return html`<li key=${t.name}><a href=${'#/knowledge?tab=db&table=' + encodeURIComponent(t.name)} aria-current=${p.table === t.name ? 'page' : null}
        onClick=${(e) => { e.preventDefault(); setParams({ table: t.name }); }}><span class="sw" style=${{ background: v ? 'var(--ok)' : 'var(--rule)' }}></span>
        <span><span class="k" style="font-weight:500">${t.name}</span><span class="t">${t.db || ''}</span></span><span class="m" title=${v + ' of ' + n.length + ' links matched in a QA sample'}>${n.length ? v + '/' + n.length : ''}</span></a></li>`;
    })}</ul>` : null;
  return html`<${Desk} rail=${rail} railLabel="Tables">
    <${PageHead} title="Knowledge"><a class="btn" href="#/ticket-map">My ticket map</a></${PageHead}>
      <${Tabs} tabs=${k ? TABS.map((t) => Object.assign({}, t, { count: t.id === 'db' ? k.tables.length : t.id === 'apis' ? k.apis.length : t.id === 'integrations' ? k.integrations.length : null })) : TABS} active=${tab}
        onChange=${(id) => setParams({ tab: id, q: '', table: '', node: '' })} label="Knowledge sections" idBase="kn" />
      <${TabPanel} idBase="kn" active=${tab}>
        ${tab === 'ask' ? html`<${Ask} key=${p.q || ''} question=${p.q || ''} />` : html`<${Load} res=${res} lines=${8}>${(k) => html`
        ${tab === 'db' ? html`<${DbTab} k=${k} table=${p.table} />` : tab === 'apis' ? html`<${ApisTab} k=${k} p=${p} />` : tab === 'integrations' ? html`<${IntegrationsTab} k=${k} />`
          : html`<${Connections} catalog=${k} id=${p.node} />`}
        `}</${Load}>`}
      </${TabPanel}>
  </${Desk}>`;
}
