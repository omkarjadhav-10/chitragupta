// Tickets: a filterable, sortable list (title, checkpoint or blocker, next action); and one ticket workspace with a
// header (goal, key, Jira status, task stage, attempts, an Actions menu) and three tabs: Overview (where it stands, the
// brief, your notes, delivery details: the earlier Branches & PRs and Notes tabs), Plan & verify (the Companion's task
// view, embedded) and Evidence (requirements and findings with their sources; Requests, DB flow, Queries, Artifacts
// and Timeline grouped by the question they answer). Every earlier ?tab= address still opens its exact section.
import { useEffect, useRef, useState } from '/vendor/hooks.module.js';
import { html } from '../lib/html.js';
import { useApi, fmtMin, fmtTs, fmtDay, setParams, href, plural, isHttp, EXPORT, parseDay, isoDay, notYours, route as routeStore, parseRoute } from '../lib/core.js';
import { Scene, Icon, Status, CopyButton, CodeBlock, Empty, Load, PageHead, TicketLink, Chip, Tabs, TabPanel, DataTable, Markdown, Diagram, Scroll, Skeleton, Menu } from '../lib/ui.js';
import { Desk, pageKeys, railStep, loadStyle } from '../lib/shell.js';
import { ShareButton } from '../lib/share.js';
import { Brief, BriefMeta } from './brief.js';
import { ReleasePlan, ReleaseLine } from '../lib/release.js';

// ------------------------------------------------------------------ branches & PRs (tk.git from branch tracking)
const DSYM = { in: '✓', same: '✓', squash: '✓', open: '…', missing: '✗', reverted: '↩', check: '?' };
const DLAB = { in: 'in target', same: 'same change in target', squash: 'via squash PR', open: 'PR open', missing: 'missing', reverted: 'reverted', check: 'check by hand' };
const DCLS = { in: 'good', same: 'good', squash: 'good', open: 'open', missing: 'bad', reverted: 'bad', check: 'check' };
const AKIND = { lost: 'Lost commits', 'only-copy': 'Only copy', gap: 'Gap', check: 'Check by hand', 'wrong-parent': 'Wrong parent', 'pr-base': 'PR base', unpushed: 'Not pushed', 'pr-stale': 'Stale PR' };
const BSTATE = { active: ['off', 'active'], pr_open: ['warn', 'PR open'], merged: ['ok', 'merged'], deleted_remote: ['off', 'deleted on remote'], abandoned: ['off', 'abandoned'] };
const PSTATE = { merged: 'ok', open: 'warn', draft: 'off', closed: 'off' };
function prSourceText(src) {
  return { gh: 'PR info from GitHub (gh)', glab: 'PR info from GitLab (glab)', az: 'PR info from Azure DevOps (az)',
    'merge-commit': 'PR info from merge commits (open PRs and reviews unavailable)', test: 'PR info from test data' }[src || ''] || 'PR info unavailable';
}
function shas(list) { return html`<span class="shas">${(list || []).map((c, i) => html`<code key=${i}>${String(c).slice(0, 9)}</code>`)}</span>`; }
export function GitAlerts({ g }) {
  let al = (g && g.alerts) || [];
  if (!al.length) return null;
  const rank = { lost: 0, 'only-copy': 1 };
  al = al.slice().sort((a, b) => (a.kind in rank ? rank[a.kind] : 9) - (b.kind in rank ? rank[b.kind] : 9));
  const bad = al.some((a) => a.kind === 'lost' || a.kind === 'only-copy');
  return html`<div class=${'alert' + (bad ? ' bad' : '')} role="alert" id="git-alerts"><${Icon} name=${bad ? 'bad' : 'warn'} size=${18} />
    <div class="grow"><strong>Branches and delivery need attention</strong><ul>${al.map((a, i) => html`<li key=${i}>
      <${Status} kind=${a.kind === 'lost' || a.kind === 'only-copy' ? 'bad' : 'warn'} quiet>${AKIND[a.kind] || a.kind}</${Status}>
      ${a.repo ? html` <span class="muted">${a.repo} ·</span>` : null} ${a.text} ${a.commits && a.commits.length ? shas(a.commits) : null}</li>`)}</ul></div></div>`;
}
function cellTitle(c) { return [c.why, c.pr ? 'PR #' + c.pr : '', c.via ? 'via ' + c.via : '', c.ref ? 'checked in ' + c.ref : ''].filter(Boolean).join(' · '); }
function GitMatrix({ e }) {
  const ts = e.targets || [], rows = e.rows || [];
  if (!ts.length || !rows.length) return e.strategy ? html`<p class="muted small">No commits for this ticket in this repo yet.</p>` : null;
  return html`<p class="gitsub">Delivery</p><${Scroll} label="Delivery matrix"><table><caption class="sr">Which commits reached which target branch</caption>
    <thead><tr><th scope="col">Commit</th><th scope="col">Subject</th>${ts.map((t) => html`<th scope="col" key=${t.role} title=${t.how || ''}>${t.name || t.role}${t.name !== t.role ? html` <span class="muted">${t.role}</span>` : null}</th>`)}</tr></thead>
    <tbody>${rows.map((r, i) => html`<tr key=${i}><td class="mono nowrap">${(r.shas || []).map((s, j) => html`<div key=${j}>${s}</div>`)}${(r.loose || []).length ? html`<div class="muted" title="cherry-picked with changes">~${r.loose.join(' ~')}</div>` : null}</td>
      <td>${r.subject}<div class="muted small">${fmtTs(r.date)}${(r.branches || []).length ? html` · <span class="mono">${r.branches.join(', ')}</span>` : null}</div></td>
      ${ts.map((t) => { const c = (r.cells || {})[t.role] || { s: 'missing' }; return html`<td key=${t.role} class=${'dv ' + (DCLS[c.s] || 'check')} title=${cellTitle(c)}>${(DSYM[c.s] || '?') + ' ' + (DLAB[c.s] || c.s)}</td>`; })}</tr>`)}</tbody>
  </table></${Scroll}>${e.rows_cut ? html`<p class="muted small">${e.rows_cut} older commits not shown.</p>` : null}`;
}
function GitBranches({ e }) {
  const bs = e.branches || [];
  if (!bs.length) return null;
  return html`<p class="gitsub">Branches</p><${Scroll} label="Branches"><table><caption class="sr">Branches linked to this ticket</caption>
    <thead><tr><th scope="col">Branch</th><th scope="col">Parent</th><th scope="col">Status</th><th scope="col">PRs</th><th scope="col" class="num">Commits</th><th scope="col" class="num">Unpushed</th><th scope="col" class="num">Ahead / behind</th><th scope="col">Linked by</th></tr></thead>
    <tbody>${bs.map((b) => {
      const st = BSTATE[b.status] || ['off', b.status || '—'];
      const inferred = b.parent_source === 'inferred' || b.role_guessed;
      const sup = b.suggested ? /superseded by (.+?)\)?$/.exec(b.suggested) : null;
      const where = [b.local ? 'local' : '', b.on_remote ? 'remote' : ''].filter(Boolean).join(' · ');
      return html`<tr key=${b.branch}><td><span class="mono">${b.branch}</span>${b.created_at ? html`<div class="muted small">created ${fmtTs(b.created_at)}</div>` : null}</td>
        <td><span class="mono">${b.parent || '—'}</span>${inferred ? html` <span class="muted">(inferred)</span>` : b.parent_source ? html` <${Chip}>${b.parent_source}</${Chip}>` : null}</td>
        <td><${Status} kind=${st[0]}>${st[1]}</${Status}>${b.suggested ? html`<div class="muted small" title=${b.suggested}>abandoned? (suggested)${sup ? html` · superseded by <span class="mono">${sup[1]}</span>` : null}</div>` : null}${where ? html`<div class="muted small">${where}</div>` : null}</td>
        <td class="nowrap">${(b.prs || []).length ? b.prs.map((n) => '#' + n).join(', ') : html`<span class="muted">—</span>`}</td>
        <td class="num">${b.own != null ? b.own : ''}</td><td class="num">${b.unpushed ? html`<strong>${b.unpushed}</strong>` : html`<span class="muted">0</span>`}</td>
        <td class="num">${b.ahead != null || b.behind != null ? '↑' + (b.ahead == null ? '?' : b.ahead) + ' ↓' + (b.behind == null ? '?' : b.behind) : html`<span class="muted">—</span>`}</td>
        <td>${b.link || '—'}</td></tr>`;
    })}</tbody></table></${Scroll}>`;
}
function GitPrs({ e }) {
  const ps = e.prs || [];
  if (!ps.length) return null;
  return html`<p class="gitsub">Pull requests</p><${Scroll} label="Pull requests"><table><caption class="sr">Pull requests for this ticket</caption>
    <thead><tr><th scope="col">PR</th><th scope="col">Title</th><th scope="col">Source to target</th><th scope="col">State</th><th scope="col">Review</th><th scope="col">Created</th><th scope="col">Merged</th></tr></thead>
    <tbody>${ps.map((p) => html`<tr key=${p.number}><td class="nowrap">${isHttp(p.url) && !EXPORT ? html`<a href=${p.url} rel="noopener noreferrer" target="_blank">#${p.number}<span class="sr"> (opens in a new tab)</span></a>` : '#' + p.number}</td>
      <td>${p.title || ''}</td><td class="mono small">${(p.source || '?') + ' → ' + (p.target || '?')}</td>
      <td><${Status} kind=${PSTATE[p.state] || 'off'}>${p.state || '—'}</${Status}></td><td>${p.review || '—'}</td>
      <td class="nowrap">${fmtTs(p.created_at)}</td><td class="nowrap">${p.merged_at ? fmtTs(p.merged_at) : html`<span class="muted">—</span>`}</td></tr>`)}</tbody></table></${Scroll}>`;
}
function GitTab({ g }) {
  const names = Object.keys((g && g.repos) || {}).sort();
  if (!names.length) return html`<${Empty} title="No branches tracked for this ticket" icon="branch">Branch tracking links branches and PRs once you commit on a branch named after the ticket. See docs/branch-tracking.md.</${Empty}>`;
  return html`<${GitAlerts} g=${g} />
    ${g.summary ? html`<p><strong>${g.summary}</strong>${g.checked_at ? html` <span class="muted">· checked ${fmtTs(g.checked_at)}</span>` : null}</p>` : null}
    ${names.map((n) => { const e = g.repos[n]; const lg = e.graph_legend || {}, ks = Object.keys(lg); return html`<div class="gitrepo" key=${n}>
      <h2><${Icon} name="branch" size=${18} />${n}</h2>
      <p class="small">${e.strategy ? html`Strategy <strong>${e.strategy}</strong>${e.strategy_how ? html` <span class="muted">(${e.strategy_how})</span>` : null}` : html`<span class="muted">${e.note || 'No branching strategy set for this repo'}</span>`} · ${prSourceText(e.pr_source)}</p>
      ${e.graph ? html`<${Diagram} code=${e.graph} label=${'Branch graph for ' + n} quiet="The branch graph couldn't be drawn here; the tables below have the same facts." />
        <p class="muted small">Highlighted dots start the base branches (their own history isn't drawn); crossed commits are missing from a target; tags mark merged PRs and cherry-picked copies.${ks.length ? ' Renamed in the graph: ' + ks.map((k) => k + ' = ' + lg[k]).join(', ') + '.' : ''}</p>`
        : e.graph_why ? html`<p class="muted small">No graph (${e.graph_why}); the tables below have everything.</p>` : null}
      <${GitMatrix} e=${e} /><${GitBranches} e=${e} /><${GitPrs} e=${e} /></div>`; })}`;
}

