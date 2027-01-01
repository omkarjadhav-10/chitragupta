// Timesheet: a month heatmap (hours against each day's target, with leave, half days and holidays marked in words and
// the days that need review marked "?" missing or "+" partial), weekly bars, the selected day's tickets, and hours per
// ticket by week or month with a CSV export. The Worklog page's Month and Week views are built from the parts exported
// here (TimesheetMonth, TimesheetWeek, given a dayHref so each day opens its entries); the Month's second measure is
// History's activity calendar (ActivityCalendar). #/timesheet now opens the Worklog's month view, and TimesheetPage
// stays as the same content on its own page.
import { useEffect, useMemo, useState } from '/vendor/hooks.module.js';
import { html } from '../lib/html.js';
import { useApi, fmtMin, fmtHours, fmtDay, setParams, isoDay, parseDay, monthName, pad, plural, addDays, runAction, toast, href } from '../lib/core.js';
import { Icon, Status, Empty, Load, PageHead, TicketLink, Scroll } from '../lib/ui.js';
import { Desk, pageKeys } from '../lib/shell.js';

export const KINDW = { leave: 'Leave', half_day: 'Half day', holiday: 'Holiday', extra_workday: 'Extra workday', weekend: 'Weekend', workday: 'Workday' };
export const KINDI = { leave: 'off', half_day: 'wait', holiday: 'off', extra_workday: 'info' };
const WDS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

export function monthRange(ym) {
  const p = ym.split('-').map(Number);
  const first = new Date(p[0], p[1] - 1, 1), last = new Date(p[0], p[1], 0);
  return [isoDay(first), isoDay(last)];
}
export function shiftMonth(ym, n) { const p = ym.split('-').map(Number); const d = new Date(p[0], p[1] - 1 + n, 1); return d.getFullYear() + '-' + pad(d.getMonth() + 1); }
export function isoWeek(s) {
  const d = parseDay(s); const t = new Date(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()));
  const day = t.getUTCDay() || 7; t.setUTCDate(t.getUTCDate() + 4 - day);
  const y0 = new Date(Date.UTC(t.getUTCFullYear(), 0, 1));
  return t.getUTCFullYear() + '-W' + pad(Math.ceil(((t - y0) / 86400000 + 1) / 7));
}
function heat(d) {
  if (!d.minutes) return '';
  const r = d.minutes / (d.target || 480);
  return r < 0.25 ? ' h1' : r < 0.6 ? ' h2' : r < 1 ? ' h3' : ' h4';
}

// Which day needs review, said in words and a symbol as well as colour: "?" missing (a past working day with nothing
// recorded) and "+" partial (a past working day with under three quarters of its target recorded, so the real time
// may be higher). Days off, weekends without a target and today (not over yet) need no review.
export const REVIEW = { missing: { sym: '?', word: 'Missing', long: 'nothing recorded on a working day' },
  partial: { sym: '+', word: 'Partial', long: "under three quarters of the day's target recorded" } };
export function reviewOf(d, today) {
  if (!d || !today || d.date >= today || !d.target) return '';
  if (!d.minutes) return 'missing';
  return d.minutes < d.target * 0.75 ? 'partial' : '';
}

