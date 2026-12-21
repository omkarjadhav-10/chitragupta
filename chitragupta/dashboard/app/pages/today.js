// Today shows one priority. Additional views mount only while selected, so their requests
// and live subscriptions stay off the initial path. The detailed activity lives on My progress.
import { useEffect, useRef, useState } from '/vendor/hooks.module.js';
import { html } from '../lib/html.js';
import { api, useApi, runAction, fmtMin, fmtDay, fmtTs, addDays, copyText, toast, plural, go, isoDay, href, notYours } from '../lib/core.js';
import { Icon, Status, CopyButton } from '../lib/ui.js';
import { Desk, pageKeys } from '../lib/shell.js';
import { CodeText, KIND_WORD, actionTarget } from '../lib/action.js';

export const SAVED_WORD = { sent: 'Sent to Slack', nudged: 'Reminder sent', failed: 'Send failed', composed: 'Composed, not sent yet', none: 'Nothing to send' };

// One reading of a day's worklog (/api/today or /api/day/<D>) for every place that shows or copies it: the Worklog's
// Day view, its c shortcut, Today's Worklog line and c, and the palette's "Copy tonight's Jira message". The saved
// message wins when it has entries, else the preview; `text` is what Copy Jira entries copies (empty when there is no
// entry to copy); `saved` is the actual saved delivery state even when its message had no entries (a reminder).
export function worklogOf(d) {
  const saved = (d && d.worklog_saved) || null, pv = (d && d.worklog_preview) || {};
  const useSaved = !!(saved && saved.entries && saved.entries.length);
  const entries = useSaved ? saved.entries : (pv.entries || []);
  const text = entries.length ? (useSaved ? saved.text : pv.text) || '' : '';
  return { useSaved, saved, pv, entries, text, total: entries.reduce((a, e) => a + (e.minutes || 0), 0) };
}

// The delivery alerts of tickets that aren't assigned to someone else (the same rule as get_alerts), and those left out.
export function alertRows(tickets, owners) {
  const rows = [], away = new Set();
  (tickets || []).forEach((t) => (t.alerts || []).forEach((a) => {
    if (notYours((owners || {})[t.key])) away.add(t.key); else rows.push({ key: t.key, a });
  }));
  return { rows, away: Array.from(away) };
}
function LeftOut({ away }) {
  return away.length ? html`<p class="muted small left-out">${plural(away.length, 'ticket')} assigned to someone else in Jira left out (${away.slice(0, 4).join(', ')}).</p>` : null;
}

const ALERTS_SHOWN = 3;  // the rest are one click away on the Tickets page, filtered to those that need you
export function Alerts({ tickets, owners }) {
  const { rows, away } = alertRows(tickets, owners);
  const left = html`<${LeftOut} away=${away} />`;
  if (!rows.length) return html`<p class="muted small" style="margin:0 0 20px"><${Icon} name="ok" size=${15} /> No delivery alerts recorded.</p>${left}`;
  const bad = rows.some((r) => r.a.kind === 'lost' || r.a.kind === 'only-copy');
  return html`<div class=${'alert' + (bad ? ' bad' : '')} role="status"><${Icon} name=${bad ? 'bad' : 'warn'} size=${18} />
    <div class="grow"><strong>${plural(rows.length, 'delivery alert')}</strong>
      <ul>${rows.slice(0, ALERTS_SHOWN).map((r, i) => html`<li key=${i}><a class="tkey" href=${'#/tickets/' + encodeURIComponent(r.key) + '?tab=branches'}
          title=${'Review ' + r.key + "'s branches" + (r.a.repo ? ' (' + r.a.repo + ')' : '')}>${r.key}</a>: ${r.a.text}</li>`)}
        ${rows.length > ALERTS_SHOWN ? html`<li><a href="#/tickets?alerts=1">${rows.length - ALERTS_SHOWN} more</a></li>` : null}</ul></div></div>${left}`;
}

