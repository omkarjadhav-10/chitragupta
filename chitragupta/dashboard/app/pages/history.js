// History: looking back rather than at today. Weekly wins (a factual summary with links, copied with its coverage
// qualifications) and personal records, each with its definition, coverage and ties; a record is only held by a
// completely collected day, and a partly collected day that shows more is listed with it. A record's day opens that
// day in the Worklog. The activity calendar moved into the Worklog's month (one calendar with the hours); a link here
// opens it. #/history?date=YYYY-MM-DD picks the week; ?month=YYYY-MM the month that link opens.
import { useEffect } from '/vendor/hooks.module.js';
import { html } from '../lib/html.js';
import { useApi, setParams, fmtDay, fmtMin, monthName, plural, isoDay, addDays } from '../lib/core.js';
import { Load, Icon, Scene, PageHead, CopyButton, Markdown, Reveal } from '../lib/ui.js';
import { weekStart } from './timesheet.js';
import { Desk, pageKeys } from '../lib/shell.js';

const DAY_RE = /^\d{4}-\d{2}-\d{2}$/;
const MONTH_RE = /^\d{4}-(0[1-9]|1[0-2])$/;

function HistorySummary({ ym }) {
  const res = useApi('/api/history');
  return html`<${Load} res=${res} lines=${3}>${d => {
    const [year, month] = ym.split('-').map(Number);
    const months = Array.from({ length: 6 }, (_, i) => {
      const key = isoDay(new Date(year, month - 6 + i, 1)).slice(0, 7);
      return { key, count: d.months[key] || 0 };
    });
    const high = Math.max(1, ...months.map(m => m.count));
    return html`<section class="history-summary" aria-label="Ticket history">
      <div class="landscape totals"><${Scene} name="history" />
        <div class="totals-row">
          <div><strong>${plural(d.completed, 'ticket')}</strong>Completed${d.first ? ' since ' + monthName(d.first.slice(0, 7)) : ''}</div>
          <div><b>${fmtMin(d.minutes)}</b>Time recorded</div>
          <div><b>${plural(d.days, 'day')}</b>With activity</div>
        </div>
      </div>
      ${d.completed ? html`<div class="history-detail">
        <div><div class="h-section"><h2>Tickets completed</h2><a class="h-link" href="#/progress">My progress<${Icon} name="right" size=${16} /></a></div>
          <div class="month-bars">${months.map(m => html`<a key=${m.key} href=${'#/worklog?view=month&month=' + m.key}
            aria-label=${monthName(m.key) + ', ' + plural(m.count, 'completion') + ', open monthly worklog'}>
            ${m.count}<span style=${{ height: 2 + Math.round(70 * m.count / high) + 'px' }}></span>${monthName(m.key).slice(0, 3)}</a>`)}
          </div>
        </div>
        <div><div class="h-section"><h2>Recently completed</h2><a class="h-link" href="#/search">Search archive<${Icon} name="right" size=${16} /></a></div>
          ${d.recent.map(t => html`<a class="context-row" key=${t.key} href=${'#/tickets/' + encodeURIComponent(t.key)}>
            <${Icon} name="ok" size=${24} /><span>${t.title}<small>${t.key}</small></span>${fmtDay(t.day, true).slice(4)}<${Icon} name="right" size=${16} /></a>`)}
        </div>
      </div>` : null}
      <details class="more"><summary>How totals are counted</summary>
        <p>Time and active days come from recorded ticket sessions${d.first ? ' since ' + fmtDay(d.first) : ''}. Unassigned time is excluded.
        Completions need a dated Done status and evidence of your contribution, assignment or inclusion in your profile.</p>
      </details>
    </section>`;
  }}</${Load}>`;
}

function Wins({ day }) {
  const res = useApi('/api/progress/wins' + (day ? '?date=' + day : ''));
  return html`<section class="sec" aria-labelledby="sec-wins"><div class="sec-head"><h2 id="sec-wins">Weekly wins</h2>
      <p class="sub">${res.data ? fmtDay(res.data.start, true) + ' to ' + fmtDay(res.data.end, true) : 'This week'}</p>
      <span class="grow"></span>${res.data ? html`<${CopyButton} text=${res.data.copy_text} label="Copy the summary" what="the weekly wins (emails and ids left out)" />` : null}</div>
    <${Load} res=${res} lines=${4}>${(w) => html`<div class="pwins"><${Markdown} text=${w.markdown} /></div>`}</${Load}></section>`;
}

