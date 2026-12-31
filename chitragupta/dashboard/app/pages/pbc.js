// Review a period without loading the daily page, worklogs or private reflections.
import { useState, useEffect } from '/vendor/hooks.module.js';
import { html } from '../lib/html.js';
import { href, setParams, useApi, runAction, toast, plural } from '../lib/core.js';
import { CopyButton, Dialog, Icon, Load, PageHead, Reveal, Scroll, TicketLink } from '../lib/ui.js';
import { Desk } from '../lib/shell.js';

const periods = { month: 'Month to date', quarter: 'Quarter to date', year: 'Year to date',
  '90': 'Last 90 days', '365': 'Last 365 days', custom: 'Custom dates' };
const metrics = { tickets_completed: 'Tickets completed', prs_merged: 'PRs merged', prs_raised: 'PRs raised', commits: 'Authored commits' };
const dayLink = date => href('progress', '', { date });
const order = ['month', 'quarter', 'year', '90', '365', 'custom'];

function Range({ report, period }) {
  const [start, setStart] = useState(report.start);
  const [end, setEnd] = useState(report.end);
  const [choice, choose] = useState(period);
  const [error, setError] = useState('');
  const apply = e => {
    e.preventDefault();
    if (end < start || (Date.parse(end) - Date.parse(start)) / 86400000 >= 366) {
      setError('Choose a range of 1 to 366 days, with the start first.');
      return;
    }
    setError('');
    setParams({ period: 'custom', from: start, to: end });
  };
  const change = e => {
    const value = e.currentTarget.value;
    choose(value);
    setError('');
    if (value !== 'custom') setParams({ period: value, from: '', to: '' });
  };
  return html`<form class="pbc-range" onSubmit=${apply}>
    <label>Review period<select value=${choice} onChange=${change}>
      ${order.map(k => html`<option key=${k} value=${k}>${periods[k]}</option>`)}</select></label>
    ${choice === 'custom' ? html`
      <label>From<input type="date" required max=${report.today} value=${start} onInput=${e => setStart(e.currentTarget.value)} /></label>
      <label>To<input type="date" required max=${report.today} value=${end} onInput=${e => setEnd(e.currentTarget.value)} /></label>
      <button class="btn" type="submit">Apply dates</button>` : null}
    ${error ? html`<p class="field-err" role="alert">${error}</p>` : null}
    <button type="button" class="btn primary pbc-jump" onClick=${() => {
      const title = document.getElementById('pbc-preview');
      title.focus();
      title.scrollIntoView({ block: 'start' });
    }}>Review summary</button>
  </form>`;
}

function count(metric) {
  if (metric.value == null) return 'Unknown';
  return String(metric.value) + (['partial', 'stale'].includes(metric.status) ? '+' : '');
}

function Totals({ report: r }) {
  const gaps = Object.keys(metrics).filter(k => r.totals[k].complete_days < r.days);
  return html`<section class="pbc-overview" aria-label="Recorded contributions">
    <dl class="pbc-totals">${Object.entries(metrics).map(([k, label]) => html`<div key=${k}>
      <dt>${label}</dt><dd>${count(r.totals[k])}
        ${['partial', 'stale'].includes(r.totals[k].status) ? html`<span>${r.totals[k].status}</span>` : null}</dd>
    </div>`)}</dl>
    ${r.start < r.coverage.start ? html`<p class="small pbc-warning">The Git import window starts on ${r.coverage.start}.
      For an annual review, check the tracking start and import up to 365 days in <a href="#/profile?section=prefs">Profile preferences</a>.</p>` : null}
    ${gaps.length ? html`<p class="small muted">A plus sign means at least that many. Unknown means no usable history. <a href="#/profile?section=tracking">Check tracking</a></p>` : null}
    <${Reveal} label="Monthly breakdown and coverage" hint=${plural(r.months.length, 'month')}>
      <${Scroll} label="Monthly totals"><table>
        <thead><tr><th scope="col">Month</th>${Object.values(metrics).map(label => html`<th scope="col" class="num">${label}</th>`)}</tr></thead>
        <tbody>${r.months.map(m => html`<tr key=${m.month}><th scope="row">${m.month}</th>
          ${Object.keys(metrics).map(k => html`<td class="num">${count(m.totals[k])}</td>`)}</tr>`)}</tbody>
      </table></${Scroll}>
      <p class="small">A ticket that was reopened and completed again counts once per period. Monthly totals can overlap.
        Only confirmed PR authors count. A merge does not establish deployment.</p>
      <ul class="small">${Object.entries(metrics).map(([k, label]) => html`<li>${label} · ${r.totals[k].complete_days} of ${r.days} days fully covered</li>`)}</ul>
      <p class="small muted">Jira needs a recorded transition to Done while the ticket was yours. Commit totals exclude co-author-only changes.</p>
    </${Reveal}>
  </section>`;
}

