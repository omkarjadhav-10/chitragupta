// Companion: Daily Planner, task Overview, plan versions, Review, evidence, the copy handoff and Updates (alerts across
// your tasks). Reads come from the shared bounded projections (/api/companion, the same envelopes the CLI, MCP bridge
// and native mod read); every change is one protected action (/api/actions/companion) under an expected revision.
// Navigation, refresh and polling never generate, evaluate, acknowledge or start anything. Drafts, focus and scroll
// survive refresh; a 403 or a profile-generation change revokes everything shown; a 409 keeps the draft.
// Routes (the native mod opens exactly these):
//   #/companion?w=<w_…>[&view=resume|plan|review|verify|handoff][&section=…]   a task view, landing on one section
//   #/companion?ticket=<KEY>[&new_attempt=1]                                   the new-task / another-repository form
//   #/companion?view=updates[&filter_ticket=<KEY>][&alert=<id>]                 Updates; the filter never selects a task
// The same task workspace (TaskWorkspace: one loader, one action path, one set of drafts) is embedded in a ticket's
// Plan & verify tab as TicketTask, driven by that route's params (#/tickets/<KEY>?tab=plan&w=…&view=…&section=…).
// Unsaved drafts and forms are also kept for this browser tab in sessionStorage (with the profile generation they
// were typed under), so they survive a reload; a revocation or a profile change clears them.
import { useEffect, useRef, useState } from '/vendor/hooks.module.js';
import { html } from '../lib/html.js';
import { api, useApi, runAction, copyText, useStore, route, setParams, fmtTs, plural } from '../lib/core.js';
import { PageHead, Status, Tabs, TabPanel, Empty, Skeleton } from '../lib/ui.js';
import { Desk } from '../lib/shell.js';

const POLL_MS = 15000;
const SECTIONS = ['approach', 'components', 'database', 'risks', 'testing', 'verification'];
const STATUSES = ['Covered', 'Partial', 'Missing', 'Unverified'];
const STAGE = { new: 'New', planning: 'Planning', planned: 'Planned', review_incomplete: 'Review incomplete', plan_reviewed: 'Plan reviewed',
  approved: 'Approved', execution_ready: 'Execution ready', in_development: 'In development', paused: 'Paused',
  awaiting_verification: 'Testing', pr_review: 'PR review', completed: 'Completed', legacy: 'Earlier work' };
const ACTIVE = ['in_development', 'awaiting_verification', 'pr_review'];
const EDITABLE = ['planned', 'review_incomplete', 'plan_reviewed', 'approved'];
// Visible labels; the IDs are the `view` URL values the native mod opens and stay stable.
const TABS = [{ id: 'resume', label: 'Overview' }, { id: 'plan', label: 'Plan' }, { id: 'review', label: 'Review' },
  { id: 'verify', label: 'Evidence' }, { id: 'handoff', label: 'Handoff' }];
const TAB_IDS = TABS.map((t) => t.id);
const KEY_RX = /^[A-Z][A-Z0-9]*-\d+$/;
const ALERT_PAGES = 20;  // Updates pages forward at most this far to find a linked alert
// Only Connected counts as current; every other state is counted under its own name.
const SOURCE_ORDER = ['Connected', 'Partial', 'Stale', 'Failing', 'Unavailable', 'Not read yet', 'Not configured', 'Unknown'];
const cap = (s) => (s ? s[0].toUpperCase() + s.slice(1) : s);
const stageLabel = (s) => STAGE[s] || String(s || '').replace(/_/g, ' ');
function url(operation, workflow, target, cursor) {
  const q = new URLSearchParams({ operation });
  if (workflow) q.set('workflow', workflow);
  if (target) q.set('ticket', target);
  if (cursor) q.set('cursor', cursor);
  return '/api/companion?' + q.toString();
}
function attUrl(status, ticket, cursor) {
  const q = new URLSearchParams({ operation: 'attention', status });
  if (ticket) q.set('ticket', ticket);
  if (cursor) q.set('cursor', cursor);
  return '/api/companion?' + q.toString();
}
const pct = (m) => (!m || m.percent == null ? (m && m.state === 'unavailable' ? 'Unavailable' : 'N/A') : m.percent.toFixed(1) + '% (' + m.numerator + '/' + m.denominator + ')');
const NOTHING_RUNS = 'Nothing is submitted or run.';
// 'ac3' -> 'AC-3' (the criterion ID as the plan and the evidence name it)
export const critLabel = (id) => { const m = /^ac(\d+)$/i.exec(String(id || '')); return m ? 'AC-' + m[1] : String(id || ''); };
// The task view a stage is decided in: what the ticket's Plan & verify tab opens on without an explicit view.
export function stageView(stage) {
  if (['new', 'planning'].includes(stage)) return 'plan';
  if (['planned', 'review_incomplete', 'plan_reviewed'].includes(stage)) return 'review';
  if (['approved', 'execution_ready'].includes(stage)) return 'handoff';
  if (['awaiting_verification', 'pr_review', 'completed'].includes(stage)) return 'verify';
  return 'resume';
}
// Drafts and forms kept for this browser tab (sessionStorage), bound to the profile generation they were typed under.
const DRAFT_STORE = 'cg-companion-drafts', VIEW_STORE = 'cg-companion-view';
const VOLATILE = ['ack', 'retryAck'];  // acknowledgements are never carried over a reload
function readStore(k) { try { const v = JSON.parse(sessionStorage.getItem(k) || 'null'); return v && typeof v === 'object' ? v : null; } catch (e) { return null; } }
function writeStore(k, v) { try { if (v) sessionStorage.setItem(k, JSON.stringify(v)); else sessionStorage.removeItem(k); } catch (e) { /* private window */ } }
function keptForms(forms) {
  const out = {};
  Object.keys(forms).forEach((w) => {
    out[w] = {};
    Object.keys(forms[w] || {}).forEach((k) => {
      const v = forms[w][k];
      out[w][k] = v && typeof v === 'object' && !Array.isArray(v) ? Object.fromEntries(Object.entries(v).filter(([x]) => !VOLATILE.includes(x))) : v;
    });
  });
  return out;
}

// ------------------------------------------------------------------ small pieces
function Measures({ m }) {
  if (!m) return null;
  const impl = m.implementation_progress;
  return html`<dl class="kv cmp-measures">
    <dt>Plan coverage (advisory)</dt><dd>${pct(m.plan_coverage)}${m.plan_coverage && m.plan_coverage.reason ? html` <span class="muted small">${m.plan_coverage.reason}</span>` : null}</dd>
    <dt>Implementation progress</dt><dd>${impl ? impl.numerator + ' of ' + impl.denominator + ' evidenced steps · ' + impl.pending + ' pending · ' + impl.uncertain + ' uncertain' : 'No plan'}</dd>
    <dt>Functional verification</dt><dd>${pct(m.functional_verification)}</dd></dl>`;
}
function Field({ id, label, children, help }) {
  return html`<div class="fld cmp-fld"><label class="lab" for=${id}>${label}</label>${children}${help ? html`<p class="muted small">${help}</p>` : null}</div>`;
}
function ChoiceButton({ c, onClick, busy, label }) {
  return html`<div class=${'cmp-choice' + (c.recommended ? ' rec' : '')}>
    <button type="button" class=${'btn' + (c.recommended ? ' primary' : '')} disabled=${busy || !c.available} onClick=${onClick}>${label || c.action}</button>
    <p class="small">${c.recommended ? html`<strong>Recommended. </strong>` : null}${c.available ? (c.why || '') : 'Unavailable: ' + c.reason}</p></div>`;
}

// ------------------------------------------------------------------ sources: counted by their own state, never as current
function sourceSummary(sources) {
  const n = {};
  (sources || []).forEach((s) => { const k = SOURCE_ORDER.includes(s.state) ? s.state : 'Unknown'; n[k] = (n[k] || 0) + 1; });
  const parts = SOURCE_ORDER.filter((k) => n[k]).map((k) => n[k] + ' ' + (k === 'Connected' ? 'current' : k.toLowerCase()));
  return parts.length ? parts.join(' · ') : 'none recorded';
}
// A collected source that needs attention links to where it is recovered: Setup when it is off, Health otherwise.
function recovery(s) {
  if (!(s.id === 'git' || s.id === 'jira' || s.id.startsWith('host:')) || s.state === 'Connected') return null;
  const off = s.state === 'Not configured';
  return html` <a href=${off ? '#/setup' : '#/health'} aria-label=${(off ? 'Open Setup for ' : 'Open Health for ') + s.label}>${off ? 'Open Setup' : 'Open Health'}</a>`;
}
function SourceList({ sources }) {
  return html`<ul class="cmp-sources">${(sources || []).map((s) => html`<li key=${s.id}><strong>${s.label}</strong>: ${s.state}${s.success_at ? ' · last success ' + fmtTs(s.success_at) : s.state === 'Connected' ? '' : ' · no recorded success'}${s.recovery ? html`<span class="muted small"> · ${s.recovery}</span>` : null}${recovery(s)}</li>`)}</ul>`;
}
function SourceStatus({ snap }) {
  if (!snap) return html`<${Skeleton} lines=${3} />`;
  const sources = snap.sources || [];
  return html`<section class="sec cmp-srcs" aria-labelledby="cmp-src-h"><div class="sec-head"><h2 id="cmp-src-h">Source status</h2><p class="sub">${sourceSummary(sources)}</p></div>
    <p class="small muted">Only a connected source counts as current. Partial, stale, failing, unavailable, not yet read and unknown sources are counted as such; they are never added to the alert count, and an alert they would raise may be missing.</p>
    <${SourceList} sources=${sources} /></section>`;
}

// ------------------------------------------------------------------ focus: next action, sources, updates summary
function Focus({ snap, onPick, selected, act, busy }) {
  if (!snap) return html`<${Skeleton} lines=${3} />`;
  const n = snap.next_action;
  // One primary action per context (UX-01): with a task open, its own panel holds the primary action.
  const lead = n && !(selected && n.workflow === selected);
  return html`<section class="sec cmp-focus" aria-labelledby="cmp-focus-h">
    <div class="sec-head"><h2 id="cmp-focus-h">Focus</h2><p class="sub">${snap.context.state === 'ambiguous' ? 'Several tasks are plausible; choose one' :
      snap.context.state === 'evidenced' ? snap.context.evidence : snap.context.state === 'explicit' ? 'Your selection' : (n ? '' : 'No task selected')}</p></div>
    ${snap.empty ? html`<p>${snap.empty}${n && n.target ? null : html` <a href=${snap.state === 'identity_unconfirmed' ? '#/profile?section=identity' : '#/setup'}>${snap.state === 'identity_unconfirmed' ? 'Open profile setup' : 'Open setup'}</a>`}</p>` : null}
    ${snap.reconcile ? html`<div class="cmp-reconcile"><p><${Status} kind="warn">Profile changed</${Status}> ${snap.reconcile.label}. <span class="small muted">${snap.reconcile.note}.</span></p>
      <button type="button" class="btn" disabled=${busy} onClick=${() => act('reconcile_profile', {})}>Reconcile ${plural(snap.reconcile.count, 'task')} with your profile</button></div>` : null}
    ${snap.focus ? html`<p class="cmp-cur"><span class="tkey">${snap.focus.ticket}</span> ${snap.focus.title}${snap.focus.repository ? html` <span class="muted small">· ${snap.focus.repository}</span>` : null}</p>` : null}
    ${n ? html`<div class="cmp-next"><p class="small muted">${n.kind === 'planner' || n.id === 'use_suggestion' ? 'Suggested from saved activity' : 'Next action'}</p>
      ${!lead ? (n.target ? html`<a class="btn" href=${n.target}>${n.label}</a>` : html`<p><strong>${n.label}</strong></p>`)
        : n.target ? html`<a class="btn primary" href=${n.target}>${n.label}</a>`
        : html`<button type="button" class="btn primary" onClick=${() => onPick(n)}>${n.label}</button>`}
      ${n.text ? (n.kind === 'planner' || n.id === 'use_suggestion' ? html`<details class="cmp-why"><summary>Why this task?</summary><p class="small">${n.text}</p></details>` : html`<p class="small">${n.text}</p>`) : null}</div>` : null}
    ${snap.context.state === 'ambiguous' ? html`<ul class="cmp-cands">${snap.context.candidates.map((c) => html`<li key=${c.workflow}>
      <button type="button" class="btn" onClick=${() => onPick({ ticket: c.ticket, workflow: c.workflow })}>${c.ticket} · ${stageLabel(c.stage)} · ${c.repository}</button>
      <span class="muted small"> ${c.evidence}</span></li>`)}</ul>` : null}
    ${snap.focus ? html`<ul class="cmp-facts">${snap.focus.facts.map((f, i) => html`<li key=${i}>${f}</li>`)}</ul>` : null}
    <details class="more"><summary>Data sources</summary><p class="small">${sourceSummary(snap.sources)}</p><${SourceList} sources=${snap.sources} /></details>

  </section>`;
}

