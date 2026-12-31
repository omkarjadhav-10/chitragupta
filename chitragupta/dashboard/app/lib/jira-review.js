// Local edits live in the posting draft. Nothing in the copy/Slack message or recorded activity changes.
import { useEffect, useRef, useState } from '/vendor/hooks.module.js';
import { html } from './html.js';
import { fmtDay, fmtMin, runAction, toast } from './core.js';
import { Dialog, Icon, Status, CopyButton } from './ui.js';

const dateLabel = day => fmtDay(day) + ' ' + day.slice(0, 4);
const stateOf = e => e.state === 'posted' ? 'In Jira' : e.state === 'unresolved' ? 'Check Jira'
  : e.needs_comment ? 'Needs description' : e.needs_timing ? 'Needs start' : e.edited ? 'Edited' : 'Draft';
const uncertain = 'Jira may have received this entry. Check the issue before trying again.';
const setup = '/cg:setup jira-worklog-post dashboard';

function EntryList({ data, active, choose, locked, edits }) {
  const label = e => edits[e.entry] ? 'Unsaved' : stateOf(e);
  const duration = e => edits[e.entry]?.duration.trim() || e.duration;
  return html`<div class="jr-list">
    <h3>${dateLabel(data.day)}</h3>
    <div class="jr-choices" role="group" aria-label="Worklog entries">${data.entries.map(e => html`
      <button key=${e.entry} type="button" aria-pressed=${String(active === e.entry)} disabled=${locked}
        onClick=${() => choose(e.entry)}><strong>${e.entry}</strong><span class="wl-num">${duration(e)}</span>
        <span class="small">${label(e)}</span>${e.state === 'posted' && html`<${Icon} name="ok" size=${16} />`}</button>`)}
    </div>
    <select aria-label="Worklog entry" value=${active} disabled=${locked} onChange=${ev => choose(ev.currentTarget.value)}>
      ${data.entries.map(e => html`<option key=${e.entry} value=${e.entry}>${e.entry} · ${duration(e)} · ${label(e)}</option>`)}
    </select>
    ${data.held.length > 0 && html`<details class="more"><summary>Excluded time (${data.held.length})</summary>
      ${data.held.map((h, i) => html`<p key=${i} class="small">${h.ticket} ${fmtMin(h.minutes)} · ${h.reason}</p>`)}</details>`}
  </div>`;
}

function SavedEntry({ row }) {
  const date = row.started.slice(0, 10), offset = row.started.slice(-5);
  return html`<div class="jr-summary">
    <dl><div><dt>Start</dt><dd>${dateLabel(date)} · ${row.started.slice(11, 16)} <span class="small">UTC${offset.slice(0, 3)}:${offset.slice(3)}</span></dd></div>
      <div><dt>Time spent</dt><dd>${row.duration}</dd></div></dl>
    <h4>${row.matched ? 'Local description' : 'Work description'}</h4><p>${row.comment}</p>
  </div>`;
}

function Editor({ row, form, update, busy, suggest, suggestion, dismiss, prepare, enabled, reset }) {
  const field = name => ({ value: form[name], disabled: !!busy, onInput: event => update(name, event.currentTarget.value) });
  const valid = form.start && form.duration.trim() && form.comment.trim();
  return html`<div class="jr-editor">
    <div class="jr-time">
      <label>Start time<input type="time" required ...${field('start')} /></label>
      <label>Time spent<input type="text" required placeholder="1h 30m" maxlength="12" aria-describedby="jr-duration" ...${field('duration')} /></label>
    </div>
    <div id="jr-duration" class="muted small">Use local time and a duration such as 45m or 1h 30m. Maximum 16h.</div>
    <div class="jr-label"><label for="jr-comment">Work description</label>
      <button type="button" class="btn quiet" disabled=${!!busy || !form.comment.trim()} onClick=${suggest}>
        <${Icon} name="chat" size=${16} />${busy === 'rephrase' ? 'Rephrasing…' : 'Rephrase with Claude'}</button></div>
    <textarea id="jr-comment" rows="4" required maxlength="1000" placeholder="Describe what you did on this ticket."
      aria-describedby="jr-words" ...${field('comment')}></textarea>
    <div class="jr-caption muted small" id="jr-words"><span>Up to 40 words per line. Rephrase sends this text to Claude.</span>
      <span>${form.comment.length}/1000</span></div>
    ${row.needs_comment && html`<p class="small">Some activity had no description. Check that your wording covers it.</p>`}
    ${suggestion && html`<div class="jr-suggestion" role="status"><strong>Suggested wording</strong><p>${suggestion}</p>
      <div class="btnline"><button type="button" class="btn" onClick=${() => update('comment', suggestion)}>Use suggestion</button>
        <button type="button" class="btn quiet" onClick=${dismiss}>Keep mine</button></div></div>`}
    <div class="jr-actions"><button type="button" class="btn quiet" disabled=${!!busy} onClick=${reset}>Reset changes</button>
      <button type="button" class="btn primary" disabled=${!!busy || !valid || !!suggestion} onClick=${prepare}>
        ${enabled ? 'Save and review' : 'Save draft'} <${Icon} name="arrow" size=${16} /></button></div>
    <p class="muted small">This saves a local draft. Recorded time and the evening message stay unchanged.</p>
  </div>`;
}

