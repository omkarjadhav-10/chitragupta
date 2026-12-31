// Setup: what you can do now, one next step and the shortest repair, from saved state only (readiness.py, in /api/status;
// `doctor` and `setup ready` print the same reasons). Opening the page starts nothing. The full checks run git, Claude
// Code and the scheduler, so they are read only when you open them.
import { useEffect } from '/vendor/hooks.module.js';
import { html } from '../lib/html.js';
import { useApi, fmtTs, plural } from '../lib/core.js';
import { Icon, Status, CopyButton, Load, PageHead, Reveal } from '../lib/ui.js';
import { Desk, pageKeys } from '../lib/shell.js';

const WORD = { ok: 'Done', warn: 'Needs a look', bad: 'Needs fixing', off: 'Off' };
const STATE = { available: ['ok', 'Available'], unknown: ['wait', 'Not known yet'], disabled: ['off', 'Off'] };

export function CapStatus({ c }) {
  const [kind, word] = c.state === 'blocked' ? (c.group === 'core' ? ['bad', 'Needs a repair'] : ['warn', 'Not working']) : STATE[c.state] || STATE.unknown;
  return html`<${Status} kind=${kind}>${word}</${Status}>`;
}

function Repair({ r, primary, about }) {
  if (!r) return null;
  if (r.href) return html`<a class=${'btn' + (primary ? ' primary' : '')} href=${r.href}>${r.label}${about ? html`<span class="sr"> (${about})</span>` : null}<${Icon} name="arrow" /></a>`;
  if (!r.run) return null;
  return html`<span class="muted small">${r.where === 'terminal' ? 'In a terminal' : 'In Claude Code'}</span><code>${r.run}</code>
    <${CopyButton} text=${r.run} label=${'Copy ' + r.run} what=${r.run} primary=${primary} />`;
}

function NextStep({ r }) {
  const n = r.next, t = n.code === 'task' ? r.task : null;
  return html`<section class="cont setup-next" aria-labelledby="next-h" data-step=${n.code}>
    <p class="cont-k"><span class="cont-kind">What you can do now</span>${t ? html` · <span class="tkey">${t.key}</span>` : null}</p>
    <h2 id="next-h" class="cont-h">${t ? t.title || t.key : n.title}</h2>
    <p class="cont-why">${n.reason}</p>
    ${n.effect ? html`<p class="cont-why">${n.effect}</p>` : null}
    ${n.guide.length ? html`<ol aria-label="Your first recorded session">${n.guide.map((g) => html`<li key=${g}>${g}</li>`)}</ol>` : null}
    <div class="cont-go" style="--ok: var(--on-accent)"><${Repair} r=${n} primary /></div>
  </section>`;
}

function Row({ c, repair = true }) {
  return html`<li key=${c.id} data-cap=${c.id} data-state=${c.state}>
    <p style=${{ margin: '12px 0 4px' }}><strong>${c.label}</strong> <${CapStatus} c=${c} /></p>
    <p class="small muted" style=${{ margin: '0 0 6px' }}>${c.reason}${c.state !== 'available' && c.effect ? ' ' + c.effect : ''}</p>
    ${repair && c.state !== 'available' && c.repair ? html`<div class="btnline" style=${{ alignItems: 'center' }}><${Repair} r=${c.repair} about=${c.label} /></div>` : null}</li>`;
}
// `next`: the capability whose repair is the next step already.
const Rows = ({ list, next }) => html`<ul class="checklist">${list.map((c) => html`<${Row} key=${c.id} c=${c} repair=${c.id !== next} />`)}</ul>`;

function SavedTask({ t }) {
  return html`<section class="sec" aria-labelledby="task-h"><h2 id="task-h">Saved task</h2>
    <p style=${{ margin: '0 0 4px' }}><span class="tkey">${t.key}</span> ${t.title}</p>
    <p class="small muted">${t.text}${t.note ? ' ' + t.note : ''}</p>
    <p><a class="btn" href=${t.href}>${t.label}</a></p></section>`;
}