export function ownersOf(list) {  // ticket key -> its ownership (profile.Policy, from /api/tickets)
  const m = {};
  (list || []).forEach((t) => { m[t.key] = t.ownership; });
  return m;
}

export function dayAlerts(list) {  // the day's tickets' alerts, in the shape the strip takes
  const by = {};
  (list || []).forEach((a) => { (by[a.ticket] = by[a.ticket] || { key: a.ticket, alerts: [] }).alerts.push(a); });
  return Object.values(by);
}

function cap(s) { return s ? s[0].toUpperCase() + s.slice(1) : s; }

// A delivery alert that is already one of the next actions (a ticket of yours) is listed once.
function sameAlert(act, key, a) {
  return act.kind === 'delivery' && act.ticket === key && (act.text === a.text || act.text === key + ': ' + a.text);
}

function GoLink({ t, label, cls }) {
  if (!t) return null;
  return t.external
    ? html`<a class=${cls} href=${t.href} rel="noreferrer noopener" target="_blank">${label}<span class="sr"> (opens the Git host)</span></a>`
    : html`<a class=${cls} href=${t.href}>${label}</a>`;
}

// Long messages, branch names and commands stay available without becoming the headline.
function Panel({ c, title, onLeave }) {
  const t = c.target;
  const text = c.text || '';
  const step = c.ticket && text.startsWith(c.ticket + ': ') ? cap(text.slice(c.ticket.length + 2)) : text;
  const long = step.length > 74 || step.includes('`') || step.includes('/cg:');
  const summary = { recover: 'Check the last sync', check: 'Check the latest review', pr: 'Review your pull request',
    release: 'Review release status', delivery: 'Check delivery status' };
  const shortTitle = title && title.length <= 74 ? title : '';
  const heading = long || !step ? shortTitle || summary[c.kind] || c.label : step;
  const detail = long ? step : '';
  const [expanded, setExpanded] = useState(false);
  return html`<section class=${'cont ' + c.kind} aria-labelledby="cont-h" onFocusOut=${onLeave}>
    <img class="horizon" src="/app/horizon.svg" alt="" />
    <p class="cont-k"><span class="cont-kind">${c.label}</span>${c.ticket ? html` · <span class="tkey">${c.ticket}</span>` : null}</p>
    <h2 id="cont-h" class="cont-h">${heading}</h2>
    ${c.stale ? html`<${Status} kind="warn" quiet>Recorded state may be out of date</${Status}>` : null}
    <div class="cont-go"><${GoLink} t=${t} cls="btn primary" label=${html`${c.verb || t.verb}<${Icon} name="arrow" />`} />
      ${detail || c.why || (title && title !== heading) ? html`<button type="button" class="btn quiet explain" aria-expanded=${String(expanded)}
        aria-controls="focus-reason" onClick=${() => setExpanded(!expanded)}>${expanded ? 'Hide details' : 'Details'} <${Icon} name=${expanded ? 'up' : 'down'} size=${15} /></button>` : null}</div>
    <div id="focus-reason" hidden=${!expanded}>
      ${title && title !== heading ? html`<p>${title}</p>` : null}
      ${detail ? html`<p><${CodeText} text=${detail} /></p>` : null}
      ${c.why ? html`<p class="cont-why">${c.why}</p>` : null}
    </div>
  </section>`;
}

// A state with nothing to decide: all caught up, collecting, a day off, or nothing ranked while a source is incomplete.
function QuietPanel({ icon, heading, text, children }) {
  return html`<section class="cont quiet" aria-labelledby="cont-h"><img class="horizon" src="/app/horizon.svg" alt="" /><h2 id="cont-h" class="cont-h">${icon ? html`<${Icon} name=${icon} size=${20} />` : null}${heading}</h2>
    ${text ? html`<p class="cont-why">${text}</p>` : null}${children}</section>`;
}

