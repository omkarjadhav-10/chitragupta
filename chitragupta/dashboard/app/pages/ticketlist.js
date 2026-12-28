// The Tickets list: each row is the title with its smaller key, the checkpoint or blocker, and the next action. Its own
// module, so a standalone ticket export (which shows one ticket) leaves it out.
import { useEffect, useMemo, useRef, useState } from '/vendor/hooks.module.js';
import { html } from '../lib/html.js';
import { useApi, fmtMin, fmtDay, setParams, plural, isoDay, notYours } from '../lib/core.js';
import { Icon, Status, Empty, Load, Chip, DataTable } from '../lib/ui.js';
import { TicketSky } from '../lib/ticket-sky.js';
import { Desk, pageKeys } from '../lib/shell.js';

// The Jira status and the status inferred from the work, each labelled; never one passed off as the other.
function StatusChips({ t }) {
  const js = t.jira_status, inf = t.status_inferred;
  if (!js && !inf) return t.status ? html`<${Chip} title="Status">${t.status}</${Chip}>` : null;
  return html`${js ? html`<${Chip} title="Jira status">Jira: ${js}</${Chip}>` : null}
    ${inf ? html`<${Chip} title="Inferred from the recorded work at day close">Inferred: ${inf}</${Chip}>` : null}`;
}

// ------------------------------------------------------------------ list
// Each row: the title with its smaller key, then the checkpoint or blocker, then the next action (the Daily Planner's
// card for the ticket where the planner's first page has one: bounded, never a per-row read). Personal scope by
// default; ownership and task-stage filters live in the address with the search and the sort, and the scroll position
// and the ticket you opened are kept for this browser tab, so Back returns to the same place.
const SINCE = [['', 'Any time'], ['7', '7 days'], ['30', '30 days'], ['90', '90 days']];
// `mine` keeps its earlier meaning ('1': yours now) and gains the other parts of your personal scope.
const OWNERSHIP = [['', 'All in your scope'], ['1', 'Yours now'], ['history', 'Your earlier work'], ['context', 'Kept as context']];
const LIST_STORE = 'cg-tickets-list';
function sinceDay(n) { const d = new Date(); d.setDate(d.getDate() - n); return isoDay(d); }
function ownMatch(t, v) {
  if (!v) return true;
  const basis = (t.scope || {}).basis, st = (t.ownership || {}).state;
  if (v === 'history') return basis === 'history' || st === 'reassigned';
  if (v === 'context') return basis === 'context';
  return !!(t.ownership && t.ownership.current);
}
function filterTickets(list, p, staged) {
  const q = (p.q || '').trim().toLowerCase();
  return list.filter((t) => (!q || (t.key + ' ' + t.title + ' ' + (t.title_hint || '') + ' ' + t.tldr).toLowerCase().indexOf(q) >= 0)
    && (!p.phase || (t.status_stage || 'unknown') === p.phase)
    && (!p.status || (t.status || 'No status') === p.status)
    && (!p.repo || (t.repos || []).indexOf(p.repo) >= 0)
    && (!p.alerts || ((t.alerts || []).length && !notYours(t.ownership)))
    && ownMatch(t, p.mine)
    && (!staged || staged.has(t.key))
    && (!p.since || (t.last || '') >= sinceDay(+p.since)));
}
// Why a ticket is (or isn't) yours, in words: profile.Policy's state. Unknown says nothing (no Jira account / no card).
const OWN = { assigned: 'Yours: assigned to you in Jira', included: 'Yours: included by you', reassigned: 'Reassigned in Jira: your earlier work is kept',
  other: 'Assigned to someone else in Jira', unassigned: 'Unassigned in Jira' };
