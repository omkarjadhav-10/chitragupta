// Evidence graph: what supports a ticket. Without acceptance criteria on its Jira card, that is the recorded evidence
// itself (Recorded, evidence.js). With them, its requirements lead, each with its three separate statuses (plan coverage,
// implementation, verification), the source line and the one next action (graphviews.summary via /api/graph).
// Selecting a requirement opens its trace: one group per layer (plan steps, code, commits, tests, pull requests,
// release), each card saying how it is linked (observed / declared / inferred), its details opening in place; the same
// trace as a nested list under "Show as text"; the ticket's other evidence; and what changed.
// Read-only: api() only, never fetch. A 403 clears the page (the profile no longer includes the ticket).
// #/graph?ticket=<KEY>&req=<gr_…>&basis=observed|declared|inferred&hist=1&gaps=1&ev=<evidence kind>
import { useEffect, useLayoutEffect, useRef, useState } from '/vendor/hooks.module.js';
import { html } from '../lib/html.js';
import { useApi, setParams, plural, fmtDay, fmtMin, fmtTs, href, go } from '../lib/core.js';
import { Scene, Reveal, Status, Empty, Load, Icon, DataTable } from '../lib/ui.js';
import { useGraphApi, graphRead as api, Gaps, Projection, graphPath, Citations, Paths, Attention, Timeline, Review, Databases, Suggestions, Impact } from './graph-tools.js';
import { Explorer, KeyFindings, Records, Advice } from './evidence.js';
import { TicketConnections } from './connections.js';
import { Desk, pageKeys } from '../lib/shell.js';

const KEY_RE = /^[A-Z][A-Z0-9]*-\d+$/;
// Every state has an icon and a word; colour is never the only signal.
const KIND = {
  plan_coverage: { Covered: 'ok', Partial: 'warn', Missing: 'bad', Unverified: 'info' },
  implementation: { Linked: 'ok', Partial: 'warn', 'Unverified association': 'warn', None: 'off' },
  verification: { 'Verified within recorded scope': 'ok', Partial: 'warn', Failed: 'bad', 'Historical only': 'warn',
    Unverified: 'info' },
};
const LABEL = { plan_coverage: 'Plan', implementation: 'Implementation', verification: 'Verification' };
const STATE_TEXT = {
  not_built: ['Not built yet', 'The background run builds the evidence graph from your cached records. Check back after the next run.'],
  rebuilding: ['Being rebuilt', 'Your profile changed, so the graph is being rebuilt for it. Nothing from before the change is shown.'],
  revoked: ['Not available', 'This ticket is outside your current profile, so nothing about it is shown.'],
};

export function StatusChip({ dim, st }) {
  const s = st || {};
  return html`<span class="egx-status" title=${(LABEL[dim] || dim) + ': ' + (s.reason || s.state || '')}>
    <${Status} kind=${(KIND[dim] || {})[s.state] || 'info'}>${s.state || 'Unknown'}</${Status}></span>`;
}

// How the Jira card was read, by the source reason (graphbuild.REASONS): the card read and the requirements found in
// it are different facts, so a card read with no criteria is not shown as a success.
const SOURCE = {
  read: ['Jira card read', 'ok'],
  empty: ['Jira card read · no acceptance criteria', 'info'],
  truncated: ['Jira card read in part · criteria cut off', 'warn'],
  partial: ['Jira card read with gaps', 'warn'],
  read_failed: ['Jira card read failed', 'bad'],
  not_found: ['Jira says the issue does not exist', 'bad'],
  not_cached: ['No Jira card cached yet', 'off'],
};

export function sourceBadge(s, d) {
  const byReason = SOURCE[s.reason];
  const [text, kind] = byReason || (s.state === 'current' ? ['Jira card read', 'ok'] : s.state === 'partial'
    ? ['Jira card read in part', 'warn'] : s.state === 'inaccessible' ? ['Jira card unavailable', 'off'] : ['Jira card state unknown', 'info']);
  return { text: text + ((d || {}).as_of_build ? ' (at the last build)' : ''), kind };
}

function SourceLine({ env }) {
  const g = env.graph || {}, s = env.snapshot || {}, d = env.source_diagnostic || {};
  const badge = sourceBadge(s, d);
  // With no requirements, a behind index matters only when the card changed since the build (as_of_build): other
  // inputs (commits, runs, files) never add requirements, so it is said quietly instead of as a warning.
  const quietBehind = !(env.requirements || {}).total && !d.as_of_build;
  return html`<p class="egx-source">
    <${Status} kind=${badge.kind} quiet=${true}>${badge.text}</${Status}>
    <span title=${'Snapshot ' + (g.snapshot == null ? '—' : g.snapshot)}>Evidence updated ${g.built_at ? fmtTs(g.built_at) : '—'}</span>
    ${g.stale ? (quietBehind
      ? html`<span class="muted egx-behind">Newer activity is added on the next background run</span>`
      : html`<${Status} kind="warn">Behind: the inputs changed since this was built; the next background run updates it</${Status}>`) : null}
    ${(s.gaps || []).length && s.reason !== 'not_cached' ? html`<span class="muted">${plural(s.gaps.length, 'source gap')}: ${s.gaps[0]}</span>` : null}
  </p>`;
}

// ------------------------------------------------------------------ a ticket without requirements
// An empty card is the common case and nothing is broken: one line, with the way to add criteria folded. Any other
// reason (no card cached, a failed read, a wrong key) has an action worth doing, so it shows.
function NoRequirements({ env }) {
  const reason = (env.snapshot || {}).reason;
  if (reason === 'empty') return html`<div class="egx-notice"><p>Without acceptance criteria, the evidence below can't be traced requirement by requirement.</p>
    <details><summary>How to add them</summary><p><${Advice} text=${env.next_action} /></p></details></div>`;
  return html`<div class="egx-notice"><p><strong>No requirements yet</strong> · ${env.source_diagnostic?.reason_text || env.snapshot?.reason || 'No criteria were read from the Jira card.'}</p>
    <p class="egx-next"><strong>Next action</strong><span><${Advice} text=${env.next_action} /></span></p></div>`;
}

