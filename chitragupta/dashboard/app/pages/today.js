// Today answers one question: what needs my attention first? One Continue card (the first of the ranked next actions
// from /api/progress: setup, then source recovery, then your PRs and tickets), "Needs attention" (the other next actions
// and the delivery alerts of tickets that aren't someone else's), a worklog comparison linking to #/worklog, and the
// sources, the day's numbers, and the milestone under "Sources and activity". Active tickets stay visible. A quiet day says
// "All caught up" only when every source is current; while the first collection runs it says "Collecting activity";
// a new profile gets "Set up tracking". It reads /api/today?view=summary (no lanes, commits or timeline), and once the
// next steps are shown, one page of the Companion's attention items (task attempts that need a decision). The day's
// entries, Day Line and history live on Worklog.
import { useEffect, useRef, useState } from '/vendor/hooks.module.js';
import { html } from '../lib/html.js';
import { useApi, fmtMin, fmtDay, fmtTs, addDays, copyText, toast, plural, go, isoDay, href, notYours } from '../lib/core.js';
import { Icon, Status, CopyButton } from '../lib/ui.js';
import { Desk, pageKeys } from '../lib/shell.js';
import { CodeText } from '../lib/release.js';
import { SourceLine, MetricRow, ActiveTickets, KIND_WORD, actionTarget } from '../lib/focus.js';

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

// The one decision: an illustrated panel with the kind, ticket key and title, the step as the heading, why in one
// sentence (with a stale qualifier beside it when the recorded state may be out of date) and one filled button.
function Panel({ c, title, onLeave }) {
  const t = c.target;
  const step = c.ticket && c.text && c.text.startsWith(c.ticket + ': ') ? cap(c.text.slice(c.ticket.length + 2)) : c.text;
  // Long release and delivery messages may contain commands. Keep those in the body.
  const detailed = title && step && (step.length > 84 || step.includes('`'));
  return html`<section class=${'cont ' + (c.kind || '')} aria-labelledby="cont-h" onFocusOut=${onLeave}>
    <img class="horizon" src="/app/horizon.svg" alt="" />
    <p class="cont-k"><span class="cont-kind">${c.label}</span>${c.ticket ? html` · <span class="tkey">${c.ticket}</span>${title && !detailed ? ' · ' + title : ''}` : null}</p>
    <h2 id="cont-h" class="cont-h"><${CodeText} text=${detailed ? title : step} /></h2>
    ${detailed ? html`<p class="cont-detail"><${CodeText} text=${step} /></p>` : null}
    ${c.why || c.stale ? html`<p class="cont-why">${cap(c.why)}${c.stale ? html` <${Status} kind="warn" quiet>Recorded state may be out of date</${Status}>` : null}</p>` : null}
    ${t ? html`<p class="cont-go"><${GoLink} t=${t} cls="btn primary" label=${html`${c.verb || t.verb}<${Icon} name="arrow" />`} /></p>` : null}</section>`;
}

// A state with nothing to decide: all caught up, collecting, a day off, or nothing ranked while a source is incomplete.
function QuietPanel({ icon, heading, text, children }) {
  return html`<section class="cont quiet" aria-labelledby="cont-h"><img class="horizon" src="/app/horizon.svg" alt="" /><h2 id="cont-h" class="cont-h">${icon ? html`<${Icon} name=${icon} size=${20} />` : null}${heading}</h2>
    ${text ? html`<p class="cont-why">${text}</p>` : null}${children}</section>`;
}

function AlsoNeedsYou({ rows, more, away }) {
  if (!rows.length && !away.length) return null;
  const shown = rows.slice(0, ALERTS_SHOWN);
  const rest = rows.length - shown.length + (more || 0);
  return html`<section class="sec today-also" aria-labelledby="sec-also"><h2 id="sec-also">Needs attention</h2>
    ${shown.length ? html`<ul class="also-list">${shown.map((r, i) => html`<li key=${i}>
      <span class="also-k"><${Icon} name="warn" size=${17} />${r.ticket ? html`<span class="tkey">${r.ticket}</span>` : html`<span class="muted">${r.label}</span>`}</span>
      <span class="also-t"><${CodeText} text=${r.text} /></span>
      <${GoLink} t=${r.target} cls="also-go" label=${html`${r.target && r.target.external ? 'Open' : 'Review'}<span class="sr"> ${r.ticket || r.label}</span> <${Icon} name="right" size=${16} />`} /></li>`)}</ul>` : null}
    ${rest > 0 ? html`<p class="small also-more"><a href="#/tickets?alerts=1">View all<span class="muted"> · ${rest} more</span></a></p>` : null}
    <${LeftOut} away=${away} /></section>`;
}