function AlsoNeedsYou({ rows, more, away }) {
  const [all, setAll] = useState(false);
  if (!rows.length && !away.length && !more) return html`<p class="muted">No other actions right now.</p>`;
  const shown = all ? rows : rows.slice(0, ALERTS_SHOWN);
  return html`<section class="sec today-also" aria-labelledby="sec-also"><h2 id="sec-also">Needs attention</h2>
    ${shown.length ? html`<ul class="also-list">${shown.map((r, i) => html`<li key=${i}>
      <span class="also-k"><${Icon} name="warn" size=${17} />${r.ticket ? html`<span class="tkey">${r.ticket}</span>` : html`<span class="muted">${r.label}</span>`}</span>
      <span class="also-t"><${CodeText} text=${r.text} /></span>
      <${GoLink} t=${r.target} cls="also-go" label=${html`${r.target && r.target.external ? 'Open' : 'Review'}<span class="sr"> ${r.ticket || r.label}</span> <${Icon} name="right" size=${16} />`} /></li>`)}</ul>` : null}
    ${rows.length > ALERTS_SHOWN ? html`<button type="button" class="btn quiet also-more" aria-expanded=${String(all)}
      onClick=${() => setAll(!all)}>${all ? 'Show fewer' : 'Show ' + (rows.length - ALERTS_SHOWN) + ' more'}</button>` : null}
    ${more ? html`<p class="small also-more"><a href="#/tickets?alerts=1">View ticket alerts</a> · <a href="#/releases">Releases</a></p>` : null}
    <${LeftOut} away=${away} /></section>`;
}

// Both bars use one scale, including days when manual entries exceed tracked time.
// Missing data never draws an empty meter that could be mistaken for a zero.
function WorklogLine() {
  const res = useApi('/api/today?view=summary');
  const d = res.data;
  const { useSaved, saved, entries, text, total } = worklogOf(d);
  const scale = Math.max(1, (d && d.total_minutes) || 0, total);
  const bar = (minutes) => html`<div class="duration-bar" aria-hidden="true"><span style=${{ width: (100 * minutes / scale) + '%' }}></span></div>`;
  const state = useSaved ? (SAVED_WORD[saved.status] || saved.status) + (saved.sent_at ? ' at ' + fmtTs(saved.sent_at) : '')
    : entries.length ? plural(entries.length, 'draft entry', 'draft entries') : 'No draft entries yet';
  return html`<section class="today-wl" aria-labelledby="sec-wl">
    <div class="daily-heading"><h2 id="sec-wl">Worklog</h2><a class="wl-open" href="#/worklog">Open worklog <${Icon} name="arrow" size=${16} /></a></div>
    ${d ? html`<${RecentDays} day=${d.day} />` : null}
    <div aria-live="polite">${d ? html`
      <div class="duration-label"><strong>${fmtMin(d.total_minutes)}</strong> tracked</div>
      ${bar(d.total_minutes)}
      <div class="duration-label"><strong>${fmtMin(total)}</strong> ${useSaved ? 'in saved entries' : 'in the Jira draft'}</div>
      ${bar(total)}
      <p class="muted small">${state}</p>`
      : html`<p class="muted">${res.error
        ? html`Worklog unavailable. <button type="button" class="btn" onClick=${res.reload}>Retry</button>` : 'Reading today’s worklog…'}</p>`}</div>
    ${text ? html`<${CopyButton} text=${text} what="Jira entries" label="Copy Jira entries" kbd="c" />` : null}
  </section>`;
}

// Keep the dates tied to the dashboard day even when the browser is in another zone.
function RecentDays({ day }) {
  return html`<nav class="recent-days" aria-label="Recent worklogs">
    ${Array.from({ length: 7 }, (_, i) => {
      const date = addDays(day, i - 6);
      return html`<a key=${date} href=${date === day ? '#/worklog' : href('worklog', '', { date })} aria-current=${date === day ? 'date' : null}
        aria-label=${'Worklog for ' + fmtDay(date)} title=${fmtDay(date)}>
        <span>${fmtDay(date, true).slice(0, 3)}</span>${Number(date.slice(-2))}</a>`;
    })}
  </nav>`;
}

const TICKETS_PATH = '/api/home?view=tickets';