function Recorded({ env, ticket, item, source, ev }) {
  return html`<div class="egx-stack">
    <section class="egx-panel egx-stands" aria-label="Where it stands">
      ${item?.tldr ? html`<h2>Where it stands</h2><p class="egx-tldr">${item.tldr}</p>` : null}
      <${SourceLine} env=${env} />
      <${NoRequirements} env=${env} />
    </section>
    ${source ? html`<${Impact} ticket=${ticket} id=${source} publication=${env.graph} initial />` : null}
    <${KeyFindings} ticket=${ticket} expected=${item?.counts?.findings} />
    <section class="egx-panel egx-trace" aria-labelledby="egx-trace-h">
      <div class="egx-panel-head"><h2 id="egx-trace-h" tabindex="-1">Recorded evidence</h2></div>
      <${Explorer} ticket=${ticket} publication=${env.graph} kind=${ev} />
      <${Records} ticket=${ticket} counts=${item?.counts} />
    </section>
    <${TicketConnections} ticket=${ticket} />
    <div><${Databases} ticket=${ticket} publication=${env.graph} />
      <${Extras} ticket=${ticket} env=${env} /></div>
  </div>`;
}

function Extras({ ticket, env, active }) {
  return html`<${Reveal} className="egx-pr" label="Review before PR" hint="PRs, checks and gaps as text to copy"><${Review} ticket=${ticket} publication=${env.graph} /></${Reveal}>
    <${Reveal} key=${ticket} className="egx-history" keep label="What changed" hint="Since the last update, yesterday or a date">
      <${Timeline} key=${active?.id} ticket=${ticket} active=${active} publication=${env.graph}><${Changes} ticket=${ticket} /></${Timeline}>
    </${Reveal}>`;
}

function columns(pick) {
  return [
    { id: 'alias', label: 'Requirement', value: (r) => r.ordinal == null ? 1e9 : r.ordinal,
      render: (r) => html`<button type="button" class="egx-req" data-id=${r.id} onClick=${() => pick(r.id)}>
        ${r.critical ? html`<span class="egx-critical" title="Needs attention first"><${Status} kind="bad">Critical</${Status}></span>` : null}
        <strong>${r.alias || r.id}</strong>${r.excluded ? html`<span class="small">Excluded</span>` : null}</button>` },
    { id: 'text', label: 'Wording', render: (r) => html`<span class="egx-text">${r.text}</span>` },
    { id: 'plan', label: 'Plan', render: (r) => html`<span class="egx-compact-label" aria-hidden="true">Plan</span><${StatusChip} dim="plan_coverage" st=${r.statuses.combined.plan_coverage} />` },
    { id: 'impl', label: 'Implementation', render: (r) => html`<span class="egx-compact-label" aria-hidden="true">Implementation</span><${StatusChip} dim="implementation" st=${r.statuses.combined.implementation} />` },
    { id: 'ver', label: 'Verification', render: (r) => html`<span class="egx-compact-label" aria-hidden="true">Verification</span><${StatusChip} dim="verification" st=${r.statuses.combined.verification} />` },
  ];
}

function Group({ title, rows, sel, pick, open }) {
  if (!rows.length) return null;
  const table = sel ? html`<div class="egx-nav-rows">${rows.map(r => html`<button type="button" key=${r.id}
      class="egx-req" aria-pressed=${String(sel === r.id)} onClick=${() => pick(r.id)}>
      <span class="egx-nav-key"><strong>${r.alias || r.id}</strong>${r.excluded ? 'Excluded' : r.critical ? 'Critical' : ''}</span>
      <span class="egx-text">${r.text}</span>
      <${StatusChip} dim="verification" st=${r.statuses.combined.verification} />
    </button>`)}</div>`
    : html`<${DataTable} caption=${title} columns=${columns(pick)} rows=${rows} rowKey=${(r) => r.id} />`;
  return open || (sel && rows.some(r => r.id === sel)) ? html`<section class="sec egx-group"><h2>${title}</h2>${table}</section>`
    : html`<details class="more egx-group"><summary>${title} (${rows.length})</summary>${table}</details>`;
}

// Up / Down move between the requirement buttons (Enter selects: they are buttons).
function listKeys(e) {
  if ((e.key !== 'ArrowDown' && e.key !== 'ArrowUp') || !e.target.classList || !e.target.classList.contains('egx-req')) return;
  const all = Array.from(document.querySelectorAll('.egx-list .egx-req')).filter(el => el.getClientRects().length);
  const next = all[all.indexOf(e.target) + (e.key === 'ArrowDown' ? 1 : -1)];
  if (next) { e.preventDefault(); next.focus(); }
}

function useRequirements(env, ticket) {
  const [more, setMore] = useState({ rows: [], next: env.next_cursor, busy: false, error: '' });
  useEffect(() => setMore({ rows: [], next: env.next_cursor, busy: false, error: '' }), [env.snapshot_id]);
  const critical = new Set((env.critical || {}).ids || []);
  const rows = env.rows.concat(more.rows).map((r) => Object.assign({}, r, { critical: r.critical || critical.has(r.id) }));
  const loadMore = () => {
    setMore((m) => Object.assign({}, m, { busy: true }));
    api('/api/graph?view=summary&ticket=' + encodeURIComponent(ticket) + '&cursor=' + encodeURIComponent(more.next)).then(
      (d) => setMore((m) => ({ rows: m.rows.concat(d.rows || []), next: d.next_cursor, busy: false, error: '' })),
      (e) => setMore((m) => Object.assign({}, m, { busy: false, error: e.message })));
  };
  return { rows, more, loadMore };
}

