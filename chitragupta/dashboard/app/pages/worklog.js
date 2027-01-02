// Worklog (#/worklog?view=day|week|month&date=YYYY-MM-DD): the end-of-day job on its own page, with one heading,
// period switcher and date picker for all three views. Day (the default) lists the day's draft or saved Jira entries
// (start, ticket and description, duration) with a copy button for each field and Copy Jira entries, the actual
// delivery state, the draft total against the tracked time with what explains a difference, the Jira read time and
// the qualifications that limit the draft, Refresh from Jira / Preview exactly, the send history with Send again,
// and under "Compare activity and entries" (?compare=1 keeps it open) the Day Line, recorded adjustments, the day's
// tickets, branch and PR events, other work and that day's delivery alerts; "Mark this day" below it. Week and Month
// are the Timesheet's parts (pages/timesheet.js): where the time went, and which day needs review. #/day/<date> and
// #/timesheet open here (lib/core.js legacyHash).
import { useEffect, useMemo, useState } from '/vendor/hooks.module.js';
import { html } from '../lib/html.js';
import { useApi, fmtMin, fmtDay, fmtTs, parseTs, mins, pad, addDays, slotFor, copyText, toast, plural, go, isoDay, runAction, href, monthName, setParams } from '../lib/core.js';
import { Icon, Status, CopyButton, Empty, Load, PageHead, TicketLink, Scroll, Dialog, Scene } from '../lib/ui.js';
import { TaskInbox } from '../lib/work-inbox.js';
import { TimeDetails } from '../lib/time-details.js';
import { JiraReview } from '../lib/jira-review.js';
import { Desk, pageKeys } from '../lib/shell.js';
import { SAVED_WORD, Alerts, ownersOf, dayAlerts, worklogOf } from './today.js';
import { TimesheetMonth, TimesheetWeek, MarkDay, monthOf, weekStart, isoWeek, shiftMonth } from './timesheet.js';

const DAY_RE = /^\d{4}-\d{2}-\d{2}$/;
const VIEWS = [['day', 'Day'], ['week', 'Week'], ['month', 'Month']];

function hhmm(ts) { return ts && ts.length >= 16 ? ts.slice(11, 16) : ts || ''; }

function Lanes({ lanes, commits, slots, entries, isToday }) {
  const [selected, setSelected] = useState(null);
  const [now, setNow] = useState(new Date());
  useEffect(() => {
    if (!isToday) return undefined;
    const timer = setInterval(() => setNow(new Date()), 60000);
    return () => clearInterval(timer);
  }, [isToday]);
  const all = lanes.flatMap((l) => l.spans || []);
  if (!all.length && lanes.some((l) => l.minutes > 0)) {  // totals in the day file, but no activity left to place them in the day
    return html`<p class="muted small">The times of day aren't available for this day, only the totals.</p>
      <ul class="other-list">${lanes.map((l) => html`<li key=${l.ticket || 'other'}><span>${l.ticket ? html`<${TicketLink} k=${l.ticket} /> ${l.title || ''}` : 'Other work'}</span><span>${fmtMin(l.minutes)}</span></li>`)}</ul>`;
  }
  if (!all.length) return html`<${Empty} title="No time recorded for this day" icon="today">Work in a repo with Claude Code and it appears here within a few minutes.</${Empty}>`;
  let lo = Math.min(...all.map((s) => mins(hhmm(s[0])))), hi = Math.max(...all.map((s) => mins(hhmm(s[1]))));
  lo = Math.min(8 * 60, Math.floor(lo / 60) * 60); hi = Math.max(18 * 60, Math.ceil(hi / 60) * 60);
  const span = Math.max(60, hi - lo);
  const validTime = (t) => /^(?:[01]\d|2[0-3]):[0-5]\d$/.test(hhmm(t));
  const placed = (entries || []).filter((e) => validTime(e.start));
  const unplaced = (entries || []).length - placed.length;
  const x = (t) => validTime(t) ? Math.max(0, Math.min(100, ((mins(hhmm(t)) - lo) / span) * 100)) : 0;
  const ticks = [];
  for (let m = lo; m <= hi; m += Math.max(60, Math.round(span / 6 / 60) * 60)) ticks.push(html`<span key=${m} style=${{ left: ((m - lo) / span) * 100 + '%' }}>${pad(Math.floor(m / 60))}:00</span>`);
  const nowMinutes = now.getHours() * 60 + now.getMinutes();
  return html`<div class="dayline">
    <div class="dayline-axis" aria-hidden="true">${ticks}</div>
    ${lanes.map((l) => html`<div class="dayline-row" key=${l.ticket || 'other'}><span class="dayline-label">${l.ticket || 'Other'}</span><div class="dayline-track">
      ${(l.spans || []).map((s, i) => html`<button type="button" key=${i} class=${'dayline-span ' + slots[l.ticket || '']}
        style=${{ left: x(s[0]) + '%', width: Math.max(0.4, x(s[1]) - x(s[0])) + '%' }}
        aria-label=${(l.ticket || 'Other work') + ', ' + hhmm(s[0]) + ' to ' + hhmm(s[1])}
        onClick=${() => setSelected({ ticket: l.ticket, title: l.title, from: hhmm(s[0]), to: hhmm(s[1]) })}>
        <span>${l.ticket || 'Other'}</span></button>`)}
    </div></div>`)}
    ${commits.length || (isToday && nowMinutes >= lo && nowMinutes <= hi) ? html`<div class="dayline-row"><span class="dayline-label">Events</span><div class="dayline-track">
      ${commits.map((c, i) => html`<span key=${i} class="dayline-commit" style=${{ left: x(c.time) + '%' }} title=${'Commit ' + c.time + ': ' + (c.subject || '')}></span>`)}
      ${isToday && nowMinutes >= lo && nowMinutes <= hi ? html`<span class="dayline-now" style=${{ left: ((nowMinutes - lo) / span) * 100 + '%' }}><span>now</span></span>` : null}
    </div></div>` : null}
    <div class="dayline-row"><span class="dayline-label">Jira</span><div class="dayline-track jira-track">
      ${placed.map((e, i) => html`<span key=${i} class="jira-span" style=${{ left: x(e.start) + '%', width: Math.max(0.4, Math.min(100 - x(e.start), (e.minutes || 0) / span * 100)) + '%' }}
        title=${e.ticket + ': ' + e.start + ', ' + e.duration}><span>${e.ticket}</span></span>`)}
    </div></div>
    ${unplaced ? html`<p class="muted small">${unplaced} Jira ${unplaced === 1 ? 'entry has' : 'entries have'} no recorded start time; see the worklog below.</p>` : null}
  </div>
  ${selected ? html`<div class="dayline-detail" role="status"><span>${selected.from}–${selected.to}</span>
    <span>${selected.ticket ? html`<${TicketLink} k=${selected.ticket} />` : 'Other work'} ${selected.title || ''}</span>
    <button type="button" class="btn quiet" onClick=${() => setSelected(null)}>Close</button></div>` : null}
  <div class="legend"><span><i class="tick"></i>Commit</span><span>Choose a stretch to see the work. Jira shows the rounded entries below.</span></div>
  <details class="more"><summary>Show the day as a table</summary>
    <${Scroll} label="The day as a table"><table><caption class="sr">Time per ticket with the times worked</caption>
      <thead><tr><th scope="col">Ticket</th><th scope="col">Worked</th><th scope="col" class="num">Time</th></tr></thead>
      <tbody>${lanes.map((l) => html`<tr key=${l.ticket || 'other'}><td>${l.ticket || 'Other work'}</td><td>${(l.spans || []).map((s) => hhmm(s[0]) + '–' + hhmm(s[1])).join(', ')}</td><td class="num">${fmtMin(l.minutes)}</td></tr>`)}</tbody>
    </table></${Scroll}></details>`;
}