// ------------------------------------------------------------------ Updates: every recorded alert, ten a page
// Paged through the attention read (signed cursors bound to the filter and content). Acknowledge / Snooze / Show again
// are the existing protected presentation actions; they never change delivery or test state. The filter ticket is a
// filter only: it never becomes the selected task.
function Updates({ params, get, act, busy, revoke, refreshSeq, onBack }) {
  const fticket = KEY_RX.test(params.filter_ticket || '') ? params.filter_ticket : '';
  const seekId = params.alert || '';
  const [scope, setScope] = useState(fticket ? 'ticket' : 'all');
  const [status, setStatus] = useState('active');
  const [pages, setPages] = useState([null]);  // the cursor that loads each page seen so far; page 1 needs none
  const [idx, setIdx] = useState(0);
  const [data, setData] = useState(null), [err, setErr] = useState(''), [note, setNote] = useState('');
  const [hl, setHl] = useState('');
  const seq = useRef(0), focused = useRef(''), headRef = useRef(null), rangeRef = useRef(null), first = useRef(true);
  const filterKey = scope === 'ticket' ? fticket : '';
  const fail = (e, n) => {
    if (e.revoked || n !== seq.current) return;
    if (e.status === 403) { revoke(); return; }
    setErr(e.message);
  };
  // Page 1, then forward to page `target` (or until `seek` is on the page), at most ALERT_PAGES pages.
  async function walk(target, seek) {
    const n = ++seq.current;
    try {
      let cursors = [null], i = 0;
      let page = await get(attUrl(status, filterKey, null));
      const hit = () => !!seek && page.items.some((it) => it.id === seek);
      while (page.cursor && i < ALERT_PAGES - 1 && (seek ? !hit() : i < target)) {
        const c = page.cursor;
        page = await get(attUrl(status, filterKey, c));
        if (n !== seq.current) return;
        cursors.push(c); i++;
      }
      if (n !== seq.current) return;
      if (seek && !hit()) {
        if (i) { cursors = [null]; i = 0; page = await get(attUrl(status, filterKey, null)); if (n !== seq.current) return; }
        setNote('That alert is no longer active' + (status === 'active' ? '' : ' in this list') + '. It may have been acknowledged, snoozed or resolved.');
        setHl('');
      } else if (seek) setHl(seek);
      setPages(cursors); setIdx(i); setData(page); setErr('');
    } catch (e) { fail(e, n); }
  }
  async function go(i) {
    const cursor = i === idx + 1 ? data.cursor : pages[i];
    const n = ++seq.current;
    try {
      const page = await get(attUrl(status, filterKey, cursor));
      if (n !== seq.current) return;
      const next = pages.slice(0, i); next[i] = cursor;
      setPages(next); setIdx(i); setData(page); setNote(''); setErr('');
      setTimeout(() => rangeRef.current && rangeRef.current.focus(), 0);
    } catch (e) {
      if (e.status === 400 && /stale or invalid cursor/.test(e.message)) {
        await walk(0);
        setNote('The alert list changed since it was loaded; showing page 1 again.');
        return;
      }
      fail(e, n);
    }
  }
  async function doAct(name, it, extra) {
    const res = await act(name, Object.assign({ item: it.id, generation: it.generation }, extra || {}));
    if (res) await walk(idx);  // the same page again, from fresh cursors (the action changed the list)
  }
  useEffect(() => {
    const seek = status === 'active' ? seekId : '';
    if (!first.current) setNote('');
    first.current = false;
    walk(0, seek);
  }, [scope, status, refreshSeq, seekId]);
  useEffect(() => () => { seq.current += 1; }, []);
  useEffect(() => {  // a linked alert: focus its row once; otherwise land on the heading
    if (!data) return;
    if (hl && focused.current !== hl) {
      const row = document.querySelector('[data-alert="' + (window.CSS && CSS.escape ? CSS.escape(hl) : hl) + '"]');
      if (row) { focused.current = hl; row.scrollIntoView({ block: 'center' }); row.focus({ preventScroll: true }); }
    } else if (!hl && !focused.current && headRef.current) { focused.current = '-'; headRef.current.focus(); }
  }, [data, hl]);
  const items = data ? data.items : [];
  const from = data && data.total ? data.offset + 1 : 0, to = data ? data.offset + items.length : 0;
  const quietWord = 'acknowledged or snoozed';
  return html`<section class="sec cmp-updates" aria-labelledby="cmp-up-h">
    <div class="sec-head"><h2 id="cmp-up-h" tabindex="-1" ref=${headRef}>Alerts across your tasks</h2><p class="sub">Recorded alerts only; some sources may be missing.</p></div>
    ${onBack ? html`<p><button type="button" class="btn quiet" onClick=${onBack}>Back to the task</button></p>` : null}
    ${data ? html`<p class="cmp-up-total"><strong>${plural(data.active_total, 'active alert')}</strong> <span class="muted small">across your profile${data.quiet_total ? ' · ' + data.quiet_total + ' ' + quietWord : ''}</span></p>` : null}
    <div class="cmp-up-filters">
      ${fticket ? html`<fieldset class="cmp-radio"><legend>Tasks</legend>
        <label><input type="radio" name="cmp-up-scope" checked=${scope === 'all'} onChange=${() => setScope('all')} /> All tasks</label>
        <label><input type="radio" name="cmp-up-scope" checked=${scope === 'ticket'} onChange=${() => setScope('ticket')} /> This ticket (${fticket})</label></fieldset>` : null}
      <fieldset class="cmp-radio"><legend>Show</legend>
        <label><input type="radio" name="cmp-up-status" checked=${status === 'active'} onChange=${() => setStatus('active')} /> Active</label>
        <label><input type="radio" name="cmp-up-status" checked=${status === 'quiet'} onChange=${() => setStatus('quiet')} /> Acknowledged & snoozed</label></fieldset></div>
    ${data && scope === 'ticket' ? html`<p class="small cmp-up-filtered">${fticket} only: ${data.total} ${status === 'active' ? 'active' : quietWord} (this ticket's count; the total above is across your profile)</p>` : null}
    ${data && status === 'quiet' && data.required_quiet ? html`<p class="small muted">${plural(data.required_quiet, 'required item')} stay listed here while acknowledged or snoozed.</p>` : null}
    ${note ? html`<p class="small" role="status"><${Status} kind="warn">${note}</${Status}></p>` : null}
    ${err ? html`<p role="alert" class="small">${err} <button type="button" class="btn quiet" onClick=${() => walk(idx)}>Retry</button></p>` : null}
    ${!data ? (err ? null : html`<${Skeleton} lines=${4} />`) : !data.total ? html`<p class="cmp-up-none">${status === 'active' ? 'No active recorded alerts' + (scope === 'ticket' ? ' for ' + fticket : '') : 'No acknowledged or snoozed alerts' + (scope === 'ticket' ? ' for ' + fticket : '')}.</p>`
      : html`<ul class="cmp-att-list" aria-label=${status === 'active' ? 'Active alerts' : 'Acknowledged and snoozed alerts'}>${items.map((a) => {
        const st = (a.presentation || {}).state || 'active';
        return html`<li key=${a.id} data-alert=${a.id} tabindex=${a.id === hl ? '-1' : null} aria-current=${a.id === hl ? 'true' : null}
          class=${'cmp-att-item' + (st !== 'active' ? ' quiet' : '') + (a.id === hl ? ' hl' : '')}>
          <p><span class="tkey">${a.ticket}</span> · <strong>${a.label}</strong>${a.required ? html` <span class="muted small">(required)</span>` : null}</p>
          <p class="small">${a.text}</p>
          <p class="small muted">${a.source}${st !== 'active' && a.presentation.label ? ' · ' + a.presentation.label : ''}${a.links && a.links.ticket ? html` · <a href=${a.links.ticket}>Open ${a.ticket}</a>` : null}</p>
          ${a.presentation && a.presentation.changed && st === 'active' ? html`<p class="small"><${Status} kind="warn">${a.presentation.label}</${Status}></p>` : null}
          <div class="btnline">${st === 'active' ? html`
            <button type="button" class="btn quiet" disabled=${busy} aria-label=${'Acknowledge ' + a.label + ' for ' + a.ticket} onClick=${() => doAct('attention_ack', a)}>Acknowledge</button>
            <select class="cmp-snooze" aria-label=${'Snooze ' + a.label + ' for ' + a.ticket} value="" disabled=${busy}
              onChange=${(e) => { const v = e.currentTarget.value; e.currentTarget.value = ''; if (v) doAct('attention_snooze', a, { duration: v }); }}>
              <option value="">Snooze…</option>${(data.snooze || []).map((s) => html`<option key=${s.id} value=${s.id}>${s.label}</option>`)}</select>`
            : html`<button type="button" class="btn quiet" disabled=${busy} aria-label=${'Show again ' + a.label + ' for ' + a.ticket} onClick=${() => doAct('attention_unsnooze', a)}>Show again</button>`}</div></li>`; })}</ul>
      <div class="cmp-pager"><p class="cmp-range" tabindex="-1" ref=${rangeRef}>Showing ${from}–${to} of ${data.total}</p>
        <div class="btnline"><button type="button" class="btn" disabled=${idx === 0} onClick=${() => go(idx - 1)}>Previous</button>
          <button type="button" class="btn" disabled=${!data.more} onClick=${() => go(idx + 1)}>Next</button></div></div>`}
    ${data && data.left_out ? html`<p class="small muted">${data.left_out} assigned to others left out.</p>` : null}
    ${data ? html`<p class="muted small">${data.semantics}.</p>` : null}
  </section>`;
}

// ------------------------------------------------------------------ Daily Planner
function Planner({ visible, data, sel, onSelect, onMore, onGroup, group, filter, setFilter, busy }) {
  const [limit, setLimit] = useState(8);
  // Keep the expanded page size when switching tasks, without rendering a hidden list or loader.
  if (!visible) return null;
  if (!data) return html`<${Skeleton} lines=${6} />`;
  const f = filter.trim().toLowerCase();
  const items = data.items.filter((c) => !f || [c.ticket, c.title || '', ...c.attempts.map(a => a.repository)].join(' ').toLowerCase().includes(f));
  const groups = [];
  items.slice(0, limit).forEach((c) => { let g = groups.find((x) => x.id === c.group); if (!g) { g = { id: c.group, label: c.group_label, items: [] }; groups.push(g); } g.items.push(c); });
  return html`<section class="sec cmp-planner" aria-labelledby="cmp-planner-h">
    <div class="sec-head"><h2 id="cmp-planner-h">Daily Planner</h2><p class="sub">${data.scope}</p></div>
    <div class="cmp-filters">
      <${Field} id="cmp-group" label="Stage"><select id="cmp-group" value=${group} onChange=${(e) => onGroup(e.currentTarget.value)}>
        <option value="all">All open stages</option>${data.groups.map((g) => html`<option key=${g.id} value=${g.id}>${g.label} (${g.count})</option>`)}</select></${Field}>
      <${Field} id="cmp-filter" label="Filter loaded tasks"><input id="cmp-filter" type="search" value=${filter} onInput=${(e) => setFilter(e.currentTarget.value)} placeholder="Ticket, title or repository" onKeyDown=${(e) => { if (e.key === 'Escape') { e.preventDefault(); setFilter(''); } }} aria-describedby="cmp-results" /></${Field}></div>
    <div class="cmp-results"><p id="cmp-results" class="small muted" role="status">${f ? plural(items.length, 'matching task') + ' in ' + data.items.length + ' loaded' : plural(data.items.length, 'loaded task')}${data.more ? ' · More tasks available' : ''}</p>
      ${filter ? html`<button type="button" class="btn quiet" onClick=${() => { setFilter(''); document.getElementById('cmp-filter')?.focus(); }}>Clear search</button>` : null}</div>
    ${data.empty ? html`<${Empty} title=${data.empty} />` : null}
    ${f && !items.length && !data.empty ? html`<${Empty} title="No matching loaded tasks">Try a ticket key, title or repository.${data.more ? ' Load more tasks to search further.' : ''}</${Empty}>` : null}
    ${groups.map((g) => html`<section key=${g.id} class="cmp-group" aria-labelledby=${'cmp-g-' + g.id}><h3 id=${'cmp-g-' + g.id}>${g.label} <span class="muted small">(${g.items.length})</span></h3>
      <ul class="cmp-cards">${g.items.map((c) => html`<li key=${c.ticket} class=${'cmp-card' + (sel.ticket === c.ticket ? ' on' : '')}>
        <button type="button" class="btn quiet cmp-pick" aria-current=${sel.ticket === c.ticket ? 'true' : null} onClick=${() => onSelect(c)}>
          <span class="tkey">${c.ticket}</span> <span class="cmp-title">${c.title || 'Untitled task'}</span></button>
        <p class="small muted">${[c.priority && c.priority !== 'Unavailable' ? 'Priority ' + c.priority : '', c.jira_status !== 'Unavailable' && c.jira_status].filter(Boolean).join(' · ')}${c.blockers.length ? html` <strong>${plural(c.blockers.length, 'blocker')}</strong>` : null}</p>
        <details class="more cmp-task-details"><summary>Task details</summary>
        <p class="small">${c.action} · ${stageLabel(c.stage)}</p>
        <p class="small muted">${c.why}</p>
        <p class="small muted">${c.criteria.label}${c.blockers.length ? ' · Blocked: ' + c.blockers[0] : ''}</p>
        ${c.attempts.length ? html`<ul class="cmp-attempts" aria-label=${'Attempts of ' + c.ticket}>${c.attempts.map((a) => html`<li key=${a.workflow}>
          <button type="button" class="btn" onClick=${() => onSelect(c, a.workflow)}>Attempt in ${a.repository} · ${stageLabel(a.stage)}</button></li>`)}</ul>` : null}
        ${c.reconstruction ? html`<p class="small">${c.reconstruction}</p>` : null}</details></li>`)}</ul></section>`)}
    <div class="btnline">
      ${items.length > limit ? html`<button type="button" class="btn" onClick=${() => setLimit(limit + 8)}>Show more tasks (${items.length - limit})</button>`
        : data.more ? html`<button type="button" class="btn" disabled=${busy} onClick=${() => { setLimit(limit + 8); onMore(); }}>More tasks</button>` : null}
      ${group !== 'completed' && data.completed.count ? html`<button type="button" class="btn quiet" onClick=${() => onGroup('completed')}>Show completed (${data.completed.count})</button>` : null}</div>
  </section>`;
}

// ------------------------------------------------------------------ a ticket with tasks in several repositories
// Selecting its card shows its attempts to choose from (never the new-task form); starting another attempt is a
// separate, explicit choice.
function Chooser({ ctx, onPick, onNew }) {
  return html`<section class="sec" aria-labelledby="cmp-choose-h"><h2 id="cmp-choose-h">${ctx.ticket}: choose an attempt</h2>
    <p class="small">This ticket has a task in more than one repository. Choosing one only changes what you look at.</p>
    <ul class="cmp-cands">${ctx.candidates.map((c) => html`<li key=${c.workflow}>
      <button type="button" class="btn" onClick=${() => onPick(c)}>Attempt in ${c.repository} · ${stageLabel(c.stage)}</button>
      <span class="muted small"> ${c.evidence}</span></li>`)}</ul>
    <button type="button" class="btn quiet" onClick=${onNew}>Start an attempt in another repository</button></section>`;
}
// The attempts a ticket already has, shown under the another-repository form: viewing one is a separate choice.
function Existing({ ticket, list, onPick }) {
  if (!list.length) return null;
  return html`<section class="sec" aria-labelledby="cmp-exist-h"><h3 id="cmp-exist-h">Existing attempts of ${ticket}</h3>
    <p class="small">They are unchanged by a new attempt. Viewing one only changes what you look at.</p>
    <ul class="cmp-cands">${list.map((c) => html`<li key=${c.workflow}><button type="button" class="btn quiet" onClick=${() => onPick(c)}>View the attempt in ${c.repository || 'its repository'}${c.stage ? ' · ' + stageLabel(c.stage) : ''}</button></li>`)}</ul></section>`;
}

// ------------------------------------------------------------------ new task: proposed baseline -> confirm
const base = (p) => String(p || '').split(/[\\/]/).filter(Boolean).pop() || '';
function NewTask({ ticket, act, busy, revoke, gen, another, used, onReady, confirmLabel }) {
  const [prop, setProp] = useState(null), [err, setErr] = useState('');
  const [inst, setInst] = useState(0), [repo, setRepo] = useState(''), [keep, setKeep] = useState({}), [extra, setExtra] = useState('');
  useEffect(() => {
    let live = true;
    api(url('proposal', '', ticket)).then((d) => {
      if (!live) return;
      if (gen.current && d.profile_generation !== gen.current) { revoke(); return; }
      setProp(d); setRepo((another && d.repositories.find((r) => !used.includes(base(r)))) || d.repositories[0] || ''); setKeep({});
    }, (e) => { if (live) { if (e.status === 403) revoke(); setErr(e.message); } });
    return () => { live = false; };
  }, [ticket]);
  useEffect(() => { if (prop && onReady) onReady(); }, [prop]);  // the form is shown: a deep link may land on it
  if (err) return html`<p role="alert">${err}</p>`;
  if (!prop) return html`<${Skeleton} lines=${4} />`;
  const p = prop.proposals[inst] || { available: false, reason: 'No confirmed Jira account' };
  const rows = p.available ? p.confirmable.criteria : [];
  const chosen = rows.filter((r) => keep[r.id] !== false);
  const confirm = () => {
    let next = Math.max(0, ...rows.map((r) => +(/^ac(\d+)$/.exec(r.id) || [0, 0])[1])) + 1;
    const manual = extra.split('\n').map((s) => s.trim()).filter(Boolean).map((text) => ({ id: 'ac' + next++, text, source: 'local clarification' }));
    const dropped = chosen.length < rows.length;
    act('create', { ticket, location: repo, jira_instance: p.instance || '', criteria: chosen.concat(manual),
      completeness: dropped || !p.available ? 'partial' : p.confirmable.completeness, coverage: p.available ? p.confirmable.coverage : undefined });
  };
  return html`<section class="sec" aria-labelledby="cmp-new-h"><h2 id="cmp-new-h" tabindex="-1">${another ? ticket + ': start an attempt in another repository' : ticket + ': confirm the requirement baseline'}</h2>
    ${another ? html`<p class="small">A separate task for the repository you choose below, with its own baseline and plan. Existing attempts are not changed and none is selected.</p>` : null}
    <p class="small">Proposed from the cached Jira card. Nothing is a requirement until you confirm it here; this never changes Jira.</p>
    ${prop.proposals.length > 1 ? html`<${Field} id="cmp-inst" label="Jira instance"><select id="cmp-inst" value=${inst} onChange=${(e) => setInst(+e.currentTarget.value)}>
      ${prop.proposals.map((x, i) => html`<option key=${i} value=${i}>${x.instance || 'Configured account'}</option>`)}</select></${Field}>` : null}
    ${!p.available ? html`<p><${Status} kind="warn">${p.reason}</${Status}></p>` : null}
    ${p.state ? html`<p><${Status} kind="warn">${p.state}</${Status}></p>` : null}
    ${p.truncated ? html`<p><${Status} kind="warn">The cached description is cut at 3,000 characters: criteria beyond it are missing.</${Status}></p>` : null}
    ${rows.length ? html`<fieldset class="cmp-crit"><legend>Proposed criteria (confirm the ones that are requirements)</legend>
      ${rows.map((r) => html`<label key=${r.id} class="cmp-check"><input type="checkbox" checked=${keep[r.id] !== false} onChange=${(e) => setKeep(Object.assign({}, keep, { [r.id]: e.currentTarget.checked }))} />
        <span><strong>${r.id}</strong> ${r.text} <span class="muted small">(${r.source})</span></span></label>`)}</fieldset>` : html`<p>Coverage unavailable: no confirmed criteria in the cached card.</p>`}
    ${p.available && p.gaps.length ? html`<details class="more" open><summary>Missing or incomplete (${p.gaps.length})</summary><ul>${p.gaps.map((g, i) => html`<li key=${i}>${g}</li>`)}</ul></details>` : null}
    ${p.available && p.proposed.length ? html`<details class="more"><summary>Jira comments (${p.proposed.length}): proposals only</summary><ul>${p.proposed.map((c) => html`<li key=${c.id}>${c.text} <span class="muted small">${c.label}</span></li>`)}</ul></details>` : null}
    <${Field} id="cmp-extra" label="Add local clarifications (one per line)" help="Kept as local criteria; Jira is not changed."><textarea id="cmp-extra" rows="3" value=${extra} onInput=${(e) => setExtra(e.currentTarget.value)} /></${Field}>
    <${Field} id="cmp-repo" label="Repository"><select id="cmp-repo" value=${repo} onChange=${(e) => setRepo(e.currentTarget.value)}>
      ${prop.repositories.map((r) => html`<option key=${r} value=${r}>${r}${another && used.includes(base(r)) ? ' (has an attempt)' : ''}</option>`)}</select></${Field}>
    <button type="button" class="btn primary" disabled=${busy || !repo || (!chosen.length && !extra.trim())} onClick=${confirm}>${confirmLabel || 'Confirm baseline'}</button>
  </section>`;
}

// ------------------------------------------------------------------ requirements: revise the confirmed baseline
// Uses the existing `requirements` action: criterion IDs and weights are kept, an excluded criterion stays on record
// with its reason, cited source lineage (fragment, digest, parent) travels with each row. Stage gates show the
// prerequisite (never an inert button): nothing pauses, reopens or cancels on its own.
const KEEP = ['id', 'text', 'weight', 'excluded', 'rationale', 'source', 'fragment', 'digest', 'parent'];
const nextId = (rows) => 'ac' + (Math.max(0, ...rows.map((r) => +((/^ac(\d+)$/.exec(r.id) || [0, 0])[1]))) + 1);
const norm = (s) => String(s || '').toLowerCase().replace(/\s+/g, ' ').trim();
// A cached Jira proposal row added to the revision: a new ID, its wording, weight, source and cited fragment kept.
function fromProposal(c, rows) {
  const out = { id: nextId(rows), excluded: false, rationale: '' };
  ['text', 'weight', 'source', 'fragment', 'digest'].forEach((k) => { if (c[k] != null) out[k] = c[k]; });
  if (!out.weight) out.weight = 1;
  return out;
}
function reqGate(d, jobs) {
  const active = jobs && jobs.active && jobs.active[0];
  const dispatch = (d.handoff || {}).dispatch;
  if (d.archived) return { text: 'This task is archived; its requirements are kept as history.' };
  if (d.stage === 'planning' || active) return { text: 'A plan job is running. Wait for it to finish, or cancel it explicitly under Job status, before changing the requirements.', go: ['plan', 'job'], label: 'Go to job status' };
  if (ACTIVE.includes(d.stage)) return { text: 'Development is active. Pause the task explicitly first (capture keeps running), then revise the requirements.', go: ['resume', 'actions'], label: 'Go to Pause task' };
  if (d.stage === 'execution_ready' || (d.stage === 'approved' && ['dispatching', 'unknown'].includes(dispatch))) return { text: 'A handoff was copied or its outcome is unknown. Record the handoff outcome first.', go: ['handoff', 'outcome'], label: 'Go to the handoff outcome' };
  if (d.stage === 'completed') return { text: 'This task is completed. Reopen it explicitly first; its completion history is kept.', go: ['resume', 'actions'], label: 'Go to Reopen' };
  return null;
}
function Requirements({ d, jobs, act, busy, goTab, form, setForm, revoke, gen, say, open, conflict }) {
  const f = form || {};
  const [prop, setProp] = useState(null);
  const gate = reqGate(d, jobs);
  const b = d.baseline;
  const change = (patch) => setForm(Object.assign({}, f, patch, { dirty: true }));
  const row = (i, patch) => change({ rows: f.rows.map((x, j) => (j === i ? Object.assign({}, x, patch) : x)) });
  async function start() {
    if (f.rows && f.dirty) { setForm(Object.assign({}, f, { editing: true })); if (!prop) loadProposal(); return; }
    try {
      const ed = await api(url('editor', d.workflow));
      if (ed.profile_generation !== gen.current) { revoke(); return; }
      const bl = ed.baseline;
      setForm({ editing: true, dirty: false, revision: ed.revision, baseline: bl.id, completeness: bl.completeness,
        rows: bl.criteria.map((c) => Object.assign({}, c)), rationale: '', add: '',
        assumed: (bl.assumptions || []).join('\n') });
      loadProposal();
    } catch (e) { if (e.status === 403) revoke(); else say(e.message); }
  }
  async function loadProposal() {
    try {
      const p = await api(url('proposal', '', d.ticket));
      if (p.profile_generation !== gen.current) { revoke(); return; }
      setProp(p);
    } catch (e) { if (e.status === 403) revoke(); else setProp({ error: e.message }); }
  }
  async function save() {
    const criteria = f.rows.map((r) => { const o = {}; KEEP.forEach((k) => { if (r[k] !== undefined && r[k] !== null) o[k] = r[k]; }); return o; });
    const ok = await act('requirements', { criteria, completeness: f.completeness, rationale: f.rationale,
      assumptions: f.assumed == null ? undefined : f.assumed.split('\n').map((x) => x.trim()).filter(Boolean) }, f.revision);
    if (ok) setForm({});
  }
  const problems = [];
  if (f.rows) {
    f.rows.forEach((r) => {
      if (!String(r.text || '').trim()) problems.push(r.id + ' needs wording');
      if (r.excluded && !String(r.rationale || '').trim()) problems.push('say why ' + r.id + ' is excluded');
    });
    if (!f.dirty) problems.push('change a criterion, its inclusion, an assumption or the completeness');
    if (!String(f.rationale || '').trim()) problems.push('write why the requirements change');
  }
  const p0 = prop && prop.proposals ? prop.proposals.find((x) => x.available) : null;
  const known = new Set((f.rows || []).map((r) => norm(r.text)));
  const offered = p0 ? p0.confirmable.criteria.filter((c) => !known.has(norm(c.text))) : [];
  const editor = f.rows ? html`<div class="cmp-editor cmp-req-ed">
    ${conflict === 'requirements' ? html`<p class="small cmp-conflict" role="status"><${Status} kind="warn">Changed since you started</${Status}> The newest confirmed baseline is listed above for comparison; your edits below are kept.</p>` : null}
    <fieldset class="cmp-crit"><legend>Criteria (IDs and weights are kept)</legend>
      ${f.rows.map((r, i) => html`<div key=${r.id} class="cmp-req-row">
        <${Field} id=${'cmp-rq-' + r.id} label=${r.id + ' · weight ' + r.weight}><textarea id=${'cmp-rq-' + r.id} rows="2" value=${r.text} onInput=${(e) => row(i, { text: e.currentTarget.value })} /></${Field}>
        <label class="cmp-check"><input type="checkbox" checked=${!!r.excluded} onChange=${(e) => row(i, { excluded: e.currentTarget.checked })} /><span>Excluded from ${r.id}'s task: kept on record, not counted as a requirement</span></label>
        ${r.excluded ? html`<${Field} id=${'cmp-rq-why-' + r.id} label=${'Why ' + r.id + ' is excluded'}><input id=${'cmp-rq-why-' + r.id} value=${r.rationale || ''} onInput=${(e) => row(i, { rationale: e.currentTarget.value })} /></${Field}>` : null}
        <p class="small muted">Source: ${r.source || 'local clarification'}${r.parent ? ' · split from ' + r.parent : ''}${r.fragment ? ' · cited from the cached ' + (r.fragment.field || 'card') : ''}</p></div>`)}
    </fieldset>
    <section class="cmp-req-prop" aria-labelledby="cmp-rq-prop-h"><h4 id="cmp-rq-prop-h" class="small">Cached Jira proposal</h4>
      ${!prop ? html`<p class="small muted">Reading the cached card…</p>` : prop.error ? html`<p class="small muted">Unavailable: ${prop.error}</p>`
        : !p0 ? html`<p class="small muted">Unavailable: ${(prop.proposals[0] || {}).reason || 'no confirmed Jira account'}</p>`
        : html`<p class="small">Completeness ${p0.completeness}${p0.state ? ' · ' + p0.state : ''}${p0.truncated ? ' · the cached description is cut at 3,000 characters' : ''}</p>
          ${p0.gaps.length ? html`<ul class="small">${p0.gaps.map((g, i) => html`<li key=${i}>${g}</li>`)}</ul>` : null}
          ${offered.length ? html`<ul class="cmp-plain">${offered.map((c) => html`<li key=${c.id}><span class="small">${c.text} <span class="muted">(${c.source})</span></span>
            <button type="button" class="btn quiet" onClick=${() => change({ rows: f.rows.concat([fromProposal(c, f.rows)]) })}>Add as ${nextId(f.rows)}</button></li>`)}</ul>`
            : html`<p class="small muted">Every proposed criterion is already in this baseline.</p>`}`}</section>
    <${Field} id="cmp-rq-add" label="Add a local criterion"><textarea id="cmp-rq-add" rows="2" value=${f.add || ''} onInput=${(e) => setForm(Object.assign({}, f, { add: e.currentTarget.value }))} /></${Field}>
    <button type="button" class="btn quiet" disabled=${!(f.add || '').trim()} onClick=${() => change({ rows: f.rows.concat([{ id: nextId(f.rows), text: f.add.trim(), weight: 1, excluded: false, rationale: '', source: 'local clarification' }]), add: '' })}>Add criterion</button>
    <${Field} id="cmp-rq-assumed" label="Assumptions, one per line"><textarea id="cmp-rq-assumed" rows="2" value=${f.assumed || ''} onInput=${(e) => change({ assumed: e.currentTarget.value })} /></${Field}>
    <${Field} id="cmp-rq-comp" label="Completeness"><select id="cmp-rq-comp" value=${f.completeness} onChange=${(e) => change({ completeness: e.currentTarget.value })}>
      <option value="complete">Complete: every requirement is listed</option><option value="partial">Partial: some may be missing</option><option value="unavailable">Unavailable</option></select></${Field}>
    <${Field} id="cmp-rq-why" label="Why the requirements change (required)"><textarea id="cmp-rq-why" rows="2" value=${f.rationale || ''} onInput=${(e) => setForm(Object.assign({}, f, { rationale: e.currentTarget.value }))} /></${Field}>
    <div class="btnline"><button type="button" class="btn primary" disabled=${busy || problems.length > 0} onClick=${save}>Save revised requirements</button>
      <button type="button" class="btn quiet" onClick=${() => setForm(Object.assign({}, f, { editing: false }))}>Hide editor (keeps your changes)</button>
      ${f.dirty ? html`<span class="muted small">Not saved yet</span>` : null}</div>
    <p class="small muted">${problems.length ? 'To save: ' + problems.join('; ') + '.' : 'Saving keeps every earlier baseline and plan version; a plan under review goes back to review against the new baseline, and an approved handoff not yet copied is superseded.'}</p>
  </div>` : null;
  return html`<details class="more cmp-reqs" data-section="requirements" open=${!!(open || f.editing)}>
    <summary>Requirements (${plural(b.criteria_total, 'criterion', 'criteria')} · ${b.completeness})</summary>
    <p class="small">The confirmed baseline this plan is measured against. Jira is never changed from here.</p>
    <ul class="cmp-plain small">${b.criteria.map((c) => html`<li key=${c.id}><strong>${c.id}</strong> ${c.text} <span class="muted">· weight ${c.weight}${c.excluded ? ' · excluded' : ''}</span></li>`)}</ul>
    ${b.criteria_total > b.criteria.length ? html`<p class="small muted">${b.criteria_total - b.criteria.length} more; the editor loads all of them.</p>` : null}
    ${b.gaps.length ? html`<p class="small"><${Status} kind="warn">Requirements incomplete</${Status}> ${b.gaps.join('; ')}</p>` : null}
    ${gate ? html`<p class="small"><${Status} kind="warn">Not editable now</${Status}> ${gate.text}</p>
        ${gate.go ? html`<button type="button" class="btn" onClick=${() => goTab(gate.go[0], gate.go[1])}>${gate.label}</button>` : null}`
      : f.editing ? editor
      : html`<button type="button" class="btn" disabled=${busy} onClick=${start}>${f.rows && f.dirty ? 'Continue revising requirements' : 'Revise requirements'}</button>`}
  </details>`;
}

// ------------------------------------------------------------------ plan versions, generation, editor, job status
/** The draft of one saved version (or an empty one). `kept` holds what the fields don't show but the new version must
 *  keep: decisions about open criteria, the link of a part to its full plan, and the assumptions. */
export function draftOf(data) {
  const p = data.plan;
  return { open: true, dirty: false, revision: data.revision, baseline: data.baseline,
    fields: p ? Object.assign({ text: p.text }, p.sections) : Object.fromEntries(['text'].concat(SECTIONS).map((k) => [k, ''])), steps: p ? p.steps : null,
    kept: p ? Object.fromEntries(['dispositions', 'part', 'assumptions'].filter((k) => p[k]).map((k) => [k, p[k]])) : {} };
}
/** What saving a draft sends. */
export function planOf(draft) {
  const ids = ((draft.baseline || {}).criteria || []).map((c) => c.id);
  const steps = draft.steps || [{ id: 'implementation', text: draft.fields.approach || 'Implement the plan', criteria: ids },
    { id: 'verification', text: draft.fields.verification || 'Verify the criteria', kind: 'verification', depends_on: ['implementation'], criteria: ids }];
  const kept = Object.assign({}, draft.kept || {});
  if (draft.assumed != null) kept.assumptions = draft.assumed.split('\n').map((x) => x.trim()).filter(Boolean);
  if (kept.part && kept.part.needs) {  // a removed step needs nothing any more
    const here = steps.map((s) => s.id);
    kept.part = Object.assign({}, kept.part, { needs: Object.fromEntries(Object.entries(kept.part.needs).filter((x) => here.includes(x[0]))) });
  }
  return Object.assign({}, draft.fields, kept, { steps });
}
/** Changes to a draft's steps; every part of a step they don't name stays as it was saved. */
export const editSteps = {
  text: (steps, id, v) => steps.map((s) => (s.id === id ? Object.assign({}, s, { text: v }) : s)),
  criterion: (steps, id, cid, on, all) => steps.map((s) => (s.id === id ? Object.assign({}, s, { criteria: all.filter((c) => (c === cid ? on : (s.criteria || []).includes(c))) }) : s)),
  supporting: (steps, id, v) => steps.map((s) => { if (s.id !== id) return s; const x = Object.assign({}, s, { supporting: v }); if (!v.trim()) delete x.supporting; return x; }),
  remove: (steps, id) => steps.filter((s) => s.id !== id).map((s) => ((s.depends_on || []).includes(id) ? Object.assign({}, s, { depends_on: s.depends_on.filter((x) => x !== id) }) : s)),
};
// The steps of the version being edited: their text, the criteria they serve and why a supporting step is needed. Every
// other part of a step stays as it was saved. `refused` is the server's answer to the last save, shown where it applies.
function StepEditor({ draft, change, refused }) {
  const all = (draft.baseline || {}).criteria || [], steps = draft.steps;
  const remove = (id) => {
    const at = steps.findIndex((s) => s.id === id);
    change(editSteps.remove(steps, id));
    const next = steps[at + 1] || steps[at - 1];  // keyboard focus goes to the neighbour, not to the top of the page
    setTimeout(() => { const el = document.getElementById(next ? 'cmp-step-' + next.id : 'cmp-steps-h'); if (el) el.focus(); }, 0);
  };
  const names = (id) => refused.split(/(?<=\.)\s+/).some((x) => x.startsWith('Step ' + id + ' '));
  return html`<div data-section="steps"><h4 id="cmp-steps-h" tabindex="-1">Steps (${steps.length})</h4>
    <p class="small muted">Link each step to the criteria it serves. A step that serves none needs a reason.</p>
    ${refused ? html`<p class="small" id="cmp-steps-refused" role="alert"><${Status} kind="warn">Not saved</${Status}> ${refused} Your text is kept.</p>` : null}
    ${steps.map((s) => {
      const f = 'cmp-step-' + s.id, bad = refused && names(s.id);
      return html`<fieldset key=${s.id} class="cmp-crit"><legend>Step ${s.id} · ${s.kind || 'implementation'}</legend>
        ${(s.depends_on || []).length ? html`<p class="small muted">After: ${s.depends_on.join(', ')}</p>` : null}
        <${Field} id=${f} label=${'What step ' + s.id + ' does'}><textarea id=${f} rows="2" value=${s.text || ''} aria-invalid=${bad ? 'true' : null} aria-describedby=${bad ? 'cmp-steps-refused' : null}
          onInput=${(e) => change(editSteps.text(steps, s.id, e.currentTarget.value))} /></${Field}>
        ${all.map((c) => html`<label key=${c.id} class="cmp-check"><input type="checkbox" checked=${(s.criteria || []).includes(c.id)}
          onChange=${(e) => change(editSteps.criterion(steps, s.id, c.id, e.currentTarget.checked, all.map((x) => x.id)))} /><span>${critLabel(c.id)} ${c.text}${c.excluded ? ' (excluded)' : ''}</span></label>`)}
        <${Field} id=${f + '-why'} label="Supporting: why the plan needs it"><input id=${f + '-why'} value=${s.supporting || ''} onInput=${(e) => change(editSteps.supporting(steps, s.id, e.currentTarget.value))} /></${Field}>
        <button type="button" class="btn quiet" onClick=${() => remove(s.id)}>Remove step ${s.id}</button></fieldset>`;
    })}</div>`;
}

function PlanTab({ d, jobs, rev, act, busy, draft, setDraft, revoke, gen, say, goTab, form, setForm, reqForm, setReqForm, section, conflict }) {
  const [view, setView] = useState(null), [refused, setRefused] = useState('');
  const caps = rev ? rev.capabilities : null;
  const improving = rev && ((rev.choices.find((c) => c.action === 'Improve Plan') || {}).modes || {}).claude;
  const advice = improving && improving.suggested === false ? improving.advice : '';
  const active = jobs && jobs.active && jobs.active[0];
  const editable = EDITABLE.includes(d.stage) || d.stage === 'new' || (d.stage === 'paused' && d.approved_plan);
  const f = form || {};
  const budget = !jobs ? 'Reading the budget…' : jobs.budget && jobs.budget.plan_call_ceiling != null
    ? 'Up to $' + jobs.budget.plan_call_ceiling + ' for this call · $' + jobs.budget.remaining + ' left today'
    : (jobs.budget && jobs.budget.plan_reason) || 'Budget unavailable';
  const last = jobs && (jobs.jobs || []).find((j) => j.kind === 'generate' || j.kind === 'improve');
  const retryable = !active && last && (last.state === 'failed' || last.state === 'outcome_unknown');
  const retryCap = caps && last ? (last.kind === 'improve' ? caps.improve_plan : caps.generate_plan) : null;
  const retryName = last && last.kind === 'improve' ? 'Improve with Claude' : 'Generate with Claude';
  async function open(pid) {
    try {
      let page = await api(url('diff', d.workflow, pid));
      if (page.profile_generation !== gen.current) { revoke(); return; }
      let text = page.text, out = page;
      for (let i = 0; page.cursor && i < 20; i++) { page = await api(url('plan', d.workflow, pid, page.cursor)); text += page.text; }
      setView(Object.assign({}, out, { text }));
    } catch (e) { if (e.status === 403) revoke(); say(e.message); }
  }
  async function edit(pid) {
    if (draft.dirty) { setDraft(Object.assign({}, draft, { open: true })); return; }
    try {
      const data = await api(url('editor', d.workflow, pid || ''));
      if (data.profile_generation !== gen.current) { revoke(); return; }
      setDraft(draftOf(data));
    } catch (e) { if (e.status === 403) revoke(); say(e.message); }
  }
  function field(k, v) { setDraft(Object.assign({}, draft, { dirty: true, fields: Object.assign({}, draft.fields, { [k]: v }) })); }
  async function save() {
    setRefused('');
    const ok = await act('save_plan', { plan: planOf(draft) }, draft.revision, setRefused);
    if (ok) setDraft({ open: false, dirty: false });
  }
  const noPlan = !d.selected_plan;
  return html`<div class="cmp-plan">
    ${noPlan ? html`<section class="sec" aria-labelledby="cmp-gen-h" data-section="manual"><h3 id="cmp-gen-h">Create a plan</h3>
      <p class="small">Writing the plan yourself costs nothing. Generating one with Claude is optional: one paid call within the budget below, run in the background, and you review the result before anything else happens.</p>
      <dl class="kv"><dt>Ticket</dt><dd>${d.ticket}</dd><dt>Repository</dt><dd>${d.repository}</dd>
        <dt>Requirement baseline</dt><dd>${plural(d.baseline.criteria_total, 'criterion', 'criteria')} · ${d.baseline.label} (${d.baseline.completeness})</dd>
        <dt>Context scope</dt><dd>Recorded ticket evidence for ${d.repository}: files, decisions, failed approaches, branches and release reminders; omissions are listed with the job</dd>
        <dt>Budget</dt><dd>${budget}</dd></dl>
      ${d.baseline.gaps.length ? html`<p class="small"><${Status} kind="warn">Requirements incomplete</${Status}> ${d.baseline.gaps[0]}</p>` : null}
      <div class="btnline"><button type="button" class="btn primary" data-focus disabled=${busy} onClick=${() => edit('')}>Write a plan manually</button>
        <button type="button" class="btn" disabled=${busy || !!active || !(caps && caps.generate_plan.available)} onClick=${() => act('generate_plan', {})}>Generate with Claude</button></div>
      ${caps && !caps.generate_plan.available ? html`<p class="small muted">Generate with Claude unavailable: ${caps.generate_plan.reason}</p>`
        : active ? html`<p class="small muted">Generate with Claude unavailable: a plan job is already running.</p>` : null}
    </section>` : null}
    <section class="sec cmp-job" aria-labelledby="cmp-job-h" data-section="job"><h3 id="cmp-job-h">${active ? 'Plan job: ' + active.label : 'Job status'}</h3>
      ${active ? html`<p class="small">${cap(active.kind)} · attempt ${active.attempt} · updated ${fmtTs(active.updated_at)}. Checks local job status every 15 seconds while this page is visible; it never restarts the job.</p>
        <button type="button" class="btn" disabled=${busy} onClick=${() => act('cancel_job', { job: active.id })}>Cancel job</button>`
        : html`<p class="small muted">No plan job is running.${jobs && jobs.jobs.length ? ' Last job: ' + jobs.jobs[0].label + (jobs.jobs[0].reason ? ' — ' + jobs.jobs[0].reason : '') : ''}</p>`}
      ${retryable ? html`<div class="cmp-retry-job">
        <p class="small"><${Status} kind="warn">${last.label}</${Status}> ${last.state === 'outcome_unknown' ? 'The provider may already have processed this attempt.' : 'This plan job failed.'} Nothing is retried automatically; refreshing never retries.</p>
        <p class="small">Budget: ${budget}</p>
        ${retryCap && !retryCap.available ? html`<p class="small muted">Retry unavailable: ${retryCap.reason}</p>` : html`
          <label class="cmp-check"><input type="checkbox" checked=${!!f.retryAck} onChange=${(e) => setForm(Object.assign({}, f, { retryAck: e.currentTarget.checked }))} />
            <span>${last.state === 'outcome_unknown' ? 'I understand a retry may duplicate the earlier call and its cost.' : 'I understand a retry makes a new paid Claude call.'}</span></label>
          <div class="btnline"><button type="button" class="btn" disabled=${busy || !f.retryAck}
            onClick=${() => act(last.kind === 'improve' ? 'improve_plan' : 'generate_plan', { retry: true }).then((r) => { if (r) setForm(Object.assign({}, f, { retryAck: false })); })}>Retry: ${retryName}</button>
            ${!f.retryAck ? html`<span class="muted small">Tick the acknowledgement to retry.</span>` : null}</div>`}</div>` : null}
    </section>
    ${!noPlan ? html`<section class="sec" aria-labelledby="cmp-vers-h" data-section="versions"><div class="sec-head"><h3 id="cmp-vers-h">Plan versions</h3><p class="sub">${d.plan_versions_total} saved; versions never change</p></div>
      <ul class="cmp-versions">${d.plan_versions.slice().reverse().map((v) => html`<li key=${v.id}>
        <span>Version ${v.number} · ${v.source === 'claude' ? 'Claude suggestion' : 'your edit'}${v.selected ? ' · selected' : ''}${v.approved ? ' · approved' : ''}${v.candidate === 'candidate' ? ' · candidate' : ''}${v.baseline_current ? '' : ' · older baseline'}</span>
        <span class="btnline"><button type="button" class="btn quiet" onClick=${() => open(v.id)}>View version ${v.number}</button>
          ${v.candidate === 'candidate' && EDITABLE.includes(d.stage) && v.baseline_current ? html`<button type="button" class="btn" disabled=${busy} onClick=${() => act('select_candidate', { plan_id: v.id })}>Select candidate</button>` :
            !v.selected && v.baseline_current && EDITABLE.includes(d.stage) ? html`<button type="button" class="btn quiet" disabled=${busy} onClick=${() => act('select_plan', { plan_id: v.id })}>Select for review</button>` : null}</span></li>`)}</ul>
      <div class="btnline" data-section="manual"><button type="button" class="btn" data-focus disabled=${busy || !editable} onClick=${() => edit(d.selected_plan)}>Edit a new version</button>
        <button type="button" class="btn" disabled=${busy || !!active || !(caps && caps.improve_plan.available) || !EDITABLE.includes(d.stage)} onClick=${() => act('improve_plan', {})}>Improve with Claude</button></div>
      ${caps && !caps.improve_plan.available ? html`<p class="small muted">Improve with Claude unavailable: ${caps.improve_plan.reason}</p>` : html`<p class="small muted">Improve with Claude: ${(jobs && jobs.budget && (jobs.budget.improve_estimate || {}).text) || budget + '.'} The result is a candidate you select explicitly.</p>`}
      ${advice ? html`<p class="small" data-section="advice">${advice} Another paid improvement is not suggested: edit a new version yourself, or clarify the requirement.</p>` : null}
    </section>` : null}
    <${Requirements} d=${d} jobs=${jobs} act=${act} busy=${busy} goTab=${goTab} form=${reqForm} setForm=${setReqForm} revoke=${revoke} gen=${gen} say=${say} open=${section === 'requirements'} conflict=${conflict} />
    ${view ? html`<section class="sec" aria-labelledby="cmp-view-h"><div class="sec-head"><h3 id="cmp-view-h">Plan ${view.plan.slice(0, 14)}</h3><p class="sub">Digest ${view.digest.slice(0, 16)} · exact saved text</p></div>
      <pre class="cmp-pre" tabindex="0" aria-label="Plan text">${view.text}</pre>
      ${view.diff ? html`<details class="more"><summary>Changes from its parent version</summary><pre class="cmp-pre" tabindex="0" aria-label="Plan diff">${view.diff.text || 'No text changes'}</pre></details>` : null}
      <button type="button" class="btn quiet" onClick=${() => setView(null)}>Close plan</button></section>` : null}
    ${draft.open ? html`<section class="sec cmp-editor" aria-labelledby="cmp-ed-h"><h3 id="cmp-ed-h">Plan editor</h3>
      <p class="small">Saving creates a new immutable version with its parent; the selected and approved versions are never overwritten.</p>
      ${conflict === 'save_plan' && d.selected_plan ? html`<p class="small cmp-conflict" role="status"><${Status} kind="warn">A newer version was saved</${Status}> Your draft below is kept.
        <button type="button" class="btn quiet" onClick=${() => open(d.selected_plan)}>Show the newest version for comparison</button></p>` : null}
      ${['text'].concat(SECTIONS).map((k) => html`<${Field} key=${k} id=${'cmp-ed-' + k} label=${k === 'text' ? 'Plan text' : cap(k)}>
        <textarea id=${'cmp-ed-' + k} rows=${k === 'text' ? 8 : 3} value=${(draft.fields || {})[k] || ''} onInput=${(e) => field(k, e.currentTarget.value)} /></${Field}>`)}
      ${draft.steps ? html`<${StepEditor} draft=${draft} refused=${refused} change=${(steps) => setDraft(Object.assign({}, draft, { dirty: true, steps }))} />`
        : refused ? html`<p class="small" role="alert"><${Status} kind="warn">Not saved</${Status}> ${refused} Your text is kept.</p>` : null}
      ${draft.kept && draft.kept.assumptions ? html`<${Field} id="cmp-ed-assumptions" label="Assumptions, one per line">
        <textarea id="cmp-ed-assumptions" rows="2" value=${draft.assumed != null ? draft.assumed : draft.kept.assumptions.join('\n')}
          onInput=${(e) => setDraft(Object.assign({}, draft, { dirty: true, assumed: e.currentTarget.value }))} /></${Field}>` : null}
      <div class="btnline"><button type="button" class="btn primary" disabled=${busy} onClick=${save}>Save new plan version</button>
        <button type="button" class="btn quiet" onClick=${() => setDraft(Object.assign({}, draft, { open: false }))}>Hide editor (keeps your draft)</button>
        ${draft.dirty ? html`<span class="muted small">Not saved yet</span>` : null}</div></section>` : null}
  </div>`;
}

// ------------------------------------------------------------------ Review: evaluation, assessment, Improve vs Prepare
function GeminiReview({ review, kind, allowed, act, busy }) {
  if (!review) return null;
  const report = review.report;
  const running = ['queued', 'running', 'cancel_requested'].includes(review.state);
  const retry = review.state === 'outcome_unknown' || review.state === 'queued';
  const request = () => {
    if (review.state === 'outcome_unknown' && !window.confirm('Google may have processed the previous request. Send a new paid request?')) return;
    return act(kind, { retry });
  };
  return html`<section class="sec"><h3>Gemini Decision 1</h3>
    <p class="small">${kind === 'gemini_plan' ? 'Plan coverage against a fresh Jira read.' : 'Completion review against a fresh Jira read and mapped evidence.'}</p>
    ${review.setup ? html`<p class="small muted">${review.setup}</p>` : null}
    ${review.state ? html`<p class="small">Latest request · ${review.state.replace(/_/g, ' ')} ${review.reason || ''}</p>` : null}
    ${report ? html`<p class="small">${review.stale ? 'Historical review · inputs changed' : 'Recorded review'} · Jira snapshot ${report.jira_fetched_at ? fmtTs(report.jira_fetched_at) : 'time unknown'} · Reviewed ${fmtTs(report.at)}</p>
      <ul class="small">${Object.entries(report.answers).map(([id, status]) => html`<li key=${id}><strong>${status}</strong> · ${id} ${report.labels && report.labels[id]}</li>`)}</ul>` : null}
    ${!review.setup && allowed ? html`<button type="button" class="btn" disabled=${busy || (running && !retry)} onClick=${request}>${retry ? 'Retry Gemini review' : 'Request Gemini review'}</button>` : null}
  </section>`;
}

// What a candidate adds, removes and leaves open against the version it was made from (planquality.changes).
const COMPARED = [['checks_removed', 'Checks it removes'], ['tests_removed', 'Tests it removes'], ['gaps_new', 'New gaps'],
  ['gaps_unchanged', 'Gaps it leaves open'], ['gaps_closed', 'Gaps it closes'], ['checks_added', 'Checks it adds'],
  ['tests_added', 'Tests it adds'], ['risks_added', 'Risks it adds']];
function Comparison({ c }) {
  if (!c) return null;
  const shown = COMPARED.filter(([k]) => (c[k] || []).length);
  return html`<div data-section="comparison">
    ${c.summary ? html`<p class="small">${c.regression || c.unhelpful ? html`<${Status} kind="warn">Look first</${Status}> ` : null}${c.summary}</p>` : null}
    ${shown.length ? html`<dl class="kv">${shown.map(([k, label]) => html`<dt key=${k}>${label}${c.counts[k] > c[k].length ? ' (' + c.counts[k] + ')' : ''}</dt>
      <dd><ul>${c[k].map((x, i) => html`<li key=${i}>${x}</li>`)}</ul></dd>`)}</dl>` : null}</div>`;
}

// The exact text an approval of this version would cover, read before approving. A preview: nothing here copies it.
function ApprovalText({ rev, gen }) {
  const [text, setText] = useState(''), [note, setNote] = useState('');
  const live = useRef(true);
  useEffect(() => () => { live.current = false; }, []);
  async function load() {
    const at = gen.current;
    setNote('Reading the text…');
    try {
      const got = await readHandoff({ state: 'preview', gone: () => (!live.current ? 'closed' : gen.current !== at ? 'profile' : ''),
        read: (cursor) => api(url('handoff', rev.workflow, rev.execute.plan, cursor)) });
      if (got.first.packet_digest !== rev.execute.text.digest) throw new CopyStop('mixed', 'The plan changed since this review. Refresh saved data.');
      setText(got.text); setNote('');
    } catch (e) { if (live.current) setNote((e.page && e.page.reason) || e.message.replace(/ Nothing was copied\.| Press Copy[^.]*\./g, '')); }
  }
  return html`<details class="more" onToggle=${(e) => { if (e.currentTarget.open && !text) load(); }}><summary>Read the exact text this approval covers</summary>
    ${note ? html`<p class="small">${note}</p>` : null}
    ${text ? html`<pre class="cmp-pre" tabindex="0" aria-label="Text this approval covers">${text}</pre>` : null}</details>`;
}

function ReviewTab({ rev, act, busy, goTab, ack, setAck, assess, setAssess, jev, section, gen }) {
  if (!rev) return html`<${Skeleton} lines=${5} />`;
  const ev = rev.evaluation, ex = rev.execute;
  const improve = rev.choices.find((c) => c.action === 'Improve Plan'), execute = rev.choices.find((c) => c.action === 'Execute Plan');
  if (!rev.selected_plan) return html`<${Empty} title="No plan to review yet">Write or generate a plan first.</${Empty}>`;
  const marks = assess.marks || {};
  const jevOff = !jev || jev.available === false;  // the live evaluator transport is blocked: no actionable request
  return html`<div class="cmp-review">
    <${GeminiReview} review=${rev.gemini} kind="gemini_plan" allowed=${EDITABLE.includes(rev.stage)} act=${act} busy=${busy} />
    <section class="sec" aria-labelledby="cmp-ev-h"><h3 id="cmp-ev-h">Jev evaluation</h3>
      <p><${Status} kind=${ev.state === 'unavailable' ? 'off' : ev.partial ? 'warn' : 'info'}>${ev.label}${ev.percent != null ? ': ' + pct(ev) : ''}</${Status}>
        <span class="muted small"> ${ev.origin}${ev.reason ? ' · ' + ev.reason : ''}${ev.stale ? ' · requirements changed since' : ''}</span></p>
      ${ev.answers && ev.answers.length ? html`<ul class="small">${ev.answers.map((a) => html`<li key=${a.criterion}>${a.criterion}: ${a.status}${a.confidence != null ? ' · confidence ' + a.confidence : ''} <span class="muted">(${a.origin})</span></li>`)}</ul>` : null}
      ${jevOff ? html`<p class="small">Automated evaluation unavailable: ${(jev && jev.reason) || 'the evaluator is not available'}. Your manual assessment below stays available.</p>`
        : html`<button type="button" class="btn quiet" disabled=${busy || !EDITABLE.includes(rev.stage)} onClick=${() => act('evaluate_plan', {})}>Request evaluation</button>`}
      ${rev.comparison ? html`<p class="small">Compared with the parent version: ${rev.comparison.direction}${rev.comparison.reasons && rev.comparison.reasons.length ? ' (' + rev.comparison.reasons.join('; ') + ')' : ''}. ${rev.comparison.advisory}</p>` : null}
    </section>
    <section class="sec" aria-labelledby="cmp-as-h" data-section="manual_assessment"><h3 id="cmp-as-h">${rev.assessment_label}</h3>
      ${rev.assessment ? html`<p class="small">Recorded: ${pct(rev.assessment)} · ${fmtTs(rev.assessment.at)}</p>` : html`<p class="small muted">None recorded.</p>`}
      <details class="more" open=${section === 'manual_assessment'}><summary>Classify the criteria yourself</summary>
        ${rev.criteria.filter((c) => !c.excluded).map((c) => html`<${Field} key=${c.id} id=${'cmp-as-' + c.id} label=${c.id + ': ' + c.text}>
          <select id=${'cmp-as-' + c.id} value=${marks[c.id] || ''} onChange=${(e) => setAssess(Object.assign({}, assess, { marks: Object.assign({}, marks, { [c.id]: e.currentTarget.value }) }))}>
            <option value="">Not classified</option>${STATUSES.map((s) => html`<option key=${s} value=${s}>${s}</option>`)}</select></${Field}>`)}
        <${Field} id="cmp-as-note" label="Note"><textarea id="cmp-as-note" rows="2" value=${assess.note || ''} onInput=${(e) => setAssess(Object.assign({}, assess, { note: e.currentTarget.value }))} /></${Field}>
        <button type="button" class="btn" disabled=${busy || !Object.values(marks).some(Boolean)} onClick=${() => act('manual_assessment', { plan_id: rev.selected_plan,
          classifications: Object.fromEntries(Object.entries(marks).filter((kv) => kv[1])), note: assess.note || '' })}>Record assessment</button></details>
    </section>
    <section class="sec cmp-choices" aria-labelledby="cmp-ch-h" data-section="approval"><h3 id="cmp-ch-h">Improve or prepare a coding handoff</h3>
      ${rev.gaps.length ? html`<p class="small">Open criteria: ${rev.gaps.map((g) => g.criterion + ' ' + g.status).join(', ')}</p>` : null}
      <dl class="kv"><dt>Exact version</dt><dd class="mono">${ex.plan}</dd><dt>Digest</dt><dd class="mono">${ex.digest}</dd>
        <dt>Requirement baseline</dt><dd>${ex.baseline.slice(0, 14)} (${ex.baseline_completeness})</dd>
        <dt>Target</dt><dd>${ex.target.repository} · <span class="mono">${ex.target.location}</span> · ${ex.target.session}</dd>
        <dt>Evaluation</dt><dd>${ex.findings.evaluation}${ex.findings.reason ? ' — ' + ex.findings.reason : ''}</dd>
        <dt>Unresolved risks</dt><dd>${ex.risks.length ? html`<ul>${ex.risks.map((r, i) => html`<li key=${i}>${r}</li>`)}</ul>` : 'None recorded'}</dd>
        ${ex.text ? html`<dt>Handoff text</dt><dd>${ex.text.state === 'complete' ? ex.text.length.toLocaleString() + ' characters, complete · ' + plural(ex.text.open_gaps, 'open gap') + ' named in it' : ex.text.reason}</dd>` : null}</dl>
      ${ex.text && ex.text.state === 'complete' ? html`<${ApprovalText} key=${ex.text.digest} rev=${rev} gen=${gen} />` : null}
      <label class="cmp-check"><input type="checkbox" checked=${ack} onChange=${(e) => setAck(e.currentTarget.checked)} disabled=${!execute.available} /><span>${ex.acknowledgement}</span></label>
      <div class="cmp-two">
        <${ChoiceButton} c=${improve} busy=${busy} onClick=${() => goTab('plan')} />
        <${ChoiceButton} c=${Object.assign({}, execute, { available: execute.available && ack, reason: execute.available ? 'Tick the acknowledgement above first' : execute.reason })} busy=${busy}
          label="Prepare coding handoff"
          onClick=${() => act('approve', { plan_id: ex.plan, context_digest: ex.context_digest, acknowledged_risks: true, session: 'reviewed-copy', text_digest: ex.text ? ex.text.digest : undefined }).then((r) => { if (r) goTab('handoff'); })} />
      </div>
      <p class="small muted">Prepare coding handoff saves an approval of exactly this version and prepares text for you to copy: Prepared; not submitted. ${NOTHING_RUNS}</p>
    </section>
    ${rev.candidates.length ? html`<section class="sec" aria-labelledby="cmp-cand-h"><h3 id="cmp-cand-h">Candidates</h3>${rev.candidates.map((c) => html`<div key=${c.plan}>
      <p class="small">${c.plan.slice(0, 14)} · ${c.state}${c.selectable ? '' : ' · not selectable'}</p>
      <${Comparison} c=${c.changes} />
      ${c.diff ? html`<pre class="cmp-pre" tabindex="0" aria-label="Candidate diff">${c.diff.text}</pre>` : null}
      ${c.selectable ? html`<button type="button" class="btn" disabled=${busy} onClick=${() => act('select_candidate', { plan_id: c.plan })}>Select candidate</button>` : null}</div>`)}</section>` : null}
    ${rev.drafts.length ? html`<p class="small">${rev.drafts.map((x) => x.label + ': ' + x.reason).join('; ')}</p>` : null}
  </div>`;
}

// ------------------------------------------------------------------ the approved handoff: one complete, current copy or none
// docs/handoff-integrity.md. Each press reads the whole text again from its first page, checks that every page belongs
// to one approval, checks length and SHA-256, asks once more whether the approval still stands, and only then writes to
// the clipboard. Any other outcome is a CopyStop with a code and a sentence; nothing partial is ever copied.
export const COPY_PAGES = 40, COPY_MS = 30000, CLIPBOARD_MS = 10000;
const SAME = ['workflow', 'ticket', 'revision', 'profile_generation', 'scope_generation', 'plan', 'plan_digest', 'baseline',
  'context_digest', 'attempt', 'approved_at', 'expires_at', 'packet_digest', 'length', 'length_unit', 'state'];
export class CopyStop extends Error {
  constructor(code, message) { super(message); this.code = code; }
}
const STOPPED = {
  cancelled: 'Copying stopped. Nothing was copied.', closed: '', selection: '', profile: '',
  slow: 'Reading the handoff took too long. Nothing was copied. Press Copy to try again.',
  mixed: 'The handoff changed while it was read. Nothing was copied. Press Copy to read it again.',
  incomplete: 'The handoff did not arrive whole. Nothing was copied. Press Copy to read it again.',
  too_long: 'The handoff is longer than one copy holds. Nothing was copied. Save a plan version with fewer steps and approve that.',
  unverified: 'This browser can’t check that the text is complete, so nothing was copied. Open the dashboard at its 127.0.0.1 address.',
};
const stop = (code) => new CopyStop(code, STOPPED[code]);
/** Characters as the server counts them: Unicode code points, not JavaScript's UTF-16 units. */
export function codePoints(s) {
  let n = s.length;
  for (let i = 0; i < s.length - 1; i++) {
    const c = s.charCodeAt(i);
    if (c >= 0xd800 && c <= 0xdbff) { const d = s.charCodeAt(i + 1); if (d >= 0xdc00 && d <= 0xdfff) { n--; i++; } }
  }
  return n;
}
async function sha256(text) {
  if (!globalThis.crypto || !crypto.subtle) throw stop('unverified');
  const raw = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
  return Array.from(new Uint8Array(raw), (b) => b.toString(16).padStart(2, '0')).join('');
}
function within(promise, ms, code) {
  let t;
  return Promise.race([promise, new Promise((_, rej) => { t = setTimeout(() => rej(stop(code)), Math.max(0, ms)); })])
    .finally(() => clearTimeout(t));
}
/** The whole text behind `read(cursor)`, or a CopyStop. `gone()` names why this copy no longer matters, else ''. */
export async function readHandoff({ read, gone, state = 'prepared_not_submitted', now = () => performance.now() }) {
  const until = now() + COPY_MS;
  let first = null, text = '', points = 0, cursor = '';
  const seen = new Set();
  for (let n = 0; ; n++) {
    if (n >= COPY_PAGES) throw stop('too_long');
    const asked = now();
    const page = await within(read(cursor), until - asked, 'slow');
    const why = gone();
    if (why) throw stop(why);
    if (now() > until) throw stop('slow');
    if (!page || page.state !== state) throw Object.assign(new CopyStop((page && page.code) || 'unavailable', ''), { page });
    if (typeof page.text !== 'string' || !page.text || page.length_unit !== 'code_points') throw stop('incomplete');
    if (!first) first = page;
    if (SAME.some((k) => page[k] !== first[k])) throw stop('mixed');
    if (page.offset !== points) throw stop('incomplete');
    text += page.text; points += codePoints(page.text);
    if (points > first.length) throw stop('incomplete');
    if (!page.cursor) break;
    if (page.next !== points || seen.has(page.cursor)) throw stop('incomplete');
    seen.add(page.cursor); cursor = page.cursor;
  }
  if (points !== first.length || (await sha256(text)) !== first.packet_digest) throw stop('incomplete');
  return { first, text, pages: seen.size + 1 };
}
/** One press of Copy. -> {state: 'copied' | 'staged', text, first, pages, reads}. `held` is a text this same press path
 *  already verified when the browser asked for a second click; it is checked against a fresh page before it is used. */
export async function copyHandoff({ read, write, gone, held = null, now = () => performance.now() }) {
  let reads = 0;
  const counted = (cursor) => { reads++; return read(cursor); };
  const got = held || await readHandoff({ read: counted, gone, now });
  const asked = now();
  const last = await within(counted(''), COPY_MS, 'slow');
  const why = gone();
  if (why) throw stop(why);
  if (!last || last.state !== got.first.state) throw Object.assign(new CopyStop((last && last.code) || 'unavailable', ''), { page: last });
  if (SAME.some((k) => last[k] !== got.first[k]) || last.text !== got.first.text) throw stop('mixed');
  // The approval must still stand at the moment of the write, measured from when that last answer was asked for.
  if (!(now() - asked < Date.parse(last.expires_at) - Date.parse(last.generated_at))) {
    throw Object.assign(new CopyStop('expired', ''), { page: { reason: 'approval expired; review current context and approve again' } });
  }
  let written;
  try { written = write(got.text); } catch (e) { written = Promise.reject(e); }
  try { await within(Promise.resolve(written), CLIPBOARD_MS, 'slow'); } catch (e) {
    return Object.assign({}, got, { state: e instanceof CopyStop ? 'unknown' : 'staged', reads });
  }
  return Object.assign({}, got, { state: 'copied', reads });
}

// ------------------------------------------------------------------ handoff: copy, outcome, association
/** Only a session the server found to match is offered. A row without an answer is not a match: the server still decides
 *  when you press the button, and refuses with its reason. */
export const associable = (s) => s.result === 'matched' || s.result === undefined;
let freshRead = 0;  // a read of its own: never the answer of a poll that was already on its way
function HandoffTab({ d, ho, act, busy, say, revoke, gen, dr, form, setForm, dbKey, embedded, conflict, reload, goTab }) {
  const [shown, setShown] = useState(null);      // {text, digest}: what this press copied
  const [held, setHeld] = useState(null);        // verified text the browser wants one more click for
  const [copying, setCopying] = useState(false);
  const run = useRef(null);                      // the one copy under way: {w, gen, stop, writing}
  useEffect(() => () => { if (run.current) run.current.stop = 'closed'; }, []);
  useEffect(() => {
    if (!run.current || run.current.w === d.workflow) return;
    run.current.stop = 'selection'; run.current = null; setCopying(false);
  }, [d.workflow]);
  const drafts = html`<${DraftsSection} d=${d} dr=${dr} act=${act} busy=${busy} say=${say} revoke=${revoke} gen=${gen} form=${form} setForm=${setForm} dbKey=${dbKey} conflict=${conflict} />`;
  if (!ho) return html`<div class="cmp-handoff"><${Skeleton} lines=${3} />${drafts}</div>`;
  const current = (x) => x && ho.state === 'prepared_not_submitted' && ho.packet_digest === x.digest;  // else never shown
  async function copy() {
    if (run.current) return;  // a second click joins the copy under way
    const me = run.current = { w: d.workflow, gen: gen.current, stop: '' };
    const gone = () => me.stop || (gen.current !== me.gen ? 'profile' : '');
    const read = async (cursor) => {
      const page = await api(url('handoff', me.w, '', cursor) + '&fresh=' + (++freshRead));
      if (page.profile_generation !== me.gen && !me.stop) { me.stop = 'profile'; if (gen.current === me.gen) revoke(); }
      return page;
    };
    setCopying(true); setShown(null); say('Checking the approval and reading the whole handoff…');
    let after = false;
    try {
      const write = (text) => { me.writing = true; return copyText(text); };  // from here on Stop comes too late
      const r = await copyHandoff({ read, write, gone, held: current(held) ? held.got : null });
      if (r.state === 'copied') {
        if (gen.current === me.gen) {
          say(embedded ? r.first.ticket + ': Prompt copied. Paste it yourself into your own Claude Code session in ' + d.repository + '; copying does not start anything.'
            : r.first.ticket + ': Approved handoff copied. Prepared; not submitted. Paste it yourself into a separate ordinary Claude turn; copying does not start anything.');
        }
        if (!me.stop) { setHeld(null); setShown({ text: r.text, digest: r.first.packet_digest }); }
      } else if (r.state === 'unknown') {
        if (!me.stop) say('The clipboard did not answer. Look at what it holds before you paste, or press Copy again.');
      } else if (!me.stop) {
        setHeld({ got: { first: r.first, text: r.text, pages: r.pages }, digest: r.first.packet_digest });
        say('The browser refused the clipboard. Nothing was copied. Press Copy now, or allow clipboard access for this page.');
      }
    } catch (e) {
      const page = e.page;
      if (e.status === 403) { if (gen.current === me.gen) revoke(); }
      else if (!me.stop) {
        setHeld(null); after = true;
        say(page || !e.message ? 'Nothing was copied: ' + ((page && page.reason) || 'no approved handoff is ready').replace(/\.?$/, '.')
          : e instanceof CopyStop ? e.message : e.message.replace(/\.?$/, '.') + ' Nothing was copied.');
      }
    } finally {
      if (run.current === me) { run.current = null; setCopying(false); }
      if (after && reload) reload();
    }
  }
  const cancelCopy = () => { if (run.current && !run.current.writing) { run.current.stop = 'cancelled'; run.current = null; setCopying(false); say(STOPPED.cancelled); } };
  const unsettled = ho.dispatch === 'dispatching' || ho.dispatch === 'unknown' || (d.handoff && (d.handoff.dispatch === 'unknown' || d.handoff.dispatch === 'dispatching'));
  return html`<div class="cmp-handoff">
    ${ho.state === 'prepared_not_submitted' ? html`<section class="sec" aria-labelledby="cmp-ho-h" data-section="copy"><h3 id="cmp-ho-h">Prepared; not submitted</h3>
      <dl class="kv"><dt>Attempt</dt><dd class="mono">${ho.attempt}</dd><dt>Approved version</dt><dd class="mono">${ho.plan}</dd><dt>Digest</dt><dd class="mono">${ho.plan_digest}</dd>
        <dt>Expires</dt><dd>${fmtTs(ho.expires_at)}</dd></dl>
      <div class="btnline"><button type="button" class="btn primary" data-focus aria-disabled=${copying ? 'true' : null} onClick=${copy}>${current(held) ? 'Copy now' : embedded ? 'Copy prompt for Claude Code' : 'Copy approved handoff'}</button>
        ${copying ? html`<button type="button" class="btn quiet" onClick=${cancelCopy}>Stop copying</button>` : null}</div>
      <ol class="small cmp-steps"><li>Copy checks the approval again and puts the complete packet on your clipboard, or nothing. ${NOTHING_RUNS}</li>
        <li>Paste it yourself into an ordinary Claude Code turn in ${d.repository}; normal permissions apply.</li>
        <li>After that session's activity is captured, associate it below. A successful copy is not evidence that work started.</li></ol>
      <p class="small muted">${ho.note}</p>
      ${current(shown) ? html`<details class="more" open><summary>Copied text</summary><pre class="cmp-pre" tabindex="0" aria-label="Approved handoff packet">${shown.text}</pre></details>`
        : current(held) ? html`<details class="more"><summary>Ready to copy, not copied yet</summary><pre class="cmp-pre" tabindex="0" aria-label="Handoff ready to copy">${held.got.text}</pre></details>` : null}
    </section>` : html`<section class="sec" data-section="copy"><h3>No current approved handoff</h3><p class="small">${cap(ho.reason)}</p>
      ${ho.recovery ? html`<div class="btnline"><button type="button" class="btn primary" data-focus onClick=${() => goTab(ho.recovery.view, ho.recovery.section)}>${ho.recovery.label}</button></div>
        <p class="small muted">Your plan and every earlier approval are kept. ${NOTHING_RUNS}</p>` : null}</section>`}
    ${ho.attempt ? html`<section class="sec" aria-labelledby="cmp-out-h" data-section="outcome"><h3 id="cmp-out-h">Record handoff outcome</h3>
      <p class="small">Chitragupta never submits or resends anything; record what you did. A recorded outcome is your statement, not observed execution.</p>
      <div class="btnline">${ho.state === 'prepared_not_submitted' ? html`<button type="button" class="btn" disabled=${busy} onClick=${() => act('record_dispatch', { attempt: ho.attempt, outcome: 'copied' })}>Record as copied</button>` : null}
        <button type="button" class="btn quiet" disabled=${busy} onClick=${() => act('record_dispatch', { attempt: ho.attempt, outcome: 'rejected' })}>Not submitted</button>
        <button type="button" class="btn quiet" disabled=${busy} onClick=${() => act('record_dispatch', { attempt: ho.attempt, outcome: 'unknown' })}>Not sure</button>
        <button type="button" class="btn quiet" disabled=${busy} onClick=${() => act('record_dispatch', { attempt: ho.attempt, outcome: 'cancelled' })}>Cancel handoff</button></div>
      ${unsettled ? html`<p><${Status} kind="warn">Execution status unknown: associate its captured session or mark it not submitted. Nothing is resent.</${Status}></p>` : null}
    </section>` : null}
    ${['approved', 'execution_ready'].includes(d.stage) ? html`<section class="sec" aria-labelledby="cmp-as-s" data-section="sessions"><h3 id="cmp-as-s">Associate captured session</h3>
      <p class="small">After you submit the copy and its activity is captured, link that session. This does not start or complete work.</p>
      ${d.sessions.length ? html`<ul>${d.sessions.map((s) => html`<li key=${s.id}><button type="button" class="btn" disabled=${busy || !associable(s)} onClick=${() => act('associate_execution', { session: s.id })}>Associate session ${s.id.slice(0, 8)}</button>
        <span class="muted small">${fmtTs(s.last_event)}${s.result === 'matched' ? '' : ' · ' + (s.result ? s.text : 'Checked against this approval when you associate it.')}</span></li>`)}</ul>` : html`<p class="small muted">No captured session for this repository yet.</p>`}
      ${d.stage === 'approved' ? html`<button type="button" class="btn quiet" disabled=${busy} onClick=${() => act('review_again', {})}>Review approval again</button>` : null}
    </section>` : null}
    ${drafts}
  </div>`;
}

// ------------------------------------------------------------------ drafts (FLOW-04): local, deterministic, never sent
// Generate draft saves a new generated version (no model); your edit stays current and the regenerated version is
// shown beside it as a diff. Save new version keeps your text as its own version (409 keeps the text). Copy re-reads
// the drafts view (access re-checked, tokens / emails / absolute paths removed) and copies; nothing is sent anywhere.
function DraftsSection({ d, dr, act, busy, say, revoke, gen, form, setForm, dbKey, conflict }) {
  const f = form || {};
  const aud = f.audience || 'pr';
  const ed = (f.editors || {})[aud] || { open: false };
  const [copied, setCopied] = useState('');
  if (!dr) return html`<${Skeleton} lines=${3} />`;
  const a = dr.audiences.find((x) => x.id === aud) || dr.audiences[0];
  const cur = a.current, shown = cur ? cur.text : (a.preview ? a.preview.text : '');
  const setEd = (x) => setForm(Object.assign({}, f, { editors: Object.assign({}, f.editors || {}, { [aud]: x }) }));
  function edit(text, base) {
    if (ed.dirty && !window.confirm('Replace the unsaved draft text in the editor?')) return;
    setEd({ open: true, dirty: false, text, base: base || null, revision: dr.revision });
  }
  async function editVersion(vid) {
    try {
      const v = await api(url('draft_version', d.workflow, vid));
      if (v.profile_generation !== gen.current) { revoke(); return; }
      edit(v.version.text, v.version.id);
    } catch (e) { if (e.status === 403) revoke(); say(e.message); }
  }
  async function save() {
    const ok = await act('draft_save', { audience: aud, text: ed.text, base: ed.base || undefined }, ed.revision);
    if (ok) setEd({ open: false, dirty: false });
  }
  async function copy() {
    try {
      const fresh = await api(url('drafts', d.workflow, dbKey));
      if (fresh.profile_generation !== gen.current) { revoke(); return; }
      const x = fresh.audiences.find((y) => y.id === aud);
      const text = x.current ? x.current.text : x.preview.text;
      await copyText(text); setCopied(text);
      say(a.label + ' draft copied. Nothing was sent; paste it where you choose.');
    } catch (e) { if (e.status === 403) revoke(); say(e.message); }
  }
  const genBody = Object.assign({ audience: aud }, dbKey ? { [dbKey.startsWith('f_') ? 'flow' : 'investigation']: dbKey } : {});
  return html`<section class="sec cmp-drafts" aria-labelledby="cmp-dr-h" data-section="drafts"><div class="sec-head"><h3 id="cmp-dr-h">Drafts</h3>
      <p class="sub">Local text for a PR reviewer, a QA tester or your next session. Nothing is sent.</p></div>
    <${Field} id="cmp-dr-aud" label="Audience"><select id="cmp-dr-aud" value=${aud} onChange=${(e) => setForm(Object.assign({}, f, { audience: e.currentTarget.value }))}>
      ${dr.audiences.map((x) => html`<option key=${x.id} value=${x.id}>${x.label}</option>`)}</select></${Field}>
    <p class="small">${cur ? 'Version ' + cur.number + ' · ' + cur.origin_label + ' · ' + fmtTs(cur.at) : a.preview.label}</p>
    ${cur && cur.stale ? html`<p><${Status} kind="warn">${cur.stale_label}</${Status}> <span class="small">Your text is kept. Generate draft to compare it with current evidence.</span></p>` : null}
    <div class="btnline">
      <button type="button" class="btn primary" disabled=${busy || d.archived} onClick=${() => act('draft_generate', genBody)}>Generate draft</button>
      <button type="button" class="btn" disabled=${busy || d.archived} onClick=${() => edit(shown, cur ? cur.id : null)}>Edit draft</button>
      <button type="button" class="btn" disabled=${!shown} onClick=${copy}>Copy draft</button></div>
    ${a.regenerated ? html`<details class="more" open><summary>${a.regenerated.label}</summary>
      <pre class="cmp-pre" tabindex="0" aria-label="Draft diff">${a.regenerated.diff.text || 'No text changes'}</pre>
      <button type="button" class="btn quiet" disabled=${busy} onClick=${() => editVersion(a.regenerated.id)}>Edit from version ${a.regenerated.number}</button></details>` : null}
    ${ed.open ? html`<div class="cmp-editor">
      ${conflict === 'draft_save' ? html`<div class="cmp-conflict" role="status"><p class="small"><${Status} kind="warn">A newer version was saved</${Status}> Your text below is kept; the newest saved version is shown for comparison.</p>
        <pre class="cmp-pre" tabindex="0" aria-label="Newest saved draft">${cur ? cur.text : ''}</pre></div>` : null}
      <${Field} id="cmp-dr-text" label="Draft text" help="No email addresses, tokens or local absolute paths: drafts are written to be shared."><textarea id="cmp-dr-text" rows="14" value=${ed.text || ''} onInput=${(e) => setEd(Object.assign({}, ed, { text: e.currentTarget.value, dirty: true }))} /></${Field}>
      <div class="btnline"><button type="button" class="btn primary" disabled=${busy || !(ed.text || '').trim()} onClick=${save}>Save new version</button>
        <button type="button" class="btn quiet" onClick=${() => setEd(Object.assign({}, ed, { open: false }))}>Hide editor (keeps your text)</button>
        ${ed.dirty ? html`<span class="muted small">Not saved yet</span>` : null}</div></div>`
      : html`<pre class="cmp-pre" tabindex="0" aria-label="Draft text">${shown}</pre>`}
    ${a.versions.length ? html`<details class="more"><summary>Versions (${a.versions_total})</summary><ul class="cmp-versions">${a.versions.map((v) => html`<li key=${v.id}>
      <span>Version ${v.number} · ${v.origin_label}${v.current ? ' · current' : ''} · ${fmtTs(v.at)}</span>
      <button type="button" class="btn quiet" disabled=${busy} onClick=${() => editVersion(v.id)}>Edit from version ${v.number}</button></li>`)}</ul></details>` : null}
    ${copied ? html`<p class="small muted">Copied ${copied.length} characters; nothing was sent.</p>` : null}
    <p class="small muted">${dr.note}</p></section>`;
}

// ------------------------------------------------------------------ evidence: the verification ledger
const TEST_KINDS = ['test', 'ci', 'acceptance'];
// Every source event of the criterion is shown and none of them is a test, CI or acceptance run.
export function noTestRun(r) {
  const ev = r.evidence || [];
  return (r.evidence_total || 0) <= ev.length && !ev.some((e) => TEST_KINDS.includes(e.kind));
}
function MappingReview({ ticket, workflow, proposal, act, busy }) {
  const [step, choose] = useState('');
  const [saved, mark] = useState(false);
  const path = '/api/graph?' + new URLSearchParams({ view:'suggestions', ticket, workflow, proposal });
  const res = useApi(path);
  if (saved) return html`<p role="status">Mapping recorded. The graph will update on its next refresh.</p>`;
  if (res.loading || res.path !== path) return html`<p>Checking the source and target…</p>`;
  const item = res.data?.items?.find(i => i.workflow === workflow && i.proposal === proposal);
  if (res.error || !item || res.data.graph.stale) return html`<p role="alert">This link changed or is no longer available. Review the refreshed graph.</p>`;
  const confirm = async () => {
    const result = await act('record_evidence', { mapping: { proposal, step } }, item.revision);
    if (result) mark(true);
  };
  return html`<section class="sec" data-section="mapping"><h3>Confirm evidence mapping</h3>
    <p>${item.repository} · ${item.label} · ${item.outcome}</p><p>${item.reason}</p>
    ${item.criterion ? html`<strong>${item.criterion} · ${item.target}</strong>` : html`
      <select aria-label="Implementation step" value=${step} onChange=${e => choose(e.currentTarget.value)}>
      <option value="">Choose a step</option>${item.steps.map(s => html`<option value=${s.id}>${s.text}</option>`)}</select>`}
    <p>Records this source as partial evidence. Verification still depends on the requirement ledger.</p>
    <button class="btn" disabled=${busy || (!item.criterion && !step)} onClick=${confirm}>Confirm mapping</button>
  </section>`;
}

function VerifyTab({ d, ver, act, busy, more, form, setForm, section, proposal, workflow }) {
  if (!ver) return html`<${Skeleton} lines=${4} />`;
  const can = ACTIVE.includes(d.stage) || ['paused', 'completed'].includes(d.stage);
  const f = form || {};
  return html`<div class="cmp-verify">
    ${section === 'mapping' && proposal && workflow ? html`<${MappingReview} key=${proposal} ticket=${d.ticket}
      workflow=${workflow} proposal=${proposal} act=${act} busy=${busy} />` : null}
    <${GeminiReview} review=${ver.gemini} kind="gemini_completion" allowed=${can} act=${act} busy=${busy} />
    <section class="sec" aria-labelledby="cmp-vm-h"><h3 id="cmp-vm-h">Three separate measures</h3><${Measures} m=${ver.measures} />
      <ul class="small muted">${Object.entries(ver.definitions).map((kv) => html`<li key=${kv[0]}>${kv[1]}</li>`)}</ul>
      <p class="small">${ver.note}${ver.recorded ? ' Last recorded ' + fmtTs(ver.recorded.at) + '.' : ''}</p>
      <button type="button" class="btn" disabled=${busy || !can} onClick=${() => act('verify', {})}>Recheck saved evidence</button>
      <p class="small muted">${can ? 'Recomputes the requirement ledger from evidence already recorded. It does not run tests or read any source.' : 'Available after development starts.'}</p></section>
    <section class="sec" aria-labelledby="cmp-vl-h" data-section="ledger"><h3 id="cmp-vl-h">Requirement ledger</h3>
      <ul class="cmp-ledger">${ver.rows.map((r) => html`<li key=${r.criterion}><p><strong>${r.criterion}</strong> · <${Status} kind=${r.status === 'Verified' ? 'ok' : r.failing ? 'bad' : 'warn'}>${r.status}</${Status}> ${r.text}</p>
        <p class="small">${r.applicability}${r.plan_steps.length ? ' · steps ' + r.plan_steps.join(', ') : ''}</p>
        ${noTestRun(r) ? html`<p class="small muted cmp-norun">No test run recorded for ${critLabel(r.criterion)}</p>` : null}
        ${r.evidence_total ? html`<details class="more"><summary>${plural(r.evidence_total, 'source event')}</summary><ul class="small cmp-plain">${r.evidence.map((e) => html`<li key=${e.id}>
          ${cap(e.kind || 'evidence')} · ${e.outcome || 'no outcome'} · ${e.basis} · ${e.revision ? 'revision ' + String(e.revision).slice(0, 12) : 'revision not captured'} · ${e.observed_at ? fmtTs(e.observed_at) : 'time unknown'}
          · <strong>${e.applicability === 'current' ? 'current' : e.applicability === 'historical' ? 'historical' : 'applicability unknown'}</strong>${e.reason ? ' (' + e.reason + ')' : ''}</li>`)}
          ${r.evidence_total > r.evidence.length ? html`<li>${r.evidence_total - r.evidence.length} more not shown</li>` : null}</ul></details>` : null}</li>`)}</ul>
      ${ver.more ? html`<button type="button" class="btn" onClick=${more}>More criteria</button>` : null}
      ${d.ticket ? html`<p class="small"><a href=${'#/graph?ticket=' + encodeURIComponent(d.ticket)}>Trace each requirement in the evidence graph</a></p>` : null}</section>
    ${can ? html`<details class="more" data-section="observation" open=${section === 'observation'}><summary>Record an acceptance observation (self-reported)</summary>
      <${Field} id="cmp-ob-c" label="Criterion"><select id="cmp-ob-c" value=${f.criterion || ''} onChange=${(e) => setForm(Object.assign({}, f, { criterion: e.currentTarget.value }))}>
        <option value="">Choose</option>${ver.rows.map((r) => html`<option key=${r.criterion} value=${r.criterion}>${r.criterion}</option>`)}</select></${Field}>
      <${Field} id="cmp-ob-o" label="What you observed"><select id="cmp-ob-o" value=${f.outcome || 'passed'} onChange=${(e) => setForm(Object.assign({}, f, { outcome: e.currentTarget.value }))}><option value="passed">Passed</option><option value="failed">Failed</option></select></${Field}>
      <${Field} id="cmp-ob-r" label="Revision (commit ID)"><input id="cmp-ob-r" value=${f.revision || ''} onInput=${(e) => setForm(Object.assign({}, f, { revision: e.currentTarget.value }))} /></${Field}>
      <${Field} id="cmp-ob-t" label="Observation"><textarea id="cmp-ob-t" rows="2" value=${f.text || ''} onInput=${(e) => setForm(Object.assign({}, f, { text: e.currentTarget.value }))} /></${Field}>
      <${Field} id="cmp-ob-l" label="Limits"><input id="cmp-ob-l" value=${f.limits || ''} onInput=${(e) => setForm(Object.assign({}, f, { limits: e.currentTarget.value }))} /></${Field}>
      <button type="button" class="btn" disabled=${busy || !f.criterion} onClick=${() => act('record_evidence', { mapping: { criteria: [f.criterion], coverage: 'complete',
        manual: { kind: 'acceptance', outcome: f.outcome || 'passed', revision: f.revision || '', text: f.text || '', limits: f.limits || '' } } })}>Record observation</button>
      <p class="small muted">Your observation is recorded as self-reported evidence; nothing runs.</p></details>` : null}
  </div>`;
}

// ------------------------------------------------------------------ decisions (FLOW-05) and impact (FLOW-06)
function Decisions({ k }) {
  if (!k || !(k.current_total || k.superseded_total || k.rejected.length || k.conflicts.length || k.needs_review.length)) return null;
  return html`<section class="sec" aria-labelledby="cmp-dc-h"><div class="sec-head"><h3 id="cmp-dc-h">Decisions</h3><p class="sub">From the ticket's recorded knowledge</p></div>
    ${k.relevant.length ? html`<ul class="cmp-plain">${k.relevant.map((r) => html`<li key=${r.id}><strong>${r.status_label}</strong>: ${r.title}${r.date ? html` <span class="muted small">${r.date}</span>` : null}
      ${r.supersedes.length ? html`<span class="small"> · supersedes ${r.supersedes.map((s) => '"' + s.title + '"').join(', ')}</span>` : null}</li>`)}</ul>` : null}
    ${k.conflicts.map((c) => html`<p key=${c.subject} class="small"><${Status} kind="warn">${c.label}</${Status}> ${c.subject}: ${c.items.map((i) => '"' + i.title + '"').join(' vs ')}</p>`)}
    ${k.needs_review.map((r) => html`<p key=${r.id} class="small"><${Status} kind="warn">Needs review</${Status}> ${r.title}</p>`)}
    ${k.rejected_here.map((r) => html`<p key=${r.id} class="small">Rejected approach here: ${r.title} <span class="muted">(${r.applies.label})</span></p>`)}
    ${k.rejected_elsewhere ? html`<p class="small muted">${plural(k.rejected_elsewhere, 'failed approach', 'failed approaches')} recorded in another repository, environment or an unknown context: context only, never a prohibition here.</p>` : null}
    <p class="small muted">${k.superseded_total ? plural(k.superseded_total, 'earlier decision') + ' kept as history. ' : ''}<a href=${k.link}>Open the ticket</a></p></section>`;
}

function Impact({ im }) {
  if (!im) return null;
  const kind = { explicit: 'info', historical: 'off', inferred: 'warn' };
  return html`<section class="sec" aria-labelledby="cmp-im-h"><div class="sec-head"><h3 id="cmp-im-h">Impact</h3><p class="sub">${im.label}</p></div>
    ${im.note ? html`<p class="small">${im.note}</p>` : null}
    ${im.items.length ? html`<ul class="cmp-impact">${im.items.map((s) => html`<li key=${s.id}>
      <p><strong>${s.item}</strong> <${Status} kind=${kind[s.confidence] || 'off'}>${s.confidence_label}</${Status}>${s.stale ? html` <${Status} kind="warn">Stale cache</${Status}>` : null}</p>
      <p class="small">${s.why}</p>
      <p class="small">Proposed check (text only; nothing runs from here): ${s.validation.text}</p>
      <ul class="small muted cmp-plain">${s.links.map((l) => html`<li key=${l.ref}>${l.text} <span class="mono">${l.ref}</span></li>`)}</ul></li>`)}</ul>` : null}
    ${im.more ? html`<p class="small muted">${im.total - im.items.length} more suggestions are not shown here.</p>` : null}
    ${im.unlinked.length ? html`<p class="small">Not linked yet: ${im.unlinked.join('; ')}</p>` : null}
    <details class="more"><summary>Coverage limits (${im.coverage})</summary><ul class="small">${im.limits.map((l, i) => html`<li key=${i}>${l}</li>`)}</ul></details></section>`;
}

// The Evidence Graph since this task's checkpoint (graphviews.resume); unavailable → one line, the rest unchanged.
const GRAPH_PARTS = [['completed', 'Completed since'], ['invalidated', 'No longer holds'], ['commits', 'New commits'],
  ['tests', 'New tests and runs'], ['prs', 'Pull requests and release'], ['jira', 'Jira changes'], ['outstanding', 'Outstanding']];
function graphItem(i) {
  if (i.statuses) return Object.entries(i.statuses).map(([k, v]) => k.replace(/_/g, ' ') + ' ' + v).join(', ');
  if (i.from !== undefined && i.kind !== 'requirements source') return i.kind.replace(/_/g, ' ') + ': ' + i.from + ' → ' + i.to;
  return [i.kind, i.outcome, i.applicability].filter(Boolean).join(' · ');
}
function GraphDelta({ g, ticket }) {
  if (!g) return null;
  const link = html`<a href=${'#/graph?ticket=' + encodeURIComponent(ticket)}>Open the evidence graph</a>`;
  if (g.state !== 'ok') return html`<section class="sec" aria-labelledby="cmp-eg-h"><h3 id="cmp-eg-h">Evidence graph</h3>
    <p class="small muted">Unavailable: ${g.reason}</p></section>`;
  const parts = GRAPH_PARTS.map(([k, label]) => [label, g[k] || (g.new || {})[k]]).filter(([, p]) => p && p.total);
  return html`<section class="sec" aria-labelledby="cmp-eg-h"><div class="sec-head"><h3 id="cmp-eg-h">Evidence graph since your checkpoint</h3>
      <p class="sub">${g.checkpoint.state === 'ok' ? 'From ' + fmtTs(g.checkpoint.at) : 'No comparison: ' + g.checkpoint.reason}</p></div>
    <p class="small"><strong>Next:</strong> ${g.next_action}</p>
    ${parts.map(([label, p]) => html`<div key=${label}><h4 class="small">${label} (${p.total})</h4><ul class="cmp-changes">${p.items.map((i, n) => html`<li key=${n}>${i.label || i.id || ''} <span class="muted small">${graphItem(i)}</span></li>`)}</ul>
      ${p.total > p.items.length ? html`<p class="small muted">${p.total - p.items.length} more in the graph.</p>` : null}</div>`)}
    <p class="small">${link}</p></section>`;
}

// ------------------------------------------------------------------ Overview by situation (A-E)
function ResumeTab({ d, changes, moreChanges, act, busy, goTab, form, setForm, db, section }) {
  const f = form || {};
  const set = (k, v) => setForm(Object.assign({}, f, { [k]: v }));
  const names = d.actions.map((a) => a.name);
  const blocking = d.recovery.filter((r) => r.blocking);
  const cont = d.continuation;
  const resumable = names.includes('Resume Execution');
  const primary = blocking.length ? null : d.situation === 'A' ? html`<button type="button" class="btn primary" onClick=${() => goTab('review')}>Review saved plan</button>`
    : d.situation === 'new' ? html`<button type="button" class="btn primary" onClick=${() => goTab('plan', 'manual')}>Create plan</button>`
    : d.situation === 'handoff' ? html`<button type="button" class="btn primary" onClick=${() => goTab('handoff')}>Open the handoff</button>`
    : d.situation === 'C' ? html`<button type="button" class="btn primary" onClick=${() => goTab('verify')}>Review checks</button>`
    : d.situation === 'D' ? html`<a class="btn primary" href=${d.links.delivery}>Review PR status</a>`
    : d.situation === 'completed' ? html`<button type="button" class="btn primary" onClick=${() => goTab('verify')}>View completion evidence</button>` : null;
  return html`<div class="cmp-resume">
    <section class="sec" aria-labelledby="cmp-na-h" data-section="recovery"><h3 id="cmp-na-h">Next action: ${d.next_action.label}</h3><p class="small">${d.next_action.text}</p>
      ${blocking.map((r) => html`<p key=${r.state}><${Status} kind="warn">${r.label}</${Status}> ${r.reason} <span class="small">${r.action}</span></p>`)}
      ${primary}</section>
    <section class="sec" aria-labelledby="cmp-st-h" data-section="context"><h3 id="cmp-st-h">Where it stands</h3>
      <details class="more cmp-checkpoint" open=${section === "context" || !!blocking.length || !!(d.ci || []).length}><summary>Plan, checkpoint and working tree</summary><dl class="kv"><dt>Approved plan</dt><dd>${d.approved_label}</dd><dt>Last session</dt><dd>${d.last_session || 'None recorded'}</dd>
        <dt>Last checkpoint</dt><dd>${fmtTs(d.last_checkpoint)} (revision ${d.revision})</dd>
        <dt>Working tree</dt><dd>${d.context.reason}${d.context.head ? ' · HEAD ' + d.context.head.slice(0, 12) : ''}${d.context.branch ? ' · ' + d.context.branch : ''}</dd>
        <dt>Steps</dt><dd>${(d.progress.completed || []).length} completed · ${(d.progress.pending || []).length} pending · ${(d.progress.uncertain || []).length} uncertain${(d.progress.revalidate || []).length ? ' · ' + d.progress.revalidate.length + ' to revalidate' : ''}</dd>
        ${(d.ci || []).length ? html`<dt>CI checks</dt><dd>${d.ci.map((c) => html`<span class="cmp-ci" key=${c.pr}>${c.text}</span>`)}</dd>` : null}</dl>
      </details><${Measures} m=${d.measures} />
      ${d.rollup && d.rollup.total > 1 ? html`<p class="small">${d.rollup.label}</p>` : null}</section>
    <section class="sec" aria-labelledby="cmp-cg-h" data-section="changes"><div class="sec-head"><h3 id="cmp-cg-h">Since your last review</h3><p class="sub">${changes ? changes.label : ''}</p></div>
      ${changes && changes.items.length ? html`<ul class="cmp-changes">${changes.items.map((c) => html`<li key=${c.id}>${cap(c.change)} ${c.kind}: ${c.label} <span class="muted small">${c.provenance} · ${c.observed_at ? fmtTs(c.observed_at) : 'time unknown'}${c.state !== 'available' ? ' · ' + c.state : ''}</span></li>`)}</ul>` : null}
      <div class="btnline">${changes && changes.more ? html`<button type="button" class="btn quiet" onClick=${moreChanges}>More changes</button>` : null}
        ${changes && changes.unread.length ? html`<button type="button" class="btn" disabled=${busy} onClick=${() => act('acknowledge', { events: changes.unread })}>Mark changes reviewed</button>` : null}</div></section>
    <${GraphDelta} g=${d.graph} ticket=${d.ticket} />
    ${cont ? html`<section class="sec" aria-labelledby="cmp-ct-h" data-section="continuation"><h3 id="cmp-ct-h">Continuation</h3>
      <dl class="kv">${cont.carry_forward && cont.carry_forward.length ? html`<dt>Carry forward</dt><dd>${cont.carry_forward.map((s) => s.step).join(', ')}</dd>` : null}
        ${cont.remaining && cont.remaining.length ? html`<dt>Remaining</dt><dd>${cont.remaining.join(', ')}</dd>` : null}
        ${cont.revalidate && cont.revalidate.length ? html`<dt>Revalidate</dt><dd>${cont.revalidate.join(', ')}</dd>` : null}
        ${cont.criteria && cont.criteria.length ? html`<dt>Unverified criteria</dt><dd>${cont.criteria.join(', ')}</dd>` : null}
        ${cont.scope ? html`<dt>Scope</dt><dd>${cont.scope}</dd>` : null}</dl>
      ${resumable ? html`<label class="cmp-check"><input type="checkbox" checked=${!!f.ack} onChange=${(e) => set('ack', e.currentTarget.checked)} /><span>I reviewed the continuation, repository differences and unresolved risks.</span></label>
        <button type="button" class="btn" disabled=${busy || !f.ack} onClick=${() => act('resume_execution', { candidate: d.resume_id, acknowledged_risks: true, session: 'reviewed-copy' })}>Prepare continuation</button>
        <p class="small muted">Prepares a continuation for you to copy (Prepared; not submitted). ${NOTHING_RUNS}</p>` : null}</section>` : null}
    <${Decisions} k=${d.knowledge} />
    <${Impact} im=${d.impact} />
    <section class="sec" aria-labelledby="cmp-ac-h" data-section="actions"><h3 id="cmp-ac-h">Task actions</h3>
      ${names.includes('Pause') ? html`<${Field} id="cmp-pause" label="Where you stopped (optional)"><input id="cmp-pause" value=${f.summary || ''} onInput=${(e) => set('summary', e.currentTarget.value)} /></${Field}>
        <button type="button" class="btn" disabled=${busy} onClick=${() => act('pause', { summary: f.summary || d.summary || 'Paused' })}>Pause task (capture keeps running)</button>
        <button type="button" class="btn quiet" disabled=${busy} onClick=${() => act('checkpoint', { summary: f.summary || d.summary || '' })}>Save checkpoint</button>
        <p class="small muted">A checkpoint reads the ticket's recorded evidence now and notes where you stopped; it acknowledges nothing.</p>` : null}
      ${d.stage === 'in_development' ? html`<${Field} id="cmp-checks" label="Remaining checks, one per line"><textarea id="cmp-checks" rows="2" value=${f.checks || ''} onInput=${(e) => set('checks', e.currentTarget.value)} /></${Field}>
        <button type="button" class="btn" disabled=${busy || !(f.checks || '').trim()} onClick=${() => act('request_verification', { checks: f.checks.split('\n').map((s) => s.trim()).filter(Boolean) })}>Request verification</button>` : null}
      ${names.includes('Complete') ? html`<details class="more"><summary>Complete (gated by current evidence)</summary>
        <${Field} id="cmp-done" label="Completion decision"><textarea id="cmp-done" rows="2" value=${f.decision || ''} onInput=${(e) => set('decision', e.currentTarget.value)} /></${Field}>
        <${Field} id="cmp-nopr" label="Why no PR is required (only if none is)"><input id="cmp-nopr" value=${f.nopr || ''} onInput=${(e) => set('nopr', e.currentTarget.value)} /></${Field}>
        <button type="button" class="btn" disabled=${busy || !(f.decision || '').trim()} onClick=${() => act('complete', { decision: f.decision, pr_not_required: f.nopr || null })}>Complete task</button></details>` : null}
      ${names.includes('Reopen') ? html`<details class="more" open=${section === 'actions'}><summary>Reopen</summary>
        <${Field} id="cmp-ro-t" label="Reopen to"><select id="cmp-ro-t" value=${f.target || 'awaiting_verification'} onChange=${(e) => set('target', e.currentTarget.value)}>
          <option value="awaiting_verification">Testing</option><option value="pr_review">PR review</option><option value="paused">Development needed (paused)</option></select></${Field}>
        <${Field} id="cmp-ro-e" label="Why it reopens"><textarea id="cmp-ro-e" rows="2" value=${f.explanation || ''} onInput=${(e) => set('explanation', e.currentTarget.value)} /></${Field}>
        <button type="button" class="btn" disabled=${busy || !(f.explanation || '').trim()} onClick=${() => act('reopen', { target: f.target || 'awaiting_verification', explanation: f.explanation })}>Reopen task</button></details>` : null}
      <details class="more" open=${section === 'context'}><summary>Record current context</summary>
        <p class="small muted">What you see in your working tree; Chitragupta inspects nothing.</p>
        <${Field} id="cmp-oc-h" label="HEAD commit"><input id="cmp-oc-h" value=${f.head || ''} onInput=${(e) => set('head', e.currentTarget.value)} /></${Field}>
        <${Field} id="cmp-oc-b" label="Branch"><input id="cmp-oc-b" value=${f.branch || ''} onInput=${(e) => set('branch', e.currentTarget.value)} /></${Field}>
        <${Field} id="cmp-oc-w" label="Working tree"><select id="cmp-oc-w" value=${f.worktree || 'unknown'} onChange=${(e) => set('worktree', e.currentTarget.value)}><option value="unknown">Unknown</option><option value="clean">Clean</option><option value="dirty">Dirty</option></select></${Field}>
        <button type="button" class="btn" disabled=${busy} onClick=${() => act('observe_context', { observation: Object.assign({ worktree: f.worktree || 'unknown' }, f.head ? { head: f.head } : {}, f.branch ? { branch: f.branch } : {}) })}>Record current context</button></details>
      ${names.includes('Cancel') ? html`<details class="more"><summary>Cancel current operation</summary><p class="small">Cancels a pending job or handoff and keeps every version; nothing is rolled back.</p>
        <button type="button" class="btn quiet" disabled=${busy} onClick=${() => act('cancel', { reason: 'cancelled from the dashboard' })}>Cancel operation</button></details>` : null}
    </section>
    <section class="sec" aria-labelledby="cmp-dl-h"><h3 id="cmp-dl-h">Delivery and database</h3>
      <p class="small">${d.delivery.release ? 'Release: ' + d.delivery.release + '. ' : ''}${d.delivery.guidance}. <a href=${d.links.delivery}>Open delivery details</a></p>
      ${d.delivery.reminders.length ? html`<ul class="small">${d.delivery.reminders.map((r, i) => html`<li key=${i}><strong>${r.label}</strong>: ${r.text}</li>`)}</ul>` : null}
      ${db && db.available ? html`<p class="small">${db.operation_label} · ${db.environment} · last evidenced: ${db.last_evidenced_step || 'none'} · gap: ${db.largest_gap || 'none'}</p>
        <p class="small"><a href=${db.links.flow || '#/knowledge?tab=db'}>Open the flow</a>${db.links.evidence ? html` · <a href=${db.links.evidence}>Evidence</a> · <a href=${db.links.journey}>Record journey</a>` : null}</p>`
        : html`<p class="small muted">${db ? db.reason : 'No database flow or investigation selected'}. <a href="#/knowledge?tab=db">Open Knowledge · Database</a></p>`}</section>
  </div>`;
}

// ------------------------------------------------------------------ stage guide (the ticket's Plan & verify tab)
// Current stage -> version -> unresolved decision -> one action, in the workflow's own verbs. Each action only opens a
// task view: confirming a baseline, generating a candidate, approving a version and copying a handoff stay separate
// buttons there, and nothing here (or on a refresh or poll) generates or approves anything.
const STAGE_PATH = [['requirements', 'Requirements confirmed'], ['plan', 'Plan drafted'], ['review', 'Plan reviewed'],
  ['approved', 'Approved and prepared'], ['development', 'In development'], ['verification', 'Verified and completed']];
const PATH_AT = { new: 0, planning: 1, planned: 1, review_incomplete: 2, plan_reviewed: 2, approved: 3, execution_ready: 3,
  in_development: 4, paused: 4, awaiting_verification: 5, pr_review: 5, completed: 5 };
function coverageOf(d, rev) {
  if (!rev || !rev.selected_plan || !d.selected_plan) return null;
  const crit = (rev.criteria || []).filter((c) => !c.excluded);
  const open = rev.gaps || [];
  const sel = (d.plan_versions || []).find((v) => v.id === d.selected_plan) || (d.plan_versions || []).find((v) => v.selected);
  const first = open[0] ? crit.find((c) => c.id === open[0].criterion) || { id: open[0].criterion, text: '' } : null;
  return { covered: Math.max(0, crit.length - open.length), total: crit.length, version: sel ? 'v' + sel.number : 'the selected version',
    open, first: first ? Object.assign({ status: open[0].status }, first) : null };
}
function guideOf(d, rev, ho) {
  const s = d.stage, cov = coverageOf(d, rev), gap = !!(cov && cov.open.length);
  const ver = cov ? cov.version : '';
  const unsettled = ho && (ho.dispatch === 'dispatching' || ho.dispatch === 'unknown');
  if (s === 'new' || !d.selected_plan) {
    return { stage: 'Requirements confirmed · no plan yet', need: plural(d.baseline.criteria_total, 'criterion', 'criteria') + ' · ' + d.baseline.completeness + ' baseline',
      act: ['Write a plan', 'plan', 'manual'], note: 'Writing it yourself costs nothing; generating one with Claude is optional, with its budget shown beside it.' };
  }
  if (s === 'planning') return { stage: 'Preparing a plan', need: 'A plan job is running in the background', act: ['Inspect the plan job', 'plan', 'job'] };
  if (['planned', 'review_incomplete', 'plan_reviewed'].includes(s) && gap) {
    return { stage: 'Review identifies a gap · plan ' + ver, need: 'Uncovered criterion, the affected step and why',
      act: ['Edit plan', 'plan', 'manual'], alt: (rev.candidates || []).some((c) => c.selectable) ? ['Review a candidate improvement', 'review', 'approval'] : ['Review plan', 'review', 'approval'] };
  }
  if (s === 'planned' || s === 'review_incomplete') return { stage: 'Plan drafted · ' + ver, need: 'The version, its proposed steps and assumptions', act: ['Review plan', 'review', 'approval'] };
  if (s === 'plan_reviewed') return { stage: 'Plan reviewed · ' + ver, need: 'The exact version to approve and where it goes', act: ['Prepare coding handoff', 'review', 'approval'] };
  if (s === 'approved' && unsettled) return { stage: 'Handoff outcome unknown', need: 'Whether you pasted the prompt', act: ['Record handoff outcome', 'handoff', 'outcome'] };
  if (s === 'approved' && ho && ho.state === 'unavailable') {
    const way = ho.recovery || { label: 'Review handoff', view: 'handoff', section: '' };
    return { stage: 'Approval needs a new review', need: cap(ho.reason), act: [way.label, way.view, way.section] };
  }
  if (s === 'approved') {
    return { stage: 'Handoff ready · approved ' + (((d.plan_versions || []).find((v) => v.approved) || {}).number ? 'v' + d.plan_versions.find((v) => v.approved).number : 'version'),
      need: 'Prompt preview and paste destination: your own Claude Code session in ' + d.repository, act: ['Copy prompt for Claude Code', 'handoff', 'copy'] };
  }
  if (s === 'execution_ready') return { stage: 'Handoff copied; not confirmed', need: 'The captured session that ran it', act: ['Associate captured session', 'handoff', 'sessions'] };
  if (s === 'awaiting_verification' || s === 'pr_review') return { stage: 'Verification pending', need: 'Each criterion, its expected outcome and the observed evidence', act: ['Inspect verification evidence', 'verify', 'ledger'] };
  if (s === 'completed') return { stage: 'Completed', need: 'The evidence the completion rests on', act: ['Inspect verification evidence', 'verify', 'ledger'] };
  if (s === 'paused') return { stage: 'Paused', need: 'Where you stopped and what carries forward', act: ['Review where you stopped', 'resume', 'continuation'] };
  return { stage: stageLabel(s), need: d.next_action ? d.next_action.text : '', act: ['Review progress', 'resume', 'context'] };
}
function measureText(m, unit) {
  if (!m || !m.denominator) return 'pending';
  return m.numerator + ' of ' + m.denominator + ' ' + unit;
}
function StageGuide({ d, rev, ho, goTab }) {
  const g = guideOf(d, rev, ho), cov = coverageOf(d, rev), m = d.measures || {};
  const at = PATH_AT[d.stage] == null ? 0 : PATH_AT[d.stage];
  const impl = m.implementation_progress, fv = m.functional_verification;
  const versions = (d.plan_versions || []).slice().reverse();
  return html`<section class="cmp-guide" aria-labelledby="cmp-guide-h" data-section="guide">
    <p class="cmp-guide-k">Task · ${stageLabel(d.stage)} · ${d.repository}</p>
    <h3 id="cmp-guide-h" class="cmp-guide-h">${g.stage}</h3>
    ${g.need ? html`<p class="small">${g.need}</p>` : null}
    ${cov ? html`<p class="cmp-guide-cov"><strong>${cov.covered} of ${plural(cov.total, 'requirement')} covered by plan ${cov.version}</strong>
      ${cov.first ? html`<span class="cmp-guide-gap"><${Status} kind="warn">${cov.first.status}</${Status}> <strong>${critLabel(cov.first.id)}</strong> ${cov.first.text}
        <button type="button" class="btn quiet" onClick=${() => goTab('plan', 'requirements')}>View requirement</button></span>` : null}</p>` : null}
    <p class="small cmp-guide-ev"><span>Implementation evidence · ${measureText(impl, 'evidenced steps')}</span> <span aria-hidden="true">·</span>
      <span>Verification · ${measureText(fv, 'criteria verified')}</span></p>
    <div class="btnline"><button type="button" class="btn primary" onClick=${() => goTab(g.act[1], g.act[2])}>${g.act[0]}</button>
      ${g.alt ? html`<button type="button" class="btn" onClick=${() => goTab(g.alt[1], g.alt[2])}>${g.alt[0]}</button>` : null}</div>
    ${g.note ? html`<p class="small muted">${g.note}</p>` : null}
    <details class="more"><summary>Stages (${at + 1} of ${STAGE_PATH.length})</summary>
      <ol class="cmp-path">${STAGE_PATH.map(([id, label], i) => html`<li key=${id} class=${i < at ? 'done' : i === at ? 'now' : ''} aria-current=${i === at ? 'step' : null}>
        ${i < at ? html`<${Status} kind="ok" quiet>Done</${Status}> ` : i === at ? html`<${Status} kind="info" quiet>Now</${Status}> ` : null}${label}</li>`)}</ol></details>
    ${versions.length ? html`<details class="more"><summary>Plan versions (${d.plan_versions_total || versions.length})</summary>
      <ul class="cmp-plain small">${versions.map((v) => html`<li key=${v.id}>Version ${v.number} · ${v.source === 'claude' ? 'Claude suggestion' : 'your edit'}${v.selected ? ' · selected' : ''}${v.approved ? ' · approved' : ''}${v.candidate === 'candidate' ? ' · candidate' : ''}</li>`)}</ul>
      <button type="button" class="btn quiet" onClick=${() => goTab('plan', 'versions')}>Open the plan versions</button></details>` : null}
  </section>`;
}

// ------------------------------------------------------------------ the workspace (Companion page and ticket tab)
// P: the route values (w, view, section, ticket, new_attempt, flow, investigation, alert, filter_ticket); set(patch):
// changes them without a history entry. embedded: inside a ticket's Plan & verify tab, for that ticket only (no
// planner, no Updates; the view defaults to the one the task's stage is decided in).
function TaskWorkspace({ P, set, embedded, ticketKey }) {
  const [loadedTab, setLoadedTab] = useState('');
  const [snap, setSnap] = useState(null), [plan, setPlan] = useState(null), [group, setGroup] = useState('all'), [filter, setFilter] = useState('');
  const [d, setD] = useState(null), [rev, setRev] = useState(null), [jobs, setJobs] = useState(null), [changes, setChanges] = useState(null);
  const [ver, setVer] = useState(null), [ho, setHo] = useState(null), [db, setDb] = useState(null), [dr, setDr] = useState(null);
  const [busy, setBusy] = useState(false), [msg, setMsg] = useState(''), [ack, setAck] = useState(false);
  const [failed, setFailed] = useState(false), [refreshSeq, setRefreshSeq] = useState(0), [showPlanner, setShowPlanner] = useState(false);
  const kept = useRef(readStore(DRAFT_STORE));
  const [drafts, setDrafts] = useState(() => (kept.current && kept.current.drafts) || {});
  const [forms, setForms] = useState(() => (kept.current && kept.current.forms) || {});
  const [conflict, setConflict] = useState('');
  const gen = useRef(null), token = useRef(0), selRef = useRef({ ticket: '', workflow: '' });
  const planRef = useRef(null), groupRef = useRef('all'), dbRef = useRef({}), refreshing = useRef(false), errRef = useRef('');
  const view = P.view || '';
  const updates = !embedded && view === 'updates';
  const tab = TAB_IDS.includes(view) ? view : embedded && d ? stageView(d.stage) : 'resume';
  const section = P.section || '';
  const newAttempt = P.new_attempt === '1';
  // A page opened on a task route lands once on that task (and on `section` when one is named); inside a ticket
  // only an explicit section is a landing request.
  const deep = useRef(embedded ? !!P.section : !updates && !!(P.w || P.ticket || view)), landed = useRef('');
  const sel = { ticket: embedded ? ticketKey : P.ticket || '', workflow: P.w || '', another: newAttempt };
  selRef.current = sel;
  const plannerOpen = useRef(false);
  plannerOpen.current = showPlanner;
  planRef.current = plan;
  groupRef.current = group;
  dbRef.current = { flow: P.flow || '', investigation: P.investigation || '' };
  const wid = sel.workflow;
  const draft = drafts[wid] || { open: false };
  const setDraft = (x) => setDrafts((all) => Object.assign({}, all, { [wid]: x }));
  const form = (k) => (forms[wid] || {})[k];
  const setForm = (k) => (v) => setForms((all) => Object.assign({}, all, { [wid]: Object.assign({}, all[wid] || {}, { [k]: v }) }));
  const say = (t) => setMsg(t);

  function revoke(text) {
    token.current += 1; gen.current = null;
    setSnap(null); setPlan(null); setD(null); setRev(null); setJobs(null); setChanges(null); setVer(null); setHo(null); setDb(null); setDr(null);
    setDrafts({}); setForms({}); setAck(false); setFailed(false); setConflict('');
    kept.current = null; writeStore(DRAFT_STORE, null); writeStore(VIEW_STORE, null);
    set({ w: '', ticket: '', new_attempt: '', section: '', alert: '', filter_ticket: '' });
    setMsg(text || 'Access changed. Your view was cleared; select your task again.');
  }
  const fresh = (data) => {
    if (gen.current && data.profile_generation && data.profile_generation !== gen.current) { revoke('Profile changed. Your view was cleared; select your task again.'); return false; }
    if (data.profile_generation && !gen.current && kept.current && kept.current.gen && kept.current.gen !== data.profile_generation) {
      kept.current = null; setDrafts({}); setForms({}); writeStore(DRAFT_STORE, null);  // typed under another profile: never restored
    }
    if (data.profile_generation) gen.current = data.profile_generation;
    return true;
  };
  // Unsaved drafts and forms follow every change into this tab's sessionStorage, under the generation they belong to.
  useEffect(() => {
    const empty = !Object.keys(drafts).length && !Object.keys(forms).length;
    if (empty) writeStore(DRAFT_STORE, null);
    else if (gen.current) writeStore(DRAFT_STORE, { gen: gen.current, drafts, forms: keptForms(forms) });
  }, [drafts, forms]);
  async function get(path) { const data = await api(path); if (!fresh(data)) throw Object.assign(new Error('revoked'), { revoked: true }); return data; }
  // A quiet poll keeps pages you expanded; an explicit refresh starts every paged list again from its first page.
  const keepPages = (explicit, w) => (cur, next) => (!explicit && cur && cur._w === w && cur.pages > 1 ? cur : Object.assign({}, next, { _w: w, pages: 1 }));
  async function loadTask(w, n, explicit) {
    const dbSel = dbRef.current;
    // The guide embedded in a ticket also uses review and handoff. Standalone tabs read only their own data.
    const detail = get(url('detail', w));
    const active = TAB_IDS.includes(view) ? view : embedded ? stageView((await detail).stage) : 'resume';
    if (n !== token.current) return;
    const [task, review, job, delta, ledger, handoff, drafts] = await Promise.all([
      detail,
      embedded || active === 'review' || active === 'plan' ? get(url('review', w)) : null,
      active === 'plan' ? get(url('jobs', w)) : null,
      active === 'resume' ? get(url('changes', w)) : null,
      active === 'verify' ? get(url('verification', w)) : null,
      embedded || active === 'handoff' ? get(url('handoff', w)) : null,
      active === 'handoff' ? get(url('drafts', w, dbSel.flow || dbSel.investigation)) : null,
    ]);
    if (n !== token.current || selRef.current.workflow !== w) return;
    const keep = keepPages(explicit, w);
    setD(task); setRev(review); setJobs(job); setHo(handoff); setDr(drafts);
    if (delta) setChanges(cur => keep(cur, delta));
    if (ledger) setVer(cur => keep(cur, ledger));
    setLoadedTab(active);
  }
  // -> true (read), false (failed; earlier sections stay), null (superseded or revoked). Reads only: never a write.
  async function load(quiet, explicit) {
    const n = token.current, s = selRef.current;
    try {
      const sn = await get(url('snapshot', s.workflow, s.workflow ? '' : s.ticket));
      if (n !== token.current) return null;
      setSnap(sn);
      const c = sn.context || {};
      if (!s.workflow && s.ticket && !s.another && c.state === 'explicit' && c.ticket === s.ticket && c.workflow) {
        set({ w: c.workflow, ticket: '' });  // the ticket has exactly one task: open it, never a second attempt
        return true;
      }
      const shown = planRef.current, g = groupRef.current;
      if (!embedded && !updates && (!s.workflow || plannerOpen.current) && (explicit || !shown || !shown.pages || shown.pages === 1)) {  // a paged-in planner is kept until an explicit refresh
        const pl = await get(url('planner', '', g === 'all' ? '' : g));
        if (n !== token.current) return null;
        setPlan(Object.assign({}, pl, { pages: 1 }));
      }
      if (s.workflow && !updates) await loadTask(s.workflow, n, explicit);
      const dbSel = dbRef.current;
      if (dbSel.flow || dbSel.investigation) {
        const x = await get(url('database', '', dbSel.flow || dbSel.investigation));
        if (n === token.current) setDb(x.database_context);
      }
      return n === token.current ? true : null;
    } catch (e) {
      if (e.revoked || n !== token.current) return null;
      if (e.status === 403) { revoke(); return null; }
      errRef.current = e.message;
      if (!quiet) say(e.message);
      return false;
    }
  }
  async function refresh() {
    if (refreshing.current) return;  // duplicate presses are ignored while one read runs
    refreshing.current = true;
    setFailed(false); setMsg('Reading saved data…'); errRef.current = '';
    try {
      const ok = await load(true, true);
      if (ok === true) { setMsg('Saved data reloaded. External sources were not checked.'); setRefreshSeq((x) => x + 1); }
      else if (ok === false) { setMsg('Showing an earlier saved view. Could not reload.'); setFailed(true); }
      else setMsg((m) => (m === 'Reading saved data…' ? '' : m));  // superseded; a revocation keeps its notice
    } finally { refreshing.current = false; }
  }
  useEffect(() => { if (!embedded) document.title = 'Companion · Chitragupta'; }, []);
  useEffect(() => { token.current += 1; load(false); }, [wid, sel.ticket, group, view]);
  useEffect(() => {
    const t = setInterval(() => { if (document.visibilityState === 'visible') load(true); }, POLL_MS);
    return () => { clearInterval(t); token.current += 1; };
  }, [wid, sel.ticket, group, view]);
  // Opening the task chooser must not reload the task or discard its draft.
  useEffect(() => {
    if (!showPlanner || !wid || updates || embedded || planRef.current) return;
    let live = true;
    get(url('planner', '', group === 'all' ? '' : group)).then(pl => {
      if (live && group === groupRef.current) setPlan({ ...pl, pages: 1 });
    }, e => {
      if (!live || e.revoked) return;
      if (e.status === 403) revoke(); else say(e.message);
    });
    return () => { live = false; };
  }, [showPlanner]);
  // Scroll and focus survive a full reload of the same address: kept when the page goes away, put back once.
  useEffect(() => {
    const keep = () => {
      const a = document.activeElement;
      writeStore(VIEW_STORE, { hash: location.hash, y: window.scrollY, focus: a && a.id && a.closest('.cmp-main, .cmp-embed') ? a.id : '' });
    };
    window.addEventListener('pagehide', keep);
    return () => window.removeEventListener('pagehide', keep);
  }, []);
  const restored = useRef(false);
  useEffect(() => {
    if (restored.current || !d || d.workflow !== wid) return;
    restored.current = true;
    const v = readStore(VIEW_STORE);
    writeStore(VIEW_STORE, null);
    if (!v || v.hash !== location.hash) return;
    deep.current = false; landed.current = wid + '|' + tab + '|' + section;  // the reader's own place wins over a landing
    setTimeout(() => {
      window.scrollTo({ top: v.y || 0, behavior: 'instant' });
      const el = v.focus ? document.getElementById(v.focus) : null;
      if (el) el.focus({ preventScroll: true });
    }, 120);
  });
  // Land on the requested task section once its data is shown (placed and focused before the planner).
  function landForm() {  // a ticket route: the baseline form, the another-repository form or the attempt chooser
    if (updates || wid || !(deep.current || newAttempt) || !sel.ticket) return;
    const h = document.getElementById('cmp-new-h') || document.getElementById('cmp-choose-h');
    const key = 't|' + sel.ticket + '|' + newAttempt;
    if (!h || landed.current === key) return;
    landed.current = key; deep.current = false;
    if (!h.hasAttribute('tabindex')) h.setAttribute('tabindex', '-1');
    h.scrollIntoView({ block: 'start' }); h.focus({ preventScroll: true });
  }
  useEffect(() => {
    if (updates) return;
    if (!wid) { landForm(); return; }
    if (!d || d.workflow !== wid) return;
    let sec = section;
    if (!sec && tab === 'plan' && d.stage === 'new' && deep.current) sec = 'manual';
    if (!sec && !deep.current) return;
    const key = wid + '|' + tab + '|' + sec;
    if (landed.current === key) return;
    const panel = document.getElementById('cmp-panel');
    if (!panel) return;
    const el = sec ? panel.querySelector('[data-section="' + sec + '"]') : null;
    if (loadedTab !== tab) return;  // this tab's detail is still loading
    landed.current = key; deep.current = false;
    let target = el ? (el.matches('[data-focus]') ? el : el.querySelector('[data-focus]') || el.querySelector('summary, h3, h4') || el)
      : document.getElementById('cmp-task-h');
    if (el && el.tagName === 'DETAILS') el.open = true;
    if (sec && !el) say('That part of the task is not shown at its current stage.');
    if (!target) return;
    if (!target.matches('button, a, input, select, textarea, summary')) target.setAttribute('tabindex', '-1');
    target.scrollIntoView({ block: 'start' }); target.focus({ preventScroll: true });
  });

  function select(card, attempt) {
    const w = attempt || card.workflow || '';
    if (drafts[wid] && drafts[wid].dirty && w !== wid && !window.confirm('Keep the unsaved plan draft for later and switch tasks? It stays for this browser tab.')) return;
    setD(null); setRev(null); setJobs(null); setChanges(null); setVer(null); setHo(null); setDr(null); setAck(false); setMsg(''); setFailed(false); setConflict('');
    setShowPlanner(false);
    set({ w, ticket: w ? '' : card.ticket, view: '', section: '', new_attempt: '', alert: '', filter_ticket: '' });
  }
  const goTab = (id, sec) => { if (sec) { deep.current = true; landed.current = ''; } set({ view: id, section: sec || '' }); };
  async function act(action, extra, revision, refusal) {  // refusal(text): also show a refused save where it was typed
    if (busy) return null;
    const n = token.current;
    setBusy(true); setMsg(''); setFailed(false);
    try {
      const body = Object.assign({ action, workflow: wid || undefined, revision: revision != null ? revision : d ? d.revision : undefined }, extra || {});
      const res = await runAction('companion', body);
      if (n !== token.current) return null;
      setConflict('');
      if (res.workflow && res.workflow !== wid) {  // a new task: its Plan view, with the free manual path focused
        if (action === 'create') { deep.current = true; landed.current = ''; }
        set(Object.assign({ w: res.workflow, ticket: '', new_attempt: '' }, action === 'create' ? { view: 'plan', section: 'manual' } : {}));
      } else await load(true);
      setAck(false);
      say(res.notice || (res.coalesced ? 'Already running: showing the active job.' : res.job ? 'Queued: ' + res.job.label + '. It runs in the background.' : 'Saved.'));
      return res;
    } catch (e) {
      if (n !== token.current) return null;
      if (e.status === 403) { revoke(); return null; }
      say(e.message + (e.status === 409 ? ' Your entered text is kept; review the current state before retrying.' : ''));
      if (e.status === 409) { setConflict(action); load(true); } else if (refusal) refusal(e.message.replace(/^Plan not saved\. /, ''));
      return null;
    } finally { setBusy(false); }
  }
  async function more() {
    try {
      const pl = await get(url('planner', '', groupRef.current === 'all' ? '' : groupRef.current, plan.cursor));
      setPlan(Object.assign({}, pl, { items: plan.items.concat(pl.items), pages: (plan.pages || 1) + 1 }));
    } catch (e) { if (e.status === 403) revoke(); else say(e.message); }
  }
  async function moreChanges() {
    try { const c = await get(url('changes', wid, '', changes.cursor)); setChanges(Object.assign({}, c, { items: changes.items.concat(c.items), unread: changes.unread.concat(c.unread), _w: wid, pages: (changes.pages || 1) + 1 })); }
    catch (e) { if (e.status === 403) revoke(); else say(e.message); }
  }
  async function moreLedger() {
    try { const v = await get(url('verification', wid, '', ver.cursor)); setVer(Object.assign({}, v, { rows: ver.rows.concat(v.rows), _w: wid, pages: (ver.pages || 1) + 1 })); }
    catch (e) { if (e.status === 403) revoke(); else say(e.message); }
  }
  const pick = (n) => { if (n.workflow || n.ticket) select({ ticket: n.ticket, workflow: n.workflow }); };
  const taskTitle = d ? d.ticket + ' · ' + d.title : '';
  // the new-task form waits for the snapshot of this ticket: a ticket with several attempts gets the chooser instead
  const ctx = snap && snap.context;
  const ctxReady = !!(ctx && (ctx.ticket === sel.ticket || (ctx.state === 'absent' && /unavailable/.test(ctx.reason || ''))));
  const choose = !wid && !!sel.ticket && ctxReady && ctx.state === 'ambiguous' && !newAttempt;
  const existing = !ctxReady || wid ? [] : ctx.state === 'ambiguous' ? ctx.candidates
    : ctx.workflow ? [{ workflow: ctx.workflow, ticket: ctx.ticket, repository: (snap.workflow_context || {}).repository, stage: (snap.workflow_context || {}).stage }] : [];
  // A task or the new-task form is open: the planner waits behind "Change task" (the attempt chooser keeps it).
  const taskOpen = !updates && (!!wid || (!!sel.ticket && ctxReady && !choose));
  const sideShown = !updates && (!taskOpen || showPlanner);
  const activeAlerts = snap && snap.attention_summary ? snap.attention_summary.total : 0;
  const jev = (snap && snap.capabilities && snap.capabilities.jev) || (rev && rev.capabilities && rev.capabilities.jev) || null;
  const otherTicket = embedded && d && wid && d.ticket !== ticketKey;
  const status = html`<p class="cmp-status" role="status" aria-live="polite">${msg}</p>
    ${failed ? html`<div class="btnline cmp-retry">${errRef.current ? html`<span class="small muted">${errRef.current}</span>` : null}
      <button type="button" class="btn" onClick=${refresh}>Retry</button>
      <button type="button" class="btn quiet" onClick=${() => { setFailed(false); setMsg(''); }}>Hide message</button></div>` : null}`;
  const main = html`
    ${!updates && choose ? html`<${Chooser} ctx=${snap.context} onPick=${(c) => select({ ticket: c.ticket }, c.workflow)}
      onNew=${() => set({ new_attempt: '1' })} />` : null}
    ${!updates && !wid && sel.ticket && !choose && ctxReady && (newAttempt || !ctx.workflow) ? html`<${NewTask} key=${sel.ticket + '|' + newAttempt} ticket=${sel.ticket} act=${act} busy=${busy} revoke=${revoke} gen=${gen}
        another=${newAttempt} used=${existing.map((c) => c.repository).filter(Boolean)} onReady=${landForm} confirmLabel=${embedded ? 'Confirm requirements' : ''} />
      ${newAttempt ? html`<${Existing} ticket=${sel.ticket} list=${existing} onPick=${(c) => select({ ticket: sel.ticket }, c.workflow)} />` : null}` : null}
    ${!updates && !wid && sel.ticket && (!ctxReady || (ctx.workflow && !choose && !newAttempt)) ? html`<${Skeleton} lines=${4} />` : null}
    ${!updates && wid && !d ? html`<${Skeleton} lines=${6} />` : null}
    ${otherTicket ? html`<p class="small" role="status"><${Status} kind="warn">That task belongs to ${d.ticket}</${Status}> <a href=${'#/tickets/' + encodeURIComponent(d.ticket) + '?tab=plan&w=' + encodeURIComponent(wid)}>Open it on ${d.ticket}</a></p>` : null}
    ${!updates && d && !otherTicket ? html`${embedded ? html`<${StageGuide} d=${d} rev=${rev} ho=${ho} goTab=${goTab} />` : null}
      <section class="sec cmp-task" aria-labelledby="cmp-task-h">
      <div class="sec-head"><h2 id="cmp-task-h">${embedded ? 'Task views' : taskTitle}</h2><p class="sub">${d.repository} · ${stageLabel(d.stage)} · ${d.situation_label}${d.archived ? ' · archived' : ''}</p></div>
      ${Object.keys(d.overlays).length ? html`<p>${Object.entries(d.overlays).map((kv) => html`<${Status} key=${kv[0]} kind="warn">${kv[1].reason}</${Status}>`)}</p>` : null}
      <${Tabs} tabs=${TABS} active=${tab} onChange=${(id) => goTab(id)} label="Task views" idBase="cmp" />
      <${TabPanel} idBase="cmp" active=${tab}>
        ${loadedTab !== tab ? html`<${Skeleton} lines=${4} />` : html`
        ${tab === 'resume' ? html`<${ResumeTab} d=${d} changes=${changes} moreChanges=${moreChanges} act=${act} busy=${busy} goTab=${goTab} form=${form('resume')} setForm=${setForm('resume')} db=${db} section=${section} />` : null}
        ${tab === 'plan' ? html`<${PlanTab} d=${d} jobs=${jobs} rev=${rev} act=${act} busy=${busy} draft=${draft} setDraft=${setDraft} revoke=${revoke} gen=${gen} say=${say}
          goTab=${goTab} form=${form('plan')} setForm=${setForm('plan')} reqForm=${form('requirements')} setReqForm=${setForm('requirements')} section=${section} conflict=${conflict} />` : null}
        ${tab === 'review' ? html`<${ReviewTab} rev=${rev} act=${act} busy=${busy} goTab=${goTab} ack=${ack} setAck=${setAck} assess=${form('assess') || {}} setAssess=${setForm('assess')} jev=${jev} section=${section} gen=${gen} />` : null}
        ${tab === 'verify' ? html`<${VerifyTab} workflow=${wid} proposal=${P.proposal} d=${d} ver=${ver} act=${act} busy=${busy} more=${moreLedger} form=${form('observe')} setForm=${setForm('observe')} section=${section} />` : null}
        ${tab === 'handoff' ? html`<${HandoffTab} d=${d} ho=${ho} act=${act} busy=${busy} say=${say} revoke=${revoke} gen=${gen} embedded=${embedded} conflict=${conflict} reload=${() => load(true)} goTab=${goTab}
          dr=${dr} form=${form('drafts')} setForm=${setForm('drafts')} dbKey=${dbRef.current.flow || dbRef.current.investigation} />` : null}
        `}
      </${TabPanel}></section>` : null}`;
  if (embedded) {
    return html`<div class="cmp-embed">
      <div class="cmp-embed-head"><p class="small muted">Saved task data; opening, refreshing or the 15-second check never generates or approves anything.</p>
        <span class="btnline"><a class="btn quiet" href=${'#/companion?view=updates&filter_ticket=' + encodeURIComponent(ticketKey)}>Updates for ${ticketKey}</a>
          <button type="button" class="btn quiet" disabled=${busy} onClick=${refresh}>Refresh saved data</button></span></div>
      ${status}
      <div class="cmp-main">${main}</div></div>`;
  }
  return html`
    <${PageHead} title="Companion">
      ${updates ? html`<a class="btn" href="#/companion">Daily Planner</a>`
        : html`<a class="btn quiet" href="#/companion?view=updates">Updates${activeAlerts ? ' (' + activeAlerts + ')' : ''}</a>`}
      <button type="button" class="btn" disabled=${busy} onClick=${refresh}>Refresh saved data</button></${PageHead}>
    ${status}
    ${taskOpen ? html`<div class="cmp-taskbar"><p class="small">${d && wid ? 'Viewing ' + d.ticket + ' · ' + d.repository : 'Viewing ' + (sel.ticket || 'a task')}</p>
      <button type="button" class="btn quiet" aria-expanded=${showPlanner ? 'true' : 'false'} aria-controls="cmp-side" onClick=${() => setShowPlanner(!showPlanner)}>${showPlanner ? 'Hide task list' : 'Change task'}</button></div>` : null}
    <div class=${'cmp-layout' + (sideShown && (taskOpen || sel.ticket) ? '' : ' solo')}>
      <div class="cmp-side" id="cmp-side" hidden=${!sideShown}>
        ${sideShown ? html`<${Focus} snap=${snap} onPick=${pick} selected=${wid} act=${act} busy=${busy} />` : null}
        <${Planner} visible=${sideShown} data=${plan} sel=${sel} onSelect=${select} onMore=${more} busy=${busy}
          onGroup=${(g) => { setPlan(null); setGroup(g); }} group=${group} filter=${filter} setFilter=${setFilter} />
      </div>
      <div class="cmp-main" hidden=${!updates && !wid && !sel.ticket}>
        ${updates ? html`<${Updates} key=${(P.filter_ticket || '') + '|' + (P.alert || '')} params=${P} get=${get} act=${act} busy=${busy} revoke=${revoke} refreshSeq=${refreshSeq}
            onBack=${wid || sel.ticket ? () => set({ view: '', alert: '', filter_ticket: '' }) : null} />
          <${SourceStatus} snap=${snap} />` : null}
        ${main}
      </div>
    </div>`;
}

// ------------------------------------------------------------------ the page
export function CompanionPage() {
  const r = useStore(route);
  return html`<${Desk} className="companion-desk"><${TaskWorkspace} P=${r.params} set=${setParams} /></${Desk}>`;
}

// A ticket's Plan & verify tab: the same workspace for this ticket's task, driven by the ticket route's params
// (w, view, section, new_attempt, flow, investigation). The ticket itself never changes from here.
const TICKET_ONLY = ['ticket', 'alert', 'filter_ticket'];
function setTicketParams(patch) {
  const p = Object.assign({}, patch);
  TICKET_ONLY.forEach((k) => { delete p[k]; });
  setParams(p);
}
export function TicketTask({ ticket, params }) {
  const P = { proposal: /^[a-f0-9]{64}$/.test(params.proposal || '') ? params.proposal : '', w: params.w || '', view: params.view || '', section: params.section || '', new_attempt: params.new_attempt || '',
    flow: params.flow || '', investigation: params.investigation || '' };
  return html`<${TaskWorkspace} P=${P} set=${setTicketParams} embedded=${true} ticketKey=${ticket} />`;
}