function Requirements({ rows, more, loadMore, total, sel, pick, ticket, publication }) {
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState('all');
  const [term, setTerm] = useState('');
  useEffect(() => {
    const timer = setTimeout(() => setTerm(query.trim()), 180);
    return () => clearTimeout(timer);
  }, [query]);
  const filtered = term || filter !== 'all';
  return html`<div class="egx-list" onKeyDown=${listKeys}>
    <div class="egx-find-req">
      <input type="search" aria-label="Find requirement" placeholder="Find requirement" maxlength="120" value=${query}
        onInput=${e => setQuery(e.currentTarget.value)} />
      <select aria-label="Requirement filter" value=${filter} onChange=${e => setFilter(e.currentTarget.value)}>
        <option value="all">All</option><option value="open">Has gaps</option>
        <option value="critical">Critical</option><option value="excluded">Excluded</option>
      </select>
    </div>
    ${filtered ? html`<${Projection} path=${graphPath('find', ticket, { query: term, filter })} publication=${publication}>${d => html`
      <p role="status" class="small muted">${d.total ? plural(d.total, 'match', 'matches') : 'No matching requirements'}</p>
      <${Group} title="Results" rows=${d.items} sel=${sel} pick=${pick} open=${true} />`}</${Projection}>`
      : html`<${Groups} rows=${rows} more=${more} loadMore=${loadMore} total=${total} sel=${sel} pick=${pick} />`}
  </div>`;
}

function Groups({ rows, more, loadMore, total, sel, pick }) {
  const live = rows.filter((r) => r.status === 'current');
  const unconfirmed = rows.filter((r) => r.status === 'unconfirmed');
  const removed = rows.filter((r) => r.status === 'removed');
  return html`<div>
    <${Group} title="Requirements" rows=${live} sel=${sel} pick=${pick} open=${true} />
    <${Group} title="Not confirmed in a task baseline" rows=${unconfirmed} sel=${sel} pick=${pick} open=${!live.length} />
    <${Group} title="Removed from Jira" rows=${removed} sel=${sel} pick=${pick} open=${false} />
    ${more.next ? html`<p><button type="button" class="btn" disabled=${more.busy} onClick=${loadMore}>
      ${more.busy ? 'Loading…' : 'Load more'}</button> <span class="muted small">${rows.length} of ${total} shown</span></p>` : null}
    ${more.error ? html`<${Status} kind="bad">${more.error}</${Status}>` : null}
  </div>`;
}

// ------------------------------------------------------------------ the trace
const LAYERS = [['plan steps', 'Plan steps'], ['code changes', 'Code'], ['commits', 'Commits'], ['tests and runs', 'Tests'],
  ['pull requests', 'Pull requests'], ['release evidence', 'Release']];
const LINK = { ADDRESSED_BY: 'plan step for it', IMPLEMENTED_BY: 'implements it', COVERED_BY_TEST: 'test for it',
  SUPPORTED_BY: 'evidence for it', PART_OF_COMMIT: 'part of commit', EXECUTED_IN: 'run of the test', INCLUDED_IN_PR: 'in pull request',
  CHECKED_BY: 'CI check of the PR', HAS_RELEASE_EVIDENCE: 'release evidence', EQUIVALENT_TO: 'same patch as',
  CHERRY_PICKED_FROM: 'cherry-picked from', SQUASHED_INTO: 'squashed into' };
const BASES = [['', 'All links'], ['observed', 'Observed'], ['declared', 'Declared'], ['inferred', 'Inferred']];

function basisLine(e, filtered) {
  if (!e) return filtered ? 'Other ticket evidence · filters active' : 'Ticket level · no link in this trace';
  return e.basis + (e.basis === 'inferred' && e.confidence != null ? ' · ' + e.confidence : '') + ' · ' + (LINK[e.type] || e.type);
}
// Flag individual results for review. Only the ledger determines requirement verification.
function isGap(i) {
  if (typeof i.review === 'boolean') return i.review;
  const e = i.edge || {};
  const a = i.node.attrs || {};
  return i.node.lifecycle !== 'current' || e.basis === 'inferred' || e.ambiguous
    || (e.applicability && e.applicability !== 'current')
    || [e.outcome, a.status, a.outcome, a.ci].some(v => ['failed', 'failure', 'error', 'fail'].includes(v));
}