// Refresh from Jira reads the status of your tickets and the day's comments and worklogs, outside the daily MCP budget.
// Preview exactly is one condensing call within it. Both run on request only.
function PreviewButtons({ d, pv, onDone }) {
  const [busy, setBusy] = useState('');
  if (!d.preview_buttons || pv.kind !== 'message' || !(d.jira_on || pv.pending_condense)) return null;
  const run = (name, done) => {
    setBusy(name);
    runAction(name, { day: d.day }).then((r) => {
      // Either Jira read can still update the preview when the other is incomplete.
      toast(r.ok ? done(r) : r.skipped + '.', r.ok ? 'ok' : 'info');
      onDone();
    }, (e) => toast(e.message, 'bad')).finally(() => setBusy(''));
  };
  return html`<div class="btnline" style="margin-top:12px">
    ${d.jira_on ? html`<button type="button" class="btn" disabled=${!!busy} onClick=${() => run('worklog-refresh', () => 'Jira data refreshed')}
      title="Reads the status of your tickets and this day's worklogs in Jira now. Read-only, and not counted in the daily MCP budget"><${Icon} name="reset" size=${15} />${busy === 'worklog-refresh' ? 'Reading Jira…' : 'Refresh from Jira'}</button>` : null}
    ${pv.pending_condense ? html`<button type="button" class="btn" disabled=${!!busy} onClick=${() => run('worklog-exact', (r) => r.model_calls ? 'Descriptions condensed as at 20:00' : 'Already exact')}
      title="One condensing call within the daily MCP budget; the 20:00 message reuses its lines"><${Icon} name="check" size=${15} />${busy === 'worklog-exact' ? 'Condensing…' : 'Preview exactly'}</button>` : null}</div>`;
}

// The delivery state from what was actually saved: the saved message's status (sent, reminder, failed, composed), a
// draft that still sends tonight, or a past day's draft that was never composed. A saved reminder beside a newer draft
// (time logged after it went out) is shown as well, so neither state hides the other.
function DeliveryState({ w, isToday }) {
  const { useSaved, saved, pv, entries } = w;
  const savedState = saved && saved.status ? html`<${Status} kind=${saved.status === 'sent' || saved.status === 'nudged' ? 'ok' : saved.status === 'failed' ? 'bad' : saved.status === 'none' ? 'off' : 'info'}
    quiet=${!useSaved && entries.length > 0}>${SAVED_WORD[saved.status] || saved.status}${saved.sent_at ? ' at ' + fmtTs(saved.sent_at) : ''}</${Status}>` : null;
  if (useSaved) return savedState;
  let draft = null;
  if (entries.length && pv.kind === 'message') {
    draft = isToday ? html`<${Status} kind="wait">Slack draft · sends at ${pv.send_at || '20:00'}</${Status}>`
      : html`<${Status} kind="off">Draft · ${saved ? 'not sent as shown' : 'never composed or sent'}</${Status}>`;
  }
  return html`${draft}${savedState}`;
}

// When the Jira read affects the draft: its time, or that there is none (so time already in Jira isn't subtracted).
// A read older than two hours on the current day, or from before the day, is flagged as possibly out of date.
function jiraRead(w, d, isToday) {
  const pv = w.pv;
  if (w.useSaved || pv.kind !== 'message' || !w.entries.length) return null;
  if (!d.jira_on) return { text: "Jira isn't read. Time already logged isn't subtracted", stale: false, at: null };
  const at = parseTs(pv.facts_at);
  if (!at) return { text: "No Jira data yet, so time already logged in Jira isn't subtracted", stale: false, at: null };
  const stale = isoDay(at) < d.day || (isToday && Date.now() - at.getTime() > 2 * 3600 * 1000);
  return { text: 'Jira data as of ' + fmtTs(pv.facts_at), stale, at };
}

// The daily target is a reference. Only explain a difference from evidence in the entry or preview.
function gapReasons(w) {
  const reasons = [];
  if (!w.useSaved && w.pv.note) reasons.push(w.pv.note);
  const manual = w.entries.filter((e) => e.manual).reduce((a, e) => a + (e.minutes || 0), 0);
  if (manual) reasons.push(fmtMin(manual) + ' entered by hand with /cg:log. A timed entry replaces overlapping activity.');
  return reasons;
}