// A guessed title (the model's or the branch name's) is never shown as the title, only labelled as a hint.
function Hint({ t }) {
  return t.title_hint ? html`<span class="muted small" title="A guess from the work or the branch name, not the Jira title">hint: ${t.title_hint}</span>` : '—';
}
// ------------------------------------------------------------------ ticket tabs
const KIND = { root_cause: 'Root cause', finding: 'Findings', how_it_works: 'How it works', fix: 'Fix', decision: 'Decisions', config: 'Config',
  repro_test: 'Repro and tests', reference: 'References', blocker: 'Blockers', question: 'Open questions', todo: 'To do' };
const KIND_ICON = { root_cause: 'warn', blocker: 'bad', fix: 'ok', decision: 'check', question: 'info', todo: 'wait' };
function Finding({ i, byId }) {
  const rep = i.status === 'superseded' && byId ? byId[i.superseded_by] : null;
  const conf = i.status === 'hypothesis' ? 'hypothesis' : i.status === 'confirmed' ? 'confirmed' : i.confidence;
  return html`<li class="finding-row" id=${'i-' + i.id} tabindex="-1"><div class="finding-copy"><div class="t">${i.title}</div>${i.detail ? html`<div class="d">${i.detail}</div>` : null}
    ${i.review ? html`<div class="m"><strong>Needs review:</strong> ${i.review.why || 'maybe not this ticket'}${i.review.suggest ? ' (suggested: ' + i.review.suggest + ')' : ''}</div>` : null}
    ${i.status === 'superseded' ? html`<div class="m">Replaced by ${rep ? html`<a href=${'#i-' + rep.id} onClick=${(e) => { e.preventDefault(); const el = document.getElementById('i-' + rep.id); if (el) { for (let d = el.closest('details'); d; d = d.parentElement && d.parentElement.closest('details')) d.open = true; el.scrollIntoView({ block: 'center' }); el.focus({ preventScroll: true }); } }}>${rep.title}</a>` : 'a newer item'}</div>` : null}</div>
    <div class="finding-evidence" aria-label="Recorded evidence"><div>${[i.date, i.time].filter(Boolean).join(' ')}</div>
      ${conf ? html`<div>${conf} confidence</div>` : null}${i.closed_by ? html`<div>Done: ${i.closed_by}</div>` : null}
      ${[].concat(i.evidence || []).map((e, n) => html`<p key=${n}>${e}</p>`)}${i.ref ? html`<p class="mono">${i.ref}</p>` : null}</div></li>`;
}
// Current items per kind; done TODOs and items a newer one replaced are collapsed under each kind (K3).
function KindItems({ list, byId }) {
  const cur = list.filter((i) => i.status !== 'superseded' && i.status !== 'done');
  const done = list.filter((i) => i.status === 'done'), sup = list.filter((i) => i.status === 'superseded');
  return html`${cur.length ? html`<ul class="findings">${cur.map((i) => html`<${Finding} key=${i.id} i=${i} />`)}</ul>` : null}
    ${done.length ? html`<details class="more"><summary>Done (${done.length})</summary><ul class="findings">${done.map((i) => html`<${Finding} key=${i.id} i=${i} />`)}</ul></details>` : null}
    ${sup.length ? html`<details class="more"><summary>Superseded (${sup.length})</summary><ul class="findings">${sup.map((i) => html`<${Finding} key=${i.id} i=${i} byId=${byId} />`)}</ul></details>` : null}`;
}
// Items out of the current view stay one click away (archived ones: copied to another ticket or kept from a rebuild).
function Collapsed({ title, list, byId }) {
  if (!list.length) return null;
  return html`<details class="more"><summary>${title} (${list.length})</summary>
    <ul class="findings">${list.map((i) => html`<${Finding} key=${i.id} i=${i} byId=${byId} />`)}</ul></details>`;
}
// Everything extracted, one click away from the brief: current items per kind, done and superseded collapsed under
// each kind (K3), items that may be another ticket's under Needs review (K8), archived ones last.
function AllFindings({ t }) {
  const [opened, setOpened] = useState(false);
  const detail = useApi(opened && t.lazy ? '/api/tickets/' + encodeURIComponent(t.key) + '?section=findings' : null);
  const findings = detail.data && detail.data.key === t.key ? detail.data.findings : t.findings;
  const groups = {}, byId = {};
  findings.forEach((i) => { byId[i.id] = i; });
  const live = findings.filter((i) => !i.archived), archived = findings.filter((i) => i.archived);
  live.filter((i) => !i.review).forEach((i) => { (groups[i.kind] = groups[i.kind] || []).push(i); });
  const order = Object.keys(KIND).filter((k) => groups[k]).concat(Object.keys(groups).filter((k) => !KIND[k]));
  const count = (k) => groups[k].filter((i) => i.status !== 'superseded' && i.status !== 'done').length;
  return html`<details class="more allfind" id="all-findings" onToggle=${(e) => { if (e.currentTarget.open) setOpened(true); }}><summary><${Icon} name="search" size=${17} />All findings (${(t.record_counts || {}).items || findings.length})</summary>
    ${order.length ? order.map((k) => html`<section class="kindgroup" key=${k} aria-labelledby=${'kg-' + k}>
      <h2 id=${'kg-' + k}><${Icon} name=${KIND_ICON[k] || 'info'} size=${17} />${KIND[k] || k}<span class="tabcount">${count(k)}</span></h2>
      <${KindItems} list=${groups[k]} byId=${byId} /></section>`)
      : html`<${Empty} title="Nothing recorded for this ticket yet">Findings, root causes and decisions appear here as you work on it with Claude Code.</${Empty}>`}
    <${NeedsReview} t=${t} list=${live.filter((i) => i.review).concat(t.record_reviews || [])} />
    <${Collapsed} title="Archived" list=${archived} byId=${byId} /></details>`;
}
function RecordedKind({ t, kind }) {
  const [opened, setOpened] = useState(false);
  const detail = useApi(opened && t.lazy ? '/api/tickets/' + encodeURIComponent(t.key) + '?section=' + kind : null);
  const rows = detail.data && detail.data.key === t.key ? detail.data.records || [] : [];
  return html`<details class="more" onToggle=${(e) => { if (e.currentTarget.open) setOpened(true); }}><summary>All recorded ${kind} (${(t.record_counts || {})[kind] || 0})</summary>
    ${detail.loading ? html`<p class="muted">Loading recorded evidence…</p>` : null}
    ${detail.error ? html`<p class="muted">${detail.error.message}</p>` : null}
    <ul class="findings">${rows.map((r) => html`<li key=${r.id}><div class="t"><code>${r.name || (r.method ? r.method + ' ' : '') + (r.path || r.id)}</code></div>
      <div class="d">${r.purpose || r.role || ''}</div><div class="m">${r.relevance || 'core'}${r.hidden_reason ? ' · ' + r.hidden_reason : ''}</div></li>`)}</ul></details>`;
}
function queryGroups(t, qs) {
  if (!(t.core_ranked || {}).queries) return [['Recorded queries (not yet ranked)', qs.slice(0, 8)]];
  return [['Key queries', qs.filter(q => q.role !== 'context').slice(0, 5)],
    ['Also used', qs.filter(q => q.role === 'context').slice(0, 3)]];
}
function CoreRecords({ t, jump, tabHref }) {
  const core = t.core || {}, ranked = t.core_ranked || {};
  return html`${queryGroups(t, t.queries || []).filter(([, rows]) => rows.length).map(([title, rows]) => html`<section class="bsec" key=${title}><h2>${title}</h2><ul class="findings">${rows.map((q) => html`<li key=${q.id}>
      <a href=${tabHref('queries')} onClick=${(e) => { e.preventDefault(); jump('queries', 'q-' + q.id); }}>${q.purpose || 'Query'}</a>${q.role ? ' · ' + q.role : ''}</li>`)}</ul></section>`)}
    ${['tables', 'apis'].map((kind) => html`<section class="bsec" key=${kind}><h2>${ranked[kind] ? (kind === 'tables' ? 'Core tables' : 'Core APIs') : 'Recorded ' + (kind === 'tables' ? 'tables' : 'APIs') + ' (not yet ranked)'}</h2>
      <ul class="findings">${(core[kind] || []).map((r) => html`<li key=${r.id}><div class="t"><code>${r.name || (r.method || '') + ' ' + (r.path || '')}</code></div><div class="d">${r.purpose || ''}</div></li>`)}</ul>
      ${!EXPORT ? html`<${RecordedKind} t=${t} kind=${kind} />` : null}</section>`)}
    ${!EXPORT ? html`<${RecordedKind} t=${t} kind="files" />` : null}`;
}
// The timeline is already part of the overview. Only include recorded days,
// with the most recent first and a common scale across the visible bars.
function Activity({ t, jump, tabHref }) {
  const rows = t.timeline.slice(0, 5);
  const peak = Math.max(1, ...rows.map(d => d.minutes));
  return html`<section class="tk-activity" aria-labelledby="tk-activity-h">
    <h2 id="tk-activity-h">Recent work</h2>
    <div class="tk-total">${fmtMin(t.minutes)} <span>across ${plural(t.timeline.length, 'day')}</span></div>
    ${rows.map(d => html`<a key=${d.day} class="tk-day" href=${href('worklog', '', { date: d.day })} title=${'Worklog · ' + d.day}>
      <span>${fmtDay(d.day, true)}</span><span class="tk-track" aria-hidden="true"><span style=${{ width: (100 * d.minutes / peak) + '%' }}></span></span>
      <span>${fmtMin(d.minutes)}</span></a>`)}
    <a href=${tabHref('timeline')} onClick=${e => { e.preventDefault(); jump('timeline'); }}>Full timeline <${Icon} name="arrow" size=${16} /></a>
  </section>`;
}

