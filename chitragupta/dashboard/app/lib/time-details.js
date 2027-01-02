import { useState } from '/vendor/hooks.module.js';
import { html } from './html.js';
import { fmtMin, useApi } from './core.js';
import { Load } from './ui.js';

const types = { session: 'Session', local: 'Time only', gap: 'Capture gap', manual: 'Manual', jira: 'Jira check',
  bruno: 'Request estimate', commit: 'Commit estimate', comment: 'Jira comment estimate' };
const clock = s => s?.slice(11, 19);
const seconds = n => n % 60 ? [fmtMin(Math.floor(n / 60)), +(n % 60).toFixed(3) + 's'].join(' ') : fmtMin(n / 60);

function Timeline({ data, offset, move }) {
  const rows = data.blocks;
  if (!rows.length) return html`<p>No timed evidence on this page.</p>`;
  const start = Date.parse(rows[0].start), span = Math.max(1, ...rows.map(b => Date.parse(b.end) - start));
  return html`<h3>Activity timeline</h3>
    <p class="small muted">Each row shows its original window. Concurrent rows share time. Jira checks describe eligibility and add no minutes.</p>
    ${rows.map((b, i) => html`<details key=${offset + i} class="time-block" data-kind=${b.source}>
      <summary><span>${clock(b.start)} – ${clock(b.end)}</span>
        <span>${types[b.source]} ${b.ticket || (b.source === 'gap' ? '' : '· Unassigned')}</span>
        <strong>${seconds(b.seconds)}</strong>
        <span class="time-track" aria-hidden="true"><i style=${{ marginLeft: (Date.parse(b.start) - start) * 100 / span + '%',
          width: Math.min(100, b.seconds * 100000 / span) + '%' }}></i></span></summary>
      <p>${b.reason} · ${b.start.slice(0, 10)} ${b.start.slice(19)}
        ${b.repo && html`<br/>Repository ${b.repo}`}${b.branch && html`<br/>Branch ${b.branch}`}
        ${b.manual_seconds > 0 && html`<br/>${seconds(b.manual_seconds)} falls inside manual entries and is replaced there.`}
        ${b.overlap > 0 && html`<br/>${seconds(b.overlap)} overlaps earlier rows of this type.`}</p>
    </details>`)}
    <div class="time-pages"><button class="btn" disabled=${!offset} onClick=${() => move(Math.max(0, offset - 40))}>Previous blocks</button>
      <span>${offset + 1}–${offset + rows.length} of ${data.count}</span>
      <button class="btn" disabled=${data.next == null} onClick=${() => move(data.next)}>Next blocks</button></div>`;
}

function Calculation({ day, compare }) {
  const [offset, move] = useState(0);
  const res = useApi('/api/time-breakdown?day=' + day + '&offset=' + offset, { live: false });
  const metric = (name, value) => html`<div><dt>${name}</dt><dd>${value}</dd></div>`;
  const minutes = n => n == null ? 'Unavailable' : fmtMin(n);
  return html`<${Load} res=${res} lines=${4}>${d => html`
    <section class="time-info" aria-label="Time calculation">
      <h3>${fmtMin(d.captured)} recorded · ${fmtMin(d.combined)} with adjustments</h3>
      ${d.provisional && html`<p role="status">The day view shows ${fmtMin(d.provisional)} from local activity while the
        first daily record is pending. Period reports use saved records and manual entries.</p>`}
      ${d.retained && html`<p role="status">The available events do not reproduce the saved total. The timeline only shows retained evidence.</p>`}
      ${d.overlap_unknown && html`<p>Manual overlap is unknown. The period report keeps the original amounts.</p>`}
      ${d.first && html`<p>First event ${clock(d.first)} · Last event ${clock(d.last)}. Gaps over ${d.idle} minutes split a turn. Each part gets a ${d.tail}-minute allowance.</p>`}
      <dl>${metric('Session windows', seconds(d.raw_seconds))}${metric('Overlap removed', seconds(d.overlap_seconds))}
        ${metric('Unique session time', seconds(d.unique_seconds))}${metric('Gaps outside sessions', seconds(d.idle_seconds))}
        ${metric('Extra estimates', seconds(d.estimated_seconds))}${metric('Manual entries', fmtMin(d.manual))}
        ${metric('Overlap with or between manual entries', d.manual_overlap_seconds == null ? 'Unknown' : seconds(d.manual_overlap_seconds))}
        ${metric('Unassigned after adjustments', fmtMin(d.unassigned))}
        ${metric('Left to daily target', d.target ? fmtMin(d.left) : 'No target')}</dl>
      <p>Session windows already exclude gaps. Timed entries replace covered activity. ${d.untimed ? fmtMin(d.untimed) + ' has no start and is added separately.' : ''}
        Estimates can extend the worklog beyond the recorded sessions. They stay outside the period totals.</p>
      ${(d.conflict_minutes || d.manual_review) ? html`<p role="status">Overlapping manual entries need review.
        ${d.conflict_minutes ? fmtMin(d.conflict_minutes) + ' has conflicting tickets and stays unassigned.' : ''}
        Check the original entries, remove the incorrect line with <code>/cg:log untime:</code> and add the correction with <code>/cg:log time:</code>.</p>` : null}
      <button type="button" class="btn" onClick=${compare}>Review activity and adjustments</button>
      <h3>Adjusted time by ticket</h3><dl>${Object.entries(d.tickets).map(([k, m]) => metric(k, fmtMin(m)))}</dl>
      <h3>Jira review</h3>
      <dl>${metric('Eligible before deductions', minutes(d.eligible))}${metric('Already logged (cached)', minutes(d.logged))}
        ${d.receipted > 0 && metric('Protected by posted receipts', fmtMin(d.receipted))}
        ${metric('Pending or excluded before adjustments', minutes(d.held))}${metric('Rounding remainder', seconds(d.rounding_seconds))}
        ${metric('Remaining for review', minutes(d.remaining))}</dl>
      <p>Jira rounds down per ticket. Its checks can exclude activity, and posted or uncertain entries stay protected. Receipts can cover the same time as the cached Jira total. These amounts should never be added together. Posting still requires review and a fresh duplicate check.</p>
      <${Timeline} data=${d} offset=${offset} move=${move} />
    </section>`}</${Load}>`;
}

export function TimeDetails({ day, compare, expanded }) {
  const [open, setOpen] = useState(expanded);
  return html`<details class="more time-details" open=${open} onToggle=${e => setOpen(e.currentTarget.open)}>
    <summary>How was my time calculated?</summary>
    ${open && html`<${Calculation} day=${day} compare=${compare} />`}
  </details>`;
}