function EntryRow({ e, i, title, pending, sendAt }) {
  const what = 'for entry ' + (i + 1) + ' (' + e.ticket + ')';
  return html`<li class="wl-row">
    <div class="wl-start"><span class="sr">Start </span><span class="wl-num">${e.start || '—'}</span>${e.start ? html`<${CopyButton} text=${e.start} quiet what=${'start ' + what} />` : null}</div>
    <div class="wl-main"><p class="wl-tk"><${TicketLink} k=${e.ticket} />${title ? html` <span class="wl-title">${title}</span>` : null}${e.manual ? html` <span class="chip small">Logged by hand</span>` : null}</p>
      <div class="wl-desc"><span class="sr">Description </span><span class="wl-text">${e.description || html`<span class="muted">No description</span>`}${pending && e.pending_condense ? html` <span class="chip small" title="This line is shortened by the model when the message is composed at 20:00">condensed at ${sendAt}</span>` : null}</span>${e.description ? html`<${CopyButton} text=${e.description} quiet what=${'description ' + what} />` : null}</div></div>
    <div class="wl-dur"><span class="sr">Duration </span><span class="wl-num">${e.duration || fmtMin(e.minutes)}</span><${CopyButton} text=${e.duration || fmtMin(e.minutes)} quiet what=${'duration ' + what} /></div></li>`;
}

// Prepare a time: directive locally. The user reviews and runs it via the existing /cg:log workflow.
function LogWork({ day, minutes }) {
  const [ticket, setTicket] = useState('');
  const [start, setStart] = useState('');
  const [duration, setDuration] = useState('');
  const [note, setNote] = useState('');
  const valid = /^[A-Z][A-Z0-9]{1,9}-[0-9]{1,6}$/.test(ticket) && start && note.trim()
    && Number.isInteger(+duration) && +duration > 0 && +duration <= Math.min(minutes, 960);
  const line = valid && '/cg:log time: ' + day + ' ' + start + ' ' + Number(duration) + 'm ' + ticket + ' ' + note.trim();
  return html`<details class="more"><summary>Prepare a /cg:log command</summary>
    <p class="small">Choose one continuous stretch of work. Check its start and duration against the day line, then run the command in Claude Code. Leave unrelated work here.</p>
    <div class="filtrow small">
      <label class="filt">Ticket<input value=${ticket} placeholder="ABC-1001" maxlength="17" onInput=${e => setTicket(e.currentTarget.value.trim().toUpperCase())} /></label>
      <label class="filt">Start<input type="time" value=${start} onInput=${e => setStart(e.currentTarget.value)} /></label>
      <label class="filt">Minutes<input type="number" min="1" max=${Math.min(minutes, 960)} value=${duration} onInput=${e => setDuration(e.currentTarget.value)} /></label>
      <label class="filt">Description<input maxlength="240" value=${note} onInput=${e => setNote(e.currentTarget.value)} /></label>
    </div>
    <div class="btnline" style="margin-top:var(--s3)">${valid ? html`<code class="wrapname">${line}</code><${CopyButton} text=${line} label="Copy command" what="the log command" />`
      : html`<span class="muted small">Enter a ticket, start time, 1–${Math.min(minutes, 960)} minutes and a short description.</span>`}</div>
  </details>`;
}

const localStates = {
  pending: 'Waiting for Jira', linked: 'Linked · check eligibility', conflict: 'Review Jira match',
  verified: 'Jira match verified', unavailable: 'Jira off', mixed: 'Mixed Jira evidence', not_linked: 'Unlinked',
};

function LocalWorklog({ d }) {
  const log = d.worklog_preview?.local_worklog;
  if (log?.error) return html`<p class="muted">${log.error}</p>`;
  if (!log?.entries?.length) return null;
  const known = new Set((d.tickets || []).map(t => t.key));
  return html`<section class="sec" aria-labelledby="sec-local">
    <div class="sec-head"><h2 id="sec-local">Local worklog</h2><span class="sub">${fmtMin(log.minutes)} of activity</span></div>
    <p class="muted small">Overlapping work counts once. Jira checks each match separately. This view never posts time.</p>
    <ul class="other-list">${log.entries.map((e, i) => html`<li key=${i}>
      <div class="wrapname">${known.has(e.ticket) ? html`<${TicketLink} k=${e.ticket} />` :
        html`<strong>${e.ticket || e.candidates.join(' or ') || 'Unassigned'}</strong>`}
        <${Status} kind=${e.sync_state === 'conflict' || e.attribution_state === 'review' ? 'warn' :
          e.sync_state === 'verified' ? 'ok' : 'wait'}>${e.attribution_state === 'review' ? 'Choose a ticket' : localStates[e.sync_state]}</${Status}>
        <details class="small"><summary>${e.sources.join(', ') || 'View activity'}</summary>
          <p>${e.windows.map(w => w.join('–')).join(', ')}</p>
          ${e.sync_reasons.map((r, j) => html`<p key=${j}>${r}</p>`)}
        </details>
      </div><strong class="wl-num">${fmtMin(e.minutes)}</strong></li>`)}</ul>
    ${log.point_minutes || d.total_minutes !== log.minutes ? html`<p class="small muted">Tracked time uses saved session totals.
      The local worklog includes ${fmtMin(log.turn_minutes)} of measured sessions and ${fmtMin(log.point_minutes)}
      of additional time estimated before commits or request runs. Navigation alone adds no time.</p>` : null}
    <details class="small"><summary>Correct a local assignment</summary>
      <p>Run <code class="wrapname">/cg:log active: ${d.day} HH:MM KEY-123 in &lt;worktree&gt;</code>
        with the time you switched, the ticket and the folder. The selection lasts until you change branches.</p>
    </details>
    ${log.manual?.length ? html`<p class="small muted">Timed adjustments replace the activity they cover. Additional manual time is shown under adjustments.</p>` : null}
  </section>`;
}