function MyTickets() {
  const { data: tickets, error, reload, loading } = useApi(TICKETS_PATH);
  const [request, setRequest] = useState(null);
  const [waiting, setWaiting] = useState(false);
  const [problem, setProblem] = useState('');
  const [all, setAll] = useState(false);
  const opened = useRef(false);

  function refresh(force) {
    setProblem('');
    setRequest({ force, snapshot: tickets });
  }

  // Wait locally for a running tick. Only a lock race can send another POST.
  // Closing this preview cancels pending timers and ignores late responses.
  useEffect(() => {
    if (!request) return;
    let cancelled = false, timer, delay = 2000;
    const deadline = Date.now() + 300000;

    function finish(message) {
      if (cancelled) return;
      setWaiting(false);
      setRequest(null);
      setProblem(message || '');
      reload({ fresh: true });
    }

    function defer() {
      if (cancelled) return;
      setWaiting(true);
      timer = setTimeout(check, Math.min(delay, Math.max(0, deadline - Date.now())));
      delay = Math.min(delay * 2, 10000);
    }

    async function check() {
      if (Date.now() >= deadline) return finish('Still waiting for the background sync. Select Refresh Jira to retry.');
      if (document.hidden) return defer();
      try {
        const latest = await api(TICKETS_PATH);
        if (cancelled) return;
        if (latest.state === 'setup') return finish();
        // Another tab may have completed the same search while we waited.
        if (latest.state === 'ready' && latest.checked_at !== request.snapshot.checked_at) return finish();
        if (latest.agent_busy) return defer();
        await search();
      } catch (e) { finish(e.message); }
    }

    async function search() {
      setWaiting(false);
      try {
        const result = await runAction('active-tickets-refresh', { force: request.force });
        if (result.busy) return defer();
        finish(result.ok ? '' : result.skipped || 'Could not check Jira.');
      } catch (e) { finish(e.message); }
    }

    if (request.snapshot.agent_busy) defer();
    else search();
    return () => { cancelled = true; clearTimeout(timer); };
  }, [request]);

  // Each explicit open verifies the signed-in user's list, including recent
  // snapshots. Cursor updates and expiry only read local data.
  useEffect(() => {
    if (!tickets || opened.current) return;
    opened.current = true;
    if (tickets.state !== 'setup') refresh(tickets.state === 'ready');
  }, [tickets]);
  useEffect(() => {
    if (tickets?.state !== 'ready') return;
    const timer = setTimeout(reload, Math.ceil(tickets.expires_in * 1000));
    return () => clearTimeout(timer);
  }, [tickets]);

  const checking = !!request || (!opened.current && tickets && tickets.state !== 'setup');
  const ready = tickets?.state === 'ready' && !error && !problem && !checking && !loading;
  const current = ready ? tickets.current : [];
  return html`<section class="daily-tickets" aria-labelledby="daily-active">
    <div class="daily-heading"><h2 id="daily-active">Active tickets</h2>
      <span class="today-browse"><a href="#/tickets">Browse tickets <${Icon} name="arrow" size=${16} /></a></span></div>
    <div class="daily-heading">
      <span class="small muted" role="status">${waiting ? 'Waiting for background sync. Jira will refresh automatically.'
        : checking ? 'Checking Jira…' : error ? 'Active tickets unavailable.'
        : problem || (loading ? 'Reading tickets…' : ready ? 'Assigned to you · Checked ' + fmtTs(tickets.checked_at)
        : tickets?.message || 'Refresh to check your Jira assignments.')}</span>
      ${error ? html`<button type="button" class="btn" onClick=${reload}>Retry</button>`
        : tickets && tickets.state !== 'setup' ? html`<button type="button" class="btn" disabled=${checking || loading}
          title="Uses one Jira search from the daily budget" onClick=${() => refresh(true)}>Refresh Jira</button>` : null}
    </div>
    ${current.length ? html`<ul>${current.slice(0, all ? current.length : 5).map(t => {
      const row = html`<span class="daily-key"><${Icon} name="tickets" size=${17} />${t.key}</span>
        <span class="daily-title">${t.title || t.key}</span>
        <span class="daily-stage">${t.status}</span>`;
      return html`<li key=${t.key}>${t.linked
        ? html`<a href=${'#/tickets/' + encodeURIComponent(t.key)}>${row}<${Icon} name="right" size=${17} /></a>`
        : html`<div class="daily-row">${row}</div>`}</li>`;
    })}</ul>` : ready && !tickets.partial ? html`<p class="small muted">No active Jira tickets assigned to you.</p>` : null}
    ${ready && tickets.partial ? html`<p class="small muted">Partial results. Only verified assignments from the first 50 issues are shown.</p>` : null}
    ${current.length > 5 ? html`<button class="btn" type="button" onClick=${() => setAll(!all)}>
      ${all ? 'Show fewer' : 'Show all ' + current.length}</button>` : null}
  </section>`;
}