function Card({ item, filtered, open, toggle, ticket, publication }) {
  const n = item.node, e = item.edge, id = 'egx-d-' + n.id;
  const facts = [['Type', n.type.replace(/_/g, ' ')], ['Lifecycle', n.lifecycle.replace(/_/g, ' ')], ['Source', n.source_ref]];
  if (e) facts.push(['Link', e.type + ' (' + e.basis + (e.confidence != null ? ', confidence ' + e.confidence : '') + ')'],
    ['Evidence', e.evidence_ref], ['Applies', e.applicability ? e.applicability + (e.reason ? ' (' + e.reason + ')' : '') : ''],
    ['Declared by', (e.declarations || []).map((d) => d.by + (d.at ? ' at ' + String(d.at).replace('T', ' ').slice(0, 16) : '')).join('; ')]);
  Object.keys(n.attrs || {}).forEach((k) => {
    const v = n.attrs[k];
    if (v != null && v !== '' && typeof v !== 'object') facts.push([k.replace(/_/g, ' '), String(v)]);
    else if (v && typeof v === 'object' && v.state) facts.push([k.replace(/_/g, ' '), v.state + (v.text ? ': ' + v.text : '')]);
  });
  return html`<li class=${'egx-card' + (e && e.basis === 'inferred' ? ' egx-inferred' : '') + (open ? ' open' : '')}>
    <button type="button" class="egx-card-btn" aria-expanded=${open ? 'true' : 'false'} aria-controls=${id} onClick=${toggle}>
      <span class="egx-card-label">${n.label}</span>
      <span class="egx-basis">${basisLine(e, filtered)}</span>
      ${e && e.basis === 'inferred' ? html`<${Status} kind="warn">Inferred: a suggestion, not counted</${Status}>` : null}
      ${n.lifecycle !== 'current' ? html`<${Status} kind="warn">${n.lifecycle.replace(/_/g, ' ')}</${Status}>` : null}
    </button>
    <dl id=${id} class="kv egx-detail" hidden=${!open}>${facts.filter((x) => x[1]).map((x) => [html`<dt key=${'t' + x[0]}>${x[0]}</dt>`, html`<dd key=${'d' + x[0]}>${x[1]}</dd>`])}</dl>
    ${open ? html`<${Impact} ticket=${ticket} id=${n.id} publication=${publication} />` : null}
  </li>`;
}

function Filters({ f, setF }) {
  return html`<div class="egx-filters" role="group" aria-label="Trace filters">
    <div class="seg" role="group" aria-label="Link basis">${BASES.map(([v, label]) => html`<button key=${v || 'all'} type="button"
      class="btn quiet" aria-pressed=${(f.basis || '') === v ? 'true' : 'false'} onClick=${() => setF({ basis: v })}>${label}</button>`)}</div>
    <label class="egx-check"><input type="checkbox" checked=${!!f.hist} onChange=${(e) => setF({ hist: e.currentTarget.checked ? '1' : '' })} /> Include historical</label>
    <label class="egx-check"><input type="checkbox" checked=${!!f.gaps} onChange=${(e) => setF({ gaps: e.currentTarget.checked ? '1' : '' })} /> Only gaps</label>
  </div>`;
}

function TextTrace({ req, layers, other, empty }) {
  return html`<ul class="egx-textlist">
    <li><strong>Requirement ${req.alias || req.id}</strong> (${req.status}): ${req.text}</li>
    ${layers.map(([layer, title, items]) => html`<li key=${layer}>${title}: ${items.length ? '' : empty(layer)}
      ${items.length ? html`<ul>${items.map((i) => html`<li key=${i.node.id}>${i.node.label} — ${basisLine(i.edge)}${i.node.lifecycle !== 'current' ? ' (' + i.node.lifecycle.replace(/_/g, ' ') + ')' : ''}</li>`)}</ul>` : null}</li>`)}
    <li>Other evidence on this ticket: ${other.length ? '' : empty('ticket evidence')}${other.length ? html`<ul>${other.map((i) => html`<li key=${i.node.id}>${i.node.label} (${i.node.type.replace(/_/g, ' ')})</li>`)}</ul>` : null}</li>
  </ul>`;
}

const LAYER_ICON = ['setup', 'file', 'branch', 'health', 'capture', 'release'];

// Render the returned verdicts and their reasons, including differing results across tasks.
function ResolvedVerdicts({ row, ticket, onRow }) {
  useEffect(() => { if (row) onRow(row); }, [row]);
  return row ? html`<${Verdicts} row=${row} ticket=${ticket} />` : null;
}

function Verdicts({ row, ticket, requirement, publication, onRow }) {
  if (!row) return html`<${Projection} path=${graphPath('explain', ticket, { requirement })} publication=${publication}>
    ${d => html`<${ResolvedVerdicts} row=${d.row} ticket=${ticket} onRow=${onRow} />`}</${Projection}>`;
  const { combined, scopes = [] } = row.statuses;
  const failures = scopes.filter(s => !s.excluded && s.verification?.state === 'Failed');
  const measures = (st) => html`<div class="egx-measures">${Object.entries(LABEL).map(([dim, label]) =>
    html`<div key=${dim}><span class="egx-dim">${label}</span><${StatusChip} dim=${dim} st=${st[dim]} />
      <span class="egx-why">${st[dim]?.reason}</span></div>`)}</div>`;
  return html`${row.excluded ? html`<p class="small">Excluded from coverage counts</p>` : measures(combined)}
    ${scopes.length ? html`<details class="egx-scopes"><summary>${plural(scopes.length, 'task')} · Evidence by repository
      ${failures.length ? html`<span class="egx-failed">${failures.map(s => s.repository).join(', ')} · Failed</span>` : null}</summary>
      ${scopes.map(s => html`<div key=${s.workflow} class="egx-scope">
        <a href=${href('tickets', ticket, { tab: 'plan', w: s.workflow, view: 'verify', section: 'ledger' })}>
          ${s.repository} · ${s.alias || row.alias} · Verification ledger</a>
        ${s.excluded ? ' · Excluded' : null}${measures(s)}</div>`)}
    </details>` : null}`;
}

