// The Tickets list: each row is the title with its smaller key, the checkpoint or blocker, and the next action. Its own
// module, so a standalone ticket export (which shows one ticket) leaves it out.
import { useEffect, useRef, useState } from '/vendor/hooks.module.js';
import { html } from '../lib/html.js';
import { useApi, fmtMin, fmtDay, setParams, plural, notYours } from '../lib/core.js';
import { Scene, Icon, Status, Empty, Load, Chip, DataTable } from '../lib/ui.js';
import { Desk, pageKeys } from '../lib/shell.js';

// The Jira status and the status inferred from the work, each labelled; never one passed off as the other.
function StatusChips({ t }) {
  const js = t.jira_status, inf = t.status_inferred;
  if (!js && !inf) return t.status ? html`<${Chip} title="Status">${t.status}</${Chip}>` : null;
  return html`${js ? html`<${Chip} title="Jira status">Jira: ${js}</${Chip}>` : null}
    ${inf ? html`<${Chip} title="Inferred from the recorded work at day close">Inferred: ${inf}</${Chip}>` : null}`;
}

// ------------------------------------------------------------------ list
// Each row: the title with its smaller key, then the checkpoint or blocker, then the next action (the Daily Planner’s
// stage and action across all visible tickets). Personal scope by
// default; ownership and task-stage filters live in the address with the search and the sort, and the scroll position
// and the ticket you opened are kept for this browser tab, so Back returns to the same place.
const SINCE = [['', 'Any time'], ['7', '7 days'], ['30', '30 days'], ['90', '90 days']];
// `mine` keeps its earlier meaning ('1': yours now) and gains the other parts of your personal scope.
const OWNERSHIP = [['', 'All in your scope'], ['1', 'Yours now'], ['history', 'Your earlier work'], ['context', 'Kept as context']];
const LIST_STORE = 'cg-tickets-list';
function filterBy(patch) { setParams({ ...patch, page: '' }); }
function listPath(p) {
  const query = new URLSearchParams({ view: 'list' });
  for (const key of [...Object.keys(CLEAR), 'sort', 'page', 'page_size']) {
    if (p[key]) query.set(key, p[key]);
  }
  return '/api/tickets?' + query;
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
const EXTRA_COLUMNS = ['requests', 'findings', 'key', 'status'];
const CLEAR = { q: '', phase: '', status: '', repo: '', alerts: '', since: '', mine: '', stage: '' };
const PHASES = [['active', 'Active'], ['done', 'Completed'], ['', 'All tickets']];
const STAGES = [['in_progress', 'In progress'], ['in_release', 'Release / UAT'], ['not_started', 'Not started'], ['unknown', 'Unknown']];

function PhaseFilters({ phases, visible, phase }) {
  return html`<div class="tk-phases" role="group" aria-label="Status group">
    ${PHASES.map(([id, label]) => {
      const n = id === 'active' ? visible - (phases.done || 0) : id ? phases[id] || 0 : visible;
      return html`<button key=${id} type="button" data-phase=${id} aria-pressed=${String(id === (phase || ''))}
        onClick=${() => filterBy({ phase: id === phase ? '' : id })}>
        ${id ? html`<span class="tk-dot"></span>` : null}${label}<span class="tk-n">${n}</span>
      </button>`;
    })}
    <details class="stage-filter" key=${phase}>
      <summary>${STAGES.find(([id]) => id === phase)?.[1] || 'Stage'}<${Icon} name="down" size=${16} /></summary>
      <div>${STAGES.map(([id, label]) => html`<button key=${id} type="button" data-phase=${id}
        aria-pressed=${String(id === phase)} onClick=${() => filterBy({ phase: id === phase ? '' : id })}>${label} (${phases[id] || 0})</button>`)}</div>
    </details>
  </div>`;
}

function TicketFilters({ facets, p, sort, columns, extra, toggle, expanded, setExpanded }) {
  const { statuses = [], repos = [], groups = [] } = facets;
  const filters = [p.status, p.repo, p.alerts, p.since, p.mine, p.stage].filter(Boolean).length;

  const stages = (groups || []).filter((g) => g.count || g.id === p.stage);
  return html`<div class="ticket-filters">
      <label class="sr" for="tk-q">Filter tickets</label>
      <div class="tk-search"><${Icon} name="search" />
        <input id="tk-q" type="search" maxlength="200" placeholder="Find by title or ticket key" value=${p.q || ''} autocomplete="off"
          onInput=${(e) => filterBy({ q: e.currentTarget.value })} /></div>
      <button type="button" class="btn" aria-expanded=${String(expanded)} aria-controls="ticket-options" onClick=${() => setExpanded(!expanded)}>
        <${Icon} name="filter" />Filters${filters ? ' (' + filters + ')' : ''}<${Icon} name=${expanded ? 'up' : 'down'} size=${15} /></button>
      <select class="tk-order" aria-label="Sort tickets" value=${sort ? sort.id + ':' + sort.dir : ''}
        title="Newest first uses the first recorded day" onChange=${e => filterBy({ sort: e.currentTarget.value })}>
        <option value="">Newest first</option>
        <option value="last:desc">Last active</option>
        <option value="minutes:desc">Most time</option>
        <option value="title:asc">Title A–Z</option>
        ${sort && !['last:desc', 'minutes:desc', 'title:asc'].includes(p.sort)
          ? html`<option value=${p.sort}>${columns.find(c => c.id === sort.id).label} ${sort.dir === 'asc' ? '↑' : '↓'}</option>` : null}
      </select>
      <button type="button" class="btn extra-cols" title="Extra columns" aria-pressed=${String(extra)} onClick=${toggle}><${Icon} name="rail" />Extra columns</button>
      ${filters || p.q || p.phase ? html`<button type="button" class="btn quiet" onClick=${() => filterBy(CLEAR)}><${Icon} name="close" size=${15} />Clear filters</button>` : null}
      <a class="h-link tk-map" href="#/ticket-map"><${Icon} name="branch" size=${16} />Ticket map<${Icon} name="arrow" size=${16} /></a>
      <div id="ticket-options" hidden=${!expanded}>
      <label>Ownership<select value=${p.mine || ''} onChange=${(e) => filterBy({ mine: e.currentTarget.value })}>${OWNERSHIP.map(([v, l]) => html`<option key=${v} value=${v}>${l}</option>`)}</select></label>
      <label>Task stage<select value=${p.stage || ''} onChange=${(e) => filterBy({ stage: e.currentTarget.value })}><option value="">Any stage</option>
        ${stages.map((g) => html`<option key=${g.id} value=${g.id}>${g.label} (${g.count})</option>`)}</select></label>
      <label>Last active<select value=${p.since || ''} onChange=${(e) => filterBy({ since: e.currentTarget.value })}>${SINCE.map(([v, l]) => html`<option key=${v} value=${v}>${l}</option>`)}</select></label>
      <label>Status<select value=${p.status || ''} onChange=${(e) => filterBy({ status: e.currentTarget.value })}><option value="">Any status</option>${statuses.map(([v, n]) => html`<option key=${v} value=${v}>${v} (${n})</option>`)}</select></label>
      <label>Repo<select value=${p.repo || ''} onChange=${(e) => filterBy({ repo: e.currentTarget.value })}><option value="">Any repo</option>${repos.map(([v, n]) => html`<option key=${v} value=${v}>${v} (${n})</option>`)}</select></label>
      <label class="check"><input type="checkbox" checked=${!!p.alerts} onChange=${(e) => filterBy({ alerts: e.currentTarget.checked ? '1' : '' })} />Only those that need you</label>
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
      : c && c.attempt_count ? html`<span class="tk-task">Task · ${c.stage_label || c.group_label}</span>${c.attempt_count > 1 ? html` <span class="muted small">· ${c.attempt_count} attempts</span>` : null}`
      : al.length ? html`<${Status} kind=${al.some((a) => a.kind === 'lost' || a.kind === 'only-copy') ? 'bad' : 'warn'}>${plural(al.length, 'delivery alert')}</${Status}> <details class="tk-why" open=${extra}><summary>View alert</summary>${al[0].text}</details>`
      : null}
    ${(t.reminders || []).length ? html`<div><${Chip} icon="release" title=${t.reminders.map((r) => r.text).join(' | ')}>${plural(t.reminders.length, 'reminder')}</${Chip}></div>` : null}</div>`;
}
// The next action, as a link to where it is done: the ticket's Plan & verify tab for a task, its delivery details for
// an alert, otherwise the ticket.
function NextStep({ t, c }) {
  const k = encodeURIComponent(t.key);
  if (c && c.action) {
    const timing = [c.priority && 'Priority ' + c.priority, c.due && 'Due ' + c.due].filter(Boolean).join(' · ');
    return html`<a href=${c.link} onClick=${() => rememberList(t.key)}>${c.opens || c.action}</a>
      ${c.why || timing ? html`<details class="tk-why"><summary>Why?</summary>${c.why}
        ${timing ? html`<div class="muted small">${timing}</div>` : null}</details>` : null}`;
  }
  if ((t.alerts || []).length && !notYours(t.ownership)) return html`<a href=${'#/tickets/' + k + '?tab=overview&open=delivery'} onClick=${() => rememberList(t.key)}>Review delivery</a>`;
  return html`<a class="tk-open" href=${'#/tickets/' + k} onClick=${() => rememberList(t.key)}>Open ticket <${Icon} name="arrow" size=${15} /></a>`;
}

function Pager({ data, bottom }) {
  if (data.pages <= 1) return null;
  const turn = (page) => {
    setParams({ page: page === 1 ? '' : page });
    if (bottom) document.querySelector('.tk-pages')?.focus();
  };
  return html`<nav class="tk-pages" tabindex="-1" aria-label=${bottom ? 'Ticket pages below table' : 'Ticket pages'}>
    <button class="btn" type="button" disabled=${data.page === 1} onClick=${() => turn(data.page - 1)}>Previous</button>
    <span>Page ${data.page} of ${data.pages}</span>
    <button class="btn" type="button" disabled=${data.page === data.pages} onClick=${() => turn(data.page + 1)}>Next</button>
  </nav>`;
}

export function TicketsPage({ route }) {
  const p = route.params;
  const [query, setQuery] = useState(p.q);
  useEffect(() => {
    const timer = setTimeout(() => setQuery(p.q), 150);
    return () => clearTimeout(timer);
  }, [p.q]);
  const res = useApi(listPath({ ...p, q: query }));
  // Keep the filter choices mounted as a new page loads, including during keyboard navigation.
  const previous = useRef(null);
  if (res.data) previous.current = res.data;
  const data = res.data || previous.current || {};
  const facets = data.facets || {};
  useEffect(() => { document.title = 'Tickets · Chitragupta'; pageKeys.set({}); }, []);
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
    { id: 'title', label: 'Title', cls: 'wide', render: (t) => html`<div class="tk-row-h" data-phase=${t.status_stage || 'unknown'}>
        <span class="tk-orb" aria-hidden="true"></span>
        <a class="tk-row-t" data-key=${t.key} href=${'#/tickets/' + encodeURIComponent(t.key)} onClick=${() => rememberList(t.key)}>${t.title || (t.title_hint ? 'hint: ' + t.title_hint : t.key)}</a>
        ${t.title || t.title_hint ? html`<span class="tk-row-k">${t.key}${t.first ? html`<span>First seen ${t.first}</span>` : null}</span>` : null}${(t.alerts || []).length && t.task && (t.task.blockers.length || t.task.attempt_count) ? html` <${Icon} name="warn" size=${15} label=${plural(t.alerts.length, 'delivery alert')} />` : null}</div>
      ${t.tldr ? html`<div class="muted small tk-row-sum">${t.tldr.length > 120 ? t.tldr.slice(0, 117) + '…' : t.tldr}</div>` : null}
      ${expanded || p.mine || !t.ownership || !t.ownership.current || (t.scope && t.scope.basis === "context") ? html`<${Ownership} o=${t.ownership} scope=${t.scope} />` : null}` },
    { id: 'checkpoint', label: 'Checkpoint', render: (t) => html`<${Checkpoint} extra=${expanded} t=${t} c=${t.task} />` },
    { id: 'next', cls: 'tk-next', label: 'Next action', render: (t) => html`<${NextStep} t=${t} c=${t.task} />` },
    { id: 'status', label: 'Jira / repos', hideSm: true, render: (t) => html`<div>${t.status || 'No status'}</div>
      <span class="muted small">${(t.repos || []).join(', ')}</span>` },
    { id: 'last', label: 'Last active', hideSm: true, render: (t) => html`<span class="nowrap">${t.last ? fmtDay(t.last, true) : '—'}</span>` },
    { id: 'minutes', cls: 'tk-time', label: 'Time', num: true, render: (t) => html`<span class="tk-duration"><${Icon} name="today" size=${15} />${fmtMin(t.minutes)}</span>` },
    { id: 'findings', label: 'Findings', num: true, hideSm: true, render: (t) => (t.counts || {}).findings || 0 },
    { id: 'requests', label: 'Requests', num: true, hideSm: true, render: (t) => (t.counts || {}).requests || 0 },
    { id: 'key', label: 'Key', hideSm: true, render: (t) => html`<span class="mono small">${t.key}</span>` },
  ];
  const sm = /^(\w+):(asc|desc)$/.exec(p.sort || '');
  const sort = sm && cols.some(c => c.id === sm[1]) ? { id: sm[1], dir: sm[2] } : null;
  const [extra, setExtra] = useState(false);
  const expanded = extra || !!(sort && EXTRA_COLUMNS.includes(sort.id));
  const [filterPanel, setFilterPanel] = useState(!!(p.status || p.repo || p.alerts || p.since || p.mine || p.stage));
  const phases = facets.phases || {};
  const filtered = p.q || p.phase || p.status || p.repo || p.alerts || p.since || p.mine || p.stage;
  return html`<${Desk} className="tickets-desk">
    <header class="pagehead tk-banner landscape"><${Scene} name=${filterPanel ? 'filters' : 'tickets'} />
      <h1 id="page-title" tabindex="-1">${filterPanel ? 'Filter tickets' : 'Tickets'}</h1>
      ${filterPanel ? html`<button class="btn quiet" onClick=${() => setFilterPanel(false)}><${Icon} name="left" size=${16} />Back to tickets</button>`
        : html`<p>${phases.in_progress || 0} in progress · ${phases.done || 0} completed · ${data.releases ? html`<a href="#/releases" aria-label="Release overview">${phases.in_release || 0} in release</a>` : 'Release tracking off'}</p>`}
    </header>
    <div class="ticket-tools"><${TicketFilters} expanded=${filterPanel} setExpanded=${setFilterPanel} facets=${facets} p=${p} sort=${sort} columns=${cols}
      extra=${expanded} toggle=${() => {
        if (sort && EXTRA_COLUMNS.includes(sort.id)) filterBy({ sort: '' });
        setExtra(!expanded);
      }} /></div>
    <div class="h-section tk-links">
      <${PhaseFilters} phases=${phases} visible=${data.visible || 0} phase=${p.phase} />
      <a class="h-link" href="#/companion"><${Icon} name="day" size=${16} />Daily Planner</a>
    </div>
    ${filterPanel && res.data ? html`<div class="h-section"><h2>${plural(res.data.total ?? res.data.tickets.length, 'matching ticket')}</h2>
      ${res.data.tickets.length > 0 && html`<a class="h-link" href=${'#/tickets/' + encodeURIComponent(res.data.tickets[0].key)}>Open first result<${Icon} name="arrow" size=${16} /></a>`}</div>` : null}
    <${Load} res=${res} lines=${10}>${(page) => (page.visible
      ? html`<div class="tk-results">
          <p class=${filtered || page.pages > 1 ? "tk-result" : "sr"} aria-live="polite">
            ${page.pages > 1 ? ((page.page - 1) * page.page_size + 1) + '–' + ((page.page - 1) * page.page_size + page.count) + ' of ' + plural(page.total, 'ticket')
              : page.total + ' of ' + plural(page.visible, 'ticket') + ' shown'}</p>
          <${Pager} data=${page} />
        </div>
        <${DataTable} columns=${expanded ? cols : cols.filter(c => !EXTRA_COLUMNS.includes(c.id))} rows=${page.tickets}
          rowKey=${(t) => t.key} caption="Tickets" serverSort sort=${sort} onSort=${(x) => filterBy({ sort: x.id + ':' + x.dir })}
          empty=${html`<div class="tk-none"><${Empty} title="No ticket matches these filters">Clear them to see every ticket in your scope, or search everything with Ctrl K.</${Empty}>
            ${filtered ? html`<p><button type="button" class="btn" onClick=${() => filterBy(CLEAR)}>Clear filters</button></p>` : null}</div>`} />
        <${Pager} data=${page} bottom />`
      : html`<${Empty} title="No tickets recorded yet" icon="tickets">Work on a branch or mention a ticket key in Claude Code, and the ticket appears here.</${Empty}>`)}</${Load}>
  </${Desk}>`;
}
