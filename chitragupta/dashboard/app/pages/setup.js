// Setup: the first-run and repair checklist, mirroring /cg:setup and /cg:doctor. Each step says what's wrong and what to
// run; steps only Claude Code can do (MCP sign-in) show as instructions to copy.
import { useEffect } from '/vendor/hooks.module.js';
import { html } from '../lib/html.js';
import { useApi, fmtTs, plural } from '../lib/core.js';
import { Status, CopyButton, Load, PageHead } from '../lib/ui.js';
import { Desk, pageKeys } from '../lib/shell.js';

const WORD = { ok: 'Done', warn: 'Needs a look', bad: 'Needs fixing', off: 'Off' };

export function SetupPage() {
  const res = useApi('/api/setup');
  useEffect(() => { document.title = 'Setup · Chitragupta'; pageKeys.set({}); }, []);
  const d = res.data;
  const n = d ? d.items.filter((i) => i.status === 'bad' || i.status === 'warn').length : 0;
  const needsFix = item => item.status === 'bad' || item.status === 'warn';
  const steps = items => html`<ul class="checklist">${items.map(i => html`<li key=${i.id}>
    <details class="reveal" id=${'step-' + i.id}>
      <summary><span>${i.label}</span><${Status} kind=${i.status}>${WORD[i.status] || i.status}</${Status}></summary>
      <div class="reveal-body">${i.detail ? html`<p class="small">${i.detail}</p>` : null}
        ${i.fix && i.fix.text && i.status !== 'ok' ? html`<div class="btnline">
          <span class="muted small">${i.fix.kind === 'claude' ? 'In Claude Code' : 'Run'}</span>
          <code>${i.fix.text}</code><${CopyButton} text=${i.fix.text} what=${'the fix for ' + i.label} /></div>` : null}
      </div>
    </details></li>`)}</ul>`;
  return html`<${Desk} className="setup-desk">
    <${PageHead} title="Setup" sub=${d ? (n ? plural(n, 'step') + ' to review' : 'No issues reported') + ' · checked ' + fmtTs(d.checked_at) : ''}>
      <a class="btn" href="#/settings?group=connections">Manage connections</a></${PageHead}>
    <${Load} res=${res} lines=${5}>${data => html`
      ${n ? html`<h2>Needs attention</h2>${steps(data.items.filter(needsFix))}` : null}
      ${data.items.length > n ? html`<details class="reveal other-checks">
        <summary>Other checks (${data.items.length - n})</summary>
        ${steps(data.items.filter(i => !needsFix(i)))}</details>` : null}`}</${Load}>
  </${Desk}>`;
}