// The month calendar. With dayHref (the Worklog) each day is a link that opens its entries and carries its review
// mark; without it (the standalone Timesheet) a day is a button that selects it (?day=).
export function Heatmap({ ym, days, sel, dayHref, today, preview }) {
  const [from, to] = monthRange(ym);
  const byDate = {};
  days.forEach((d) => { byDate[d.date] = d; });
  const start = parseDay(from);
  const lead = (start.getDay() + 6) % 7;  // Monday first
  const cells = [];
  let cur = addDays(from, -lead);
  const end = addDays(to, (7 - ((parseDay(to).getDay() + 6) % 7) - 1));
  while (cur <= end) { cells.push(cur); cur = addDays(cur, 1); }
  const weeks = [];
  for (let i = 0; i < cells.length; i += 7) weeks.push(cells.slice(i, i + 7));
  return html`<div class="heat" role="grid" aria-label=${'Hours per day in ' + monthName(ym)}>
    <div role="row" style="display:contents"><span role="columnheader" class="wd"><span class="sr">Week</span></span>${WDS.map((w) => html`<span role="columnheader" class="wd" key=${w}>${w}</span>`)}</div>
    ${weeks.map((wk) => html`<div role="row" style="display:contents" key=${wk[0]}><span role="rowheader" class="wk">${isoWeek(wk[0]).slice(6)}</span>
      ${wk.map((s) => {
        const inMonth = s >= from && s <= to;
        const d = byDate[s] || { date: s, minutes: 0, kind: '', target: 0 };
        if (!inMonth) return html`<span role="gridcell" class="dcell out" key=${s}></span>`;
        const kind = d.kind && d.kind !== 'workday' ? d.kind : '';
        const rv = dayHref ? reviewOf(d, today) : '';
        const label = fmtDay(s) + ': ' + (d.minutes ? fmtMin(d.minutes) : 'nothing recorded') + (d.target ? ' of ' + fmtMin(d.target) : '') + (kind ? ', ' + KINDW[kind] : '')
          + (d.note ? ' (' + d.note + ')' : '') + (rv ? '. Needs review: ' + REVIEW[rv].word.toLowerCase() + ', ' + REVIEW[rv].long : '');
        const cls = 'dcell' + heat(d) + (s > today ? ' future' : '') + (kind === 'weekend' && !d.minutes ? ' weekend' : '') + (rv ? ' rv-' + rv : '');
        const inner = html`<span class="dn">${parseDay(s).getDate()}</span>
          ${kind && kind !== 'weekend' ? html`<span class="dk"><${Icon} name=${KINDI[kind] || 'info'} size=${12} />${KINDW[kind]}</span>`
            : rv ? html`<span class="dk rv"><${Icon} name="warn" size=${12} />${REVIEW[rv].word}</span>` : null}
          <span class="dh">${d.minutes ? (dayHref ? duration(d.minutes) : fmtHours(d.minutes) + 'h') : ''}${rv ? html`<span class="rv-sym">${REVIEW[rv].sym}</span>` : ''}</span>`;
        if (dayHref) {
          return html`<span role="gridcell" key=${s}><a class=${cls} href=${dayHref(s)} aria-current=${sel === s ? 'date' : null}
            onFocus=${() => preview(s)} onPointerEnter=${e => { if (e.pointerType === 'mouse') preview(s); }}
            title=${label} aria-label=${label + '. Open its entries'}>${inner}</a></span>`;
        }
        return html`<span role="gridcell" key=${s}><button type="button" class=${cls} aria-pressed=${sel === s ? 'true' : 'false'}
          aria-label=${label} onClick=${() => setParams({ day: sel === s ? '' : s })}>${inner}</button></span>`;
      })}</div>`)}
  </div>
  ${!dayHref && html`<div class="heatkey" aria-hidden="true">Less <i style="background:var(--heat-0)"></i><i style="background:var(--heat-1)"></i><i style="background:var(--heat-2)"></i><i style="background:var(--heat-3)"></i><i style="background:var(--heat-4)"></i> At or over the day's target</div>`}
  ${dayHref ? html`<p class="heatkey rv-key"><span><b class="rv-sym">?</b> Missing: ${REVIEW.missing.long}</span><span><b class="rv-sym">+</b> Partial: ${REVIEW.partial.long}</span>
    <span>Leave, half days and holidays are named in the day. Select a day to open its entries.</span></p>` : null}`;
}

export function WeekBars({ days }) {
  const weeks = {};
  days.forEach((d) => { const w = isoWeek(d.date); const x = weeks[w] || (weeks[w] = { m: 0, t: 0 }); x.m += d.minutes || 0; x.t += d.target || 0; });
  const ks = Object.keys(weeks).sort();
  if (!ks.length) return null;
  const max = Math.max(...ks.map((k) => Math.max(weeks[k].m, weeks[k].t)), 60);
  return html`<div class="bars" role="list" aria-label="Hours per week against the target">${ks.map((k) => html`<div class="bar-row" role="listitem" key=${k}>
    <span>${k.replace('-W', ' week ')}</span>
    <span class="bar-track" aria-hidden="true"><span class="fill" style=${{ width: (weeks[k].m / max) * 100 + '%' }}></span>${weeks[k].t ? html`<span class="target" style=${{ left: (weeks[k].t / max) * 100 + '%' }}></span>` : null}</span>
    <span class="num">${fmtHours(weeks[k].m)}h <span class="muted">/ ${fmtHours(weeks[k].t)}h</span></span></div>`)}</div>`;
}

// Mark a day: one inbox line, the same as /cg:log; the next background run (within about 5 minutes) applies it.
export function MarkDay({ d }) {
  const marked = ['leave', 'half_day', 'holiday', 'extra_workday'].indexOf(d.kind) >= 0;
  const weekend = d.kind === 'weekend' || d.kind === 'extra_workday';
  const opts = [['leave', 'Leave'], ['half-day', 'Half day'], ['holiday', 'Holiday']].concat(weekend ? [['workday', 'Extra workday']] : [])
    .concat(marked ? [['clear', 'Remove the mark']] : []);
  const [kind, setKind] = useState(marked ? 'clear' : 'leave');
  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState('');
  const id = 'mark-' + d.date;
  const save = (e) => {
    e.preventDefault();
    setBusy(true);
    runAction('calendar-mark', { day: d.date, kind, name }).then((r) => { setDone(r.line); toast('Added to inbox.md: ' + r.line, 'ok'); },
      (err) => toast(err.message, 'bad')).finally(() => setBusy(false));
  };
  return html`<form class="markday" onSubmit=${save}><label for=${id}>Mark this day</label>
    <div class="btnline"><select id=${id} value=${kind} onChange=${(e) => setKind(e.currentTarget.value)}>${opts.map((o) => html`<option key=${o[0]} value=${o[0]}>${o[1]}</option>`)}</select>
      ${kind === 'holiday' ? html`<input type="text" aria-label="Holiday name (optional)" placeholder="Name (optional)" maxlength="60" value=${name} onInput=${(e) => setName(e.currentTarget.value)} />` : null}
      <button type="submit" class="btn" disabled=${busy}>${busy ? 'Saving…' : 'Save'}</button></div>
    <p class="muted small" aria-live="polite">${done ? 'Added “' + done + '”; it shows here after the next background run (within about 5 minutes).' : 'Adds one line to inbox.md, the same as /cg:log. A sent day gets a corrected message.'}</p></form>`;
}

export function DayPanel({ d }) {
  if (!d) return html`<${Empty} title="Pick a day" icon="day">Select a day in the calendar to see its tickets.</${Empty}>`;
  const ks = Object.keys(d.tickets || {}).sort((a, b) => d.tickets[b] - d.tickets[a]);
  return html`<div class="card"><h3>${fmtDay(d.date)}${d.kind && d.kind !== 'workday' ? html`<${Status} kind=${KINDI[d.kind] || 'off'}>${KINDW[d.kind] || d.kind}</${Status}>` : null}</h3>
    <p>${fmtMin(d.minutes)} recorded${d.target ? ' of ' + fmtMin(d.target) + ' target' : ''}${d.note ? ' · ' + d.note : ''}</p>
    ${ks.length ? html`<ul class="other-list" style="margin-top:12px">${ks.map((k) => html`<li key=${k}><span>${k ? html`<${TicketLink} k=${k} />` : 'Other work'}</span><span>${fmtMin(d.tickets[k])}</span></li>`)}</ul>` : null}
    <p style="margin-top:12px"><a class="btn" href=${href('worklog', '', { date: d.date })}><${Icon} name="day" size=${16} />Open this day</a></p>
    <${MarkDay} key=${d.date + d.kind} d=${d} /></div>`;
}

export function PerTicket({ period }) {
  const res = useApi('/api/timesheet?period=' + period);
  return html`<section class="sec" aria-labelledby="sec-pt"><div class="sec-head"><h2 id="sec-pt">Hours per ticket</h2><span class="grow"></span>
    <div class="seg" role="group" aria-label="Group by">${[['week', 'By ISO week'], ['month', 'By month']].map(([v, l]) => html`<button key=${v} type="button" aria-pressed=${period === v ? 'true' : 'false'} onClick=${() => setParams({ period: v === 'week' ? '' : v })}>${l}</button>`)}</div>
    <a class="btn" href=${'/api/timesheet.csv?period=' + period} download><${Icon} name="download" size=${16} />Download CSV</a></div>
    <${Load} res=${res} lines=${6}>${(d) => {
      if (!d.periods.length) return html`<${Empty} title="No days recorded yet" icon="timesheet" />`;
      const ps = d.periods.slice().reverse();
      const grand = ps.reduce((a, p) => a + (d.totals[p] || 0), 0);
      return html`<${Scroll} label="Hours per ticket table"><table><caption class="sr">Hours per ticket per ${period}</caption>
        <thead><tr><th scope="col">Ticket</th><th scope="col" class="hide-sm">Title</th>${ps.map((p) => html`<th scope="col" class="num" key=${p}>${p}</th>`)}<th scope="col" class="num">Total</th></tr></thead>
        <tbody>${d.rows.map((r) => html`<tr key=${r.ticket || 'other'}><td>${r.ticket ? html`<${TicketLink} k=${r.ticket} />` : html`<span class="muted">No ticket</span>`}</td><td class="hide-sm">${r.title || ''}</td>
          ${ps.map((p) => html`<td class="num" key=${p}>${r.minutes[p] ? fmtMin(r.minutes[p]) : html`<span class="muted" aria-label="none">·</span>`}</td>`)}<td class="num"><strong>${fmtMin(r.total)}</strong></td></tr>`)}</tbody>
        <tfoot><tr><td>Total</td><td class="hide-sm"></td>${ps.map((p) => html`<td class="num" key=${p}>${fmtMin(d.totals[p] || 0)}</td>`)}<td class="num">${fmtMin(grand)}</td></tr></tfoot></table></${Scroll}>`;
    }}</${Load}></section>`;
}

// The month of ?month=YYYY-MM, else of ?date=YYYY-MM-DD, else the current month.
export function monthOf(params) {
  if (/^\d{4}-(0[1-9]|1[0-2])$/.test(params.month || '')) return params.month;
  if (/^\d{4}-\d{2}-\d{2}$/.test(params.date || '')) return params.date.slice(0, 7);
  const now = new Date();
  return now.getFullYear() + '-' + pad(now.getMonth() + 1);
}

export function MonthNav({ ym }) {
  return html`<div class="month-actions"><button type="button" class="btn quiet" onClick=${() => setParams({ month: shiftMonth(ym, -1), day: '' })} aria-label="Previous month"><${Icon} name="left" />${monthName(shiftMonth(ym, -1))}</button>
      <button type="button" class="btn quiet" onClick=${() => setParams({ month: shiftMonth(ym, 1), day: '' })} aria-label="Next month">${monthName(shiftMonth(ym, 1))}<${Icon} name="right" /></button></div>`;
}

// Hours per ticket across weeks or months, folded in the Worklog's week and month: read only once the fold opens (a
// ?period= bookmark opens it), so the period view's first screen asks only for its own days.
function PerTicketFold({ open, period, summary }) {
  const [shown, setShown] = useState(open);
  return html`<details class="more month-notes" open=${open} onToggle=${(e) => { if (e.currentTarget.open) setShown(true); }}><summary>${summary}</summary>
    ${shown ? html`<${PerTicket} period=${period} />` : null}</details>`;
}

// The days that need review in a month or week (see reviewOf), newest first, each opening its entries.
function NeedsReview({ days, today, dayHref, period }) {
  const [expanded, setExpanded] = useState(false);
  const list = days.filter((d) => reviewOf(d, today)).sort((a, b) => (a.date < b.date ? 1 : -1));
  return html`<section class="sec wl-review" aria-labelledby="sec-review"><div class="sec-head"><h2 id="sec-review">Needs review</h2>
      <p class="sub">${list.length ? plural(list.length, 'working day') + ' this ' + period : 'Past working days with missing or partial time'}</p></div>
    ${list.length ? html`<ul class="rlist">${(expanded ? list : list.slice(0, 3)).map((d) => { const rv = REVIEW[reviewOf(d, today)]; return html`<li key=${d.date}><a href=${dayHref(d.date)}>
      <span class="sw"></span><span><span class="k">${fmtDay(d.date, true)}</span><span class="t"><b class="rv-sym" aria-hidden="true">${rv.sym}</b> ${rv.word}<span class="sr">: ${rv.long}</span></span></span>
      <span class="m">${d.minutes ? fmtMin(d.minutes) : '—'}</span></a></li>`; })}</ul>
      ${list.length > 3 ? html`<button class="btn quiet" aria-expanded=${String(expanded)} onClick=${() => setExpanded(!expanded)}>
        ${expanded ? 'Show fewer days' : 'Review all ' + list.length + ' days'}</button>` : null}`
      : html`<p class="muted small">No past working day this ${period} is missing time or under three quarters of its target.</p>`}</section>`;
}

function HistoryLink({ date }) {
  return html`<a class="h-link" href=${'#/history' + (date ? '?date=' + date : '')}>
    ${!date && html`<${Icon} name="history" size=${16} />`}
    ${date ? 'View history' : 'View completed work and milestones'}<${Icon} name=${date ? 'right' : 'arrow'} size=${16} /></a>`;
}

function duration(minutes) { return fmtMin(minutes).replace(/ 00m$/, ''); }

// Both previews are derived from the period response. Moving across the grid never fetches a day.
function breakdown(days) {
  const totals = new Map();
  let other = 0;
  for (const d of days) {
    const rows = Object.entries(d.tickets || {});
    for (const [key, m] of rows) totals.set(key, (totals.get(key) || 0) + m);
    other += Math.max(0, d.minutes - rows.reduce((sum, [, m]) => sum + m, 0));
  }
  const rows = [...totals].sort((a, b) => b[1] - a[1]);
  if (other) rows.push(['', other]);
  return rows;
}

function SelectedDate({ day, dayHref, edit }) {
  if (!day) return null;
  const date = day.date;
  const [weekday, ...label] = fmtDay(date).split(' ');
  return html`<section class="selected-date" aria-labelledby="sec-sel">
    <span class="h-label">${weekday}</span><h2 id="sec-sel">${label.join(' ')}</h2>
    <span>${duration(day.minutes)} recorded</span>
    ${day.overlap_unknown && html`<span>Original amounts retained. Manual overlap is unknown.</span>`}
    ${day.conflict_minutes > 0 && html`<span>Conflicting manual entries need review.</span>`}
    ${day.note && html`<span>${day.note}</span>`}
    <div class="day-split">${breakdown([day]).map(([key, m]) => html`<div key=${key}>
      ${key ? html`<${TicketLink} k=${key} />` : 'Unassigned'}<span>${duration(m)}</span></div>`)}</div>
    <a class="btn primary" href=${dayHref(date)}>Open day<${Icon} name="arrow" size=${16} /></a>
    <a class="h-link" href=${href('worklog', '', { view: 'week', date: weekStart(date) })}>View week<${Icon} name="right" size=${16} /></a>
    ${edit && html`<${MarkDay} key=${date + day.kind} d=${day} />`}
  </section>`;
}

function MonthGrid({ days, ym, sel, today, dayHref }) {
  const [preview, setPreview] = useState('');
  const day = days.find(d => d.date === (preview || sel || today))
    || days.slice().reverse().find(d => d.minutes) || days[0];
  return html`<div class="h-month">
    <section aria-label=${monthName(ym)}><${Heatmap} ym=${ym} days=${days} sel=${day?.date}
      dayHref=${dayHref} today=${today} preview=${sel ? () => {} : setPreview} /></section>
    <${SelectedDate} day=${day} dayHref=${dayHref} edit=${!!sel} />
  </div>`;
}

// History's activity calendar, folded into the Worklog's month as its second measure: commits, PRs and completed
// tickets per day from /api/progress/calendar, "?" not known and "+" partly collected; each day opens its entries.
function activityLabel(c) {
  const head = fmtDay(c.date) + (c.kind && c.kind !== 'workday' ? ', ' + (KINDW[c.kind] || c.kind) : '');
  if (c.activity == null) return head + ': not known (outside the collected history or no source)';
  if (!c.activity) return head + ': no commits or PRs recorded';
  const parts = [];
  if (c.commits) parts.push(plural(c.commits, 'commit'));
  if (c.prs_raised) parts.push(plural(c.prs_raised, 'PR') + ' raised');
  if (c.prs_merged) parts.push(plural(c.prs_merged, 'PR') + ' merged');
  if (c.tickets_completed) parts.push(plural(c.tickets_completed, 'ticket') + ' completed');
  return head + ': ' + plural(c.activity, 'activity event') + ' (' + parts.join(', ') + ')' + (c.status === 'partial' ? ', partly collected' : '');
}
export function ActivityCalendar({ ym, dayHref, sel }) {
  const res = useApi('/api/progress/calendar?month=' + ym);
  return html`<${Load} res=${res} lines=${5}>${(cal) => html`<div class="heat pcal" role="grid" aria-label=${'Commits, PRs and completed tickets per day in ' + monthName(cal.month)}>
      <div role="row" style="display:contents"><span role="columnheader" class="wd"><span class="sr">Week</span></span>${WDS.map((w) => html`<span role="columnheader" class="wd" key=${w}>${w}</span>`)}</div>
      ${cal.weeks.map((wk, i) => html`<div role="row" style="display:contents" key=${i}><span role="rowheader" class="wk">${wk.find(Boolean) ? isoWeek(wk.find(Boolean).date).slice(6) : ''}</span>
        ${wk.map((c, j) => !c ? html`<span role="gridcell" class="dcell out" key=${'x' + j}></span>`
          : html`<span role="gridcell" key=${c.date}><a class=${'dcell' + (c.level ? ' h' + c.level : '') + (c.activity == null ? ' unknown' : '') + (c.kind === 'weekend' || c.kind === 'leave' || c.kind === 'holiday' ? ' weekend' : '')}
            href=${dayHref(c.date)} aria-current=${sel === c.date ? 'date' : null} aria-label=${activityLabel(c) + '. Open its entries'}>
            <span class="dn">${parseDay(c.date).getDate()}</span>
            ${c.kind && ['leave', 'holiday', 'half_day'].indexOf(c.kind) >= 0 ? html`<span class="dk">${KINDW[c.kind]}</span>` : null}
            <span class="dh">${c.activity == null ? '?' : String(c.activity) + (c.status === 'partial' ? '+' : '')}</span></a></span>`)}</div>`)}
    </div>
    <details class="more"><summary>What the numbers mean</summary><p class="heatkey">Commits, PRs and completed tickets per day: a count, not a score. Each day shows its count of distinct activity events; “?” is not known (before the collected history, or a source that isn’t set up) and “+” partly collected (the count may be higher). Days off are striped; nothing is expected on them. <a href="#/progress">My progress</a> has each day’s numbers with their definitions.</p></details>`}</${Load}>`;
}

// Everything the month shows under its heading: totals, the month calendar (hours against each day's target, or
// commits and PRs with ?measure=activity) with its CSV, the days that need review, the selected day (?day=), the
// weeks, days off and hours per ticket. p / n move a month while it is on screen. With dayHref (the Worklog) each day
// opens its entries; without it (the standalone Timesheet page) a day is selected in place.
export function TimesheetMonth({ route, ym, dayHref, selHref }) {
  const [from, to] = monthRange(ym);
  const res = useApi('/api/calendar?from=' + from + '&to=' + to);
  const sel = route.params.day || '';
  const today = isoDay(new Date());
  const [ptOpen] = useState(!!route.params.period);  // a bookmark with ?period= opens the per-ticket fold once
  const measure = dayHref && route.params.measure === 'activity' ? 'activity' : 'hours';
  useEffect(() => {
    pageKeys.set({ p: { label: 'Previous month', run: () => setParams({ month: shiftMonth(ym, -1), day: '' }) }, n: { label: 'Next month', run: () => setParams({ month: shiftMonth(ym, 1), day: '' }) } });
    return () => pageKeys.set({});
  }, [ym]);
  const days = (res.data && res.data.days) || [];
  const tot = useMemo(() => {
    const t = { m: 0, target: 0, worked: 0, off: [], review: 0 };
    days.forEach((d) => { t.m += d.minutes || 0; t.target += d.target || 0; if (d.minutes) t.worked++; if (['leave', 'half_day', 'holiday', 'extra_workday'].indexOf(d.kind) >= 0) t.off.push(d); if (reviewOf(d, today)) t.review++; });
    return t;
  }, [days]);
  const link = selHref || ((day) => '#/timesheet?month=' + ym + '&day=' + day);
  const rail = html`<div class="daynav" style="margin:0 0 12px"><button type="button" class="btn icon" onClick=${() => setParams({ month: shiftMonth(ym, -1), day: '' })} aria-label="Previous month"><${Icon} name="left" /></button>
      <h2 style="margin:0" aria-live="polite">${monthName(ym)}</h2>
      <button type="button" class="btn icon" onClick=${() => setParams({ month: shiftMonth(ym, 1), day: '' })} aria-label="Next month"><${Icon} name="right" /></button></div>
    <dl class="kv"><dt>Recorded</dt><dd>${fmtMin(tot.m)}</dd><dt>Target</dt><dd>${fmtMin(tot.target)}</dd><dt>Days with work</dt><dd>${tot.worked}</dd>
      <dt>Hours per day</dt><dd>${res.data ? res.data.hours_per_day : '—'}</dd></dl>
    <h2 style="margin-top:20px">Days off and extra days</h2>
    ${tot.off.length ? html`<ul class="rlist">${tot.off.map((d) => html`<li key=${d.date}><a href=${link(d.date)} aria-current=${sel === d.date ? 'true' : null}
      onClick=${(e) => { e.preventDefault(); setParams({ day: d.date }); }}><span class="sw"></span><span><span class="k">${fmtDay(d.date, true)}</span><span class="t">${KINDW[d.kind]}${d.note ? ' · ' + d.note : ''}</span></span><span class="m"></span></a></li>`)}</ul>`
      : html`<p class="muted small">None this month.</p>`}
    <p class="muted small" style="margin-top:16px">${dayHref ? 'Select a day off to see it and change its mark; mark any day from its entries (Mark this day).' : 'Select a day to mark leave, a half day or a holiday.'}</p>`;
  const perTicket = html`<${PerTicket} period=${route.params.period === 'month' ? 'month' : 'week'} />`;
  if (!dayHref) {
    return html`
      <div class="day-total"><div><span class="tracked-total">${fmtMin(tot.m)}</span><span class="total-target">of ${fmtMin(tot.target)}</span></div><p>${tot.worked} days with recorded work</p></div>
      <${Load} res=${res} lines=${8}>${() => html`<div class="two month-layout">
        <section class="sec" aria-labelledby="sec-heat"><div class="sec-head"><h2 id="sec-heat">Month</h2><p class="sub">Darker means closer to the day's target</p></div><${Heatmap} ym=${ym} days=${days} sel=${sel} /></section>
        <div><section class="sec" aria-labelledby="sec-sel"><h2 id="sec-sel" class="sr">Selected day</h2><${DayPanel} d=${days.find((d) => d.date === sel)} /></section>
          <details class="more weekly-bars"><summary>Weekly totals</summary><section class="sec" aria-labelledby="sec-wk"><div class="sec-head"><h2 id="sec-wk">Weeks</h2><p class="sub">Bar is recorded time; the line is the target</p></div><${WeekBars} days=${days} /></section></details></div></div>`}</${Load}>
      <details class="more month-notes"><summary>Month totals and days off</summary>${rail}</details>
      ${perTicket}`;
  }
  const seg = html`<div class="seg" role="group" aria-label="Show per day">${[['hours', 'Hours'], ['activity', 'Commits and PRs']].map(([v, l]) => html`<button key=${v} type="button"
    aria-pressed=${measure === v ? 'true' : 'false'} onClick=${() => setParams({ measure: v === 'hours' ? '' : v })}>${l}</button>`)}</div>`;
  return html`
    <${Load} res=${res} lines=${8}>${() => html`
      ${measure === 'hours' ? html`<${MonthGrid} key=${ym + sel} ym=${ym} days=${days} sel=${sel} today=${today} dayHref=${dayHref} />`
        : html`<${ActivityCalendar} ym=${ym} dayHref=${dayHref} sel=${sel} />`}
      <${HistoryLink} date="" />
      <div class="day-total period-details">
        <h2 id="sec-heat">${monthName(ym)}</h2>${seg}
        <p>${duration(tot.m)} recorded of ${duration(tot.target)} · ${plural(tot.worked, 'day')} with recorded work</p>
      </div>
      <${NeedsReview} key=${ym} days=${days} today=${today} dayHref=${dayHref} period="month" />
      <details class="more weekly-bars"><summary>Weekly totals</summary><section class="sec" aria-labelledby="sec-wk"><div class="sec-head"><h2 id="sec-wk">Weeks</h2><p class="sub">Bar is recorded time; the line is the target</p></div><${WeekBars} days=${days} /></section></details>`}</${Load}>
    <details class="more month-notes"><summary>Month totals and days off</summary>${rail}</details>
    <${PerTicketFold} open=${ptOpen} period=${route.params.period === 'month' ? 'month' : 'week'} summary="Hours per ticket, by week or month" />`;
}

// Monday of the week that holds the day.
export function weekStart(day) { return addDays(day, -((parseDay(day).getDay() + 6) % 7)); }

export function WeekNav({ start }) {
  return html`<div class="month-actions"><button type="button" class="btn quiet" onClick=${() => setParams({ date: addDays(start, -7), day: '' })}><${Icon} name="left" />Previous week</button>
      <button type="button" class="btn quiet" onClick=${() => setParams({ date: addDays(start, 7), day: '' })}>Next week<${Icon} name="right" /></button></div>`;
}

// Where the week's time went: each ticket's time per day and in total (time without a ticket on its own row), each
// day's column heading opening its entries, and the week's CSV placed with it.
function WeekTickets({ days, titles, start, dayHref }) {
  const per = {};
  days.forEach((d) => Object.keys(d.tickets || {}).forEach((k) => { per[k] = (per[k] || 0) + d.tickets[k]; }));
  const other = days.map((d) => Math.max(0, (d.minutes || 0) - Object.values(d.tickets || {}).reduce((a, b) => a + b, 0)));
  const keys = Object.keys(per).sort((a, b) => per[b] - per[a] || (a < b ? -1 : 1));
  const otherTotal = other.reduce((a, b) => a + b, 0);
  const total = days.reduce((a, d) => a + (d.minutes || 0), 0);
  const week = isoWeek(start);
  const cell = (m) => m ? fmtMin(m) : html`<span class="muted" aria-label="none">·</span>`;
  return html`<section class="sec wl-week-tickets" aria-labelledby="sec-wt"><div class="sec-head"><h2 id="sec-wt">Where the time went</h2><p class="sub">By ticket and by day</p><span class="grow"></span>
      <a class="btn" href=${'/api/timesheet.csv?period=week&key=' + week} download><${Icon} name="download" size=${16} />Download CSV<span class="sr"> for ${week.replace('-W', ' week ')}</span></a></div>
    ${keys.length || otherTotal ? html`<${Scroll} label="Time per ticket and day"><table><caption class="sr">Time per ticket for each day of ${week.replace('-W', ' week ')}</caption>
      <thead><tr><th scope="col">Ticket</th><th scope="col" class="hide-sm">Title</th>${days.map((d) => html`<th scope="col" class="num" key=${d.date}><a href=${dayHref(d.date)} aria-label=${'Open the entries of ' + fmtDay(d.date)}>${fmtDay(d.date, true).replace(/ \S+$/, '')}</a></th>`)}<th scope="col" class="num">Total</th></tr></thead>
      <tbody>${keys.map((k) => html`<tr key=${k}><td><${TicketLink} k=${k} /></td><td class="hide-sm">${(titles || {})[k] || ''}</td>${days.map((d) => html`<td class="num" key=${d.date}>${cell((d.tickets || {})[k])}</td>`)}<td class="num"><strong>${fmtMin(per[k])}</strong></td></tr>`)}
        ${otherTotal ? html`<tr><td><span class="muted">No ticket</span></td><td class="hide-sm">Other work</td>${other.map((m, i) => html`<td class="num" key=${i}>${cell(m)}</td>`)}<td class="num"><strong>${fmtMin(otherTotal)}</strong></td></tr>` : null}</tbody>
      <tfoot><tr><td>Total</td><td class="hide-sm"></td>${days.map((d) => html`<td class="num" key=${d.date}>${fmtMin(d.minutes || 0)}</td>`)}<td class="num">${fmtMin(total)}</td></tr></tfoot></table></${Scroll}>`
      : html`<${Empty} title="Nothing recorded this week" icon="timesheet">Time appears here as you work with Claude Code or log it with /cg:log.</${Empty}>`}</section>`;
}

// One ISO week with live daily totals, ticket shares and a detailed CSV breakdown.
export function TimesheetWeek({ route, start, dayHref }) {
  const end = addDays(start, 6);
  const res = useApi('/api/calendar?from=' + start + '&to=' + end);
  const sel = route.params.day || '';
  const today = isoDay(new Date());
  const [ptOpen] = useState(!!route.params.period);
  useEffect(() => {
    pageKeys.set({ p: { label: 'Previous week', run: () => setParams({ date: addDays(start, -7), day: '' }) }, n: { label: 'Next week', run: () => setParams({ date: addDays(start, 7), day: '' }) } });
    return () => pageKeys.set({});
  }, [start]);
  const days = (res.data && res.data.days) || [];
  const minutes = days.reduce((sum, d) => sum + (d.minutes || 0), 0);
  const totals = breakdown(days);
  const other = totals.find(([key]) => !key);
  const visible = days.filter(d => d.date <= today || d.minutes);
  const shown = visible.length ? visible : days;
  const weekdays = shown.map(d => fmtDay(d.date).split(' ')[0]);
  return html`<${Load} res=${res} lines=${6}>${c => html`
    <div class="day-total week-heading"><h2>${duration(minutes)} recorded</h2><${HistoryLink} date=${start} /></div>
    <p class="week-note">${weekdays.length > 1 ? weekdays[0] + ' to ' + weekdays[weekdays.length - 1] : weekdays[0] || 'No days recorded'}${other ? ' · Includes ' + duration(other[1]) + ' without a ticket' : ''}</p>
    <ul class="week-days hour-bars">${shown.map(d => {
      const rv = reviewOf(d, today);
      const desc = [KINDW[d.kind], d.note, rv && REVIEW[rv].word, d.target && 'Target ' + duration(d.target)].filter(Boolean).join(' · ');
      return html`<li key=${d.date}><a class="week-day" href=${dayHref(d.date)} title=${desc}
        aria-current=${d.date === (sel || today) ? 'date' : null}>
        <span>${fmtDay(d.date, true).split(' ').slice(0, 2).join(' ')}<span class="sr"> ${desc}</span></span>
        <span class="h-track"><i style=${{ width: Math.min(100, 100 * d.minutes / (d.target || 480)) + '%' }}></i></span>
        <span class="hours">${d.minutes ? duration(d.minutes) : ['leave','holiday','half_day'].includes(d.kind) ? KINDW[d.kind] : '—'}</span>
        <${Icon} name="right" size=${16} /></a></li>`;
    })}</ul>
    <div class="h-section"><h2>Where the time went</h2><a class="h-link" href="#/tickets">View tickets<${Icon} name="right" size=${16} /></a></div>
    ${totals.map(([key, m]) => html`<a class="week-ticket" key=${key} href=${key ? href('tickets', key) : '#/inbox'}>
      <span>${key || 'No ticket'}</span>${key ? c.titles?.[key] || '' : 'Unassigned work'}
      <span class="hours">${duration(m)}</span><${Icon} name="right" size=${16} /></a>`)}
    ${sel && html`<${DayPanel} d=${days.find(d => d.date === sel)} />`}
    <details class="more week-breakdown"><summary>This week by ticket · Download CSV</summary>
      <${WeekTickets} days=${days} titles=${c.titles} start=${start} dayHref=${dayHref} />
      <${WeekBars} days=${days} /></details>
    <${PerTicketFold} open=${ptOpen} period=${route.params.period === 'month' ? 'month' : 'week'} summary="Hours per ticket, every week or month" />`}</${Load}>`;
}

export function TimesheetPage({ route }) {
  const ym = monthOf(route.params);
  useEffect(() => { document.title = 'Timesheet · Chitragupta'; }, []);
  return html`<${Desk} className="timesheet-desk">
    <${PageHead} title=${monthName(ym)} sub="Timesheet"><${MonthNav} ym=${ym} /></${PageHead}>
    <${TimesheetMonth} route=${route} ym=${ym} />
  </${Desk}>`;
}