function ReviewActions({ row, confirm, busy, locked, enabled, next, choose, onClose, back, submit, prepare }) {
  if (row.state === 'posted') {
    const id = row.worklog_id;
    return html`<p class="jr-confirmed" role="status"><${Icon} name="ok" />
      ${id && id !== '?' ? 'Jira worklog ' + id : 'Matching worklog found in Jira'}</p>
      ${row.matched && html`<p class="muted small">Jira already has this start and duration. Check the description in Jira. No new entry was added.</p>`}
      <div class="jr-actions"><button type="button" class="btn" onClick=${onClose}>Done</button>
        ${next && html`<button type="button" class="btn primary" onClick=${() => choose(next.entry)}>Next entry <${Icon} name="arrow" size=${16} /></button>`}</div>`;
  }
  const unknown = row.state === 'unresolved';
  if (confirm) return html`<p>Only this entry will be added to Jira. Any changes after posting must be made in Jira.</p>
    <div class="jr-actions"><button type="button" class="btn" disabled=${!!busy} onClick=${back}>${unknown ? 'Back' : 'Back to edit'}</button>
      <button type="button" class="btn primary" disabled=${!!busy} onClick=${submit}>
        ${busy === 'post' ? 'Submitting…' : 'Post to Jira'} <${Icon} name="check" size=${16} /></button></div>`;
  return html`<div class="jr-actions"><${CopyButton} text=${row.comment} label="Copy description" what="work description" />
    ${unknown ? enabled && html`<button type="button" class="btn primary" disabled=${locked} onClick=${prepare}>Review again</button>`
      : html`<button type="button" class="btn" onClick=${back}>Edit draft</button>`}</div>`;
}

