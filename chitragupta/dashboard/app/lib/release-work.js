// Explicit local confirmations. Each write carries the version of the evidence the developer saw.
import { useState } from '/vendor/hooks.module.js';
import { html } from './html.js';
import { fmtDay, fmtTs } from './core.js';
import { Icon, Status } from './ui.js';
import { UatFacts } from './release.js';

export const yes = (u, k) => !!u.revision?.rev && u[k]?.rev === u.revision.rev && u[k].state === 'yes';

function AddItem({ r, act, environments }) {
  const [kind, setKind] = useState('script');
  const [name, setName] = useState('');
  const [targets, setTargets] = useState([]);
  const [due, setDue] = useState('');
  const [show, setShow] = useState(false);
  const submit = async e => {
    e.preventDefault();
    if (await act('add', { kind, label: name, targets, due })) {
      setName(''); setShow(false);
    }
  };
  return html`
    ${r.work.suggestions.length ? html`<div class="rw-suggest">SQL files found on this ticket
      <div class="rw-line">${r.work.suggestions.map(s => html`<button class="btn quiet" type="button" key=${s}
        onClick=${() => { setName(s); setKind('script'); setShow(true); }}><${Icon} name="plus" size=${14} />${s}</button>`)}</div>
    </div>` : null}
    ${!show ? html`<button class="btn" onClick=${() => setShow(true)}><${Icon} name="plus" />Add script or task</button>` :
    html`<form class="rw-form" onSubmit=${submit}>
      <div class="rw-line"><select aria-label="Work type" value=${kind} onChange=${e => setKind(e.target.value)}>
        <option value="script">DB script</option><option value="task">Task</option></select>
        <input type="text" aria-label="Script or task name" placeholder=${kind === 'script' ? 'File name or change reference' : 'What needs doing?'}
          required maxlength="160" value=${name} onInput=${e => setName(e.target.value)} /></div>
      <fieldset><legend>Where is this needed?</legend><div class="rw-line">
        ${environments.map(env => html`<label key=${env}><input type="checkbox" checked=${targets.includes(env)}
          onChange=${e => setTargets(e.target.checked ? targets.concat(env) : targets.filter(t => t !== env))} /> ${env === 'Release' ? 'Release-wide' : env}</label>`)}
      </div></fieldset>
      <label class="rw-line">Remind me on <input type="date" value=${due} onInput=${e => setDue(e.target.value)} />
        <span class="muted">Defaults to release day</span></label>
      <div class="rw-line"><button class="btn primary" type="submit" disabled=${!targets.length || !name.trim()}>Add to checklist</button>
        <button class="btn quiet" type="button" onClick=${() => setShow(false)}>Cancel</button></div>
    </form>`}`;
}

function Run({ run, item, act, locked }) {
  const [editing, setEditing] = useState(false);
  const [note, setNote] = useState('');
  const data = { id: item.id, env: run.env };
  const log = async e => {
    e.preventDefault();
    if (await act('log', { ...data, note })) { setEditing(false); setNote(''); }
  };
  return html`<div class="rw-run">
    <div class="rw-line"><strong>${run.env}</strong>
      <span class=${run.done ? 'rw-good' : run.at ? 'rw-warn' : 'muted'}>${run.done ? '✓ Confirmed' : run.at ? 'Recheck changes' : 'Pending'}</span>
      ${run.done ? html`<button class="btn quiet" onClick=${() => act('undo', data)}>Undo</button>` :
        !editing ? html`<button class="btn" disabled=${locked} onClick=${() => setEditing(true)}>${item.kind === 'script' ? 'Record run' : 'Mark done'}</button>` : null}</div>
    ${run.at ? html`<div class="muted">${run.done ? '' : 'Previous confirmation · '}${fmtTs(run.at)}${run.note ? ' · ' + run.note : ''}</div>` : null}
    ${editing ? html`<form onSubmit=${log} class="rw-form">
      <strong>${item.label} · ${run.env}</strong>
      <input type="text" aria-label="Evidence or change reference" value=${note} onInput=${e => setNote(e.target.value)} maxlength="180" placeholder="Evidence or change reference (optional)" />
      <div class="rw-line"><button class="btn primary" type="submit" disabled=${locked}>Confirm ${run.env} ${item.kind === 'script' ? 'run' : 'completion'}</button>
        <button type="button" class="btn quiet" onClick=${() => setEditing(false)}>Cancel</button></div></form>` : null}
  </div>`;
}