// Both bars use one scale, including days when manual entries exceed tracked time.
// Missing data never draws an empty meter that could be mistaken for a zero.
function WorklogLine({ res }) {
  const d = res.data;
  const { useSaved, saved, entries, text, total } = worklogOf(d);
  const scale = Math.max(1, (d && d.total_minutes) || 0, total);
  const bar = (minutes) => html`<div class="duration-bar" aria-hidden="true"><span style=${{ width: (100 * minutes / scale) + '%' }}></span></div>`;
  const state = useSaved ? (SAVED_WORD[saved.status] || saved.status) + (saved.sent_at ? ' at ' + fmtTs(saved.sent_at) : '')
    : entries.length ? plural(entries.length, 'draft entry', 'draft entries') : 'No draft entries yet';
  return html`<section class="today-wl" aria-labelledby="sec-wl">
    <div class="daily-heading"><h2 id="sec-wl">Worklog</h2><a class="wl-open" href="#/worklog">Open worklog <${Icon} name="arrow" size=${16} /></a></div>
    <div aria-live="polite">${d ? html`
      <div class="duration-label"><strong>${fmtMin(d.total_minutes)}</strong> tracked</div>
      ${bar(d.total_minutes)}
      <div class="duration-label"><strong>${fmtMin(total)}</strong> ${useSaved ? 'in saved entries' : 'in the Jira draft'}</div>
      ${bar(total)}
      <p class="muted small">${state}</p>`
      : html`<p class="muted">${res.error ? 'Worklog not available: ' + res.error.message : 'Reading today’s worklog…'}</p>`}</div>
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

function MyTickets({ tickets, loading }) {
  const current = (tickets && tickets.current) || [];
  return html`<section class="daily-tickets" aria-labelledby="daily-active">
    <div class="daily-heading"><h2 id="daily-active">Active tickets</h2>
      <span class="today-browse"><a href="#/tickets">Browse tickets <${Icon} name="arrow" size=${16} /></a></span></div>
    ${current.length ? html`<ul>${current.slice(0, 5).map(t => html`<li key=${t.key}>
      <a href=${'#/tickets/' + encodeURIComponent(t.key)}>
        <span class="daily-key"><${Icon} name="tickets" size=${17} />${t.key}</span>
        <span class="daily-title">${t.title || t.key}</span>
        <span class="daily-stage">${t.status || (t.blocked ? 'Blocked' : t.last ? fmtDay(t.last, true) : '')}</span>
        <${Icon} name="right" size=${17} /></a></li>`)}</ul>`
      : html`<p class="small muted">${tickets ? 'No active tickets confirmed yet.' : loading ? "Reading tickets…" : "Active tickets unavailable."}</p>`}
    ${current.length > 5 ? html`<a class="small more-active" href="#/tickets?mine=1">All ${current.length} active tickets</a>` : null}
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

function Focus({ p, tickets, att, res }) {
  const na = p.next_actions || {}, st = p.status || {};
  const acts = na.actions || [];
  const firstUse = st.state === 'setup';
  let primary = null, rest = acts;
  if (firstUse) {
    const setup = acts.find((a) => a.kind === 'setup');
    primary = { kind: 'setup', label: KIND_WORD.setup, text: 'Set up tracking', why: st.text, verb: 'Set up tracking',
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
    primary = { kind: 'task', label: 'Task', ticket: r.ticket, text: r.target.verb, why: r.text, target: r.target, verb: r.target.verb };
  }
  rows = rows.concat(tasks);
  // Keep the focused action stable while live updates arrive: a new first action waits until focus leaves the panel.
  const held = useRef(null);
  const [, setTick] = useState(0);
  const panelFocused = typeof document !== 'undefined' && document.activeElement && document.activeElement.closest
    && document.activeElement.closest('.cont');
  if (held.current && primary && held.current.key !== keyOf(primary) && panelFocused) primary = held.current.primary;
  else held.current = primary ? { key: keyOf(primary), primary } : null;
  // listed once: the primary item and duplicates (same ticket, same step) are dropped from the rows
  const seen = new Set([primary ? (primary.ticket || '') + '|' + bare(primary.ticket, primary.text || '') : '']);
  rows = rows.filter((r) => { const k = (r.ticket || '') + '|' + r.text; if (seen.has(k)) return false; seen.add(k); return true; });
  const titles = {};
  (tickets || []).forEach((t) => { titles[t.key] = t.title; });
  let lead;
  if (primary) lead = html`<${Panel} c=${primary} title=${primary.ticket ? titles[primary.ticket] : ''} onLeave=${() => setTimeout(() => setTick((n) => n + 1), 0)} />`;
  else if (na.day_off) lead = html`<${QuietPanel} heading="A day off" text=${na.kind === 'weekend' ? 'Weekend · No suggested tasks today.' : na.note} />`;
  else if (st.state === 'collecting') lead = html`<${QuietPanel} icon="wait" heading="Collecting activity" text=${st.text} />`;
  else if (st.state === 'ok') lead = html`<${QuietPanel} icon="ok" heading="All caught up" text=${na.note} />`;
  else {
    lead = html`<${QuietPanel} heading="Nothing ranked yet" text=${na.note || 'Not every source is complete, so this may not be the full picture.'}>
      ${st.href ? html`<p class="cont-go"><a href=${st.href}>See which sources need attention</a></p>` : null}</${QuietPanel}>`;
  }
  // A source problem goes first when it makes the recommendation unreliable (unless the action is already its recovery).
  const sourceFirst = st.state === 'attention' && !(primary && primary.kind === 'recover');
  return html`<div class="today-focus">
    ${sourceFirst ? html`<${SourceLine} s=${st} />` : null}
    ${lead}
    <div class="daily-grid">
      <div><${AlsoNeedsYou} rows=${rows} more=${na.more} away=${away} />
        <${MyTickets} tickets=${p.tickets} /></div>
      <${WorklogLine} res=${res} />
    </div></div>`;
}

// The band's supporting detail, folded: the routine source line, the day's five numbers, the counting note, the first
// milestone (My progress shows the full list).
function SourcesFold({ p }) {
  return html`<details class="more today-sources"><summary>Sources and activity</summary>
    ${p.status && p.status.state !== 'attention' && p.status.state !== 'setup' ? html`<${SourceLine} s=${p.status} />` : null}
    <${MetricRow} m=${p.metrics} sources=${p.sources} />${p.note ? html`<p class="small muted">${p.note}</p>` : null}
    ${(p.celebrations || []).length ? html`<p class="small milestone-line">${p.celebrations[0]}${p.celebrations.length > 1 ? html` <span class="muted">(+${p.celebrations.length - 1} more on <a href="#/progress">My progress</a>)</span>` : null}</p>` : null}
    <${ActiveTickets} t=${p.tickets} limit=${5} quiet=${true} />
    <p class="small pagelink"><a href="#/progress">My progress: the day's numbers, milestones and reflection</a></p></details>`;
}

export function TodayPage() {
  const res = useApi('/api/today?view=summary');  // totals and the worklog only: no lanes, commits or timeline
  const tks = useApi('/api/tickets');
  const prog = useApi('/api/progress');
  // read only after the next steps arrive, so it never delays the first view; a failure or 403 just leaves it out
  const att = useApi(prog.data && (prog.data.status || {}).state !== 'setup' ? '/api/companion?operation=attention&status=active' : null);
  const d = res.data, p = prog.data;
  const day = (d && d.day) || (p && p.date) || isoDay(new Date());
  useEffect(() => { document.title = 'Today · Chitragupta'; }, []);
  useEffect(() => {
    const text = worklogOf(d).text;
    const keys = { p: { label: "Previous day's worklog", run: () => go(href('worklog', '', { date: addDays(day, -1) })) } };
    if (text) keys.c = { label: 'Copy the whole Jira message', run: () => copyText(text).then(() => toast('Copied the whole Jira message', 'ok'), () => toast("Couldn't copy. Open the worklog and select the text.", 'bad')) };
    pageKeys.set(keys);
    return () => pageKeys.set({});
  }, [d, day]);
  return html`<${Desk} className="today-desk">
    <div class="today-head"><div><h1 id="page-title" tabindex="-1">Today</h1><p class="today-date">${fmtDay(day)}</p></div><${RecentDays} day=${day} /></div>
    ${p ? html`<${Focus} p=${p} tickets=${tks.data && tks.data.tickets} att=${att.data} res=${res} />`
      : html`<div class="today-focus"><section class="cont quiet loading" aria-labelledby="cont-h"><img class="horizon" src="/app/horizon.svg" alt="" /><h2 id="cont-h" class="cont-h">${prog.error ? 'Next steps are not available' : 'Reading today’s next steps…'}</h2>
        ${prog.error ? html`<p class="cont-why">${prog.error.message}</p>` : null}</section></div>`}
    ${!p ? html`<div class="daily-grid"><${MyTickets} loading=${!prog.error} /><${WorklogLine} res=${res} /></div>` : null}
    ${p ? html`<${SourcesFold} p=${p} />` : null}
  </${Desk}>`;
}