// Overview: where the work stands (goal, checkpoint, changes since review, next action), then the brief, your notes
// and the delivery details (Branches & PRs with the release plan), each fold loading its detail when opened; the
// ticket's key queries, tables and APIs and every finding sit one click below (open in an export).
function Overview({ t, jump, tabHref, task, fold }) {
  const core = t.core || {};
  const n = (t.queries || []).length + (core.tables || []).length + (core.apis || []).length;
  const g = t.git || {};
  const nb = Object.values(g.repos || {}).reduce((a, e) => a + (e.branches || []).length, 0);
  const activity = !EXPORT && t.timeline && t.timeline.length > 0;
  return html`<div class=${activity ? 'tk-overview' : null}>
      <${Resume} t=${t} task=${task} jump=${jump} />
      ${activity ? html`<${Activity} t=${t} jump=${jump} tabHref=${tabHref} />` : null}
    </div>
    <details class="more ticket-brief" open=${EXPORT || !!(t.brief && t.brief.stale)}><summary><${Icon} name="knowledge" size=${17} />Ticket brief</summary>
      <${Brief} t=${t} jump=${jump} tabHref=${tabHref} />
    </details>
    ${fold('notes', 'Your notes', null, () => html`<${Notes} t=${t} />`)}
    ${fold('delivery', 'Delivery: branches, PRs and release', (t.lazy && !EXPORT && !t.git_loaded ? (t.record_counts || {}).branches : nb) || null,
      () => html`<${ReleasePlan} plan=${t.release_plan} brief=${t.release_brief} k=${t.key} /><${GitTab} g=${t.git} />`,
      (g.alerts || []).length > 0 || ((t.release_plan || {}).reminders || []).some((r) => r.severity === 'alert'))}
    ${t.focused ? html`<details class="more core-records" open=${EXPORT}><summary><${Icon} name="db" size=${17} />Queries, tables and APIs${n ? ' (' + n + ')' : ''}</summary>
      <${CoreRecords} t=${t} jump=${jump} tabHref=${tabHref} /></details>` : null}
    ${!(EXPORT && t.focused) ? html`<${AllFindings} t=${t} />` : null}`;
}
// Items recorded under this ticket that may be another ticket's (K8): never moved, resolved with an inbox line.
function NeedsReview({ t, list }) {
  if (!list.length) return null;
  return html`<details class="more"><summary>Needs review (${list.length})</summary>
    <p class="muted small">Recorded under ${t.key} but maybe not about it. A line in inbox.md resolves each: <span class="mono">${t.key}: keep &lt;id&gt;</span> keeps it, <span class="mono">${t.key}: move &lt;id&gt; &lt;KEY&gt;</span> copies it to that ticket and archives it here.</p>
    <ul class="findings">${list.map((i) => { const keep = t.key + ': keep ' + i.id, move = t.key + ': move ' + i.id + ' ' + (i.review.suggest || '<KEY>');
      return html`<li key=${i.id}><div class="t">${i.title}</div>${i.detail ? html`<div class="d">${i.detail}</div>` : null}
        <div class="m">${i.review.why}</div><div class="m"><span class="mono">${keep}</span> <${CopyButton} text=${keep} what="the keep line" /> · <span class="mono">${move}</span> <${CopyButton} text=${move} what="the move line" /></div></li>`; })}</ul></details>`;
}
function Requests({ rq }) {
  if (!rq.steps.length) return html`<${Empty} title=${'No saved requests' + (rq.captured ? ' (' + rq.captured + ' captured calls, not curated yet)' : '')} icon="api">Ask Claude to save the essential requests for this ticket to the worklog.</${Empty}>`;
  return html`${rq.setup ? html`<p class="muted small">Run these in Git Bash from the data home; the first block loads base URLs and secrets from bruno/.env.</p><${CodeBlock} code=${rq.setup} label="Setup" what="the setup block" />` : null}
    ${rq.steps.map((s) => html`<div class="step" key=${s.n} id=${'rq-' + s.n} tabindex="-1"><div class="step-head"><strong>${s.n}. ${s.name}</strong>${s.method ? html`<span class="method">${s.method}</span>` : null}
      ${s.url ? html`<span class="url">${s.url}</span>` : null}<span class="grow"></span>${s.curl ? html`<${CopyButton} text=${s.curl} label="Copy as curl" what=${'for step ' + s.n} />` : null}</div>
      <div class="small muted">Expected: ${s.expected || '2xx'}${s.owner === 'user' ? ' · yours' : ''}${s.executed === false ? ' · not yet executed' : ''}${s.critical_fields && s.critical_fields.length ? ' · critical: ' + s.critical_fields.join(', ') : ''}</div>
      ${s.curl ? html`<details class="more"><summary>Show the curl command</summary><pre tabindex="0"><code>${s.curl}</code></pre></details>` : null}</div>`)}
    <p class="small muted">${rq.dropped ? rq.dropped + ' other captured calls left out. ' : ''}${rq.bruno_folder ? html`Bruno folder: <span class="mono">${rq.bruno_folder}</span> <${CopyButton} text=${rq.bruno_folder} label="Copy path" what="Bruno folder path" />` : null}</p>`;
}
function Query({ q }) {
  return html`<div class="step" id=${'q-' + q.id} tabindex="-1"><div class="step-head"><strong>${q.purpose || 'Query'}</strong><span class="muted small">${[q.date, q.time].filter(Boolean).join(' ')} · ${[q.dialect, q.kind].filter(Boolean).join(' · ')}</span><span class="grow"></span><${CopyButton} text=${q.text} what="query" /></div>
    ${q.tables && q.tables.length ? html`<div class="small muted">Tables: ${q.tables.map((x, i) => html`<code key=${i}>${x}</code> `)}</div>` : null}
    ${q.revealed ? html`<div class="small">Revealed: ${q.revealed}</div>` : null}
    ${q.ref ? html`<div class="small muted">Sent: <span class="mono">${q.ref}</span></div>` : q.sent === null && q.evidence && q.evidence.length ? html`<div class="small muted">Saved in: <span class="mono">${q.evidence[0]}</span></div>` : null}
    <pre tabindex="0" style="margin-top:8px"><code>${q.text}</code></pre></div>`;
}
// Only SQL that was sent (or a script you saved) is listed; SQL the notes mention but never sent stays collapsed.
function Queries({ qs, t }) {
  const [opened, setOpened] = useState(false);
  const detail = useApi(opened && t.lazy ? '/api/tickets/' + encodeURIComponent(t.key) + '?section=queries' : null);
  if (t.focused) {
    const all = detail.data && detail.data.key === t.key ? detail.data.queries : qs;
    // Keep the server's role order when the date-ordered full evidence arrives.
    const byId = new Map(all.map(q => [q.id, q]));
    const core = qs.filter(q => q.sent !== false && !q.review && !q.archived && q.relevance === 'core' && !q.variant_of).map(q => byId.get(q.id) || q);
    const ids = new Set(core.map(q => q.id)), rest = all.filter(q => !ids.has(q.id));
    return html`${queryGroups(t, core).filter(([, rows]) => rows.length).map(([title, rows]) => html`<section key=${title}><h2>${title}</h2>${rows.map(q => html`<${Query} key=${q.id} q=${q} />`)}</section>`)}
      ${!EXPORT ? html`<details id="all-queries" class="more" onToggle=${(e) => { if (e.currentTarget.open) setOpened(true); }}><summary>All recorded (${(t.record_counts || {}).queries || all.length})</summary>
        <p class="muted small">Key queries are shown above; other evidence remains recorded below.</p>
        ${detail.loading ? html`<p class="muted">Loading recorded queries…</p>` : null}
        ${rest.map((q) => html`<div key=${q.id}><p class="small muted">${q.relevance || 'supporting'}${q.hidden_reason ? ' · ' + q.hidden_reason : ''}${q.review ? ' · Needs review: ' + q.review.why : ''}</p><${Query} q=${q} /></div>`)}</details>` : null}`;
  }
  const run = qs.filter((q) => q.sent !== false), notRun = qs.filter((q) => q.sent === false);
  if (!qs.length) return html`<${Empty} title="No queries recorded" icon="db">Queries you run while working on the ticket are kept here.</${Empty}>`;
  return html`${run.length ? run.map((q) => html`<${Query} key=${q.id} q=${q} />`) : html`<${Empty} title="No queries sent" icon="db">The notes mention SQL that was never sent; it is kept below.</${Empty}>`}
    ${notRun.length ? html`<details class="more"><summary>Not run (${notRun.length})</summary><p class="muted small">Written or reworded in the notes, but not found among the SQL sent in the session.</p>${notRun.map((q) => html`<${Query} key=${q.id} q=${q} />`)}</details>` : null}`;
}
function Artifacts({ list }) {
  const cols = [
    { id: 'date', label: 'Date', value: (a) => a.last || a.date || '', render: (a) => html`<span class="nowrap">${a.last || a.date || ''}</span>` },
    { id: 'name', label: 'Artifact', value: (a) => (a.name || '').toLowerCase(), render: (a) => html`<div>${a.name}</div>${a.path ? html`<${CopyButton} text=${a.path} label="Copy path" what=${a.name} />` : null}` },
    { id: 'kind', label: 'Kind', hideSm: true, value: (a) => a.kind || '', render: (a) => a.kind || '' },
    { id: 'purpose', label: 'Purpose', render: (a) => a.purpose || '' },
    { id: 'versions', label: 'Versions', num: true, hideSm: true, value: (a) => +a.versions || 1, render: (a) => a.versions || 1 },
  ];
  return html`<${DataTable} columns=${cols} rows=${list} rowKey=${(a) => a.id} caption="Artifacts" sort=${{ id: 'date', dir: 'desc' }}
    empty=${html`<${Empty} title="No artifacts filed" icon="file">Drop a file whose name starts with the ticket key into _drop, or ask Claude to save an analysis.</${Empty}>`} />`;
}
function Timeline({ days }) {
  if (!days.length) return html`<${Empty} title="No days recorded yet" icon="day" />`;
  return html`<${Scroll} label="Timeline"><table><caption class="sr">Days worked on this ticket</caption><thead><tr><th scope="col">Day</th><th scope="col" class="num">Time</th><th scope="col">What happened</th></tr></thead>
    <tbody>${days.map((d) => html`<tr key=${d.day}><td class="nowrap">${EXPORT ? fmtDay(d.day, true) : html`<a href=${href('worklog', '', { date: d.day })}>${fmtDay(d.day, true)}</a>`}</td><td class="num">${fmtMin(d.minutes)}</td><td>${d.line}</td></tr>`)}</tbody></table></${Scroll}>`;
}
function Notes({ t }) {
  const paths = Object.keys(t.paths || {});
  const files = (t.files || []).filter((f) => f.verified === true);
  const unverified = (t.files || []).filter((f) => f.verified !== true);
  return html`${t.readme ? html`<${Markdown} text=${t.readme} />` : html`<${Empty} title="No notes file yet" icon="file">The ticket's README.md is written by the background tick.</${Empty}>`}
    ${paths.length ? html`<h2 style="margin:24px 0 8px">Files in the data home</h2><ul class="findings">${paths.map((k) => html`<li key=${k} style="display:flex;gap:12px;align-items:center;flex-wrap:wrap">
      <${Chip}>${k}</${Chip}><span class="mono small" style="flex:1;min-width:0;overflow-wrap:anywhere">${t.paths[k]}</span><${CopyButton} text=${t.paths[k]} label="Copy path" what=${k} /></li>`)}</ul>` : null}
    ${files.length ? html`<details class="more" id="code-files"><summary>Code files touched (${files.length})</summary><ul class="findings">${files.map((f, i) => html`<li key=${i} class="mono small">${f.path || f.file || JSON.stringify(f)}${f.changed ? html` <span class="muted">${f.change === 'edited, not committed' ? f.change : 'changed'}</span>` : null}</li>`)}</ul></details>` : null}
    ${unverified.length ? html`<details class="more"><summary>Unverified paths (${unverified.length})</summary><p class="muted small">Named in the notes but not found in the repo: not edited in a session, not in a commit.</p><ul class="findings">${unverified.map((f, i) => html`<li key=${i} class="mono small">${f.path || ''}</li>`)}</ul></details>` : null}`;
}
function DbFlow({ df, ticket }) {
  if (!df.markdown) return html`<${Empty} title="No DB flow recorded yet" icon="db">Saved database activity will appear here.</${Empty}>`;
  return html`${EXPORT ? null : html`<p><a href=${href('knowledge', '', { tab: 'db', start: 'ticket:' + ticket })}>Explore this flow in Knowledge</a></p>`}
    ${df.qa_trace ? html`<p class="small muted">QA worked example from ${df.qa_trace.env || 'QA'}${df.qa_trace.fetched_at ? ', fetched ' + fmtTs(df.qa_trace.fetched_at) : ''}.</p>` : null}<${Markdown} text=${df.markdown} />`;
}

// ------------------------------------------------------------------ one ticket: three tabs
// Overview · Plan & verify · Evidence. The earlier tab addresses keep working: each opens its new tab with the exact
// section unfolded (and the address is rewritten in place to the new one, so a reload keeps it open).
const TABS = ['overview', 'plan', 'evidence'];
const LEGACY_TABS = { branches: ['overview', 'delivery'], notes: ['overview', 'notes'], dbflow: ['evidence', 'dbflow'],
  requests: ['evidence', 'requests'], queries: ['evidence', 'queries'], artifacts: ['evidence', 'artifacts'], timeline: ['evidence', 'timeline'] };
// The folds whose detail loads on demand (`/api/tickets/<KEY>?section=`), and the section each reads.
const SECTION_OF = { delivery: 'branches', notes: 'notes', dbflow: 'dbflow', requests: 'requests', artifacts: 'artifacts' };
export function placeOf(p) {
  const legacy = LEGACY_TABS[p.tab];
  if (legacy) return { tab: legacy[0], open: legacy[1] };
  return { tab: TABS.indexOf(p.tab) >= 0 ? p.tab : 'overview', open: p.open || '' };
}
function Plain({ children }) { return children; }
// The claim a reader leaves from when an evidence link moves them: its own id, or its section's heading.
function claimOf(el) {
  if (!el || !el.closest) return '';
  const own = el.closest('li[id], .step[id], [data-claim]');
  if (own && own.id) return own.id;
  const sec = el.closest('section, li');
  const h = sec && (sec.id ? sec : sec.querySelector('h2[id], h3[id], [id]'));
  return h ? h.id : '';
}
// A Companion address becomes this ticket's Plan & verify tab with the same task, view and section.
function taskHref(key, target) {
  if (!target || target.indexOf('#/companion?') !== 0) return target || '';
  const q = new URLSearchParams(target.slice('#/companion?'.length));
  if (q.get('view') === 'updates') return target;
  const out = { tab: 'plan' };
  ['w', 'view', 'section'].forEach((k) => { if (q.get(k)) out[k] = q.get(k); });
  return href('tickets', key, out);
}
// A missing release decision that blocks the work: it leads the checkpoint.
function releaseBlock(t) {
  return ((t.release_plan || {}).reminders || []).find((r) => r.severity === 'alert' || r.kind === 'mapping') || null;
}

// Goal -> checkpoint -> changes since review -> next action, from the brief and (when the ticket has a task) the
// Companion's saved checkpoint. One filled action at most.
function Resume({ t, task, jump }) {
  const sum = (t.brief || {}).summary;
  const sec = (id) => sum && (sum.sections || []).find((s) => s.id === id);
  const first = (s) => (s && (s.claims || [])[0] ? s.claims[0].text : '');
  const goal = first(sec('problem')) || t.tldr || t.title || '';
  const wc = task && task.wc, na = task && task.next;
  const rel = releaseBlock(t);
  const stale = (t.brief || {}).stale;
  const last = (t.timeline || []).slice().sort((a, b) => (a.day < b.day ? 1 : -1))[0];
  const k = t.key;
  const planHref = href('tickets', k, Object.assign({ tab: 'plan' }, task && task.w ? { w: task.w } : {}));
  const next = na && na.label ? html`<strong>${na.label}</strong>${na.text ? ' · ' + na.text : ''}` : first(sec('next_action')) || 'Not recorded yet';
  return html`<section class="tk-resume" aria-labelledby="tk-resume-h"><h2 id="tk-resume-h" class="tk-resume-h">Where you left off</h2>
    <dl class="tk-resume-dl">
      <dt>Goal</dt><dd>${goal || 'Not recorded yet'}</dd>
      <dt>Checkpoint</dt><dd>${rel ? html`<p class="tk-rel-block"><${Status} kind="warn">Release decision needed</${Status}> ${rel.text}
          ${EXPORT ? null : html` <a href=${href('tickets', k, { open: 'delivery', item: 'release-plan' })} onClick=${(e) => { e.preventDefault(); jump('branches', 'release-plan'); }}>Review the release plan</a>`}</p>` : null}
        ${wc ? html`<span>Task · ${wc.stage_label}${wc.summary ? ': ' + wc.summary : ''}</span> <span class="muted small">· ${wc.repository} · saved ${fmtTs(wc.checkpoint && wc.checkpoint.at)}</span>`
          : last ? html`<span>Last worked ${fmtDay(last.day, true)}${last.line ? ': ' + last.line : ''}</span>` : html`<span class="muted">No checkpoint recorded yet</span>`}</dd>
      ${EXPORT || (wc ? wc.unread : stale) ? html`<dt>Changes since review</dt><dd>${wc ? (wc.unread ? (EXPORT ? plural(wc.unread, 'change') : html`<a href=${href('tickets', k, { tab: 'plan', w: task.w, view: 'resume', section: 'changes' })}>${plural(wc.unread, 'change')} since your last review</a>`)
          : 'Nothing new since your last review')
        : stale ? 'New findings since ' + fmtTs(stale.since) + (stale.new ? ' (' + plural(stale.new, 'item') + ')' : '') : html`<span class="muted">No task review recorded</span>`}</dd>` : null}
      <dt>Next action</dt><dd>${next}</dd>
    </dl>
    ${EXPORT ? null : html`<p class="tk-resume-go">${na && na.target && wc ? html`<a class="btn primary" href=${taskHref(k, na.target)}>${na.label}</a>`
      : html`<a class="btn" href=${planHref}>${wc ? 'Open Plan & verify' : 'Plan this work'}</a>`}</p>`}
  </section>`;
}

// ------------------------------------------------------------------ Evidence: by the question each source supports
const PLAN_KIND = { Covered: 'ok', Partial: 'warn', Missing: 'bad', Unverified: 'info' };
const IMPL_KIND = { Linked: 'ok', Partial: 'warn', 'Unverified association': 'warn', None: 'off' };
const VER_KIND = { 'Verified within recorded scope': 'ok', Partial: 'warn', Failed: 'bad', 'Historical only': 'warn', Unverified: 'info' };
function stateOf(r, dim) { return (((r.statuses || {}).combined || {})[dim] || {}).state || 'Unknown'; }
function ReqClaims({ k, graph, task }) {
  const link = html`<a href=${'#/graph?ticket=' + encodeURIComponent(k)}>Open the evidence graph</a>`;
  if (EXPORT) return html`<p class="small muted">Requirement traces live in the dashboard's evidence graph; they are not part of this export.</p>`;
  if (!graph.data) return graph.error ? html`<p class="small muted">Requirement traces are not available: ${graph.error.message}. ${link}</p>` : html`<${Skeleton} lines=${2} />`;
  const rows = graph.data.rows || [];
  if (!rows.length) return html`<p class="small muted">${graph.data.next_action || 'No requirement traced for this ticket yet.'} ${link}</p>`;
  const verify = task && task.w ? href('tickets', k, { tab: 'plan', w: task.w, view: 'verify', section: 'ledger' }) : '';
  const claims = list => html`<ul class="ev-list">${list.map((r) => html`<li key=${r.id} class="ev-claim" id=${'ev-req-' + r.id} tabindex="-1">
      <p class="ev-what"><strong>${r.alias || r.id}</strong> ${r.text || ''}</p>
      <p class="ev-says"><span><span class="ev-l">Plan</span> <${Status} kind=${PLAN_KIND[stateOf(r, 'plan_coverage')] || 'info'} quiet>${stateOf(r, 'plan_coverage')}</${Status}></span>
        <span><span class="ev-l">Implementation</span> <${Status} kind=${IMPL_KIND[stateOf(r, 'implementation')] || 'info'} quiet>${stateOf(r, 'implementation')}</${Status}></span>
        <span><span class="ev-l">Verification</span> <${Status} kind=${VER_KIND[stateOf(r, 'verification')] || 'info'} quiet>${stateOf(r, 'verification')}</${Status}></span></p>
      <p class="ev-src small"><a href=${'#/graph?ticket=' + encodeURIComponent(k) + '&req=' + encodeURIComponent(r.id)}>${(r.alias || r.id) + ' · requirement trace'}</a>
        ${verify ? html` · <a href=${verify}>${(r.alias || r.id) + ' · verification ledger'}</a>` : null}</p></li>`)}</ul>
    `;
  return html`${claims(rows.slice(0, 3))}
    ${rows.length > 3 ? html`<details class="more"><summary>${rows.length - 3} more requirements</summary>${claims(rows.slice(3))}</details>` : null}
    ${graph.data.more_available || graph.data.next_cursor ? html`<p class="small muted">More requirements in the graph. ${link}</p>` : null}`;
}
const CLAIM_KINDS = ['root_cause', 'finding', 'fix', 'decision', 'blocker', 'repro_test'];
function FindingClaims({ t, jump }) {
  const cur = (t.findings || []).filter((i) => !i.archived && !i.review && i.status !== 'superseded' && i.status !== 'done' && CLAIM_KINDS.indexOf(i.kind) >= 0);
  if (!cur.length) return html`<p class="small muted">No current findings recorded yet.</p>`;
  const shown = cur.slice(0, 8);
  return html`<ul class="ev-list">${shown.map((i) => {
    const src = [].concat(i.evidence || [])[0] || i.ref || '';
    const label = (KIND[i.kind] || i.kind).replace(/s$/, '') + (i.date ? ' · ' + fmtDay(i.date, true) : '');
    return html`<li key=${i.id} class="ev-claim" id=${'ev-i-' + i.id} tabindex="-1">
      <p class="ev-what"><strong>${KIND[i.kind] ? (KIND[i.kind] === 'Findings' ? 'Finding' : KIND[i.kind]) : i.kind}</strong> ${i.title}</p>
      ${i.detail ? html`<p class="ev-says small">${i.detail.length > 160 ? i.detail.slice(0, 157) + '…' : i.detail}</p>` : null}
      <p class="ev-src small">${src ? html`<span class="mono">${src}</span> · ` : null}<a href=${href('tickets', t.key, { item: 'i-' + i.id })}
        onClick=${(e) => { e.preventDefault(); jump('overview', 'i-' + i.id); }}>${label}</a></p></li>`;
  })}</ul>
  ${cur.length > shown.length ? html`<p class="small"><a href=${href('tickets', t.key, { item: 'all-findings' })} onClick=${(e) => { e.preventDefault(); jump('overview', 'all-findings'); }}>All findings (${cur.length})</a></p>` : null}`;
}
const RECORDS = [['requests', 'Requests'], ['dbflow', 'DB flow'], ['queries', 'Queries'], ['artifacts', 'Artifacts'], ['timeline', 'Timeline']];
function EvidenceTab({ t, fold, jump, graph, task }) {
  const c = t.counts || {}, pend = (id) => t.lazy && !EXPORT && !t['_' + id];
  const count = { requests: pend('requests') ? c.requests : t.requests.steps.length, dbflow: null,
    queries: t.queries.filter((q) => q.sent !== false).length, artifacts: pend('artifacts') ? c.artifacts : t.artifacts.length, timeline: t.timeline.length };
  const epic = t.epic ? html`<${Empty} title=${t.epic_note} icon="info">Open a child ticket from the Overview for its DB flow, requests and queries.</${Empty}>` : null;
  const body = {
    requests: () => (t.epic ? epic : html`<${Requests} rq=${t.requests} />`),
    dbflow: () => (t.epic ? epic : html`<${DbFlow} df=${t.dbflow} ticket=${t.key} />`),
    queries: () => (t.epic ? epic : html`<${Queries} qs=${t.queries} t=${t} />`),
    artifacts: () => html`<${Artifacts} list=${t.artifacts} />`,
    timeline: () => html`<${Timeline} days=${t.timeline} />`,
  };
  const verify = task && task.w ? href('tickets', t.key, { tab: 'plan', w: task.w, view: 'verify', section: 'ledger' }) : href('tickets', t.key, { tab: 'plan' });
  return html`<div class="ev">
    <section class="ev-q" aria-labelledby="ev-req-h"><h2 id="ev-req-h">Which requirements hold?</h2><${ReqClaims} k=${t.key} graph=${graph} task=${task} /></section>
    <section class="ev-q" aria-labelledby="ev-find-h"><h2 id="ev-find-h">Findings</h2><${FindingClaims} t=${t} jump=${jump} /></section>
    <section class="ev-q" aria-labelledby="ev-records"><h2 id="ev-records">Supporting records</h2>
      ${RECORDS.map(([id, label]) => html`<div key=${id}>${fold(id, label, count[id], body[id])}</div>`)}</section>
    <section class="ev-q" aria-labelledby="ev-dv-h"><h2 id="ev-dv-h">Delivery and verification</h2>
      <ul class="ev-links small"><li><a href=${href('tickets', t.key, { open: 'delivery' })} onClick=${(e) => { e.preventDefault(); jump('branches', null); }}>Delivery details · branches, PRs and release</a></li>
        ${EXPORT ? null : html`<li><a href=${verify}>Verification · Plan & verify</a></li>`}</ul></section>
    ${EXPORT ? null : html`<p class="ev-graph"><a class="btn" href=${'#/graph?ticket=' + encodeURIComponent(t.key)} title="Each requirement traced to plan, code, tests, pull requests and release">Open the evidence graph</a></p>`}
  </div>`;
}