function Trace({ ticket, req, rows, f, setF, onResolved, publication }) {
  const path = '/api/graph?view=trace&ticket=' + encodeURIComponent(ticket) + '&requirement=' + encodeURIComponent(req)
    + (f.basis ? '&basis=' + f.basis : '') + (f.hist ? '&history=1' : '');
  const response = useGraphApi(path);
  const res = response.path === path ? response : { loading: true };
  const [more, setMore] = useState({ items: [], next: null, busy: false });
  const [open, setOpen] = useState('');
  const [asText, setAsText] = useState(false);
  const env = res.data;
  const canonical = env?.requirement?.id;
  useEffect(() => {
    if (canonical && canonical !== req) onResolved(prev => prev?.req === req && prev.id === canonical ? prev : { req, id: canonical });
  }, [req, canonical]);
  // Reset before the new cards are interactive so the first activation survives.
  useLayoutEffect(() => { setMore({ items: [], next: null, busy: false }); setOpen(''); }, [path, env && env.snapshot_id]);
  const close = (e) => {   // Escape closes the open card and returns focus to it
    if (e.key !== 'Escape' || !open) return;
    const btn = document.getElementById(open)?.previousElementSibling;
    setOpen('');
    if (btn) btn.focus();
  };
  const loadMore = () => {
    const cursor = more.next || env.next_cursor;
    setMore((m) => Object.assign({}, m, { busy: true }));
    api(path + '&cursor=' + encodeURIComponent(cursor)).then(
      (d) => setMore((m) => ({ items: m.items.concat(d.items || []), next: d.next_cursor, busy: false })),
      (e) => setMore((m) => Object.assign({}, m, { busy: false, error: e.message })));
  };
  const body = (d) => {
    if (d.graph?.snapshot !== publication.snapshot || d.graph?.content !== publication.content)
      return html`<p role="alert">The evidence snapshot changed. <button class="btn" onClick=${() => location.reload()}>Reload ticket</button></p>`;
    if (!d.requirement) return html`<${Empty} title="Trace unavailable">The graph is being prepared. Check again after the next background run.</${Empty}>`;
    const all = d.items.concat(more.items);
    const linked = all.filter((i) => i.layer !== 'ticket evidence');
    const other = all.filter((i) => i.layer === 'ticket evidence');
    const shown = f.gaps ? linked.filter(isGap) : linked;
    const layers = LAYERS.map(([layer, title]) => [layer, title, shown.filter((i) => i.layer === layer)]);
    const next = more.items.length ? more.next : d.next_cursor;
    const r = d.requirement;
    const card = (i) => {
      const id = 'egx-d-' + i.node.id;
      return html`<${Card} key=${id} ticket=${ticket} publication=${d.graph} item=${i} filtered=${f.basis || f.gaps} open=${open === id} toggle=${() => setOpen(open === id ? '' : id)} />`;
    };
    const count = (layer) => (d.totals || {})[layer] || 0;
    const looseOnly = !f.paths && !f.basis && !f.gaps && count('ticket evidence') > 0 && !LAYERS.some(([layer]) => count(layer));
    const empty = (layer) => {
      if (count(layer) && !all.some(i => i.layer === layer)) return 'Not yet loaded';
      if (f.gaps && count(layer)) return 'No gaps shown';
      return f.basis ? 'No match for this filter' : 'Nothing recorded';
    };
    return html`<div class=${looseOnly ? 'egx-columns egx-unmapped' : 'egx-columns'} onKeyDown=${close}>
        <section class="egx-col egx-col-req" aria-label="Requirement">
          <h3><span>${r.alias || r.id}</span>${r.text}</h3>
          ${f.gaps ? html`<${Gaps} ticket=${ticket} requirement=${r.id} publication=${d.graph} />` : null}
          ${d.filtered_count ? html`<p class="small muted">${d.filtered_count} linked items hidden by the link filter</p>` : null}
          <${Verdicts} key=${r.id} publication=${d.graph} requirement=${r.id} row=${rows.find(row => row.id === r.id)} ticket=${ticket}
            onRow=${row => onResolved({ req, id: r.id, row })} />
          <${Citations} key=${r.id} ticket=${ticket} requirement=${r.id} publication=${d.graph} />
          ${r.revisions?.length > 1 ? html`<details class="egx-scopes"><summary>Compare wording (${r.revisions.length})</summary>
            ${r.revisions.map(v => html`<p key=${v.id}><strong>${v.lifecycle}</strong> · ${v.text || 'Wording unavailable'}</p>`)}
          </details>` : null}
        </section>
        ${f.paths ? html`<${Paths} ticket=${ticket} requirement=${r.id} publication=${d.graph} filters=${f} labels=${LINK} />` : null}
        ${!f.paths && layers.map(([layer, title, items], index) => html`<section key=${layer} class=${'egx-col' + (items.length ? ' egx-has-items' : '')} aria-label=${title}>
          <h3><${Icon} name=${LAYER_ICON[index]} size=${17} />${title}
            <span class="egx-number">${items.length < count(layer) ? items.length + ' of ' : ''}${count(layer)}</span></h3>
          ${items.length ? html`<ul class="egx-cards">${items.map(card)}</ul>` : html`<p class="muted small">${empty(layer)}</p>`}</section>`)}
      </div>
      ${more.error ? html`<p role="alert">${more.error}</p>` : null}
      ${next ? html`<p><button type="button" class="btn" disabled=${more.busy} onClick=${loadMore}>${more.busy ? 'Loading…' : 'Load more of the trace'}</button>
        <span class="muted small">${all.length} of ${d.total} shown</span></p>` : null}
      <p><button type="button" class="btn quiet" aria-expanded=${asText ? 'true' : 'false'} aria-controls="egx-text-trace" onClick=${() => setAsText(!asText)}>Show as text</button></p>
      <div id="egx-text-trace" hidden=${!asText}><${TextTrace} req=${r} layers=${layers} other=${other} empty=${empty} /></div>
      ${looseOnly ? html`<p class="egx-unlinked">This ticket has evidence, but no link to this requirement is shown.${' '}
        <a href=${href('tickets', ticket, { tab: 'plan' })}>Review the mapping in Plan &amp; verify</a></p>` : null}
      <details class="more egx-other" key=${String(looseOnly)} open=${looseOnly} onKeyDown=${close}><summary>Other evidence on this ticket (${count('ticket evidence')})</summary>
        ${other.length ? html`<ul class="egx-cards">${other.map(card)}</ul>` : html`<p class="muted small">${empty('ticket evidence')}</p>`}</details>`;
  };
  return html`<div class="egx-mode seg" role="group" aria-label="Trace view">
      ${[['', 'Cards'], ['paths', 'Relationships']].map(([mode, title]) =>
        html`<button class="btn quiet" aria-pressed=${String(f.paths === !!mode)} onClick=${() => setF({ mode })}>${title}</button>`)}
    </div>
    <${Filters} f=${f} setF=${setF} />
    ${res.error ? html`<${Status} kind="bad">${res.error.message}</${Status}>` : html`<${Load} res=${res} lines=${5}>${body}</${Load}>`}`;
}