// The activity calendar now lives in the Worklog's month (pages/timesheet.js ActivityCalendar, "Commits and PRs"), one
// calendar with the hours and leave; History keeps a link to it, and ?month= still names the month it opens.
function CalendarMoved({ ym }) {
  const to = '#/worklog?view=month&month=' + ym + '&measure=activity';
  return html`<p class="related-links"><a href=${to}>Activity calendar · ${monthName(ym)}</a></p>`;
}

function Records() {
  const res = useApi('/api/progress/records');
  return html`<section class="sec" aria-labelledby="sec-rec"><div class="sec-head"><h2 id="sec-rec">Personal records</h2>
      <p class="sub">Your best days</p></div>
    <${Load} res=${res} lines=${4}>${(r) => html`<ul class="precords">${r.records.map((x) => html`<li key=${x.id}>
      <h3>${x.label}</h3>
      ${x.value ? html`<p class="ptile-v">${x.value}</p>
        <p class="small"><a href=${'#/worklog?date=' + x.date} aria-label=${'Open the worklog of ' + fmtDay(x.date)}>${fmtDay(x.date, true)}</a>${x.ties ? ' · tied with ' + plural(x.ties, 'other day') : ''}</p>
        ${x.breakdown ? html`<p class="small muted">${plural(x.breakdown.commits || 0, 'commit')} · ${x.breakdown.prs_raised || 0} raised · ${x.breakdown.prs_merged || 0} merged${x.breakdown.tickets_completed ? ' · ' + plural(x.breakdown.tickets_completed, 'ticket') + ' completed' : ''}</p>` : null}`
        : html`<p class="small muted">${x.why || 'None yet'}</p>`}
      ${(x.partial_days || []).length ? html`<p class="small"><span class="status warn quiet">Not a record:</span> ${x.partial_days.map((p) => fmtDay(p.date, true) + ' shows at least ' + p.value + ' but was partly collected').join('; ')}</p>` : null}
      <details class="more"><summary>How this is counted</summary><p class="small muted">${x.coverage}</p>${x.definition ? html`<p class="small">${x.definition}</p>` : null}
        ${r.coverage ? html`<p class="small muted">Only completely collected days ${r.coverage.label} count; the earliest day wins a tie.</p>` : null}</details></li>`)}</ul>`}</${Load}></section>`;
}

export function HistoryPage({ route }) {
  const day = DAY_RE.test(route.params.date || '') ? route.params.date : '';
  const today = isoDay(new Date());
  const ym = MONTH_RE.test(route.params.month || '') ? route.params.month : (day || today).slice(0, 7);
  useEffect(() => { document.title = 'History · Chitragupta'; }, []);
  useEffect(() => {  // p / n move the weekly wins a week
    const start = weekStart(day || today);
    pageKeys.set({ p: { label: 'Previous week', run: () => setParams({ date: addDays(start, -7), month: '' }) },
      n: { label: 'Next week', run: () => setParams({ date: addDays(start, 7) > today ? '' : addDays(start, 7), month: '' }) } });
    return () => pageKeys.set({});
  }, [day]);
  return html`<${Desk} className="history-desk">
    <${PageHead} title="History">
      <a class="btn" href="#/history"><${Icon} name="day" size=${16} />All time</a>
    </${PageHead}>
    <${HistorySummary} ym=${ym} />
    <div class="btnline">
      <button class="btn" onClick=${() => setParams({ date: addDays(weekStart(day || today), -7), month: '' })}>Previous week</button>
      ${day && weekStart(day) !== weekStart(today) ? html`<button class="btn" onClick=${() => setParams({ date: '', month: '' })}>This week</button>
        <button class="btn" onClick=${() => setParams({ date: addDays(weekStart(day), 7), month: '' })}>Next week</button>` : null}
    </div>
    <${Wins} day=${day} />
    <${Reveal} label="Personal records" className="history-records"><${Records} /></${Reveal}>
    <${CalendarMoved} ym=${ym} />
  </${Desk}>`;
}