function Ownership({ o, scope }) {
  const label = o && OWN[o.state];
  // a ticket that is listed although it is no longer yours says why it is still here
  const why = o && (o.state === 'reassigned' || o.state === 'other' || (scope && scope.basis === 'context')) && scope && scope.reason;
  if (!label && !why) return null;
  if (why) return html`<details class="tk-why"><summary>${label || 'Included as context'}</summary>${why}</details>`;
  return html`<div class="muted small" title=${o.reason || ''}>${label}</div>`;
}
function counts(list, f) {
  const m = {};
  list.forEach((t) => [].concat(f(t)).forEach((v) => { m[v] = (m[v] || 0) + 1; }));
  return Object.keys(m).sort((a, b) => m[b] - m[a] || a.localeCompare(b)).map((k) => [k, m[k]]);
}
const EXTRA_COLUMNS = ['requests', 'findings', 'key', 'status'];
const CLEAR = { q: '', phase: '', status: '', repo: '', alerts: '', since: '', mine: '', stage: '' };
const PHASES = [['', 'All'], ['in_progress', 'In progress'], ['in_release', 'Release / UAT'],
  ['not_started', 'Not started'], ['done', 'Done'], ['unknown', 'Unknown']];

function PhaseFilters({ list, phase }) {
  return html`<div class="tk-phases" role="group" aria-label="Status group">
    ${PHASES.map(([id, label]) => {
      const n = id ? list.filter(t => (t.status_stage || 'unknown') === id).length : list.length;
      return html`<button key=${id} type="button" data-phase=${id} aria-pressed=${String(id === (phase || ''))}
        onClick=${() => setParams({ phase: id === phase ? '' : id })}>
        ${id ? html`<span class="tk-dot"></span>` : null}${label}<span class="tk-n">${n}</span>
      </button>`;
    })}
  </div>`;
}

// The first day in this worklog, independent of later edits. Same-day
// tickets use their numeric issue order, including across digit boundaries.
function newest(a, b) {
  return (b.first || '').localeCompare(a.first || '') || b.key.localeCompare(a.key, 'en', { numeric: true });
}