function Changes({ ticket }) {
  const [since, setSince] = useState('');
  const [asked, setAsked] = useState('');
  const path = '/api/graph?view=changes&ticket=' + encodeURIComponent(ticket) + (asked ? '&since=' + asked : '');
  const res = useGraphApi(path);
  const [more, setMore] = useState({ items: [], next: null, busy: false });
  useEffect(() => setMore({ items: [], next: null, busy: false }), [path, res.data && res.data.snapshot_id]);
  const loadMore = (cursor) => {
    setMore((m) => Object.assign({}, m, { busy: true }));
    api(path + '&cursor=' + encodeURIComponent(cursor)).then(
      (d) => setMore((m) => ({ items: m.items.concat(d.items || []), next: d.next_cursor, busy: false })),
      () => setMore((m) => Object.assign({}, m, { busy: false })));
  };
  const rows = (d) => d.items.concat(more.items);
  const next = (d) => (more.items.length ? more.next : d.next_cursor);
  return html`<div class="egx-changes">
    <form class="egx-since" onSubmit=${(e) => { e.preventDefault(); setAsked(/^\d+$/.test(since) ? since : ''); }}>
      <label for="egx-since">Since journal position</label>
      <input id="egx-since" inputmode="numeric" value=${since} placeholder="latest change" onInput=${(e) => setSince(e.currentTarget.value)} />
      <button type="submit" class="btn quiet">Show</button></form>
    <${Load} res=${res} lines=${3}>${(d) => d.baseline !== 'ok'
      ? html`<${Status} kind="warn">${'Changes unavailable: ' + (d.reason || 'unknown')}</${Status}>`
      : html`<p class="muted small">After ${d.from} up to ${d.to} (${plural(d.entries, 'entry', 'entries')})</p>
        ${rows(d).length ? html`<ul class="egx-changelist">${rows(d).map((i, n) => html`<li key=${n}><strong>${i.category}</strong>: ${i.kind || ''}
          ${i.label || (i.id ? String(i.id).slice(0, 12) : '')}${i.from !== undefined ? ' ' + (i.from || '—') + ' → ' + (i.to || '—') : i.state ? ' (' + i.state + ')' : ''}</li>`)}</ul>`
        : html`<p class="muted small">Nothing changed in this window.</p>`}
        ${next(d) ? html`<p><button type="button" class="btn" disabled=${more.busy} onClick=${() => loadMore(next(d))}>${more.busy ? 'Loading…' : 'Load more changes'}</button>
          <span class="muted small">${rows(d).length} of ${d.total} shown</span></p>` : null}`}</${Load}>
  </div>`;
}

function Summary({ env, ticket, sel, pick, f, setF, source, counts, ev }) {
  const r = env.requirements || {};
  const list = useRequirements(env, ticket);
  const initial = list.rows.find(row => row.status === 'current') || list.rows[0];
  // A saved filter also identifies a trace view in older bookmarks.
  const selected = sel || ((f.basis || f.hist || f.gaps) && initial && initial.id);
  const [resolved, setResolved] = useState(null);
  const bookmark = resolved?.req === selected ? resolved : null;
  const active = list.rows.find(row => row.id === (bookmark?.id || selected)) || bookmark?.row;
  const counted = r.total - r.removed - r.excluded;
  const verified = env.counts?.verification?.['Verified within recorded scope'] || 0;
  const returning = useRef(null);
  const back = () => {
    returning.current = active?.id || selected;
    setF({ req: '', hist: '', gaps: '', basis: '', mode: '' });
  };
  useLayoutEffect(() => {
    if (selected || !returning.current) return;
    const buttons = Array.from(document.querySelectorAll('.egx-list .egx-req'));
    const button = buttons.find(el => el.dataset.id === returning.current) || buttons[0];
    if (!button) return;
    returning.current = null;
    const group = button.closest('details');
    if (group) group.open = true;
    button.focus();
  }, [selected, list.rows.length]);
  return html`
    <div class="egx-overview">
      <p class="egx-next"><${Icon} name="capture" size=${20} /><strong>Next action</strong><span>${env.next_action}</span>
        ${env.next_issue && !selected ? html`<button class="btn quiet egx-inspect" onClick=${() => pick(env.next_issue.requirement)}>Inspect</button>` : null}</p>
      <${SourceLine} env=${env} />
      ${env.source_coverage?.gaps?.length ? html`<p class="small"><${Status} kind="warn">Newer head observed</${Status}>
        Recheck the recorded revision before relying on earlier results.</p>` : null}
    </div>
    <div class="egx-summary">
      <span>${plural(r.total, 'requirement')} · ${r.current} confirmed in a task · ${r.unconfirmed} unconfirmed${r.removed ? ' · ' + r.removed + ' removed' : ''}${r.excluded ? ' · ' + r.excluded + ' excluded' : ''}</span>
      ${counted > 0 && verified === counted ? html`<${Status} kind="ok">Every requirement is verified within its recorded scope</${Status}>`
        : counted > 0 ? html`<span>${verified} of ${counted} verified in scope</span>` : null}
    </div>
    ${source ? html`<${Impact} ticket=${ticket} id=${source} publication=${env.graph} initial />` : null}
    <div class=${selected ? 'egx-workspace' : ''}>
      <${Requirements} ticket=${ticket} publication=${env.graph} ...${list} total=${env.total} sel=${active?.id || selected} pick=${pick} />
      ${selected ? html`<section class="sec egx-trace" aria-labelledby="egx-trace-h">
        <div class="sec-head"><h2 id="egx-trace-h" tabindex="-1">Requirement trace</h2>
          <button type="button" class="btn quiet" onClick=${back}><${Icon} name="left" size=${15} />Back to requirements</button></div>
        <${Trace} publication=${env.graph} key=${ticket + selected + env.snapshot_id + f.basis + f.hist} onResolved=${setResolved} ticket=${ticket} req=${selected} rows=${list.rows} f=${f} setF=${setF} />
      </section>` : html`<p class="small muted">Select a requirement to trace its evidence.</p>`}
    </div>
    <${Reveal} className="egx-investigate" initial=${!!ev} label="Investigate impact" hint="All recorded evidence, and what each item could affect">
      <${Explorer} ticket=${ticket} publication=${env.graph} kind=${ev} traced />
      <${Records} ticket=${ticket} counts=${counts} />
      <${Databases} ticket=${ticket} publication=${env.graph} />
      <${TicketConnections} ticket=${ticket} />
    </${Reveal}>
    ${r.current ? html`<${Reveal} className="egx-suggest" label="Review suggested links" hint="Possible matches to confirm">
      <${Suggestions} ticket=${ticket} publication=${env.graph} />
    </${Reveal}>` : null}
    <${Extras} ticket=${ticket} env=${env} active=${active} />`;
}