function NoteForm({ report, note, finish, close }) {
  const [draft, setDraft] = useState(note);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [remove, confirm] = useState(false);
  const edit = key => e => setDraft({ ...draft, [key]: e.currentTarget.value });
  const save = async op => {
    setBusy(true);
    try {
      await runAction('pbc-note', { ...draft, op });
      toast(op === 'remove' ? 'Impact note removed' : 'Impact note saved', 'ok');
      finish();
    } catch (e) { setError(e.message); setBusy(false); }
  };
  return html`<${Dialog} open title=${note.id ? 'Edit impact note' : 'Add impact note'} onClose=${close}>
    <form class="preflect pbc-editor" onSubmit=${e => { e.preventDefault(); save(note.id ? 'edit' : 'add'); }}>
      <p class="small muted">Saved locally and included in your review as self-reported. Leave out sensitive details.</p>
      <label>Date<input type="date" min=${report.start} max=${report.end} required disabled=${!!note.id}
        value=${draft.date} onInput=${edit('date')} /></label>
      <label>Area<select value=${draft.area} onChange=${edit('area')}>${report.areas.map(a => html`<option value=${a}>${a}</option>`)}</select></label>
      <label>What did you do?<textarea rows="2" maxlength="300" required value=${draft.work} onInput=${edit('work')}
        placeholder="Describe your role and the problem you solved."></textarea></label>
      <label>What changed as a result?<textarea rows="3" maxlength="500" required value=${draft.impact} onInput=${edit('impact')}
        placeholder="Who benefited? Include a measured result or feedback if available."></textarea></label>
      <label>Goal or evidence (optional)<input type="text" maxlength="100" value=${draft.reference} onInput=${edit('reference')}
        placeholder="PBC goal, ticket key or PR number" /></label>
      ${error ? html`<p class="field-err" role="alert">${error}</p>` : null}
      ${remove ? html`<p>Remove this note from all review periods?</p>
        <div class="btnline"><button class="btn" type="button" disabled=${busy} onClick=${() => save('remove')}>Confirm removal</button>
          <button class="btn" type="button" onClick=${() => confirm(false)}>Keep note</button></div>` : html`
        <div class="btnline"><button type="submit" class="btn primary" disabled=${busy}>Save impact note</button>
          ${note.id ? html`<button class="btn" type="button" disabled=${busy} onClick=${() => confirm(true)}>Remove</button>` : null}
        </div>`}
    </form></${Dialog}>`;
}

function Impact({ report: r, reload }) {
  const [draft, edit] = useState(null);
  const add = reference => edit({ date: r.end, area: r.areas[0], work: '', impact: '', reference });
  return html`<section class="sec pbc-impact" aria-labelledby="pbc-impact">
    <div class="sec-head"><h2 id="pbc-impact">Impact notes</h2><span class="grow"></span>
      <button type="button" class="btn" onClick=${() => add('')}>Add impact note</button></div>
    ${r.notes.length ? html`<ul class="pbc-list">${r.notes.map(n => html`<li key=${n.id}>
      <div><span class="small muted">${[n.area, n.date, n.reference].filter(Boolean).join(' · ')}</span>
        <h3>${n.work}</h3><p>${n.impact}</p></div>
      <button type="button" class="btn" aria-label=${'Edit note for ' + n.date} onClick=${() => edit(n)}>Edit</button>
    </li>`)}</ul>` : html`<p class="muted">Add outcomes that Git can’t show, like time saved, a recurring issue resolved or a teammate you helped.</p>`}
    ${r.team_shares?.length ? html`<h3>Knowledge shared · ${plural(r.team_shares.length, 'ticket')}</h3>
      <p class="small muted">These are your recorded publications. Add a result if a teammate confirmed how it helped.</p>
      <ul class="pbc-list">${r.team_shares.map(s => html`<li key=${s.key}>
        <div>${s.target ? html`<a href=${href('team', '', { target: s.target, dir: s.dir })}>${s.key}</a>` : s.key} · ${s.date}</div>
        <button type="button" class="btn" onClick=${() => edit({ date: s.date, area: 'Collaboration',
          work: 'Shared investigation notes for ' + s.key, impact: '', reference: s.key })}>Add outcome</button>
      </li>`)}</ul>` : null}
    ${draft ? html`<${NoteForm} note=${draft} report=${r} finish=${() => { edit(null); reload({ fresh: true }); }} close=${() => edit(null)} />` : null}
  </section><${Evidence} groups=${r.groups} add=${add} />`;
}