function ReviewBody({ day, titles, onClose }) {
  const [data, setData] = useState(null);
  const [active, setActive] = useState('');
  const [edits, setEdits] = useState({});
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [reload, setReload] = useState(false);
  const [suggestion, setSuggestion] = useState('');
  const [stage, setStage] = useState('edit');
  const [receipt, setReceipt] = useState('');
  const pending = useRef(false);
  const heading = useRef(null);
  const warningBox = useRef(null);
  useEffect(() => {
    if (error) warningBox.current?.scrollIntoView({ block: 'nearest' });
  }, [error]);
  const row = data?.entries.find(e => e.entry === active);
  const form = edits[active] || (row && { start: row.needs_timing && row.state !== 'unresolved' ? '' : row.start,
    duration: row.duration, comment: row.comment });
  const locked = !!busy || stage === 'confirm' || reload;
  const refocus = () => requestAnimationFrame(() => heading.current?.focus());

  function choose(id) {
    setActive(id); setSuggestion(''); setError(''); setStage('edit'); setReceipt('');
  }
  function reset() {
    setEdits(old => { const next = { ...old }; delete next[active]; return next; });
    setSuggestion(''); setError('');
  }
  function update(name, value) {
    setEdits({ ...edits, [active]: { ...form, [name]: value } });
    if (name === 'comment') setSuggestion('');
    setError('');
  }
  async function run(name, body, done) {
    if (pending.current) return;
    pending.current = true;
    setBusy(name); setError('');
    try {
      const answer = await runAction('worklog-' + name, body);
      done(answer);
    } catch (err) {
      setError(name === 'post' && (!err.status || err.status >= 500) ? uncertain : err.message);
      if (name === 'post' || err.code === 'stale' || name === 'draft') setReload(true);
    } finally {
      pending.current = false;
      setBusy('');
    }
  }
  function load() {
    run('draft', { day }, view => {
      // Keep unrelated edits when recovering from a stale review or a network error.
      setEdits(old => Object.fromEntries(view.entries.filter(e => e.state !== 'posted' && e.state !== 'unresolved' && old[e.entry]
        && data?.entries.some(prev => prev.entry === e.entry && prev.revision === e.revision))
        .map(e => [e.entry, old[e.entry]])));
      setData(view); setReload(false);
      choose((view.entries.find(e => e.entry === active) || view.entries.find(e => e.state !== 'posted') || view.entries[0])?.entry || '');
    });
  }
  useEffect(load, []);
  const fields = () => ({ day, entry: active, revision: row.revision, comment: form.comment });
  const suggest = () => run('rephrase', fields(), r => setSuggestion(r.suggestion));
  const prepare = () => run('prepare', { ...fields(), start: form.start, duration: form.duration.trim() }, view => {
    setData(view); reset(); setStage(view.confirmation ? 'confirm' : 'saved'); refocus();
  });
  const submit = () => run('post', { confirmation: data.confirmation }, r => {
    if (!r.ok || r.entry !== active || !['posted', 'skipped-duplicate', 'skipped-already-posted'].includes(r.status)) {
      setError(r.status === 'unknown' ? uncertain : r.why || uncertain);
      setReload(true);
      return;
    }
    const message = r.status === 'posted' ? 'Posted to Jira' : 'Already in Jira';
    setData({ ...data, confirmation: null, entries: data.entries.map(e => e.entry !== active ? e :
      { ...e, state: 'posted', matched: r.status === 'skipped-duplicate', worklog_id: r.worklog_id }) });
    setReceipt(message); setStage('edit'); refocus();
    toast(active + ' · ' + message, 'ok');
  });
  const confirm = stage === 'confirm', posted = row?.state === 'posted', unknown = row?.state === 'unresolved';
  const next = data?.entries.find(e => e.entry !== active && e.state !== 'posted');
  const note = html`<div role="status" class="jr-progress">${({ draft: 'Opening your draft…', prepare: 'Saving your draft…',
    post: 'Checking Jira and submitting this entry. Closing this window won’t stop the request.' })[busy]}</div>`;
  const warning = error && html`<div role="alert" ref=${warningBox} class="jr-warning">${error}
    ${reload && edits[active] && html`<${CopyButton} text=${form.comment} label="Copy unsaved text" what="work description" />`}
    ${reload && html`<button type="button" class="btn" disabled=${!!busy} onClick=${load}>Reload entries</button>`}</div>`;
  if (!data) return html`${note}${warning}`;
  if (!row) return html`<h3>No eligible entries for ${dateLabel(day)}</h3>
    <p>${data.blocked || 'Check the recorded activity and Jira attribution for this day.'}</p>
    ${data.held.map((h, i) => html`<p key=${i}>${h.ticket} ${fmtMin(h.minutes)} · ${h.reason}</p>`)}
    ${data.notes.map((text, i) => html`<p key=${i}>${text}</p>`)}`;
  return html`<div class="jr-layout">
    <${EntryList} data=${data} active=${active} locked=${locked} choose=${choose} edits=${edits} />
    <section class="jr-detail" aria-labelledby="jr-ticket">
      <div class="jr-title"><h3 id="jr-ticket" ref=${heading} tabindex="-1">${row.entry}</h3>
        <${Status} kind=${posted ? 'ok' : unknown ? 'warn' : 'info'}>${receipt || (confirm ? 'Final review' : stage === 'saved' ? 'Saved locally' : stateOf(row))}</${Status}></div>
      ${titles[row.ticket] && html`<p class="jr-sub">${titles[row.ticket]}</p>`}
      ${!posted && !data.enabled && html`<div class="jr-warning small"><span>Posting is off. ${!data.jira_on && 'Connect Jira first. '}
        Run <code>${setup}</code> to post from Worklog.</span>
        <${CopyButton} text=${setup} what="the setup request" label="Copy setup request" /></div>`}
      ${!posted && data.estimated && html`<p class="muted small">Check the ticket assignment. Jira attribution is off.</p>`}
      ${data.notes.filter(t => t.startsWith(row.ticket + ':') || t.startsWith(active + ':')).map((t, i) => html`<p key=${i} class="small">${t}</p>`)}
      ${unknown && html`<p class="jr-warning small">An earlier attempt may be in Jira. Check the issue first. Posting again checks for a match before adding the same entry.</p>`}
      ${confirm || posted || unknown || stage === 'saved' ? html`
        <${SavedEntry} row=${row} />
        <${ReviewActions} row=${row} confirm=${confirm} busy=${busy || reload} locked=${locked}
          enabled=${data.enabled} next=${next} choose=${choose} onClose=${onClose}
          back=${() => setStage('edit')} submit=${submit} prepare=${prepare} />`
        : html`<${Editor} row=${row} form=${form} update=${update} busy=${busy || reload} suggest=${suggest}
          suggestion=${suggestion} dismiss=${() => setSuggestion('')} prepare=${prepare} enabled=${data.enabled} reset=${reset} />`}
      ${note}${warning}
    </section></div>`;
}

export function JiraReview({ open, day, titles, onClose }) {
  return html`<${Dialog} open=${open} title="Jira worklog" className="review-settings jira-review" wide onClose=${onClose}>
    <${ReviewBody} day=${day} titles=${titles} onClose=${onClose} />
  </${Dialog}>`;
}