function Item({ item, act, locked }) {
  const [remove, setRemove] = useState(false);
  return html`<section class="rw-item"><div class="rw-line">
    <${Icon} name=${item.kind === 'script' ? 'db' : 'setup'} /><strong>${item.label}</strong>
    ${item.due ? html`<span class="muted">Due ${fmtDay(item.due, true)}</span>` : null}
    <button class="btn quiet" onClick=${() => setRemove(!remove)}>${remove ? 'Cancel' : 'Remove'}</button></div>
    ${remove ? html`<button class="btn" onClick=${() => act('remove', { id: item.id })}>Remove from checklist</button>` : null}
    ${item.runs.map(run => html`<${Run} run=${run} key=${run.env} item=${item} act=${act} locked=${locked} />`)}
  </section>`;
}

export function Checklist({ r, act, environments }) {
  const w = r.work, locked = !!r.pending_check || !r.planned_date;
  const atUat = r.uat.revision?.rev && !r.stale && !locked;
  const waiting = w.items.some(i => i.runs.some(run => run.env === 'UAT' && !run.done));
  return html`<div class="rw-panel">
    <h4><${Icon} name="db" /> Scripts & tasks <span>${w.done}/${w.total} checks</span></h4>
    <p>Log work you completed outside Chitragupta. Use names and references only. No SQL runs here.</p>
    ${waiting && atUat ? html`<p class="rw-warn">Changes reached the UAT branch. Check deployment and the outstanding UAT work.</p>` : null}
    ${w.items.map(i => html`<${Item} key=${i.id} item=${i} act=${act} locked=${locked} />`)}
    <${AddItem} r=${r} act=${act} environments=${environments} />
    <div class="rw-sign">${w.reviewed ? html`<span class="rw-good">✓ Checklist reviewed · ${fmtTs(w.review_at)}</span>` :
      html`<p>${locked ? 'Confirm the release date and wait for branch checks before signing off.' :
        'Have you listed every required script and task for these changes?'}</p>
      <button class="btn" disabled=${locked} onClick=${() => act('review')}>${w.total ? 'Confirm list is complete' : 'No scripts or tasks needed'}</button>`}</div>
  </div>`;
}

function DateChoice({ r, act }) {
  const [date, setDate] = useState(r.local_date || '');
  return html`<div class="rw-line"><label>Local release date <input type="date" value=${date} onInput=${e => setDate(e.target.value)} /></label>
    <button class="btn" disabled=${!date} onClick=${() => act('date', { value: date })}>Set date</button>
    ${r.local_date ? html`<button class="btn quiet" onClick=${() => act('date', { value: '' })}>Clear</button>` : null}</div>`;
}

export function Decisions({ r, act }) {
  const u = r.uat, req = u.requirement?.state || 'unknown';
  const deploy = yes(u, 'deployed'), accepted = yes(u, 'accepted');
  const confirmed = !!u.revision?.rev && !r.pending_check && !r.stale;
  const waiting = r.work.items.some(i => i.runs.some(run => run.env === 'UAT' && !run.done));
  return html`<div class="rw-panel">
    <h4><${Icon} name="release" /> Release & UAT</h4>
    ${r.versions.length > 1 ? html`<div class="rw-line">${r.versions.map(v => html`<button class="btn" key=${v.key}
      onClick=${() => act('pick', { value: v.key })}>Use ${v.name}</button>`)}
      <button class="btn quiet" onClick=${() => act('pick', { value: '' })}>Clear choice</button></div>` : null}
    ${(!r.planned_date || r.date_source === 'set by you') && (r.release || r.versions.length < 2)
      ? html`<${DateChoice} r=${r} act=${act} />` : null}
    <p>${r.release || r.unresolved_why} ${r.planned_date ? ' · ' + r.planned_date + ' · ' + r.date_source : ''}</p>
    <div class="rw-line"><strong>Needs UAT?</strong>
      ${[['required', 'Yes'], ['not_required', 'No'], ['', 'Use Jira']].map(([v, text]) => html`<button class="btn" key=${v}
        aria-pressed=${String(u.requirement?.source === 'set by you' ? req === v : !v)}
        onClick=${() => act('uat', { value: v })}>${text}</button>`)}</div>
    <p><${UatFacts} uat=${u} /></p>
    ${req === 'required' ? html`
      ${!confirmed ? html`<p class="rw-warn">Verify the latest changes in every UAT branch before confirming deployment.</p>` : null}
      <div class="rw-line">
        ${!deploy ? html`<button class="btn" disabled=${!confirmed} onClick=${() => act('deployed')}>Confirm UAT deployment</button>` : null}
        ${!accepted ? html`<button class="btn" disabled=${!confirmed || !deploy || waiting} onClick=${() => act('accepted')}>Confirm UAT acceptance</button>` : null}
      </div>${waiting ? html`<p>Finish UAT checklist items before confirming acceptance.</p>` : null}` : null}
    ${r.pending_check ? html`<p role="status">Waiting for the next background check. To check sooner, use <code>/cg:check ${r.key}</code>.</p>` : null}
  </div>`;
}