function Evidence({ groups, add }) {
  const [query, search] = useState('');
  const q = query.trim().toLowerCase();
  const visible = q ? groups.filter(g => [g.key, g.title, ...g.prs.map(p => p.repo + ' #' + p.number + ' ' + p.title),
    ...g.commits.map(c => c.repo + ' ' + c.sha + ' ' + c.subject)].some(v => v.toLowerCase().includes(q))) : groups;
  return html`<section class="sec" aria-labelledby="pbc-evidence">
    <div class="sec-head"><h2 id="pbc-evidence">Supporting evidence</h2><span class="grow"></span>
      ${groups.length ? html`<input type="search" aria-label="Find evidence" placeholder="Ticket, PR, repo or commit" value=${query}
        onInput=${e => search(e.currentTarget.value)} />` : null}</div>
    ${!groups.length ? html`<p class="muted">No events recorded in this period. Check your <a href="#/profile">profile and repositories</a>.</p>` : null}
    ${!visible.length && groups.length ? html`<p role="status">No matches. Search only filters this list.</p>` : null}
    ${visible.map(g => {
      const label = [g.key, g.title].filter(Boolean).join(' · ') || 'Other contributions';
      const hint = [g.completed.length ? 'Completed' : '', g.prs.length ? plural(g.prs.length, 'PR') : '',
        g.commits.length ? plural(g.commits.length, 'commit') : ''].filter(Boolean).join(' · ');
      return html`<${Reveal} key=${g.key} label=${label} hint=${hint} className="pbc-group">
        <div class="btnline">${g.visible ? html`<${TicketLink} k=${g.key} />` : null}
          <button type="button" class="btn" onClick=${() => add(g.key)}>Record impact</button></div>
        ${g.completed.length ? html`<p class="small">Completed on ${g.completed.join(', ')}</p>` : null}
        <ul class="pbc-list">${g.prs.map(p => html`<li><div>
          ${p.url ? html`<a href=${p.url} target="_blank" rel="noreferrer noopener">${p.repo} #${p.number}</a>` : p.repo + ' #' + p.number}
          ${p.title}<div class="small muted">${[p.raised && 'Raised ' + p.raised, p.merged && 'Merged ' + p.merged,
            p.draft && 'Last seen as draft', p.link === 'ambiguous' && 'Multiple ticket references'].filter(Boolean).join(' · ')}</div></div></li>`)}
          ${g.commits.map(c => html`<li><div><span class="mono small">${c.repo} ${c.sha}</span> ${c.subject}
            <div class="small muted"><a href=${dayLink(c.date)}>${c.date}</a> · ${c.role === 'coauthor' ? 'Co-author only' : c.shared ? 'Author with co-authors' : 'Author'}</div></div></li>`)}
        </ul></${Reveal}>`;
    })}
  </section>`;
}

function Preview({ report: r }) {
  const [full, toggle] = useState(false);
  const text = r.summary + (full ? r.appendix : '');
  const download = () => {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([text], { type: 'text/plain;charset=utf-8' }));
    a.download = 'PBC-' + r.start + '-to-' + r.end + '.txt';
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 30000);
  };
  return html`<section class="pbc-preview" aria-labelledby="pbc-preview">
    <h2 id="pbc-preview" tabindex="-1">Manager summary</h2>
    <p class="small muted">Check the text before sharing. Only your PBC notes and recorded contributions appear here.</p>
    ${r.appendix ? html`<label class="check"><input type="checkbox" checked=${full} onChange=${e => toggle(e.currentTarget.checked)} />
      Include PR and commit details</label>` : null}
    <pre class="pbc-paper" tabindex="0" role="region" aria-label="Review text">${text}</pre>
    <div class="btnline"><${CopyButton} text=${text} label="Copy review" primary />
      <button type="button" class="btn" onClick=${download}><${Icon} name="download" size=${16} />Download text</button>
      <button type="button" class="btn" onClick=${() => window.print()}>Print / Save PDF</button></div>
  </section>`;
}

export function ReviewPage({ route }) {
  const { from, to, period } = route.params;
  const span = from ? 'custom' : period || 'quarter';
  const query = new URLSearchParams({ period: span });
  if (from) query.set('from', from);
  if (to) query.set('to', to);
  const path = '/api/progress/pbc?' + query;
  const res = useApi(path);
  const r = res.path === path && !res.error ? res.data : null;
  useEffect(() => { document.title = 'PBC review · Chitragupta'; }, []);
  return html`<${Desk} className="progress-desk pbc-desk">
    <${PageHead} scene="progress" title="My progress" sub=${r ? r.start + ' to ' + r.end : 'PBC review'} />
    <nav class="view-links" aria-label="Progress views">
      <a href=${dayLink(to)}>Daily activity</a>
      <a href="#/progress?view=pbc" aria-current="page">PBC review</a>
    </nav>
    <${Load} res=${{ ...res, data: r }} lines=${5}>${data => html`
      <${Range} key=${path} report=${data} period=${span} />
      <${Totals} report=${data} />
      <${Impact} key=${'impact' + path} report=${data} reload=${res.reload} />
      <${Preview} key=${'preview' + path} report=${data} />`}</${Load}>
    ${res.error ? html`<a href="#/progress?view=pbc">Reset review dates</a>` : null}
  </${Desk}>`;
}