function keyOf(c) { return c ? [c.kind, c.ticket || '', c.text].join('|') : ''; }

// Companion attention items about a task attempt (blocked, stale, a handoff or job outcome unknown): the same bounded,
// profile-scoped read the Updates list uses, one page. Each opens its ticket's Plan & verify tab at the exact attempt,
// view and section. Branch and release items are left out: they are already the delivery alerts and next actions.
export function taskRows(att) {
  const seen = new Set(), out = [];
  ((att && att.items) || []).forEach((i) => {
    const t = i.task, link = i.links && i.links.task;
    if (!t || !link || !i.ticket) return;
    const k = i.ticket + '|' + t.workflow + '|' + i.label;
    if (seen.has(k)) return;
    seen.add(k);
    out.push({ ticket: i.ticket, label: 'Task', text: i.label + ' · ' + t.repository + (i.text ? ': ' + i.text : ''), why: i.text,
      target: { href: link, verb: i.label, external: false }, task: true });
  });
  return out;
}

function choices(p, att) {
  const tickets = p.tickets;
  const na = p.next_actions || {}, st = p.status || {};
  const acts = na.actions || [];
  const firstUse = st.state === 'setup';
  let primary = null, rest = acts;
  if (firstUse) {
    const setup = acts.find((a) => a.kind === 'setup');
    primary = { kind: 'setup', label: 'Welcome', text: 'Connect your work', why: st.text, verb: 'Set up tracking',
      target: { href: (setup && setup.url) || st.href || '#/setup', external: false } };
    rest = acts.filter((a) => a !== setup);
  } else if (acts.length) {
    const a = acts[0];
    // a step with no address of its own (a PR without a link) still gets a verb: My progress lists every next action
    primary = { kind: a.kind, label: KIND_WORD[a.kind] || 'Next', ticket: a.ticket, text: a.text, why: a.why, stale: !!a.stale,
      target: actionTarget(a) || { href: '#/progress', verb: 'See it on My progress', external: false } };
    rest = acts.slice(1);
  }
  const { rows: alerts, away } = alertRows(tickets, ownersOf(tickets));
  const bare = (key, text) => key && text.indexOf(key + ': ') === 0 ? cap(text.slice(key.length + 2)) : text;  // the key is shown beside it
  let rows = rest.map((a) => ({ ticket: a.ticket, label: KIND_WORD[a.kind] || 'Next', text: bare(a.ticket, a.text || ''), target: actionTarget(a) }))
    .concat(alerts.filter((r) => !acts.some((a) => sameAlert(a, r.key, r.a)))
      .map((r) => ({ ticket: r.key, text: r.a.text, target: { href: '#/tickets/' + encodeURIComponent(r.key) + '?tab=branches', verb: 'Review delivery' } })));
  const tasks = taskRows(att).filter((r) => !rest.concat(acts).some((a) => a.ticket === r.ticket && a.text && a.text.indexOf(r.target.verb) >= 0));
  if (!primary && rows.length && !na.day_off && !firstUse) {  // no next action, but a delivery alert: it is the first thing to look at
    const r = rows.shift();
    primary = { kind: 'delivery', label: KIND_WORD.delivery, ticket: r.ticket, text: r.text, why: 'A delivery alert on this ticket', target: r.target };
  }
  if (!primary && tasks.length && !na.day_off && !firstUse) {  // nothing else ranked: a task that needs a decision
    const r = tasks.shift();
    primary = { kind: 'task', label: 'Task', ticket: r.ticket, text: r.target.verb, why: r.text, target: r.target, verb: 'Open task' };
  }
  rows = rows.concat(tasks);
  // listed once: the primary item and duplicates (same ticket, same step) are dropped from the rows
  const seen = new Set([primary ? (primary.ticket || '') + '|' + bare(primary.ticket, primary.text || '') : '']);
  rows = rows.filter((r) => { const k = (r.ticket || '') + '|' + r.text; if (seen.has(k)) return false; seen.add(k); return true; });
  return { primary, rows, away: away.concat(p.away || []) };
}