function Target({ x, act, role, list }) {
  const [value, setValue] = useState('');
  const title = role === 'release' ? 'Release' : 'UAT';
  const options = [...new Set([...(role === 'release' ? x.candidates.filter(n => list.includes(n)) : []), ...list])];
  const apply = () => act(role === 'release' ? 'branch' : 'uat_target', { repo: x.repo, value: value === '-' ? '' : value });
  return html`<div class="rw-line"><select aria-label=${title + ' target in ' + x.repo} value=${value} onChange=${e => setValue(e.target.value)}>
    <option value="">Choose ${title} branch</option>
    ${options.map(n => html`<option value=${n} key=${n}>${n}${x.candidates.includes(n) ? ' · suggested' : ''}</option>`)}
    <option value="-">Clear my override</option></select><button class="btn" disabled=${!value} onClick=${apply}>Apply</button></div>`;
}

export function Targets({ x, act, heads, req }) {
  return html`<details class="rw-target"><summary>Set target branches</summary>
    <p>Choose from fetched branches for this ticket. Verify the month and destination.</p>
    <${Target} x=${x} act=${act} role="release" list=${heads.release} />
    ${req === 'required' ? html`<${Target} x=${x} act=${act} role="uat" list=${heads.uat} />` : null}
  </details>`;
}

const CELL = { in: 'In', same: 'Same patch', squash: 'Squashed', missing: 'Missing', reverted: 'Reverted', check: 'Review', open: 'PR open', unknown: 'Unknown', 'n/a': 'N/A' };
const tone = s => ['in', 'same', 'squash'].includes(s) ? 'rw-good' : ['missing', 'reverted', 'open'].includes(s) ? 'rw-bad' : 'muted';

export function Commits({ r }) {
  if (!r.personal.length) return null;
  const repos = new Map();
  for (const c of r.personal) {
    if (!repos.has(c.repo)) repos.set(c.repo, []);
    repos.get(c.repo).push(c);
  }
  return html`<section class="rw-own" aria-label=${'My commits for ' + r.key}>
    ${[...repos].map(([repo, list]) => {
      const t = list[0].targets;
      return html`<div key=${repo} class="rw-commits">
        <div class="rw-line rw-repo"><strong>${repo}</strong><span class="muted">Release · <code>${t.release || 'Unconfirmed'}</code></span>
          <span class="muted">UAT · <code>${t.uat === null ? 'Not required' : t.uat || 'Unconfirmed'}</code></span></div>
        <div class="rw-commit"><strong>Missing commits (${list.length})</strong><span>Release</span><span>QA</span><span>UAT</span></div>
        ${list.sort((a, b) => b.missing.length - a.missing.length).map(c => html`<div class=${'rw-commit' + (c.missing.length ? ' rw-gap' : '')} key=${c.sha}>
          <div><code>${c.sha}</code> ${c.local ? html`<span class="rw-local">Local only</span>` : null} ${c.subject}</div>
          ${['release', 'qa', 'uat'].map(k => html`<span key=${k} title=${t[k] || ''} class=${tone(c.states[k])}>${CELL[c.states[k]] || 'Review'}</span>`)}
        </div>`)}
      </div>`;
    })}
  </section>`;
}