// ------------------------------------------------------------------ Plan & verify: the Companion's task view, embedded
// Loaded when the tab opens (the Companion module stays out of the first load); an export has no task data.
function PlanVerify({ k, params }) {
  const [mod, setMod] = useState(null), [err, setErr] = useState(false), [n, setN] = useState(0);
  useEffect(() => {
    if (EXPORT) return undefined;
    let live = true;
    Promise.all([import('./companion.js'), loadStyle('companion')]).then(([m]) => { if (live) setMod(m); }, () => { if (live) setErr(true); });
    return () => { live = false; };
  }, [n]);
  if (EXPORT) return html`<${Empty} title="Plan & verify is not part of this export" icon="info">Open ${k} in the dashboard for its task, plan versions, handoff and verification.</${Empty}>`;
  if (err) return html`<p role="alert">The Plan & verify view could not load. <button type="button" class="btn" onClick=${() => { setErr(false); setN(n + 1); }}>Retry</button></p>`;
  if (!mod) return html`<${Skeleton} lines=${5} />`;
  return html`<${mod.TicketTask} ticket=${k} params=${params} />`;
}

// Several attempts (a task per repository): each with its repository and saved checkpoint, chosen explicitly.
function Attempts({ list, w }) {
  if (!list || list.length < 2) return null;
  return html`<div class="tk-attempts" role="group" aria-labelledby="tk-att-h"><p id="tk-att-h" class="small"><strong>${list.length} attempts</strong> · choose one; choosing only changes what you look at</p>
    <ul>${list.map((c) => html`<li key=${c.workflow}><button type="button" class=${'btn' + (c.workflow === w ? ' on' : ' quiet')} aria-pressed=${c.workflow === w ? 'true' : 'false'}
      onClick=${() => setParams({ w: c.workflow, view: '', section: '' })}>${c.repository} · ${c.stage_label || c.stage} · saved ${fmtTs(c.saved_at)}</button></li>`)}</ul></div>`;
}