function TicketFilters({ list, p, groups, sort, columns, extra, toggle }) {
  const statuses = counts(list, (t) => t.status || 'No status');
  const repos = counts(list, (t) => t.repos || []);
  const filters = [p.status, p.repo, p.alerts, p.since, p.mine, p.stage].filter(Boolean).length;
  const [expanded, setExpanded] = useState(!!filters);
  const stages = (groups || []).filter((g) => g.count || g.id === p.stage);
  return html`<div class="ticket-filters">
      <label class="sr" for="tk-q">Filter tickets</label>
      <div class="tk-search"><${Icon} name="search" />
        <input id="tk-q" type="search" placeholder="Search by key, title or summary" value=${p.q || ''} autocomplete="off"
          onInput=${(e) => setParams({ q: e.currentTarget.value })} /></div>
      <select class="tk-order" aria-label="Sort tickets" value=${sort ? sort.id + ':' + sort.dir : ''}
        title="Newest first uses the first recorded day" onChange=${e => setParams({ sort: e.currentTarget.value })}>
        <option value="">Newest first</option>
        <option value="last:desc">Last active</option>
        <option value="minutes:desc">Most time</option>
        <option value="title:asc">Title A–Z</option>
        ${sort && !['last:desc', 'minutes:desc', 'title:asc'].includes(p.sort)
          ? html`<option value=${p.sort}>${columns.find(c => c.id === sort.id).label} ${sort.dir === 'asc' ? '↑' : '↓'}</option>` : null}
      </select>
      <button type="button" class="btn" aria-expanded=${String(expanded)} aria-controls="ticket-options" onClick=${() => setExpanded(!expanded)}>
        <${Icon} name="filter" />Filters${filters ? ' (' + filters + ')' : ''}<${Icon} name=${expanded ? 'up' : 'down'} size=${15} /></button>
      <button type="button" class="btn extra-cols" aria-pressed=${String(extra)} onClick=${toggle}><${Icon} name="rail" />Extra columns</button>
      ${filters || p.q || p.phase ? html`<button type="button" class="btn quiet" onClick=${() => setParams(CLEAR)}><${Icon} name="close" size=${15} />Clear filters</button>` : null}
      <div id="ticket-options" hidden=${!expanded}>
      <label>Ownership<select value=${p.mine || ''} onChange=${(e) => setParams({ mine: e.currentTarget.value })}>${OWNERSHIP.map(([v, l]) => html`<option key=${v} value=${v}>${l}</option>`)}</select></label>
      <label>Task stage<select value=${p.stage || ''} onChange=${(e) => setParams({ stage: e.currentTarget.value })}><option value="">Any stage</option>
        ${stages.map((g) => html`<option key=${g.id} value=${g.id}>${g.label} (${g.count})</option>`)}</select></label>
      <label>Last active<select value=${p.since || ''} onChange=${(e) => setParams({ since: e.currentTarget.value })}>${SINCE.map(([v, l]) => html`<option key=${v} value=${v}>${l}</option>`)}</select></label>
      <label>Status<select value=${p.status || ''} onChange=${(e) => setParams({ status: e.currentTarget.value })}><option value="">Any status</option>${statuses.map(([v, n]) => html`<option key=${v} value=${v}>${v} (${n})</option>`)}</select></label>
      <label>Repo<select value=${p.repo || ''} onChange=${(e) => setParams({ repo: e.currentTarget.value })}><option value="">Any repo</option>${repos.map(([v, n]) => html`<option key=${v} value=${v}>${v} (${n})</option>`)}</select></label>
      <label class="check"><input type="checkbox" checked=${!!p.alerts} onChange=${(e) => setParams({ alerts: e.currentTarget.checked ? '1' : '' })} />Only those that need you</label>
      </div>
    </div>`;
}
function readList() { try { return JSON.parse(sessionStorage.getItem(LIST_STORE) || 'null'); } catch (e) { return null; } }
function keepList(v) { try { if (v) sessionStorage.setItem(LIST_STORE, JSON.stringify(v)); else sessionStorage.removeItem(LIST_STORE); } catch (e) { /* private window */ } }
function rememberList(key) {
  const wrap = document.querySelector('.tickets-desk .tablewrap');
  keepList({ hash: location.hash, y: window.scrollY, inner: wrap ? wrap.scrollTop : 0, key });
}
// The checkpoint or blocker: the task's blocker or stage first, then delivery alerts, then the Jira status.
function Checkpoint({ t, c, extra }) {
  const blockers = (c && c.blockers) || [];
  const al = t.alerts || [];
  return html`<div class="tk-cp">
    <div class="tk-status" data-phase=${t.status_stage || 'unknown'}>${t.status ? html`<${StatusChips} t=${t} />` : 'No status'}</div>
    ${blockers.length ? html`<${Status} kind="warn">Blocked</${Status}> <span>${blockers[0]}</span>`
      : c && (c.attempts || []).length ? html`<span class="tk-task">Task · ${c.group_label}</span>${c.attempts.length > 1 ? html` <span class="muted small">· ${c.attempts.length} attempts</span>` : null}`
      : al.length ? html`<${Status} kind=${al.some((a) => a.kind === 'lost' || a.kind === 'only-copy') ? 'bad' : 'warn'}>${plural(al.length, 'delivery alert')}</${Status}> <details class="tk-why" open=${extra}><summary>View alert</summary>${al[0].text}</details>`
      : null}
    ${(t.reminders || []).length ? html`<div><${Chip} icon="release" title=${t.reminders.map((r) => r.text).join(' | ')}>${plural(t.reminders.length, 'reminder')}</${Chip}></div>` : null}</div>`;
}
// The next action, as a link to where it is done: the ticket's Plan & verify tab for a task, its delivery details for
// an alert, otherwise the ticket.
function NextStep({ t, c }) {
  const k = encodeURIComponent(t.key);
  if (c && c.action) {
    return html`<a href=${'#/tickets/' + k + '?tab=plan'} onClick=${() => rememberList(t.key)}>${c.action}</a>${c.why ? html`<details class="tk-why"><summary>Why?</summary>${c.why}</details>` : null}`;
  }
  if ((t.alerts || []).length && !notYours(t.ownership)) return html`<a href=${'#/tickets/' + k + '?tab=overview&open=delivery'} onClick=${() => rememberList(t.key)}>Review delivery</a>`;
  return html`<a class="tk-open" href=${'#/tickets/' + k} onClick=${() => rememberList(t.key)}>Open ticket <${Icon} name="arrow" size=${15} /></a>`;
}