const ATTENTION = '/api/companion?operation=attention&status=active';

function Focus({ p }) {
  const na = p.next_actions, st = p.status;
  const needTask = !na.day_off && st.state !== 'setup' && !na.actions.length;
  const att = useApi(needTask ? ATTENTION : null);
  let { primary } = choices(p, needTask ? att.data : null);
  // Keep a focused action stable unless it would preserve an obsolete delivery warning.
  if (primary) primary.title = p.title;
  const held = useRef(null);
  const [, setTick] = useState(0);
  const panelFocused = typeof document !== 'undefined' && document.activeElement && document.activeElement.closest
    && document.activeElement.closest('.cont');
  if (held.current && primary && held.current.key !== keyOf(primary) && panelFocused
      && held.current.primary.kind !== 'delivery') primary = held.current.primary;
  else held.current = primary ? { key: keyOf(primary), primary } : null;
  if (needTask && !att.data && !att.error) return html`<${QuietPanel} heading="Checking for updates…" />`;
  let lead;
  if (primary) lead = html`<${Panel} key=${keyOf(primary)} c=${primary} title=${primary.title} onLeave=${() => setTimeout(() => setTick((n) => n + 1), 0)} />`;
  else if (na.day_off) lead = html`<${QuietPanel} heading="A day off" text=${na.kind === 'weekend' ? null : na.note} />`;
  else if (st.state === 'collecting') lead = html`<${QuietPanel} icon="wait" heading="Collecting activity" text="Your first update will appear here." />`;
  else if (needTask && att.error) lead = html`<${QuietPanel} heading="Task updates unavailable"><a href="#/companion">Open Companion</a></${QuietPanel}>`;
  else if (st.state === 'ok') lead = html`<${QuietPanel} icon="ok" heading="All caught up" />`;
  else {
    lead = html`<${QuietPanel} heading="Nothing ranked yet" text=${na.note || 'Not every source is complete, so this may not be the full picture.'}>
      ${st.href ? html`<p class="cont-go"><a href=${st.href}>See which sources need attention</a></p>` : null}</${QuietPanel}>`;
  }
  // A source problem goes first when it makes the recommendation unreliable (unless the action is already its recovery).
  const sourceFirst = st.state === 'attention' && primary && primary.kind !== 'recover';
  return html`<div class="today-focus">
    ${sourceFirst ? html`<p class="home-warning" role="status"><${Icon} name="warn" size=${16} /> Some sources need attention. <a href="#/health">Check health</a></p>` : null}
    ${lead}</div>`;
}

// Expire an old warning even if the background tracker has stopped sending updates.
function useHome(path) {
  const result = useApi(path);
  useEffect(() => {
    const seconds = result.data?.delivery_expires_in;
    if (!(seconds > 0)) return;
    const timer = setTimeout(() => result.reload({ fresh: true }), Math.ceil(seconds * 1000));
    return () => clearTimeout(timer);
  }, [result.data]);
  return result;
}