function UnassignedWork({ d, onCompare, onCount }) {
  const rows = d.unassigned || [];
  const attributed = d.worklog_preview?.attribution?.on;
  return html`<section class="sec wl-inbox" aria-labelledby="sec-inbox">
    <div class="sec-head"><h2 id="sec-inbox">Unassigned work inbox</h2></div>
    <${TaskInbox} key=${d.day} day=${d.day} onCount=${onCount} />
    ${d.unassigned_minutes ? html`<div class="sec-head"><h3>Recorded activity</h3><span class="sub">${fmtMin(d.unassigned_minutes)} outside Jira entries</span>
      <span class="grow"></span><button class="btn quiet" type="button" onClick=${onCompare}>Review activity</button></div>
    <ul class="other-list">${rows.map((r, i) => html`<li key=${i}><span class="wrapname">${r.group}
      ${r.hint ? html` <${CopyButton} text=${r.hint} label="Copy suggestion" what="the suggested entry" />` : null}</span>
      <strong class="wl-num">${fmtMin(r.minutes)}</strong></li>`)}</ul>
    ${!attributed ? html`<${LogWork} key=${d.day} day=${d.day} minutes=${d.unassigned_minutes} />` : null}` : null}
  </section>`;
}

// The day's Jira entries as a scannable list (start, ticket and description, duration), with a copy button for each
// field and Copy Jira entries for the whole message; the delivery state; the draft total against the tracked time and
// what explains a difference; and the qualifications that change how far the draft can be trusted.
function Entries({ d, isToday, timelineGone, onReload, onCompare, taskCount }) {
  const w = worklogOf(d);
  const { useSaved, saved, pv, entries, text, total } = w;
  const [copied, setCopied] = useState(null);
  const [review, setReview] = useState(false);
  const [posting, setPosting] = useState(false);
  const [reviewed, setReviewed] = useState(false);
  const reviewButton = html`<button type="button" class="btn primary jira-open" onClick=${() => setPosting(true)}>
    Review for Jira <${Icon} name="arrow" size=${16} /></button>`;
  const titles = {};
  (d.tickets || []).forEach((t) => { titles[t.key] = t.title; });
  const sendAt = pv.send_at || '20:00';
  const read = jiraRead(w, d, isToday);
  const tracked = d.total_minutes || 0, diff = total - tracked;
  const quals = [];
  if (reviewed || d.has_post_draft) quals.push('This is the original message. Open Review for Jira to see saved edits and posting receipts.');
  if (saved?.estimated) quals.push('The saved message used a padded estimate. This draft uses the recorded time.');
  if (!useSaved && entries.some(e => !e.manual) && pv.attribution?.mode === 'off') {
    quals.push('Durations come from recorded activity. Jira attribution is off, so check the ticket assignments.');
  }
  if (!useSaved && pv.kind === 'message' && entries.length && isToday) quals.push(html`Draft through ${d.last_activity || "now"}. Entries may change.`);
  if (read && !read.at) quals.push(read.text + '.');
  if (read && read.stale) quals.push(html`<${Status} kind="warn" quiet>${read.text}: it may be out of date.</${Status}> Time logged in Jira since then isn't subtracted. ${d.preview_buttons && d.jira_on ? 'Refresh from Jira below before you copy.' : ''}`);
  const pending = !useSaved ? entries.filter((e) => e.pending_condense).length : 0;
  if (pending) quals.push(html`${plural(pending, 'description')} ${pending === 1 ? 'is' : 'are'} shortened when the message is composed at ${sendAt}.`);
  if (timelineGone && entries.length) quals.push("This day's recorded activity is gone: only its totals remain, so the entries can't be checked against the times worked.");
  const unplaced = entries.filter((e) => !/^\d{1,2}:\d{2}$/.test(e.start || '')).length;
  if (unplaced) quals.push(html`${plural(unplaced, 'entry', 'entries')} ${unplaced === 1 ? 'has' : 'have'} no recorded start time.`);
  if (saved && saved.status === 'failed' && saved.last_error) quals.push(html`<${Status} kind="bad" quiet>Slack answered: ${saved.last_error}</${Status}>${(saved.history || []).length ? ' Send it again from Send history below.' : ''}`);
  let body;
  if (!entries.length) {
    const why = pv.kind === 'error' ? pv.reason : tracked || d.unassigned_minutes || taskCount ? 'No Jira entries yet.'
      : pv.kind === 'nudge' ? (isToday ? 'Nothing tracked yet today.' : 'Nothing was tracked that day.')
        : pv.reason ? 'No Jira worklog for this day: ' + pv.reason + '.' : 'No Jira worklog yet.';
    // While a Jira read is pending the resolver may not know the ticket yet.
    const explain = (pv.attribution?.held || []).some((h) => h.ticket || h.state === 'pending');
    const detail = explain && pv.note ? pv.note
      : d.unassigned_minutes ? 'Review the unassigned work below. Only time linked to a ticket can appear in the draft.'
      : taskCount && !tracked ? 'Your tasks are saved in the inbox. Add time with /cg:log if you get a ticket.'
      : pv.note || (tracked ? 'Tracked activity is still available under Compare activity and entries.' : 'Use /cg:log to record work by hand.');
    body = html`<${Empty} title=${why} icon="timesheet">${detail}</${Empty}>`;
  } else {
    const reasons = diff ? gapReasons(w) : [];
    body = html`
      ${diff ? html`<div class="wl-why"><p><strong>${fmtMin(Math.abs(diff))} ${diff > 0 ? 'more' : 'less'} in the entries than the tracked time.</strong>
        </p>
        ${reasons.length ? html`<details class="wl-explain"><summary>Why the totals differ</summary>
          ${reasons.map((r, k) => html`<p key=${k}>${r}</p>`)}</details>` : html`<p>The reason for this difference isn't recorded.</p>`}
        <button type="button" class="btn quiet" onClick=${onCompare}><${Icon} name="day" size=${15} />Compare</button></div>` : null}
      ${quals.length ? html`<ul class="wl-qual">${quals.map((q, k) => html`<li key=${k}>${q}</li>`)}</ul>` : null}
      <div class="entry-foot">
        ${reviewButton}
        <div class="btnline">${copied && html`<button type="button" class="btn quiet" onClick=${() => setReview(true)}>Review copied entries <${Icon} name="right" size=${16} /></button>`}
        ${text ? html`<${CopyButton} text=${text} label="Copy Jira entries" onCopied=${value => setCopied({ value, count: entries.length, total, unassigned: d.unassigned_minutes })} what=${'the Jira entries for ' + fmtDay(d.day)} kbd="c" />` : null}</div></div>
      <div class="wl-cols" aria-hidden="true"><span>Start</span><span>Ticket and description</span><span>Duration</span></div>
      <ol class="wl-list" aria-label=${(useSaved ? 'Jira entries' : 'Draft Jira entries') + ' for ' + fmtDay(d.day)}>${entries.map((e, i) => html`<${EntryRow} key=${i} e=${e} i=${i} title=${titles[e.ticket] || ''} pending=${!useSaved} sendAt=${sendAt} />`)}</ol>
      ${text ? html`<details class="more"><summary>Show the full message</summary><pre tabindex="0">${text}</pre></details>` : null}`;
  }
  if (!useSaved) body = html`${body}<${PreviewButtons} d=${d} pv=${pv} onDone=${onReload} />`;
  body = html`${body}<${SendHistory} saved=${saved} day=${d.day} />`;
  const sub = entries.length ? [(useSaved ? 'Jira total ' : 'Draft Jira total ') + fmtMin(total) + ' in ' + plural(entries.length, 'entry', 'entries'),
    diff ? null : 'matches the tracked time', read && read.at && !read.stale ? read.text : null].filter(Boolean).join(' · ') : '';
  return html`<section class="sec worklog-ledger" aria-labelledby="sec-jira"><div class="sec-head"><h2 id="sec-jira">${useSaved ? 'Jira entries' : 'Jira draft'}</h2>
    <p class="sub">${sub}</p><span class="grow"></span><span class="wl-state"><${DeliveryState} w=${w} isToday=${isToday} /></span></div>${body}
    ${!entries.length && d.has_post_draft ? html`<div class="btnline">${reviewButton}</div>` : null}
    <${JiraReview} open=${posting} day=${d.day} titles=${titles} onClose=${() => { setPosting(false); setReviewed(true); }} />
    <${Dialog} open=${review} title="Jira entries" className="review-settings copy-review" wide onClose=${() => setReview(false)}>
      ${copied && html`<div class="h-note"><${Icon} name="ok" size=${24} /><span><strong>${plural(copied.count, 'entry', 'entries')} copied</strong>
        <small>${fmtMin(copied.total)} in the entries. Copying makes no changes in Jira.</small></span><a class="h-link" href="#/today">Day summary ›</a></div>
        <h2>Copied text</h2><pre tabindex="0">${copied.value}</pre>
        ${copied.unassigned > 0 && html`<a class="context-row" href="#/inbox"><${Icon} name="phone" size=${20} /><span>Unassigned work<small>This time stays in your local worklog.</small></span>${fmtMin(copied.unassigned)} ›</a>`}
        <button type="button" class="btn primary" onClick=${() => setReview(false)}>Finish review<${Icon} name="arrow" size=${16} /></button>`}
    </${Dialog}></section>`;
}

