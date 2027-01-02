// Today shows one priority. Additional views mount only while selected, so their requests
// and live subscriptions stay off the initial path. The detailed activity lives on My progress.
import { useEffect, useRef, useState } from '/vendor/hooks.module.js';
import { html } from '../lib/html.js';
import { api, useApi, runAction, fmtMin, fmtDay, fmtTs, addDays, copyText, toast, plural, go, isoDay, href, notYours } from '../lib/core.js';
import { Icon, Status, CopyButton, Scene } from '../lib/ui.js';
import { Desk, loadStyle, pageKeys } from '../lib/shell.js';
import { AssignmentRefresh } from '../lib/assignment-refresh.js';
import { CodeText, KIND_WORD, actionTarget } from '../lib/action.js';

export const SAVED_WORD = { sent: 'Sent to Slack', nudged: 'Reminder sent', failed: 'Send failed', composed: 'Composed, not sent yet', none: 'Nothing to send' };

// One reading of a day's worklog (/api/today or /api/day/<D>) for every place that shows or copies it: the Worklog's
// Day view, its c shortcut, Today's Worklog line and c, and the palette's "Copy tonight's Jira message". The saved
// message wins unless it was padded to a target. Otherwise use the preview. `text` is what Copy Jira entries copies (empty when there is no
// entry to copy); `saved` is the actual saved delivery state even when its message had no entries (a reminder).
export function worklogOf(d) {
  const saved = (d && d.worklog_saved) || null, pv = (d && d.worklog_preview) || {};
  const useSaved = !!(saved && !saved.estimated && saved.entries && saved.entries.length);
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
function Panel({ c, title, scene, onLeave }) {
  const t = c.target;
  const text = c.text || '';
  const step = c.ticket && text.startsWith(c.ticket + ': ') ? cap(text.slice(c.ticket.length + 2)) : text;
  const long = step.length > 74 || step.includes('`') || step.includes('/cg:');
  const summary = { recover: 'Check the last sync', check: 'Check the latest review', pr: 'Review your pull request',
    release: 'Review release status', delivery: 'Check delivery status' };
  const shortTitle = title && title.length <= 60 ? title : '';
  const heading = shortTitle || (long || !step ? summary[c.kind] || c.label : step);
  const detail = long ? step : '';
  const [expanded, setExpanded] = useState(false);
  return html`<section class=${'cont ' + c.kind} aria-labelledby="cont-h" onFocusOut=${onLeave}>
    <${Scene} name=${scene} />
    <p class="cont-k"><span class="cont-kind">${c.label}</span>${c.ticket ? html`  /  <span class="tkey">${c.ticket}</span>` : null}</p>
    <h2 id="cont-h" class="cont-h">${heading}</h2>
    ${!long && step && step !== heading ? html`<p class="cont-why">${step}</p>` : null}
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
function QuietPanel({ scene = 'home', icon, heading, text, children }) {
  return html`<section class="cont quiet" aria-labelledby="cont-h"><${Scene} name=${scene} /><h2 id="cont-h" class="cont-h">${icon ? html`<${Icon} name=${icon} size=${20} />` : null}${heading}</h2>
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
      <div class="duration-label"><a href="#/worklog?time=1"><strong>${fmtMin(d.total_minutes)}</strong> tracked</a></div>
      ${bar(d.total_minutes)}
      <div class="duration-label"><strong>${fmtMin(total)}</strong> ${useSaved ? 'in saved entries' : 'in the Jira draft'}</div>
      ${bar(total)}
      <p class="muted small">${state}</p>
      ${d.unassigned_minutes > 0 ? html`<a class="small" href="#/worklog">Review ${fmtMin(d.unassigned_minutes)} of unassigned work</a>` : null}`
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

// Only the background sync checks Jira. A page read never queues a job.
export function nextCheck(t) {
  const at = t.next_due_at ? fmtTs(t.next_due_at) : '';
  switch (t.reason) {
    case 'fresh': return 'Next check after ' + at + '.';
    case 'failed': return 'Next try after ' + at + '.';
    case 'running': return 'A check is running now.';
    case 'budget': {
      const b = t.budget;
      if (b && b.limit <= b.reserved) {
        return 'The daily MCP job budget (' + b.limit + ') cannot cover a ticket check after the worklog reserve (' + b.reserved + ').';
      }
      const why = !b ? 'The remaining reads are kept for your worklog.'
        : b.remaining === 0 ? 'The daily limit of ' + b.limit + ' MCP jobs has been reached.'
        : b.remaining + ' of ' + b.limit + ' daily MCP jobs left, all reserved for your worklog.';
      return why + ' Next check after ' + at + '.';
    }
    case 'offline': return 'The Jira connection failed. Next try after ' + at + '.';
    case 'paused': return 'Recording is paused. Checks go on when you resume it.';
    default: return 'The next check is due and runs with the next background sync, normally within five minutes.';
  }
}

function checkedText(t) {
  if (t.state === 'setup') return t.message;
  if (t.state === 'stale') return 'The last check failed. This is the list from ' + fmtTs(t.checked_at) + '. ' + nextCheck(t);
  if (!t.checked_at) return (t.reason === 'failed' ? 'The first check failed. ' : 'Jira has not been checked yet. ') + nextCheck(t);
  if (t.reason === 'budget') return 'Showing your Jira assignments from ' + fmtTs(t.checked_at) + '. ' + nextCheck(t);
  return 'Assigned to you · Checked ' + fmtTs(t.checked_at) + '. ' + nextCheck(t);
}

const REFUSED = {
  owner: 'Jira no longer assigns it to you.',
  status: 'It is finished in Jira, or its status is not clear.',
  gone: 'It is no longer on your list.',
  scope: 'Your Jira settings changed.',
  expired: 'It could not be checked within a day.',
  failed: 'Jira could not be read.',
};

function TicketRow({ t, busy, add }) {
  const planned = t.add === 'added';
  const queued = t.add === 'queued' || busy;
  const row = html`<span class="daily-key"><${Icon} name="tickets" size=${17} />${t.key}</span>
    <span class="daily-title">${t.title || t.key}
      ${t.older ? html` <span class="small muted">Not in the last check. Seen ${fmtTs(t.seen_at)}</span>` : null}
      ${planned ? html` <span class="small muted">In your planner. Open Plan & verify</span>` : null}
      ${queued ? html` <span class="small muted">Added with the next background sync</span>` : null}
      ${t.add === 'refused' ? html` <span class="small muted">Not added. ${REFUSED[t.add_reason] || 'Jira’s answer did not match this ticket.'}</span>` : null}</span>
    <span class="daily-stage">${t.status}</span>`;
  if (t.linked) {
    return html`<a href=${'#/tickets/' + encodeURIComponent(t.key) + (planned ? '?tab=plan' : '')}>${row}<${Icon} name="right" size=${17} /></a>`;
  }
  // One button in every state, so the keyboard focus stays where it was pressed.
  return html`<div class="daily-row">${row}${t.add || busy ? html`<button type="button" class="btn" style=${{ justifySelf: 'start' }} aria-disabled=${String(!!queued)}
    onClick=${() => { if (!queued) add(t); }}>${queued ? 'Being added' : 'Add to planner'}<span class="sr"> ${t.key}</span></button>` : null}</div>`;
}

// The saved list, as it is on this machine. Opening, reloading, a lapsed time and a changed cursor only read it again.
function MyTickets() {
  const { data, error, reload, loading } = useApi(TICKETS_PATH);
  const [all, setAll] = useState(false);
  const [busy, setBusy] = useState('');
  const [note, setNote] = useState('');
  const last = useRef(null);
  if (data) last.current = data;
  const tickets = last.current;

  useEffect(() => {  // the words change when the next check becomes due
    if (!data?.refresh_in) return;
    const delay = data.sync === 'running' ? Math.min(10, data.refresh_in) : data.refresh_in;
    const timer = setTimeout(reload, Math.min(delay * 1000, 2 ** 31 - 1));
    return () => clearTimeout(timer);
  }, [data]);

  async function add(t) {
    if (busy) return;
    setBusy(t.key);
    setNote('');
    try {
      const r = await runAction('planner-add', { key: t.key, generation: tickets.generation });
      setNote(r.state === 'added' ? t.key + ' is in your planner.'
        : t.key + ' will be added with the next background sync, after one more check of the ticket in Jira.');
    } catch (e) { setNote(e.message); }
    reload({ fresh: true });
    setBusy('');
  }

  const current = tickets?.current || [];
  const held = tickets?.adding && nextCheck(tickets.adding.reason ? { reason: tickets.adding.reason, next_due_at: tickets.adding.next_at } : {});
  return html`<section class="daily-tickets" aria-labelledby="daily-active">
    <div class="daily-heading"><h2 id="daily-active">Active tickets</h2>
      <span class="today-browse"><a href="#/tickets">Browse tickets <${Icon} name="arrow" size=${16} /></a></span></div>
    ${error ? html`<p class="small" role="status">${tickets ? 'Couldn’t read the list again. This is what was shown last.' : 'Active tickets unavailable.'}
      <button type="button" class="btn" onClick=${reload}>Retry</button></p>` : null}
    ${tickets ? html`<p class="small muted" role="status" data-state=${tickets.state}>${['stale', 'budget'].includes(tickets.state) ? html`<${Icon} name="warn" size=${15} /> ` : null}${checkedText(tickets)}
      ${tickets.reason === 'budget' ? html` <a href="#/settings?group=models">Review daily MCP job budget</a>` : null}</p>`
      : loading ? html`<p class="small muted" role="status">Reading tickets…</p>` : null}
    <${AssignmentRefresh} tickets=${tickets} reload=${reload} />
    ${note || tickets?.adding ? html`<p class="small" role="status">${note} ${tickets.adding?.reason ? 'Adding to the planner waits. ' + held : ''}</p>` : null}
    ${current.length ? html`<ul>${current.slice(0, all ? current.length : 5).map((t) =>
      html`<li key=${t.key}><${TicketRow} t=${t} busy=${busy === t.key} add=${add} /></li>`)}</ul>`
      : tickets?.checked_at && !tickets.partial && !tickets.hidden ? html`<p class="small muted">${tickets.state === 'fresh'
        ? 'No active Jira tickets assigned to you.' : 'That check found no active Jira tickets assigned to you.'}</p>` : null}
    ${tickets?.partial ? html`<p class="small muted">Partial results. Jira did not return or confirm every ticket, so some may be missing.</p>` : null}
    ${tickets?.hidden ? html`<p class="small muted">${plural(tickets.hidden, 'ticket is', 'tickets are')} hidden because newer Jira data disagrees with this list.</p>` : null}
    ${current.length > 5 ? html`<button class="btn" type="button" aria-expanded=${String(all)} onClick=${() => setAll(!all)}>
      ${all ? 'Show fewer' : 'Show all ' + current.length}</button>` : null}
  </section>`;
}

// A task is the same item while its step changes, so the panel says the new step in place and keeps the keyboard focus.
function keyOf(c) { return c ? [c.kind, c.ticket || '', c.kind === 'task' ? '' : c.text].join('|') : ''; }
/** What a read of the tasks shows. A refused one (another account, another scope) takes its tasks with it; any other failure keeps them. */
const seen = (r) => (r.error && r.error.status === 403 ? null : r.data);
const asTask = (r) => ({ kind: 'task', label: 'Task', ticket: r.ticket, text: r.target.verb, why: r.text, target: r.target, verb: 'Open task' });

// Companion attention items about a task attempt (blocked, stale, a handoff or job outcome unknown): the same bounded,
// profile-scoped read the Updates list uses, one page. A task has one row, whatever is recorded about it: its next step
// (nextaction.py), opening the ticket's Plan & verify tab at the exact attempt and place. Branch and release items are left out:
// they are already the delivery alerts and next actions.
export function taskRows(att) {
  const rows = new Map();
  ((att && att.items) || []).forEach((i) => {
    const t = i.task, n = i.next, link = i.links && (i.links.next || i.links.task);
    if (!t || !link || !i.ticket) return;
    const k = i.ticket + '|' + t.workflow, had = rows.get(k), why = i.text || '';
    if (had) { if (why && !had.why.includes(why)) had.why += ' ' + why; return; }
    const verb = n ? n.opens || n.label : i.label;
    rows.set(k, { ticket: i.ticket, label: 'Task', text: (n ? n.label : i.label) + ' · ' + t.repository + (why ? ': ' + why : ''), why,
      target: { href: link, verb, external: false }, task: true });
  });
  return [...rows.values()];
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
    primary = asTask(tasks.shift());
  }
  rows = rows.concat(tasks);
  // listed once: the primary item and duplicates (same ticket, same step) are dropped from the rows
  const seen = new Set([primary ? (primary.ticket || '') + '|' + bare(primary.ticket, primary.text || '') : '']);
  rows = rows.filter((r) => { const k = (r.ticket || '') + '|' + r.text; if (seen.has(k)) return false; seen.add(k); return true; });
  return { primary, rows, away: away.concat(p.away || []) };
}

const ATTENTION = '/api/companion?operation=attention&status=active';

export function Focus({ p }) {
  const na = p.next_actions, st = p.status;
  const needTask = !na.day_off && st.state !== 'setup' && !na.actions.length;
  const att = useApi(needTask ? ATTENTION : null);
  const found = needTask ? seen(att) : null;
  let { primary, rows } = choices(p, found);
  // Keep a focused action stable unless it would preserve an obsolete delivery warning, or a task that is no longer yours to see.
  if (primary) primary.title = p.title;
  const held = useRef(null);
  const [, setTick] = useState(0);
  const panelFocused = typeof document !== 'undefined' && document.activeElement && document.activeElement.closest
    && document.activeElement.closest('.cont');
  const was = held.current && held.current.primary, task = was && was.kind === 'task' ? rows.find((r) => r.task && r.ticket === was.ticket) : null;
  if (was && primary && held.current.key !== keyOf(primary) && panelFocused
      && (was.kind === 'task' ? task : was.kind !== 'delivery')) primary = task ? Object.assign(asTask(task), { title: p.title }) : was;
  else held.current = primary ? { key: keyOf(primary), primary } : null;
  if (needTask && !found && !att.error) return html`<${QuietPanel} heading="Checking for updates…" />`;
  const scene = p.overview?.phase || 'home';
  const recorded = p.overview?.worked || [];
  const unassigned = (p.overview?.minutes || 0) - recorded.reduce((n, r) => n + r.minutes, 0);
  let lead;
  if (scene === 'evening' && st.state === 'ok' && !att.error && (!panelFocused || document.activeElement.closest('.cont.evening'))
      && (!primary || (primary.kind === 'pr' && !primary.stale))) {
    lead = html`<section class="cont evening" aria-labelledby="cont-h" onFocusOut=${() => setTimeout(() => setTick(n => n + 1), 0)}><${Scene} name=${scene} />
      <p class="cont-k"><span class="cont-kind">Day review${p.day && " · " + fmtDay(p.day, true).slice(4)}</span></p>
      <h2 id="cont-h" class="cont-h"><a href="#/worklog?time=1">${fmtMin(p.overview.minutes)} recorded</a></h2>
      <p class="cont-why">${recorded.length ? plural(recorded.length, 'ticket') + ' shown' + (unassigned > 0 ? ' · ' + fmtMin(unassigned) + ' outside these tickets.' : '.') : 'Check the day’s entries before you finish.'}</p>
      <div class="cont-go"><a class="btn primary" href="#/worklog">Review worklog <${Icon} name="arrow" /></a>
        ${primary ? html`<${GoLink} t=${primary.target} cls="btn quiet" label=${primary.target.verb} />`
          : html`<a class="btn quiet" href="#/progress">My progress</a>`}</div></section>`;
  } else if (primary) lead = html`<${Panel} scene=${scene} key=${keyOf(primary)} c=${primary} title=${primary.title} onLeave=${() => setTimeout(() => setTick((n) => n + 1), 0)} />`;
  else if (na.day_off) lead = html`<${QuietPanel} scene=${scene} heading="A day off" text=${na.kind === 'weekend' ? null : na.note} />`;
  else if (st.state === 'collecting') lead = html`<${QuietPanel} scene=${scene} icon="wait" heading="Collecting activity" text="Your first update will appear here." />`;
  else if (needTask && att.error) lead = html`<${QuietPanel} scene=${scene} heading="Task updates unavailable"><a href="#/companion">Open Companion</a></${QuietPanel}>`;
  else if (st.state === 'ok') lead = html`<${QuietPanel} scene=${scene} icon="ok" heading="All caught up" />`;
  else {
    lead = html`<${QuietPanel} scene=${scene} heading="Nothing ranked yet" text=${na.note || 'Not every source is complete, so this may not be the full picture.'}>
      ${st.href ? html`<p class="cont-go"><a href=${st.href}>See which sources need attention</a></p>` : null}</${QuietPanel}>`;
  }
  // A source problem goes first when it makes the recommendation unreliable (unless the action is already its recovery).
  const sourceFirst = st.state === 'attention' && primary && primary.kind !== 'recover';
  return html`<div class="today-focus">
    ${sourceFirst ? html`<p class="home-warning" role="status"><${Icon} name="warn" size=${16} /> Some sources need attention. <a href="#/health">Check health</a></p>` : null}
    ${lead}</div>`;
}

// Refresh at the next expiry, even when no new event arrives.
function useHome(path) {
  const result = useApi(path, { feedback: path === '/api/home' });
  useEffect(() => {
    const seconds = Math.min(result.data?.overview?.refresh_in ?? Infinity, result.data?.delivery_expires_in ?? Infinity, result.data?.debugging?.expires_in ?? Infinity);
    if (!Number.isFinite(seconds) || seconds <= 0) return;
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
  const { rows, away } = choices(actions.data, setup ? null : seen(att));
  return html`<div>
    ${!setup && !att.data && !att.error ? html`<p role="status">Checking for updates…</p>`
      : html`<${AlsoNeedsYou} rows=${rows} more=${actions.data.next_actions.more} away=${away} />`}
    ${att.error ? html`<p class="muted">Task updates unavailable.</p>` : null}
    <a class="more-active" href="#/progress">View progress and sources <${Icon} name="arrow" size=${16} /></a></div>`;
}

// The hook found these tickets. Opening Today never starts a search or sends a diagnostic.
function SimilarBugs({ hint }) {
  // The evidence stays readable if its optional stylesheet fails to load.
  useEffect(() => { loadStyle('debugging').catch(() => {}); }, []);
  const [index, setIndex] = useState(0);
  const [open, setOpen] = useState(true);
  const n = hint.matches.length, i = Math.min(index, n - 1), row = hint.matches[i];
  const verification = row.qa ? 'Ticket passed QA' : row.rerun ? 'Test passed on rerun' : 'Verification unknown';
  return html`<section class="debug-history" aria-labelledby="debug-title">
    <div class="debug-head">
      <h2 id="debug-title"><${Icon} name="history" size=${19} />Similar bugs</h2>
      <span class="small muted">Matched at <time datetime=${hint.at}>${fmtTs(hint.at)}</time></span>
      <button type="button" class="btn quiet" aria-expanded=${String(open)} aria-controls="debug-detail"
        onClick=${() => setOpen(!open)}>${open ? 'Hide' : 'Show'}<span class="sr"> similar bugs</span>
        <${Icon} name=${open ? 'up' : 'down'} size=${16} /></button>
    </div>
    <div id="debug-detail" hidden=${!open}>
      <div class="debug-nav">
        <a class="tkey" href=${row.dir ? href('team', '', { target: row.target, dir: row.dir }) : '#/tickets/' + encodeURIComponent(row.key)}>
          ${row.dir ? 'Team note · ' : ''}${row.key} <${Icon} name="arrow" size=${16} /></a>
        ${row.date ? html`<time class="small muted" datetime=${row.date}>${row.date}</time>` : null}
        ${n > 1 ? html`<div class="debug-pages small">
          <button type="button" class="btn quiet" aria-label="Previous similar bug" disabled=${!i}
            onClick=${() => setIndex(i - 1)}><${Icon} name="left" size=${16} /></button>
          ${i + 1} of ${n}
          <button type="button" class="btn quiet" aria-label="Next similar bug" disabled=${i === n - 1}
            onClick=${() => setIndex(i + 1)}><${Icon} name="right" size=${16} /></button>
        </div>` : null}
      </div>
      <div aria-live="polite" aria-atomic="true">
        <p class="debug-symptom"><span class="sr">${row.key} </span>${row.symptom}</p>
        <p class="small muted">${row.reason}</p>
        <dl>
          <dt>Root cause</dt><dd>${row.cause || 'No root cause recorded.'}
            ${row.cause ? html` <span class="small muted">(${row.confidence})</span>` : null}</dd>
          <dt>${row.dir ? 'Shared fix' : 'Applied fix'}</dt><dd>${row.fix || 'No applied fix recorded.'}
            ${row.fix ? html` <${Status} kind=${row.qa || row.rerun ? 'ok' : 'off'} quiet>${verification}</${Status}>` : null}</dd>
        </dl>
      </div>
    </div>
  </section>`;
}

function DayContext({ overview }) {
  if (!overview) return null;
  const evening = overview.phase === 'evening';
  const rows = evening ? overview.worked : overview.next;
  const labels = { setup: 'Connect a source', recover: 'Restore a source', check: 'Verify review status',
    pr: 'Review pull request', release: 'Review release', delivery: 'Check delivery' };
  return html`<div class="day-context">
    ${rows?.length ? html`<section aria-labelledby="next-title">
      <div class="daily-heading"><h2 id="next-title">${evening ? 'Worked on today' : 'Up next'}</h2>
        <a href=${evening ? '#/history' : '#/tickets'}>${evening ? 'View history' : 'All tickets'} <${Icon} name="arrow" size=${16} /></a></div>
      ${rows.map((a, i) => {
        const key = a.key || a.ticket;
        const label = labels[a.kind] || 'Review next step';
        const target = evening ? { href: '#/tickets/' + encodeURIComponent(key) } : actionTarget(a) || { href: '#/progress' };
        return html`<${GoLink} key=${i} t=${target} cls="context-row" label=${html`
          <${Icon} name=${evening ? 'today' : a.kind === 'release' ? 'release' : 'branch'} size=${20} />
          <span>${a.title || (evening ? key : label)}
            <small>${key && a.title ? key + (evening ? '' : ' · ') : ''}${evening || !a.title ? '' : label}</small></span>
          ${a.stale ? 'May be out of date' : evening ? fmtMin(a.minutes) : a.verb}
          <${Icon} name="right" size=${16} />`} />`;
      })}
    </section>` : null}
    ${evening && overview.minutes > 0 ? html`<a class="h-link" href=${rows?.[0]?.key ? '#/companion?view=handoff&ticket=' + encodeURIComponent(rows[0].key) : '#/companion'}>Prepare tomorrow’s handoff <${Icon} name="right" size=${16} /></a>` : null}
    ${overview.yesterday > 0 ? html`<p class="yesterday"><${Icon} name="history" size=${16} /> Yesterday · ${fmtMin(overview.yesterday)} tracked <a href="#/history">View history <${Icon} name="arrow" size=${16} /></a></p>` : null}
  </div>`;
}

function ReadStatus({ home }) {
  if (home.data && home.error) return html`<div class="read-status refresh-error" role="status">
    <${Icon} name="warn" size=${16} /> Couldn’t refresh Today · Last saved activity
    <button type="button" class="h-link" onClick=${home.reload}>Retry</button></div>`;
  if (!home.wait && !home.stopped) return null;
  return html`<div class="read-status" role="status" data-wait=${home.wait}>
    ${home.stopped ? 'Refresh stopped' : home.wait === 'slow' ? 'Still reading activity…' : 'Reading activity…'}
    ${home.stopped ? html`<button class="btn quiet" onClick=${home.reload}>Retry</button>`
      : home.wait === 'slow' ? html`<button class="btn quiet" onClick=${home.stop}>Stop</button>` : null}
  </div>`;
}

const VIEWS = [
  ['tickets', 'Active tickets', 'tickets', MyTickets],
  ['worklog', 'Worklog', 'today', WorklogLine],
  ['actions', 'More actions', 'setup', OtherActions],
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
        aria-controls=${'preview-' + id} onClick=${() => setOpen(id === open ? '' : id)}>
        <${Icon} name=${icon} size=${24} />${name}<${Icon} name=${open === id ? 'up' : 'down'} size=${15} /></button>`,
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
    <div class="today-head"><h1 id="page-title" tabindex="-1">Today</h1><${ReadStatus} home=${home} /><p class="today-date"><${Icon} name="day" size=${16} /> ${fmtDay(day).replace(' ', ', ')}</p></div>
    ${p ? html`<${Focus} p=${p} />` : html`<${QuietPanel} heading=${home.stopped ? 'Refresh stopped' : home.error ? 'Next step unavailable' : 'Finding your next step…'}>
      ${home.error ? html`<button type="button" class="btn" onClick=${() => home.reload()}>Retry</button>` : null}</${QuietPanel}>`}
    <${QuickViews} setup=${p && p.status.state === 'setup'} />
    ${p?.commit_due && !home.error ? html`<p class="home-warning">
      <${Icon} name="branch" /> <a href="#/releases">My commits missing from Release or UAT</a>
      ${Object.entries(p.commit_due).map(([key, n]) => html` <a key=${key} class="tkey"
        href=${'#/releases?ticket=' + encodeURIComponent(key)}>${key} (${n})</a>`)}
    </p>` : null}
    ${p?.release_due && !home.error ? html`<p class="home-warning">
      <${Icon} name="release" /> <a href="#/releases">Release checks due on ${plural(p.release_due.count, 'ticket')}</a>
      ${p.release_due.tickets.map(k => html` <a key=${k} class="tkey" href=${'#/releases?ticket=' + encodeURIComponent(k)}>${k}</a>`)}
    </p>` : null}
    ${p?.debugging?.matches?.length && !home.error ? html`<${SimilarBugs} key=${p.debugging.at} hint=${p.debugging} />` : null}
    <${DayContext} overview=${p?.overview} />
  </${Desk}>`;
}