// What a ticket has on record, and up to two of its repositories: a row says whether it is worth opening.
const HELD = [['findings', 'finding'], ['requests', 'request'], ['queries', 'query', 'queries'], ['dbflow', 'database flow'], ['artifacts', 'artifact']];
function Held({ item }) {
  const counts = HELD.filter(([id]) => item.counts?.[id]).map(([id, one, many]) => plural(item.counts[id], one, many));
  const repos = item.repos || [];
  return html`${counts.length ? html`<small class="egx-held">${counts.join(' · ')}</small>` : null}
    ${repos.length ? html`<small title=${repos.join(', ')}>${repos.slice(0, 2).join(' · ')}${repos.length > 2 ? ' +' + (repos.length - 2) : ''}</small>` : null}`;
}

function RecentTickets({ list }) {
  const [query, setQuery] = useState('');
  const [limit, setLimit] = useState(8);
  const [attention, switchTo] = useState(false);
  const term = query.trim().toLowerCase();
  const matches = list.filter(t => [t.key, t.title, t.title_hint, ...(t.repos || [])].some(s => s?.toLowerCase().includes(term)));
  if (!list.length) return html`<${Empty} title="No recorded tickets" icon="tickets">Tickets appear here as you record work in your current profile.</${Empty}>`;
  const modes = html`<div class="egx-mode seg" role="group" aria-label="Ticket view">
    <button class="btn quiet" aria-pressed=${String(!attention)} onClick=${() => switchTo(false)}>Recent tickets</button>
    <button class="btn quiet" aria-pressed=${String(attention)} onClick=${() => switchTo(true)}>Needs attention</button>
  </div>`;
  if (attention) return html`${modes}<${Attention} list=${list} />`;
  return html`${modes}<section aria-labelledby="egx-recent">
    <div class="egx-find">
      <h2 id="egx-recent">${term ? 'Matching tickets' : 'Recently active'}</h2>
      <label><${Icon} name="search" /><input type="search" aria-label="Search tickets" placeholder="Key, title or repository"
        value=${query} onInput=${e => { setQuery(e.currentTarget.value); setLimit(8); }} /></label>
    </div>
    <div class="egx-recent-list">
      ${matches.slice(0, limit).map(t => html`<a key=${t.key} class="egx-recent" data-phase=${t.status_stage || 'unknown'} href=${href('graph', '', { ticket: t.key })}>
        <span class="egx-key"><i class="tk-orb"></i>${t.key}</span>
        <span class="egx-ticket-title">${t.title || (t.title_hint ? 'Hint · ' + t.title_hint : 'View ticket evidence')}
          <${Held} item=${t} /></span>
        <span class="egx-stage">${t.status_inferred && !t.jira_status ? 'Inferred · ' : ''}${t.status || 'Status unknown'}</span>
        <span class="egx-date">${fmtDay(t.last, true)}</span><${Icon} name="arrow" size=${17} />
      </a>`)}
    </div>
    <p class="small muted" role="status">${matches.length ? Math.min(limit, matches.length) + ' of ' + plural(matches.length, 'ticket') : 'No matching tickets. Try another key, title or repository.'}</p>
    ${limit < matches.length ? html`<button type="button" class="btn" onClick=${() => setLimit(limit + 20)}>Show more tickets</button>` : null}
  </section>`;
}

function Picker({ ticket, list }) {
  return html`<label class="egx-picker">Ticket
    <select aria-label="Choose a ticket" value=${ticket} onChange=${e => go(href('graph', '', { ticket: e.currentTarget.value }))}>
      <option value="">Recent tickets</option>
      ${list.map(t => html`<option key=${t.key} value=${t.key}>${t.key}${t.title ? ' · ' + t.title : ''}</option>`)}
    </select></label>`;
}