function DayEvents({ events }) {
  if (!events || !events.length) return null;
  return html`<section class="sec" aria-labelledby="sec-git"><div class="sec-head"><h2 id="sec-git">Branches and PRs that day</h2><p class="sub">${plural(events.length, 'event')}</p></div>
    <ul class="other-list">${events.map((e, i) => html`<li key=${i}><span><span class="mono small">${e.time || '··:··'}</span> ${e.ticket ? html`<${TicketLink} k=${e.ticket} /> ` : null}${e.text}
      ${e.repo ? html` <span class="muted">(${e.repo})</span>` : null}</span><span class="muted small">${e.kind === 'pr' ? 'PR' : 'branch'}</span></li>`)}</ul></section>`;
}

const STATE_WORD = { not_connected: 'Slack not connected', off: 'Slack switched off' };
function rid() { try { return crypto.randomUUID(); } catch (e) { return Date.now().toString(36) + Math.random().toString(36).slice(2); } }

function SendAgain({ day }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [id, setId] = useState('');
  const send = () => {
    setBusy(true);
    runAction('worklog-resend', { day, request_id: id }).then((r) => { toast(r.duplicate ? 'Already asked; it goes out once' : r.warning ? 'Queued, but ' + r.warning : 'Queued: the next background run sends it', r.warning ? 'info' : 'ok'); setOpen(false); },
      (e) => toast(e.message, 'bad')).finally(() => setBusy(false));
  };
  return html`<button type="button" class="btn" onClick=${() => { setId(rid()); setOpen(true); }}><${Icon} name="chat" size=${15} />Send again</button>
    <${Dialog} open=${open} title="Send this day's message again?" onClose=${() => setOpen(false)}>
      <p>The next background run (within a few minutes) composes ${fmtDay(day)} again and sends it to you on Slack as a new version. Nothing goes to Jira.</p>
      <div class="pagehead-act" style="margin-top:16px;justify-content:flex-end"><button type="button" class="btn" onClick=${() => setOpen(false)}>Cancel</button>
        <button type="button" class="btn primary" disabled=${busy} onClick=${send}>${busy ? 'Queuing…' : 'Send again'}</button></div></${Dialog}>`;
}

function SendHistory({ saved, day }) {
  const h = (saved && saved.history) || [];
  if (!h.length) return null;
  return html`<details class="more" style="margin-top:12px"><summary>Send history (${plural(h.length, 'version')}) and send again</summary>
    <div class="btnline" style="margin:8px 0 12px">${saved.resend_ok === false
      ? html`<span class="muted small">Send again works for days from ${fmtDay(saved.resend_from)} on; this day is no longer sent.</span>`
      : html`<${SendAgain} day=${day} />`}</div>
    <${Scroll} label="Send history"><table><caption class="sr">Every version of this day's message</caption>
      <thead><tr><th scope="col">Version</th><th scope="col">When</th><th scope="col">Why</th><th scope="col">Slack</th></tr></thead>
      <tbody>${h.map((x) => html`<tr key=${x.v}><td>${x.v}</td><td class="nowrap">${fmtTs(x.at)}</td><td>${x.why || x.kind || 'first'}</td>
        <td>${x.sent ? html`<${Status} kind="ok" quiet>Sent</${Status}>` : x.error ? html`<${Status} kind="bad" quiet>${x.error}</${Status}>` : html`<${Status} kind="off" quiet>${STATE_WORD[x.state] || 'Not sent'}</${Status}>`}</td></tr>`)}</tbody>
    </table></${Scroll}></details>`;
}