// /api/setup starts version checks and asks the scheduler, so it is mounted only by opening it.
function FullChecks() {
  const res = useApi('/api/setup');
  const needsFix = (i) => i.status === 'bad' || i.status === 'warn';
  const steps = (items) => html`<ul class="checklist">${items.map((i) => html`<li key=${i.id}>
    <details class="reveal" id=${'step-' + i.id}>
      <summary><span>${i.label}</span><${Status} kind=${i.status}>${WORD[i.status] || i.status}</${Status}></summary>
      <div class="reveal-body">${i.detail ? html`<p class="small">${i.detail}</p>` : null}
        ${i.fix && i.fix.text && i.status !== 'ok' ? html`<div class="btnline">
          <span class="muted small">${i.fix.kind === 'claude' ? 'In Claude Code' : 'Run'}</span>
          <code>${i.fix.text}</code><${CopyButton} text=${i.fix.text} what=${'the fix for ' + i.label} /></div>` : null}
      </div>
    </details></li>`)}</ul>`;
  return html`<${Load} res=${res} lines=${5}>${(data) => {
    const n = data.items.filter(needsFix).length;
    return html`<p class="small muted">${n ? plural(n, 'step') + ' to review' : 'No issues reported'} · checked ${fmtTs(data.checked_at)}</p>
      ${n ? html`<h3>Needs attention</h3>${steps(data.items.filter(needsFix))}` : null}
      ${data.items.length > n ? html`<details class="reveal other-checks">
        <summary>Other checks (${data.items.length - n})</summary>
        ${steps(data.items.filter((i) => !needsFix(i)))}</details>` : null}`;
  }}</${Load}>`;
}

export function SetupPage() {
  const res = useApi('/api/status');
  useEffect(() => { document.title = 'Setup · Chitragupta'; pageKeys.set({}); }, []);
  const r = res.data && res.data.readiness;
  const by = (test) => (r ? r.capabilities.filter(test) : []);
  const repairs = by((c) => c.group === 'core' && c.state === 'blocked' && c.id !== r.next.capability && !['capture', 'read'].includes(c.id));
  const optional = by((c) => c.group === 'optional');
  return html`<${Desk} className="setup-desk">
    <${PageHead} scene="setup" title="Set up Chitragupta" sub=${r?.summary || "Your local worklog works without a Jira connection."}>
      ${r ? html`<${CopyButton} text=${r.export} label="Copy diagnostics" what="the diagnostics: codes, versions and times only" />` : null}
      <a class="btn" href="#/settings?group=connections">Manage connections</a></${PageHead}>
    <${Load} res=${res} lines=${5}>${() => html`
      ${r ? html`<section class="sec local-capabilities" aria-labelledby="local-h"><h2 id="local-h">Connect your tools</h2>
          <${Rows} list=${by((c) => c.id === 'capture' || c.id === 'read')} next=${r.next.capability} /></section>
        <${NextStep} r=${r} />
        ${r.task && r.next.code !== 'task' ? html`<${SavedTask} t=${r.task} />` : null}
        ${r.task && r.task.more ? html`<p class="small"><a href="#/tickets">Your other tickets (${r.task.more})</a></p>` : null}
        <p class="small muted">Saved state from ${fmtTs(r.checked_at)}.</p>
        ${r.after ? html`<p class="small">${r.after}</p>` : null}
        ${repairs.length ? html`<section class="sec" aria-labelledby="repair-h"><h2 id="repair-h">Needs a repair</h2><${Rows} list=${repairs} /></section>` : null}
        <${Reveal} label="Optional connections" hint="Local work doesn’t need them"><${Rows} list=${optional} /></${Reveal}>
        <${Reveal} label="Installation details"><${Rows} list=${by((c) => ['setup', 'background', 'runtime'].includes(c.id))} />
          <p class="small" style=${{ marginTop: '16px' }}><strong>Pull request rule for Jira time.</strong> ${r.pr_rule.text}</p></${Reveal}>`
        : html`<p>What you can do now can’t be worked out from the saved state. The checks below still run.</p>`}
      <${Reveal} label="All checks on this machine" hint="Runs git, Claude Code and scheduler checks"><${FullChecks} /></${Reveal}>`}</${Load}>
  </${Desk}>`;
}