export function GraphPage({ route }) {
  const ticket = KEY_RE.test(route.params.ticket || '') ? route.params.ticket : '';
  const sel = route.params.req || '';
  const tickets = useApi('/api/tickets');
  const path = ticket ? '/api/graph?view=summary&ticket=' + encodeURIComponent(ticket) : null;
  const response = useApi(path);
  const res = response.path === path ? response : { loading: true };
  useEffect(() => { document.title = (ticket ? ticket + ' · ' : '') + 'Evidence graph · Chitragupta'; }, [ticket]);
  useEffect(() => () => pageKeys.set({}), []);
  const pick = (id) => {
    setParams({ req: id, node: '' });
    requestAnimationFrame(() => {
      const trace = document.querySelector('.egx-trace');
      if (!trace) return;
      const { top } = trace.getBoundingClientRect();
      if (top < 70 || top > innerHeight - 360) trace.scrollIntoView({ block: 'start' });
      if (matchMedia('(max-width: 1000px)').matches) document.getElementById('egx-trace-h')?.focus({ preventScroll: true });
      else document.querySelector('.egx-nav-rows [aria-pressed=true]')?.focus();
    });
  };
  const f = { basis: ['observed', 'declared', 'inferred'].indexOf(route.params.basis) >= 0 ? route.params.basis : '',
    paths: route.params.mode === 'paths', hist: route.params.hist === '1', gaps: route.params.gaps === '1' };
  const setF = (patch) => setParams(patch);   // in the URL: a filter never loses the selection or reloads the page
  const [denied, setDenied] = useState(null);
  useEffect(() => {
    setDenied(null);
    const clear = e => { if (e.detail === ticket) setDenied(ticket); };
    window.addEventListener('graph-denied', clear);
    return () => window.removeEventListener('graph-denied', clear);
  }, [ticket]);
  const revoked = ticket === denied || res.error && res.error.status === 403;
  const state = revoked ? 'revoked' : res.data && res.data.graph ? res.data.graph.state : '';
  const list = tickets.error ? [] : tickets.data?.tickets || [];
  const item = ticket && !revoked ? list.find(t => t.key === ticket) : null;
  const ev = route.params.ev || '';
  const source = /^g[a-z]_[0-9a-f]{24}$/.test(route.params.node || '') ? route.params.node : '';
  const known = ticket && ['ok', 'behind', 'not_built', 'rebuilding'].includes(state);
  const body = !ticket && !revoked ? html`<${Load} res=${tickets.error ? { ...tickets, data: null } : tickets}>${() => html`<${RecentTickets} list=${list} />`}</${Load}>`
    : STATE_TEXT[state] ? html`<div class=${'egx-state egx-' + state}><${Empty} title=${STATE_TEXT[state][0]} icon=${state === 'revoked' ? 'off' : 'wait'}>${STATE_TEXT[state][1]}</${Empty}>
        ${state === 'not_built' ? html`<${TicketConnections} key=${ticket} ticket=${ticket} />` : null}</div>`
      : html`<${Load} res=${res} lines=${8}>${(env) => (env.requirements || {}).total
        ? html`<${Summary} key=${ticket + env.snapshot_id} source=${source} counts=${item?.counts} ev=${ev} env=${env} ticket=${ticket} sel=${sel} pick=${pick} f=${f} setF=${setF} />`
        : html`<${Recorded} key=${ticket + env.snapshot_id} source=${source} item=${item} ev=${ev} env=${env} ticket=${ticket} />`}</${Load}>`;
  const open = ticket && !revoked;
  const title = item && (item.title || (item.title_hint ? 'Hint · ' + item.title_hint : ''));
  const stage = item && (item.jira_status || item.status);
  return html`<${Desk} className="egx-desk">
    ${known && html`<a class="h-link" href=${href('tickets', ticket)}><${Icon} name="left" size=${16} />${ticket}</a>`}
    <header class=${'tk-banner landscape egx-banner' + (open ? ' egx-focused' : '')}><${Scene} name="evidence" />
      ${open ? html`<p class="egx-eyebrow">Evidence graph · ${ticket}</p>` : null}
      <h1 id="page-title" tabindex="-1">${open ? title || ticket : 'Evidence graph'}</h1>
      ${ticket ? null : html`<p>What each ticket has on record, from findings to release.</p>`}
      ${known && html`<a class="btn primary" href=${href('companion', '', { ticket, view: 'handoff' })}>Prepare handoff<${Icon} name="arrow" size=${16} /></a>`}
    </header>
    ${item ? html`<p class="egx-states">
      ${stage ? html`<span class="egx-stage" data-phase=${item.status_stage || 'unknown'}><i class="tk-dot"></i>${item.jira_status ? 'Jira · ' : item.status_inferred ? 'Inferred · ' : ''}${stage}</span>` : null}
      ${item.last ? html`<span><${Icon} name="day" size=${16} />Last active ${fmtDay(item.last, true)}</span>` : null}
      ${item.minutes ? html`<span><${Icon} name="today" size=${16} />${fmtMin(item.minutes)} recorded</span>` : null}</p>` : null}
    <div class="h-tabs"><nav class="egx-links" aria-label="Evidence">
        <a href=${href('graph', '', { ticket: known ? ticket : '' })} aria-current="page">Evidence</a>
        ${known ? html`<a href=${href('tickets', ticket, { tab: 'plan' })}>Plan &amp; verify</a>` : null}
        <a href=${href('ticket-map', '', { ticket: known ? ticket : '' })}>Ticket map</a>
        ${known ? html`<a href=${href('knowledge', '', { tab: 'connections', node: STATE_TEXT[state] ? '' : JSON.stringify(['Ticket', ticket]) })}>Knowledge connections</a>` : null}
        <a href="#/history">Source history</a>
      </nav>
      ${ticket ? html`<${Picker} ticket=${revoked ? '' : ticket} list=${revoked ? [] : list} />` : null}</div>
    ${body}
  </${Desk}>`;
}
