// A request is a task, never a time entry. The standalone inbox spans all dates, Worklog shows the selected day.
import { useEffect, useRef, useState } from '/vendor/hooks.module.js';
import { html } from './html.js';
import { fmtDay, fmtMin, runAction, toast, useApi } from './core.js';
import { Icon } from './ui.js';

const sources = { call: 'Call', message: 'Message' };
const newTask = () => ({ source: 'call', title: '', requester: '', notes: '', spent_minutes: '' });
const taskKey = t => ({ id: t.id, revision: t.revision });

export function TaskInbox({ day = '', onCount, onDetails }) {
  const [state, setState] = useState('open');
  const [offset, setOffset] = useState(0);
  const path = '/api/work-inbox?state=' + state + '&offset=' + offset + (day ? '&day=' + day : '');
  const res = useApi(path);
  const data = res.path === path ? res.data : null;
  useEffect(() => {
    if (data) onCount?.(data.open + data.done);
  }, [data, onCount]);
  const [draft, setDraft] = useState(newTask);
  const [details, setDetails] = useState(false);
  const [edit, setEdit] = useState(null);
  const [confirm, setConfirm] = useState(false);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const title = useRef(null);
  const request = useRef(null);
  useEffect(() => { onDetails?.(edit ? 'Edit task' : details ? 'New task' : ''); }, [edit, details, onDetails]);
  const form = edit || draft;
  const change = fields => (edit ? setEdit : setDraft)({ ...form, ...fields });
  const field = name => ({ value: form[name] ?? '', onInput: e => change({ [name]: e.currentTarget.value }) });
  const focus = () => requestAnimationFrame(() => title.current?.focus());

  function startEdit(item) {
    setEdit(item);
    setConfirm(false);
    setError('');
    focus();
  }

  async function save(body) {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      await runAction('inbox-task', body);
      if (body.op === 'add') {
        request.current = null;
        setDraft(newTask());
        setDetails(false);
        setState('open');
        setOffset(0);
      }
      setEdit(null);
      setConfirm(false);
      res.reload({ fresh: true });
      toast(({ add: 'Task added', edit: 'Task updated', done: 'Task completed', reopen: 'Task reopened', delete: 'Task deleted' })[body.op], 'ok');
      focus();
    } catch (e) {
      setError(e.message);
      if (e.status === 409) {
        if (body.op === 'add') request.current = null;
        res.reload({ fresh: true });
      }
    } finally { setBusy(false); }
  }

  function submit(e) {
    e.preventDefault();
    if (busy || confirm || !form.title.trim()) return;
    const fields = { title: form.title, source: form.source, requester: form.requester, notes: form.notes,
      spent_minutes: form.spent_minutes ? Number(form.spent_minutes) : null };
    if (edit) return save({ op: 'edit', ...taskKey(edit), ...fields });
    // Reuse the same ID on retry if the server saved the first request but the reply was lost.
    if (!request.current) request.current = Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, '0')).join('');
    save({ op: 'add', id: request.current, ...(day ? { day } : {}), ...fields });
  }

  const total = data?.[state] || 0;
  const end = data ? data.offset + data.items.length : 0;
  const showDetails = !!edit || details;
  const capture = !day && showDetails;
  return html`<div class=${capture ? 'task-inbox capture-task' : 'task-inbox'} aria-busy=${busy}>
    <form onSubmit=${submit} autocomplete="off">
      <div class="inbox-line">
        ${capture && html`<span class="small">Source</span>`}
        <div class="seg" role="group" aria-label="Received via">
          ${Object.entries(sources).map(([id, label]) => html`<button type="button" key=${id} disabled=${busy}
            aria-pressed=${String(id === form.source)} onClick=${() => change({ source: id })}>
            <${Icon} name=${id === 'call' ? 'phone' : 'chat'} size=${16} />${label}</button>`)}
        </div>
        ${capture && html`<label for="capture-title" class="small">Task</label>`}
        <input id=${capture ? 'capture-title' : null} type="text" ref=${title} aria-label="Task title" required maxlength="240" placeholder="What needs doing?" disabled=${busy} ...${field('title')} />
        ${edit ? html`<button type="button" class="btn quiet" disabled=${busy} onClick=${() => startEdit(null)}>Cancel</button>`
          : html`<button type="button" class="btn quiet" aria-expanded=${String(details)} onClick=${() => setDetails(!details)}>
            ${capture ? 'Back to task inbox' : 'Details'} <${Icon} name=${details ? 'up' : 'down'} size=${15} /></button>`}
        <button type="submit" class="btn primary" disabled=${busy || confirm || !form.title.trim()}>
          <${Icon} name=${edit ? 'check' : 'plus'} size=${16} />${edit || capture ? 'Save task' : 'Add task'}</button>
      </div>
      ${showDetails ? html`<div class="inbox-details">
        <label class="field">Requested by (optional)<input type="text" maxlength="100" disabled=${busy} ...${field('requester')} /></label>
        <label class="field">Minutes spent (optional)<input type="number" min="1" max="1440" step="1" disabled=${busy} ...${field('spent_minutes')} /></label>
        <label class="field">Notes (optional)<textarea rows="2" maxlength="1000" disabled=${busy} ...${field('notes')}></textarea></label>
      </div>` : null}
      <div class="inbox-caption small muted">
        <span>${day ? 'For ' + fmtDay(day, true) + '. ' : ''}Saved locally. No Jira ticket needed. Minutes entered here don’t change tracked time.</span>
        ${edit ? confirm ? html`<div class="btnline">
          <button type="button" class="btn" disabled=${busy} onClick=${() => setConfirm(false)}>Keep task</button>
          <button type="button" class="btn inbox-remove" disabled=${busy} onClick=${() => save({ op: 'delete', ...taskKey(edit) })}>Delete permanently</button></div>`
          : html`<button type="button" class="btn quiet inbox-remove" disabled=${busy} onClick=${() => setConfirm(true)}>Delete task</button>` : null}
      </div>
    </form>
    ${error ? html`<p class="small" role="alert">${error}</p>` : null}
    ${res.error ? html`<p role="alert" class="small">${res.error.message} <button type="button" class="btn" onClick=${res.reload}>Retry</button></p>` : null}
    ${!data && !res.error ? html`<p class="small muted" role="status">Loading tasks…</p>` : null}
    ${!capture && data && (data.open || data.done || !day) ? html`
      <div class="inbox-toolbar">
        <div class="seg" role="group" aria-label="Task status">
          ${['open', 'done'].map(s => html`<button type="button" key=${s} aria-pressed=${String(state === s)} disabled=${busy || !!edit}
            onClick=${() => { setState(s); setOffset(0); }}>${s === 'open' ? 'Open' : 'Done'} (${data[s]})</button>`)}
        </div>
        ${!day ? html`<span class="muted small">All workdays</span>` : null}
      </div>
      ${total ? html`<ul class="inbox-list" aria-label="Tasks">
        ${data.items.map(t => html`<li key=${t.id}>
          <div class="inbox-task">
            <strong>${t.title}</strong>
            <div class="inbox-meta small muted"><span><${Icon} name=${t.source === 'call' ? 'phone' : 'chat'} size=${15} /> ${sources[t.source]}</span>
              ${t.requester ? html`<span>${t.requester}</span>` : null}
              ${!day ? html`<time datetime=${t.day}>${fmtDay(t.day, true)} ${t.day.slice(0, 4)}</time>` : null}
              ${t.spent_minutes ? html`<span>${fmtMin(t.spent_minutes)} noted</span>` : null}</div>
            ${t.notes ? html`<p class="small">${t.notes}</p>` : null}
          </div>
          <div class="btnline">
            <button type="button" class="btn quiet" disabled=${busy || !!edit} onClick=${() => startEdit(t)}>Edit<span class="sr"> ${t.title}</span></button>
            <button type="button" class="btn" disabled=${busy || !!edit} onClick=${() => save({ op: t.done_at ? 'reopen' : 'done', ...taskKey(t) })}>
              <${Icon} name=${t.done_at ? 'reset' : 'check'} size=${15} />${t.done_at ? 'Reopen' : 'Mark done'}<span class="sr"> ${t.title}</span></button>
          </div>
        </li>`)}
      </ul>` : html`<p class="small muted">${state === 'open' ? 'No open tasks.' : 'No completed tasks.'}</p>`}
      ${data.offset || end < total ? html`<div class="btnline inbox-pager small">
        <button class="btn" type="button" disabled=${busy || !!edit || !data.offset} onClick=${() => setOffset(Math.max(0, data.offset - data.page_size))}>Previous tasks</button>
        <span>${data.offset + 1}–${end} of ${total}</span>
        <button class="btn" type="button" disabled=${busy || !!edit || end >= total} onClick=${() => setOffset(end)}>Next tasks</button>
      </div>` : null}` : null}
  </div>`;
}