export function TicketsPage({ route }) {
  const res = useApi('/api/tickets');
  const p = route.params;
  // the Daily Planner's projection (one bounded page): stage, blockers and next action per ticket, and the stages
  const plan = useApi('/api/companion?operation=planner' + (p.stage ? '&ticket=' + encodeURIComponent(p.stage) : ''));
  useEffect(() => { document.title = 'Tickets · Chitragupta'; pageKeys.set({}); }, []);
  const all = (res.data && res.data.tickets) || [];
  const cards = useMemo(() => {
    const m = {};
    ((plan.data && plan.data.items) || []).forEach((c) => { m[c.ticket] = c; });
    return m;
  }, [plan.data]);
  const staged = p.stage && plan.data ? new Set(Object.keys(cards)) : null;
  const shown = useMemo(() => filterTickets(all, p, staged).sort(newest),
    [all, p.q, p.phase, p.status, p.repo, p.alerts, p.since, p.mine, p.stage, cards]);
  // Back from a ticket: the same scroll position, and focus on the ticket that was opened.
  const restored = useRef(false);
  useEffect(() => {
    if (restored.current || !res.data) return;
    restored.current = true;
    const v = readList();
    keepList(null);
    if (!v || v.hash !== location.hash) return;
    setTimeout(() => {
      const wrap = document.querySelector('.tickets-desk .tablewrap');
      if (wrap && v.inner) wrap.scrollTop = v.inner;
      window.scrollTo({ top: v.y || 0, behavior: 'instant' });
      setTimeout(() => {
        const a = v.key ? document.querySelector('.tickets-desk a[data-key="' + (window.CSS && CSS.escape ? CSS.escape(v.key) : v.key) + '"]') : null;
        if (a) a.focus({ preventScroll: true });
      }, 60);
    }, 120);
  }, [res.data]);
  const cols = [
    { id: 'title', label: 'Title', cls: 'wide', value: (t) => (t.title || t.title_hint || t.key).toLowerCase(), render: (t) => html`<div class="tk-row-h" data-phase=${t.status_stage || 'unknown'}>
        <span class="tk-orb" aria-hidden="true"></span>
        <a class="tk-row-t" data-key=${t.key} href=${'#/tickets/' + encodeURIComponent(t.key)} onClick=${() => rememberList(t.key)}>${t.title || (t.title_hint ? 'hint: ' + t.title_hint : t.key)}</a>
        ${t.title || t.title_hint ? html`<span class="tk-row-k">${t.key}${t.first ? html`<span>First seen ${t.first}</span>` : null}</span>` : null}${(t.alerts || []).length && cards[t.key] && (cards[t.key].blockers.length || cards[t.key].attempts?.length) ? html` <${Icon} name="warn" size=${15} label=${plural(t.alerts.length, 'delivery alert')} />` : null}</div>
      ${expanded && t.tldr ? html`<div class="muted small tk-row-sum">${t.tldr.length > 120 ? t.tldr.slice(0, 117) + '…' : t.tldr}</div>` : null}
      ${expanded || p.mine || !t.ownership || !t.ownership.current || (t.scope && t.scope.basis === "context") ? html`<${Ownership} o=${t.ownership} scope=${t.scope} />` : null}` },
    { id: 'checkpoint', label: 'Checkpoint', value: (t) => { const c = cards[t.key]; return c && c.blockers.length ? '0' + c.blockers[0] : c ? '1' + c.group_label : '2' + (t.status || ''); },
      render: (t) => html`<${Checkpoint} extra=${expanded} t=${t} c=${cards[t.key]} />` },
    { id: 'next', cls: 'tk-next', label: 'Next action', value: (t) => (cards[t.key] || {}).action || '', render: (t) => html`<${NextStep} t=${t} c=${cards[t.key]} />` },
    { id: 'status', label: 'Jira / repos', hideSm: true, value: (t) => t.status || '', render: (t) => html`<div>${t.status || 'No status'}</div>
      <span class="muted small">${(t.repos || []).join(', ')}</span>` },
    { id: 'last', label: 'Last active', hideSm: true, value: (t) => t.last || '', render: (t) => html`<span class="nowrap">${t.last ? fmtDay(t.last, true) : '—'}</span>` },
    { id: 'minutes', cls: 'tk-time', label: 'Time', num: true, value: (t) => t.minutes, render: (t) => html`<span class="tk-duration"><${Icon} name="today" size=${15} />${fmtMin(t.minutes)}</span>` },
    { id: 'findings', label: 'Findings', num: true, hideSm: true, value: (t) => (t.counts || {}).findings || 0, render: (t) => (t.counts || {}).findings || 0 },
    { id: 'requests', label: 'Requests', num: true, hideSm: true, value: (t) => (t.counts || {}).requests || 0, render: (t) => (t.counts || {}).requests || 0 },
    { id: 'key', label: 'Key', hideSm: true, value: (t) => t.key, render: (t) => html`<span class="mono small">${t.key}</span>` },
  ];
  const sm = /^(\w+):(asc|desc)$/.exec(p.sort || '');
  const sort = sm && cols.some(c => c.id === sm[1]) ? { id: sm[1], dir: sm[2] } : null;
  const [extra, setExtra] = useState(false);
  const expanded = extra || !!(sort && EXTRA_COLUMNS.includes(sort.id));
  const groups = plan.data && plan.data.groups;
  const filtered = p.q || p.phase || p.status || p.repo || p.alerts || p.since || p.mine || p.stage;
  return html`<${Desk} className="tickets-desk">
    <header class="pagehead tk-banner"><${TicketSky} />
      <h1 id="page-title" tabindex="-1">Tickets</h1>
      <div class="pagehead-act">
        <a class="btn tk-map" href="#/ticket-map"><${Icon} name="branch" />Ticket map<${Icon} name="arrow" size=${15} /></a>
        <a class="btn quiet" href="#/companion"><${Icon} name="day" />Daily Planner</a>
        ${res.data && res.data.releases ? html`<a class="btn quiet" href="#/releases"><${Icon} name="release" />Release overview</a>` : null}
      </div>
    </header>
    <${PhaseFilters} list=${all} phase=${p.phase} />
    <div class="ticket-tools"><${TicketFilters} list=${all} p=${p} groups=${groups} sort=${sort} columns=${cols}
      extra=${expanded} toggle=${() => {
        if (sort && EXTRA_COLUMNS.includes(sort.id)) setParams({ sort: '' });
        setExtra(!expanded);
      }} /></div>
    ${p.stage && plan.data && plan.data.more ? html`<p class="small muted">Showing the first ${plan.data.items.length} tasks at this stage. <a href="#/companion">The Daily Planner lists all of them.</a></p>` : null}
    ${p.stage && plan.error ? html`<p class="small muted">Task stages are not available: ${plan.error.message}</p>` : null}
    <${Load} res=${res} lines=${10}>${() => (all.length
      ? html`<p class=${filtered ? "tk-result" : "sr"} aria-live="polite">${shown.length} of ${plural(all.length, "ticket")} shown</p>
        <${DataTable} columns=${expanded ? cols : cols.filter(c => !EXTRA_COLUMNS.includes(c.id))} rows=${shown} rowKey=${(t) => t.key} caption="Tickets" virtual sort=${sort} onSort=${(x) => setParams({ sort: x.id + ':' + x.dir })}
          empty=${html`<div class="tk-none"><${Empty} title="No ticket matches these filters">Clear them to see every ticket in your scope, or search everything with Ctrl K.</${Empty}>
            ${filtered ? html`<p><button type="button" class="btn" onClick=${() => setParams(CLEAR)}>Clear filters</button></p>` : null}</div>`} />`
      : html`<${Empty} title="No tickets recorded yet" icon="tickets">Work on a branch or mention a ticket key in Claude Code, and the ticket appears here.</${Empty}>`)}</${Load}>
  </${Desk}>`;
}