// The day, as Today used to show it (and #/day/<date> before that): totals, the entries to copy, and the captured
// activity behind them folded under one comparison link (?compare=1 keeps it open on reload).
function DayView({ date, compare, expanded }) {
  const [taskCount, setTaskCount] = useState(0);
  const res = useApi(date ? '/api/day/' + encodeURIComponent(date) : '/api/today');
  const d = res.data;
  const tks = useApi(compare && d && (d.alerts || []).length ? '/api/tickets' : null);  // ownership for the day's delivery alerts, read only when there are some
  // Stretches come from activity blocks; minutes come from the day file, like the summary, the
  // Timesheet and the ticket totals, so every number on the page agrees.
  const lanes = useMemo(() => {
    if (!d) return [];
    const local = d.worklog_preview?.local_worklog;
    if (!d.lanes?.length && local?.turn_minutes) {
      // Jira may hold every block. Plot the saved timeline while it checks the tickets.
      const byTicket = new Map();
      for (const entry of local.entries) {
        const key = entry.ticket || '';
        const lane = byTicket.get(key) || { ticket: key, title: '', minutes: 0, spans: [] };
        lane.minutes += entry.minutes;
        lane.spans.push(...entry.windows);
        byTicket.set(key, lane);
      }
      return [...byTicket.values()];
    }
    const m = {};
    (d.tickets || []).forEach((t) => { m[t.key] = t.minutes; });
    if (d.other?.length) m[''] = d.other.reduce((a, o) => a + o.minutes, 0);
    const out = (d.lanes || []).map((l) => Object.assign({}, l, { minutes: m[l.ticket || ''] != null ? m[l.ticket || ''] : l.minutes }));
    (d.tickets || []).forEach((t) => { if (!out.some((l) => l.ticket === t.key)) out.push({ ticket: t.key, title: t.title, minutes: t.minutes, spans: [] }); });
    if (m[''] && !out.some(l => !l.ticket)) out.push({ ticket: '', minutes: m[''], spans: [] });
    return out.filter((l) => l.minutes > 0 || (l.spans || []).length).sort((x, y) => y.minutes - x.minutes);
  }, [d]);
  const slots = useMemo(() => slotFor(lanes.map((l) => l.ticket || '')), [lanes.map((l) => l.ticket).join()]);
  const today = isoDay(new Date());
  const shown = d ? d.day : date || today;
  useEffect(() => { document.title = 'Worklog · ' + fmtDay(shown) + ' · Chitragupta'; }, [shown]);
  useEffect(() => {
    const text = worklogOf(d).text;  // the same text Copy Jira entries and the palette copy
    const keys = {
      p: { label: 'Previous day', run: () => shown && go(dayHref(addDays(shown, -1), today)) },
      n: { label: 'Next day', run: () => shown && shown < today && go(dayHref(addDays(shown, 1), today)) },
    };
    if (text) keys.c = { label: 'Copy the Jira entries', run: () => copyText(text).then(() => toast('Copied the Jira entries for ' + fmtDay(shown), 'ok'), () => toast("Couldn't copy. Use Copy Jira entries: it shows the text to select.", 'bad')) };
    pageKeys.set(keys);
    return () => pageKeys.set({});
  }, [d, shown]);
  const openCompare = () => {
    setParams({ compare: '1' });
    requestAnimationFrame(() => {
      const el = document.getElementById('wl-compare');
      if (!el) return;
      el.open = true;
      el.scrollIntoView({ block: 'start' });
      const s = el.querySelector('summary');
      if (s) s.focus({ preventScroll: true });
    });
  };
  const dayKind = d && d.day_kind;
  const suppliedTarget = d && (d.target_minutes ?? (d.worklog_preview || {}).target);
  const target = suppliedTarget ?? (['weekend', 'holiday', 'leave'].includes(dayKind) ? 0 : 480);
  const isToday = d ? d.is_today !== false && !date : !date;
  const timelineGone = lanes.length > 0 && !lanes.some((l) => (l.spans || []).length);
  const ticketSummary = html`<section class="sec day-tickets"><h2>${isToday ? "Today's tickets" : 'Tickets that day'}</h2>
    <ul class="rlist">${lanes.length ? lanes.map((l) => html`<li key=${l.ticket || 'other'}>${l.ticket
      ? html`<a href=${'#/tickets/' + encodeURIComponent(l.ticket)} class=${slots[l.ticket]}><span class="sw"></span><span><span class="k">${l.ticket}</span><span class="t">${l.title || ''}</span></span><span class="m">${fmtMin(l.minutes)}</span></a>`
      : html`<div class="ritem to"><span class="sw"></span><span><span class="k">Other work</span><span class="t">No ticket</span></span><span class="m">${fmtMin(l.minutes)}</span></div>`}</li>`)
      : html`<li class="muted small" style="padding:8px">No tickets yet.</li>`}</ul></section>`;
  return html`
    <${WorklogHead} view="day" anchor=${shown} today=${today} />
    <${ViewTabs} view="day" anchor=${shown} today=${today} />
    <${Load} res=${res} lines=${8}>${(d) => html`
      <div class="day-total landscape daily-metrics" id="wl-summary">
        <${Scene} name="worklog" />
        <div title=${target ? 'Daily target · ' + fmtMin(target) : null}><span class="tracked-total">${fmtMin(d.total_minutes)}</span><span class="total-label sr">Tracked time</span>${isToday ? 'Recorded today' : 'Recorded that day'}</div>
        <div><strong>${fmtMin(worklogOf(d).total)}</strong>${worklogOf(d).useSaved ? 'In saved entries' : 'In the Jira draft'}</div>
        <div><strong>${fmtMin(d.unassigned_minutes)}</strong>Unassigned</div>
        <div class=${target ? 'sr' : 'target-note'}><p>${target ? d.total_minutes >= target ? 'Daily target reached.' : fmtMin(Math.max(0, target - d.total_minutes)) + ' to your daily target.' : ({ weekend: 'A weekend. No daily target.', holiday: 'A holiday. No daily target.', leave: 'On leave. No daily target.' }[dayKind] || 'No daily target.')}${d.closed ? ' Day closed.' : ''}${d.updated_at ? html`<span class="updated-at">Updated ${fmtTs(d.updated_at)}</span>` : null}</p></div></div>
      <${TimeDetails} key=${d.day} day=${d.day} compare=${openCompare} expanded=${expanded} />
      ${d.summary ? html`<details class="more day-summary"><summary>Day summary</summary><p class="lede">${d.summary}</p></details>` : null}
      <${Entries} key=${d.day} taskCount=${taskCount} d=${Object.assign({ is_today: isToday }, d)} isToday=${isToday} timelineGone=${timelineGone} onReload=${res.reload} onCompare=${openCompare} />
      <${UnassignedWork} d=${d} onCompare=${openCompare} onCount=${setTaskCount} />
      <${LocalWorklog} d=${d} />
      <details id="wl-compare" class="more day-records wl-compare" open=${!!compare} onToggle=${(e) => { const o = e.currentTarget.open; if (o !== !!compare) setParams({ compare: o ? '1' : '' }); }}>
      <summary>Compare activity and entries<span class="muted"> · ${plural(d.sessions || 0, 'session')} · ${plural(d.commits || 0, 'commit')}</span></summary>
      ${compare ? html`${!lanes.length && !d.total_minutes && !d.worklog_saved ? html`<${Empty} title=${'Nothing was recorded on ' + fmtDay(d.day)} icon="day">
        No Claude Code sessions, commits or Jira entries for this day. Use the date picker or previous and next to move; <a href="#/worklog">go to today</a>.</${Empty}>` : html`
      <section class="sec dayline-section" aria-labelledby="sec-day"><div class="sec-head"><h2 id="sec-day">The day line</h2>
        <p class="sub">${fmtMin(d.total_minutes)} tracked${d.other && d.other.length ? ', ' + fmtMin(d.other.reduce((a, o) => a + o.minutes, 0)) + ' without a ticket' : ''}</p></div>
        <${Lanes} lanes=${lanes} commits=${d.commit_list || []} slots=${slots} entries=${worklogOf(d).entries} isToday=${isToday} /></section>`}
      <${Adjustments} d=${d} />
      ${ticketSummary}
      <${DayEvents} events=${d.branch_events} />
      ${d.other && d.other.length ? html`<section class="sec" aria-labelledby="sec-other"><div class="sec-head"><h2 id="sec-other">Other work</h2><p class="sub">Repos and branches with no ticket</p></div>
        <ul class="other-list">${d.other.map((o) => html`<li key=${o.group}><span>${o.group}</span><span>${fmtMin(o.minutes)}</span></li>`)}</ul></section>` : null}
      ${(d.alerts || []).length ? html`<section class="sec day-alerts" aria-labelledby="sec-dalerts"><h2 id="sec-dalerts">Delivery alerts of ${isToday ? "today's" : "that day's"} tickets</h2>
        <${Alerts} tickets=${dayAlerts(d.alerts)} owners=${ownersOf(tks.data && tks.data.tickets)} /></section>` : null}
      ` : null}</details>
      <${MarkThisDay} day=${d.day} />
    `}</${Load}>`;
}