// Only this slim bar stays in view: the tabs, plus the key and title once the page heading has scrolled away. The
// full header above it scrolls normally, so a small window keeps most of its height for the content.
function TicketBar({ t, tabs, tab, setTab }) {
  const [stuck, setStuck] = useState(false);
  const mark = useRef(null);
  const topH = () => (EXPORT ? 0 : parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--top-h')) || 60);
  useEffect(() => {
    const h1 = document.getElementById('page-title');
    if (!h1 || !window.IntersectionObserver) return undefined;
    const io = new IntersectionObserver(([e]) => setStuck(!e.isIntersecting), { rootMargin: '-' + topH() + 'px 0px 0px 0px' });
    io.observe(h1);
    return () => io.disconnect();
  }, [t.key]);
  const change = (id) => {
    setTab(id);
    // switching tabs further down the page starts the new tab at its top, right under the bar
    const m = mark.current;
    if (stuck && m) window.scrollTo({ top: m.getBoundingClientRect().top + window.scrollY - topH(), behavior: 'instant' });
  };
  return html`<div ref=${mark}></div><div class=${'tkbar' + (stuck ? ' stuck' : '')}>
    <span class="tkbar-id" aria-hidden="true"><strong>${t.key}</strong>${t.title ? html`<span>${t.title}</span>` : null}</span>
    <${Tabs} tabs=${tabs} active=${tab} onChange=${change} label=${t.key + ' sections'} idBase="tk" />
    ${!EXPORT && html`<a class="h-link" href=${'#/companion?ticket=' + encodeURIComponent(t.key) + '&view=handoff'}>Handoff</a>`}</div>`;
}

export function TicketPage({ route }) {
  const key = route.arg;
  const res = useApi('/api/tickets/' + encodeURIComponent(key));
  const [switchOpen, setSwitchOpen] = useState(false);
  const list = useApi(switchOpen && !EXPORT ? '/api/tickets' : null);
  useEffect(() => {
    const el = document.querySelector('.ticket-switcher[data-step]');
    if (!el || !switchOpen || !(list.data || list.error)) return;
    const dir = Number(el.dataset.step);
    delete el.dataset.step;
    if (list.data && el.open && document.activeElement === el.querySelector('summary')) railStep(dir);
  }, [list.data, list.error, switchOpen]);
  const [railQ, setRailQ] = useState('');
  const [exp, setExp] = useState({ tab: 'overview', open: '' });  // an export file has no router: its place lives in component state
  const place = EXPORT ? exp : placeOf(route.params);
  const tab = place.tab;
  const [opened, setOpened] = useState(() => new Set(place.open ? [place.open] : []));
  useEffect(() => { document.title = key + ' · Chitragupta'; }, [key]);
  // An earlier tab address (?tab=branches, …) is rewritten in place to its new tab and open section.
  useEffect(() => {
    const l = LEGACY_TABS[route.params.tab];
    if (l && !EXPORT) setParams({ tab: l[0] === 'overview' ? '' : l[0], open: l[1] });
  }, [route.params.tab]);
  useEffect(() => { if (place.open) setOpened((o) => (o.has(place.open) ? o : new Set([...o, place.open]))); }, [place.open]);
  const setTab = EXPORT ? (id) => setExp((e) => Object.assign({}, e, { tab: id })) : (id) => setParams({ tab: id === 'overview' ? '' : id, open: '', item: '' });
  const toggle = (id, on) => {
    if (on === opened.has(id)) return;
    setOpened((o) => { const n = new Set(o); if (on) n.add(id); else n.delete(id); return n; });
    if (!EXPORT) setParams({ open: on ? id : (route.params.open === id ? '' : route.params.open || '') });
  };
  const tabHref = (id) => {
    if (EXPORT) return '#';
    const pl = placeOf({ tab: id });
    return href('tickets', key, { tab: pl.tab === 'overview' ? '' : pl.tab, open: pl.open });
  };
  // Show one element: unfold the details around it, scroll it into view, mark it and focus it (waiting for a fold's
  // detail to load).
  const reveal = (el, fallback) => {
    const deadline = performance.now() + 5000;
    const show = () => {
      const e = el ? document.getElementById(el) : document.getElementById(fallback || 'tk-panel');
      if (!e) {
        if (el && el.startsWith('q-')) { const recorded = document.getElementById('all-queries'); if (recorded) recorded.open = true; }
        if (performance.now() < deadline) requestAnimationFrame(show);
        return;
      }
      for (let d = e.closest('details'); d; d = d.parentElement && d.parentElement.closest('details')) d.open = true;
      if (e.tagName === 'DETAILS') e.open = true;
      e.scrollIntoView({ block: el ? 'center' : 'start' });
      if (el) { e.classList.add('hit'); setTimeout(() => e.classList.remove('hit'), 2000); }
      if (!e.matches('a, button, summary, input, select, textarea, [tabindex]')) e.setAttribute('tabindex', '-1');
      e.focus({ preventScroll: true });
    };
    requestAnimationFrame(show);
  };
  // An evidence chip or an "All details" link (earlier tab names are understood): open the tab and the fold, then
  // show the element. The page first remembers the claim the reader came from, then moves with a history entry, so
  // Back returns to that claim.
  const jump = (id, el) => {
    const pl = placeOf({ tab: id });
    if (pl.open) setOpened((o) => (o.has(pl.open) ? o : new Set([...o, pl.open])));
    if (EXPORT) setExp({ tab: pl.tab, open: pl.open });
    else {
      const claim = claimOf(document.activeElement);
      try { history.replaceState({ claim, y: window.scrollY }, '', location.hash); } catch (e) { /* ignore */ }
      const h = href('tickets', key, Object.assign({}, route.params, { tab: pl.tab === 'overview' ? '' : pl.tab, open: pl.open, item: el || '' }));
      try { history.pushState(null, '', h); } catch (e) { /* ignore */ }
      routeStore.set(parseRoute(h));
    }
    reveal(el, pl.open ? 'f-' + pl.open : null);
  };
  // Back: return to the claim the evidence link was followed from.
  useEffect(() => {
    if (EXPORT) return undefined;
    const back = (e) => {
      const st = e.state;
      if (!st || (!st.claim && st.y == null)) return;
      setTimeout(() => {
        const el = st.claim ? document.getElementById(st.claim) : null;
        if (el) {
          for (let d = el.closest('details'); d; d = d.parentElement && d.parentElement.closest('details')) d.open = true;
          el.scrollIntoView({ block: 'center' });
          if (!el.matches('a, button, summary, [tabindex]')) el.setAttribute('tabindex', '-1');
          el.focus({ preventScroll: true });
        } else window.scrollTo({ top: st.y || 0, behavior: 'instant' });
      }, 150);
    };
    window.addEventListener('popstate', back);
    return () => window.removeEventListener('popstate', back);
  }, [key]);
  // A directly linked item (?item=…) is shown once its ticket has loaded.
  const itemShown = useRef('');
  useEffect(() => {
    const it = route.params.item;
    if (!it || !res.data || itemShown.current === it) return;
    itemShown.current = it;
    reveal(it, place.open ? 'f-' + place.open : null);
  }, [res.data, route.params.item]);
  useEffect(() => {
    const k = {};
    TABS.forEach((id, i) => { k[String(i + 1)] = { label: 'Ticket tab ' + (i + 1), run: () => setTab(id) }; });
    pageKeys.set(k);
    return () => pageKeys.set({});
  }, [key]);
  // Each fold's detail, read when the fold opens (never all at once).
  const lazy = !!(res.data && !res.data.outside && res.data.lazy && !EXPORT);
  const secUrl = (id) => (lazy && opened.has(id) ? '/api/tickets/' + encodeURIComponent(key) + '?section=' + SECTION_OF[id] : null);
  const secs = { delivery: useApi(secUrl('delivery')), notes: useApi(secUrl('notes')), dbflow: useApi(secUrl('dbflow')),
    requests: useApi(secUrl('requests')), artifacts: useApi(secUrl('artifacts')) };
  // The ticket's task (Companion snapshot for this ticket; a second read only to show one of several attempts).
  const snapT = useApi(EXPORT || (res.data && res.data.outside) ? null : '/api/companion?operation=snapshot&ticket=' + encodeURIComponent(key));
  const ctxT = snapT.data && snapT.data.context;
  const amb = !!(ctxT && ctxT.state === 'ambiguous');
  const wSel = /^w_[A-Za-z0-9_-]+$/.test(route.params.w || '') ? route.params.w : '';
  const snapW = useApi(!EXPORT && amb && wSel ? '/api/companion?operation=snapshot&workflow=' + encodeURIComponent(wSel) : null);
  const srcSnap = amb ? (wSel ? snapW.data : null) : snapT.data;
  const wc = srcSnap && srcSnap.workflow_context;
  const task = wc && (!srcSnap.context || srcSnap.context.ticket === key) ? { wc, next: srcSnap.next_action, w: wc.workflow } : null;
  const graph = useApi(!EXPORT && tab === 'evidence' && res.data && !res.data.outside ? '/api/graph?view=summary&ticket=' + encodeURIComponent(key) : null);
  if (res.data && res.data.outside) {  // somebody else's work: the server says only that, and why
    const s = res.data.scope || {};
    return html`<${Desk}><${PageHead} title=${key} sub="Outside your personal scope" />
      <div class="alert quietalert" role="status"><${Icon} name="info" size=${18} /><div class="grow">
        <p><strong>${key} isn't part of your work.</strong> ${s.reason || ''}.</p>
        <p class="small">Chitragupta shows only your own work on tickets: assigned to one of your confirmed Jira accounts, included by you, or carrying your own sessions, findings or commits.
          If you work on it with someone, <a href="#/profile?section=scope">include it on the Profile page</a> with a reason; only your own activity on it will count.</p></div></div></${Desk}>`;
  }
  const extra = {};
  Object.keys(secs).forEach((id) => {
    const d = secs[id].data;
    if (d && d.key === key && d.section === SECTION_OF[id]) { Object.assign(extra, d); extra['_' + id] = true; if (id === 'delivery') extra.git_loaded = true; }
  });
  const t = res.data ? Object.assign({}, res.data, extra) : res.data;
  const pendingFold = (id) => !!(SECTION_OF[id] && lazy && opened.has(id) && !(t && t['_' + id]) && !secs[id].error);
  const fold = (id, title, count, render, alert) => html`<details class="more tk-fold" id=${'f-' + id} open=${opened.has(id)}
      onToggle=${(e) => toggle(id, e.currentTarget.open)}>
    <summary>${id === 'notes' || id === 'delivery' ? html`<${Icon} name=${id === 'notes' ? 'tickets' : 'branch'} size=${17} />` : null}${title}${count != null ? html`<span class="tabcount">${count}</span>` : null}${alert ? html` <${Icon} name="warn" size=${14} label="needs attention" />` : null}</summary>
    ${opened.has(id) ? html`<div class="tk-fold-b">${pendingFold(id) ? html`<${Skeleton} lines=${3} />`
      : secs[id] && secs[id].error && !(t && t['_' + id]) ? html`<p class="small muted" role="alert">${secs[id].error.message}</p>` : render()}</div>` : null}</details>`;
  const g = (t && t.git) || {};
  const tabs = t ? [
    { id: 'overview', label: 'Overview', count: t.findings.filter((i) => !i.archived && !i.review && i.status !== 'superseded' && i.status !== 'done').length || null,
      alert: (g.alerts || []).length > 0 || ((t.release_plan || {}).reminders || []).some((r) => r.severity === 'alert') },
    { id: 'plan', label: 'Plan & verify' },
    { id: 'evidence', label: 'Evidence' },
  ] : [];
  const all = (list.data && list.data.tickets) || [];
  const rq = railQ.trim().toLowerCase();
  const rail = EXPORT ? null : html`<div class="rail-tools"><label class="sr" for="tk-rail-q">Filter the ticket list</label>
      <input id="tk-rail-q" type="search" placeholder="Filter tickets" value=${railQ} onInput=${(e) => setRailQ(e.currentTarget.value)} autocomplete="off" /></div>
    <ul class="rlist">${all.filter((x) => !rq || (x.key + ' ' + x.title + ' ' + (x.title_hint || '')).toLowerCase().indexOf(rq) >= 0).map((x) => html`<li key=${x.key}>
      <a href=${'#/tickets/' + encodeURIComponent(x.key)} aria-current=${x.key === key ? 'page' : null}><span class="sw" style=${{ background: x.key === key ? 'var(--accent)' : 'var(--rule)' }}></span>
        <span><span class="k">${x.key}${(x.alerts || []).length ? html`<${Icon} name="warn" size=${14} label="has delivery alerts" />` : null}</span><span class="t">${x.title || (x.title_hint ? 'hint: ' + x.title_hint : '')}</span></span><span class="m">${fmtMin(x.minutes)}</span></a></li>`)}</ul>`;
  const Wrap = EXPORT ? Plain : Desk;
  const deliveryOpen = tab === 'overview' && opened.has('delivery');
  return html`<${Wrap} className="ticket-desk">
    <${Load} res=${res} lines=${10}>${() => html`
      <div class="tkhead">
        <div class="tkhead-row">
          ${EXPORT ? null : html`<div class="tk-nav">
            <a href="#/tickets"><${Icon} name="left" size=${16} />Tickets</a>
            <details class="ticket-switcher" onToggle=${(e) => setSwitchOpen(e.currentTarget.open)}><summary><span class="sr">Switch ticket </span> /　 ${t.key}<${Icon} name="down" size=${16} /></summary>
              ${switchOpen ? html`<${Load} res=${list} lines=${3}>${() => rail}</${Load}>` : null}</details>
            <a href=${href('ticket-map', '', { ticket: t.key })}><${Icon} name="branch" size=${15} />View on map</a>
          </div>`}
          ${EXPORT ? html`<p class="exportline">Exported ${String((t.export || {}).at || '').replace('T', ' ').slice(0, 16)} · ${(t.export || {}).mode || 'full'}</p>`
          : html`<div class="pagehead-act"><${Menu} id="tk-actions" label="Actions" title=${'Actions for ' + t.key}>
            <a class="btn quiet" href=${'/api/tickets/' + encodeURIComponent(t.key) + '/export?mode=full'} download title="Everything as recorded, for your own use"><${Icon} name="download" size=${16} />Export</a>
            <a class="btn quiet" href=${'/api/tickets/' + encodeURIComponent(t.key) + '/export?mode=shareable'} download title="Redacted for sharing: no links, hosts, paths, payloads, query results or QA values">Export to share</a>
            <${ShareButton} k=${t.key} />
            <a class="btn quiet" href=${'#/graph?ticket=' + encodeURIComponent(t.key)} title="Each requirement traced to plan, code, tests, pull requests and release">Evidence graph</a>
            <a class="btn quiet" href=${task ? '#/companion?w=' + encodeURIComponent(task.w) : '#/companion?ticket=' + encodeURIComponent(t.key)}>Open in Companion</a></${Menu}></div>`}
        </div>
        <div class="tk-banner landscape">
          ${EXPORT ? null : html`<${Scene} name="ticket" />`}
          <h1 id="page-title" tabindex="-1">${t.title ? html`<span class="title">${t.title}</span> ` : null}<span class="tk-key">${t.key}</span></h1>
          ${!t.title && t.title_hint ? html`<p class="muted small" style="margin:0 0 6px"><${Hint} t=${t} /> · no Jira card yet</p>` : null}
          ${!EXPORT && html`<a class="btn primary" href=${task ? '#/companion?w=' + encodeURIComponent(task.w) : '#/companion?ticket=' + encodeURIComponent(t.key)}>Resume work<${Icon} name="arrow" size=${16} /></a>`}
        </div>
          <p class="tk-states">
            <span class="tk-jira" data-phase=${t.jira_status ? t.status_stage : 'unknown'}><span class="tk-dot"></span>Jira · ${((t.brief || {}).header || {}).jira_status || t.jira_status || 'status unknown'}</span>
            ${!EXPORT && !t.jira_status && t.status ? html`<span class="tk-jira" data-phase=${t.status_stage}>${t.status_inferred ? 'Inferred' : 'Recorded'} · ${t.status}</span>` : null}
            ${task ? html` <${Status} kind=${task.wc.blocking ? 'warn' : 'off'}>Task · ${task.wc.stage_label}</${Status}> <span class="muted small">${task.wc.repository}</span>` : null}
            ${EXPORT ? null : html`<span><${Icon} name="today" size=${16} />${fmtMin(t.minutes)} recorded</span>
              ${t.last ? html`<span title=${t.last}><${Icon} name="day" size=${16} />Last active ${fmtDay(t.last, true)}</span>` : null}`}
          </p>
        <details class="ticket-context" open=${EXPORT}><summary>Ticket details and release</summary>
        <${BriefMeta} t=${t} noJira=${true} />
        <${ReleaseLine} plan=${t.release_plan} href=${tabHref('branches')} onOpen=${() => jump('branches', 'release-plan')} />
        <div class="chips">
          ${(t.repos || []).length > 1 ? html`<${Chip} icon="branch" title=${'Repos ' + t.repos.join(', ')}>+${plural(t.repos.length - 1, 'repo')}</${Chip}>` : null}
          ${(t.branches || []).length > 1 ? html`<${Chip} title=${t.branches.slice(1).join(', ')}>+${plural(t.branches.length - 1, 'branch', 'branches')}</${Chip}>` : null}
          <${Chip} icon="today" title="Time recorded">${fmtMin(t.minutes)}</${Chip}>
          <${Chip} title="Active">${(t.first || '—') + ' to ' + (t.last || '—')}</${Chip}>
          ${(g.alerts || []).length ? html`<${Status} kind="warn">${plural(g.alerts.length, 'delivery alert')}</${Status}>` : null}
        </div></details>
        ${amb ? html`<${Attempts} list=${ctxT.candidates} w=${wSel} />` : null}
      </div>
      ${tab !== 'overview' && !(t.brief && (t.brief.has_brief || t.brief.summary)) && t.tldr ? html`<p class="ticket-summary">${t.tldr}</p>` : null}
      ${deliveryOpen ? null : html`<${GitAlerts} g=${t.git} />`}
      <${TicketBar} t=${t} tabs=${tabs} tab=${tab} setTab=${setTab} />
      <${TabPanel} idBase="tk" active=${tab}>
        ${tab === 'overview' ? html`<${Overview} t=${t} jump=${jump} tabHref=${tabHref} task=${task} fold=${fold} />` : null}
        ${tab === 'plan' ? html`<${PlanVerify} k=${t.key} params=${route.params} />` : null}
        ${tab === 'evidence' ? html`<${EvidenceTab} t=${t} fold=${fold} jump=${jump} graph=${graph} task=${task} />` : null}
      </${TabPanel}>`}</${Load}>
  </${Wrap}>`;
}