function OtherActions({ setup }) {
  const actions = useHome('/api/home?view=actions');
  const att = useApi(setup ? null : ATTENTION);
  if (!actions.data) return html`<p role="status">${actions.error
    ? html`Actions unavailable. <button type="button" class="btn" onClick=${actions.reload}>Retry</button>`
    : 'Reading actions…'}</p>`;
  const { rows, away } = choices(actions.data, setup ? null : att.data);
  return html`<div>
    ${!setup && !att.data && !att.error ? html`<p role="status">Checking for updates…</p>`
      : html`<${AlsoNeedsYou} rows=${rows} more=${actions.data.next_actions.more} away=${away} />`}
    ${att.error ? html`<p class="muted">Task updates unavailable.</p>` : null}
    <a class="more-active" href="#/progress">View progress and sources <${Icon} name="arrow" size=${16} /></a></div>`;
}

const VIEWS = [
  ['tickets', 'Active tickets', 'tickets', MyTickets],
  ['worklog', 'Worklog', 'today', WorklogLine],
  ['actions', 'Other actions', 'setup', OtherActions],
];

function QuickViews({ setup }) {
  const [open, setOpen] = useState('');
  const close = () => {
    setOpen('');
    document.getElementById('quick-' + open)?.focus();
  };
  return html`<div class="quick-controls" onKeyDown=${e => {
    if (e.key === 'Escape' && open) { e.stopPropagation(); close(); }
  }}>
    ${VIEWS.map(([id, name, icon, View]) => [
      html`<button type="button" key=${id} id=${'quick-' + id} aria-expanded=${String(id === open)}
        title=${id === 'tickets' ? 'Opening checks Jira using one search from the daily budget' : undefined}
        aria-controls=${'preview-' + id} onClick=${() => setOpen(id === open ? '' : id)}>
        <${Icon} name=${icon} size=${19} />${name}<${Icon} name=${open === id ? 'up' : 'down'} size=${15} /></button>`,
      html`<div class="quick-content" key=${'preview-' + id} id=${'preview-' + id} hidden=${id !== open}
        role="region" aria-labelledby=${'quick-' + id}>
        ${id === open ? html`<${View} setup=${setup} />` : null}
      </div>`,
    ])}
  </div>`;
}

// Fetch the latest saved message or preview only on an explicit copy request.
export const copyToday = () => api('/api/today?view=summary').then(d => {
  const text = worklogOf(d).text;
  if (!text) { toast('There is no Jira message for today yet.', 'info'); return; }
  return copyText(text).then(() => toast("Copied tonight's Jira message", 'ok'),
    () => toast("Couldn't copy. Open the Worklog and select the text there.", 'bad'));
}, () => toast('Could not read today’s worklog.', 'bad'));

export function TodayPage() {
  const home = useHome('/api/home');
  const p = home.data;
  const day = (p && p.day) || isoDay(new Date());
  useEffect(() => { document.title = 'Today · Chitragupta'; }, []);
  useEffect(() => {
    pageKeys.set({
      p: { label: "Previous day's worklog", run: () => go(href('worklog', '', { date: addDays(day, -1) })) },
      c: { label: 'Copy the whole Jira message', run: copyToday },
    });
    return () => pageKeys.set({});
  }, [day]);
  return html`<${Desk} className="today-desk">
    <div class="today-head"><h1 id="page-title" tabindex="-1">Today</h1><p class="today-date">${fmtDay(day)}</p></div>
    ${p && home.error ? html`<p class="home-warning" role="status">Couldn’t refresh Today. Showing the last update.
      <button type="button" class="btn" onClick=${home.reload}>Retry</button></p>` : null}
    ${p ? html`<${Focus} p=${p} />` : html`<${QuietPanel} heading=${home.error ? 'Next step unavailable' : 'Finding your next step…'}>
      ${home.error ? html`<button type="button" class="btn" onClick=${() => home.reload()}>Retry</button>` : null}</${QuietPanel}>`}
    <${QuickViews} setup=${p && p.status.state === 'setup'} />
  </${Desk}>`;
}