// Time logged by hand (/cg:log, inbox.md) for the day: the recorded adjustments behind a difference between the
// captured activity and the entries.
function Adjustments({ d }) {
  const list = worklogOf(d).entries.filter((e) => e.manual);
  return html`<section class="sec" aria-labelledby="sec-adj"><div class="sec-head"><h2 id="sec-adj">Recorded adjustments</h2><p class="sub">Time logged by hand with /cg:log</p></div>
    ${list.length ? html`<ul class="other-list">${list.map((e, i) => html`<li key=${i}><span><${TicketLink} k=${e.ticket} /> ${e.description || ''}</span><span>${e.duration || fmtMin(e.minutes)}</span></li>`)}</ul>`
      : html`<p class="muted small">None recorded for this day. A difference not explained here or by the Day Line has no recorded reason.</p>`}</section>`;
}

// Mark the day as leave, a half day, a holiday or an extra workday: the Timesheet's own form (one inbox line, the same
// as /cg:log), read for this one day only when the fold opens.
function MarkThisDay({ day }) {
  const [open, setOpen] = useState(false);
  return html`<details class="more wl-mark" onToggle=${(e) => setOpen(e.currentTarget.open)}><summary>Mark this day: leave, half day, holiday or extra workday</summary>
    ${open ? html`<${MarkLoader} day=${day} />` : null}</details>`;
}
function MarkLoader({ day }) {
  const res = useApi('/api/calendar?from=' + day + '&to=' + day, { live: false });
  return html`<${Load} res=${res} lines=${2}>${(c) => c.days && c.days[0] ? html`<${MarkDay} key=${day + c.days[0].kind} d=${c.days[0]} />` : null}</${Load}>`;
}

// Addresses: today's day view is #/worklog; a week is named by its Monday, a month by YYYY-MM.
function dayHref(day, today) { return day === today ? '#/worklog' : href('worklog', '', { date: day }); }
function weekHref(start) { return href('worklog', '', { view: 'week', date: start }); }
function monthHref(ym) { return href('worklog', '', { view: 'month', month: ym }); }

// The same heading, period switcher and date picker in every view, in the same place, so moving between days, weeks,
// months or views never shifts them: Previous, Today and Next (Next is unavailable past today), and a date to jump to.
function WorklogHead({ view, anchor, today }) {
  const unit = view === 'day' ? 'day' : view;
  let sub, prev, next, cur, nextOk;
  if (view === 'day') {
    sub = fmtDay(anchor, true).replace(' ', ', ') + ' ' + anchor.slice(0, 4);
    prev = dayHref(addDays(anchor, -1), today); next = dayHref(addDays(anchor, 1), today);
    nextOk = anchor < today; cur = anchor === today;
  } else if (view === 'week') {
    const end = addDays(anchor, 6);
    const dm = (x) => fmtDay(x, true).replace(/^\S+ /, '');  // "30 Nov"
    sub = (end.slice(0, 7) === anchor.slice(0, 7) ? dm(anchor).split(' ')[0] : dm(anchor)) + ' – ' + dm(end) + ' ' + end.slice(0, 4);
    prev = weekHref(addDays(anchor, -7)); next = weekHref(addDays(anchor, 7));
    nextOk = addDays(anchor, 7) <= today; cur = anchor === weekStart(today);
  } else {
    const ym = anchor.slice(0, 7);
    sub = monthName(ym);
    prev = monthHref(shiftMonth(ym, -1)); next = monthHref(shiftMonth(ym, 1));
    nextOk = shiftMonth(ym, 1) <= today.slice(0, 7); cur = ym === today.slice(0, 7);
  }
  const home = view === 'day' ? '#/worklog' : view === 'week' ? weekHref(weekStart(today)) : monthHref(today.slice(0, 7));
  const pick = (v) => go(view === 'day' ? dayHref(v, today) : view === 'week' ? weekHref(weekStart(v)) : monthHref(v.slice(0, 7)));
  return html`<div class=${'wl-nav period-' + view}>
    ${view !== 'day' ? html`<div class="landscape"><${Scene} name=${view} /></div>` : null}
    <h1 id="page-title" tabindex="-1">Worklog</h1>
    <details class="period-picker" key=${view + anchor}
      onKeyDown=${e => { if (e.key === 'Escape') { e.currentTarget.open = false; e.currentTarget.querySelector('summary').focus(); } }}
      onFocusOut=${e => { if (e.relatedTarget && !e.currentTarget.contains(e.relatedTarget)) e.currentTarget.open = false; }}>
      <summary><${Icon} name="day" size=${16} />${sub}<${Icon} name="down" size=${16} /></summary>
      <div class="day-tools"><div class="daynav">
      <a class="btn" href=${prev}><${Icon} name="left" size=${16} />Previous<span class="sr"> ${unit}</span></a>
      ${cur ? html`<span class="btn" aria-disabled="true">Today</span>` : html`<a class="btn" href=${home}>Today</a>`}
      ${nextOk ? html`<a class="btn" href=${next}>Next<span class="sr"> ${unit}</span><${Icon} name="right" size=${16} /></a>`
        : html`<span class="btn" aria-disabled="true">Next<span class="sr"> ${unit}</span><${Icon} name="right" size=${16} /></span>`}
    </div>
    <label class="field"><span class="sr">${view === 'day' ? 'Go to a day' : 'Go to the ' + unit + ' of a day'}</span>
      <input type="date" value=${anchor} max=${today} onChange=${(e) => { const v = e.currentTarget.value; if (DAY_RE.test(v)) pick(v); }} /></label></div></details></div>`;
}

// The Day / Week / Month switch: links, so every view has its own address; the date carries across (a week or month
// that holds today opens today).
function ViewTabs({ view, anchor, today }) {
  const day = view === 'week' ? (anchor <= today && today <= addDays(anchor, 6) ? today : anchor)
    : view === 'month' ? (anchor.slice(0, 7) === today.slice(0, 7) ? today : anchor) : anchor;
  const to = (v) => v === 'day' ? dayHref(day, today) : v === 'week' ? weekHref(weekStart(day)) : monthHref(day.slice(0, 7));
  const periodKey = view === 'week' ? isoWeek(anchor) : anchor.slice(0, 7);
  return html`<div class="h-tabs"><nav class="wl-views" aria-label="Worklog period">${VIEWS.map(([v, l]) => html`<a key=${v} href=${to(v)} aria-current=${view === v ? 'page' : null}>${l}</a>`)}</nav>
    ${view === 'day' ? html`<a href=${anchor === today ? '#/today' : '#wl-summary'}><${Icon} name="today" size=${16} />${anchor === today ? 'Today’s summary' : 'Day summary'}</a>`
      : html`<a download href=${'/api/timesheet.csv?period=' + view + '&key=' + periodKey}><${Icon} name="download" size=${16} />Download CSV<span class="sr"> for ${view === 'week' ? periodKey.replace('-W', ' week ') : monthName(periodKey)}</span></a>`}
  </div>`;
}

export function WorklogPage({ route }) {
  const p = route.params || {};
  const view = p.view === 'week' || p.view === 'month' ? p.view : 'day';
  const date = DAY_RE.test(p.date || '') ? p.date : '';
  const today = isoDay(new Date());
  if (view === 'day') {
    return html`<${Desk} className="worklog-desk"><${DayView} key=${date || 'today'} date=${date} compare=${p.compare === '1'} expanded=${p.time === '1'} /></${Desk}>`;
  }
  if (view === 'week') {
    const start = weekStart(date || (DAY_RE.test(p.day || '') ? p.day : '') || today);
    return html`<${Desk} className="worklog-desk"><${PeriodTitle} label=${'Week of ' + fmtDay(start, true)} />
      <${WorklogHead} view="week" anchor=${start} today=${today} />
      <${ViewTabs} view="week" anchor=${start} today=${today} />
      <${TimesheetWeek} route=${route} start=${start} dayHref=${(d) => dayHref(d, today)} /></${Desk}>`;
  }
  const ym = monthOf(p);
  return html`<${Desk} className="timesheet-desk worklog-desk"><${PeriodTitle} label=${monthName(ym)} />
    <${WorklogHead} view="month" anchor=${ym + '-01'} today=${today} />
    <${ViewTabs} view="month" anchor=${ym + '-01'} today=${today} />
    <${TimesheetMonth} route=${route} ym=${ym} dayHref=${(d) => dayHref(d, today)} selHref=${(day) => href('worklog', '', { view: 'month', month: ym, day })} /></${Desk}>`;
}

function PeriodTitle({ label }) {
  useEffect(() => { document.title = 'Worklog · ' + label + ' · Chitragupta'; }, [label]);
  return null;
}
