// What a ticket has on record, without needing a requirement: the findings that explain it, then every commit, pull
// request, file, test and release fact, newest first (graphexplorer.investigate through /api/graph).
// Read-only. Recorded evidence is never presented as implementation or verification coverage.
import { useEffect, useState } from '/vendor/hooks.module.js';
import { html } from '../lib/html.js';
import { useApi, href, plural, fmtDay, fmtTs, parseTs, parseDay, isoDay, pad, setParams } from '../lib/core.js';
import { Status, Empty, Icon, Tabs, Skeleton } from '../lib/ui.js';
import { Projection, Impact, graphPath, denied } from './graph-tools.js';

// ------------------------------------------------------------------ plain words for the next action
// The text is written for the command line too: times become readable and a command reads as one.
export function Advice({ text }) {
  const clean = String(text || '').replace(/\d{4}-\d\d-\d\dT[\d:.]+(?:Z|[+-]\d\d:?\d\d)?/g, (t) => fmtTs(t));
  const parts = (clean.charAt(0).toUpperCase() + clean.slice(1)).split('`');
  return parts.map((part, i) => (i % 2 ? html`<code key=${i}>${part}</code>` : part));
}

// ------------------------------------------------------------------ key findings
const FINDING = { root_cause: 'Root cause', fix: 'Fix', decision: 'Decision' };
const SURE = ['confirmed', 'likely'];
const sure = (i) => (i.status === 'hypothesis' ? 'hypothesis' : i.confidence || '');

// Up to three root causes, then the newest fixes and decisions; either fills the places the other leaves.
export function pickFindings(list, most = 5) {
  const rank = (i) => (SURE.indexOf(sure(i)) + SURE.length + 1) % (SURE.length + 1);
  const when = (i) => (i.date || '') + (i.time || '');
  const live = list.filter((i) => FINDING[i.kind] && !i.archived && !i.review && i.status !== 'superseded' && i.status !== 'done');
  const causes = live.filter((i) => i.kind === 'root_cause').sort((a, b) => rank(a) - rank(b) || when(b).localeCompare(when(a)));
  const rest = live.filter((i) => i.kind !== 'root_cause').sort((a, b) => when(b).localeCompare(when(a)));
  const first = causes.slice(0, Math.max(3, most - rest.length));
  return first.concat(rest).slice(0, most);
}

export function KeyFindings({ ticket, expected }) {
  const res = useApi(expected === 0 ? null : '/api/tickets/' + encodeURIComponent(ticket) + '?section=findings');
  useEffect(() => { if (res.error && res.error.status === 403) denied(ticket); }, [res.error, ticket]);
  if (expected === 0 || res.error) return null;
  const shown = res.data ? pickFindings(res.data.findings || []) : null;
  if (shown && !shown.length) return null;
  const link = (item) => href('tickets', ticket, { item });
  return html`<section class="egx-panel egx-findings" aria-labelledby="egx-find-h">
    <div class="egx-panel-head"><h2 id="egx-find-h">Key findings</h2>
      <a href=${link('all-findings')}>All findings<${Icon} name="arrow" size=${15} /></a></div>
    ${!shown ? html`<${Skeleton} lines=${3} />` : html`<ul>${shown.map((i) => html`<li key=${i.id}>
      <p class="egx-finding-kind"><strong>${FINDING[i.kind]}</strong>${sure(i) ? html`<span>${sure(i)}</span>` : null}<span>${fmtDay(i.date, true)}</span></p>
      <a href=${link('i-' + i.id)}>${i.title}${i.title.length >= 90 && !/[.!?…]$/.test(i.title) ? '…' : ''}</a>
      ${i.detail ? html`<p>${i.detail.length > 200 ? i.detail.slice(0, 197).replace(/\s+\S*$/, '').replace(/[\s.,:;]+$/, '') + '…' : i.detail}</p>` : null}</li>`)}</ul>`}
  </section>`;
}

// ------------------------------------------------------------------ one recorded item, in words
const KINDS = [['commit', 'Commits', 'branch'], ['pull_request', 'Pull requests', 'capture'], ['code_change', 'Files', 'file'],
  ['test_run', 'Tests', 'health'], ['release_evidence', 'Release', 'release'], ['observation', 'Observations', 'eye']];
const ICON = Object.fromEntries(KINDS.map(([kind, , icon]) => [kind, icon]));
const cap = (s) => String(s || '').replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase());
const PR_STATE = { merged: 'ok', open: 'info', closed: 'off', abandoned: 'off' };
const RUN = { passed: 'ok', failed: 'bad', error: 'bad', cancelled: 'off', skipped: 'off' };
const FACT = { present: 'ok', yes: 'ok', partial: 'warn', missing: 'warn', absent: 'warn', no: 'warn', unknown: 'off' };

// A run whose outcome was not captured still has its counts: they are shown as counts, never as "passed".
export function runResult(item) {
  const status = (item.attrs || {}).status || 'unknown', counts = item.counts || '';
  if (RUN[status]) return { kind: RUN[status], word: cap(status), note: counts };
  const broken = (/(\d+) failed/.exec(counts) || [])[1] * 1 || 0, errors = (/(\d+) errors/.exec(counts) || [])[1] * 1 || 0;
  if (!counts) return { kind: 'off', word: 'Result not captured', note: '' };
  return broken || errors ? { kind: 'bad', word: [broken && broken + ' failed', errors && errors + ' with errors'].filter(Boolean).join(', '), note: counts }
    : { kind: 'info', word: counts, note: 'Status not captured' };
}

export function describe(item) {
  const a = item.attrs || {}, label = item.label || '';
  if (item.type === 'code_change') {
    const at = label.replace(/\\/g, '/').lastIndexOf('/');
    return { title: label.slice(at + 1), under: at > 0 ? label.slice(0, at) : '', meta: [cap(a.state)] };
  }
  if (item.type === 'commit') return { title: label, meta: [a.short && html`<span class="mono">${a.short}</span>`] };
  if (item.type === 'pull_request') {
    const state = a.state ? { kind: PR_STATE[a.state] || 'info', word: cap(a.state) } : null;
    return { title: label.replace(/^#\d+\s+(?=\S)/, ''), state, meta: [a.number != null && '#' + a.number, a.target && 'into ' + a.target] };
  }
  if (item.type === 'test_run') {
    const { note, ...state } = runResult(item);
    return { title: label.startsWith(a.status + ': ') ? label.slice(a.status.length + 2) : label, state, meta: [note, a.source === 'ci' && 'CI'] };
  }
  if (item.type === 'release_evidence') {
    const title = a.fact === 'inclusion' && a.environment ? 'Commits in ' + a.environment : label.replace(/:\s*[^:]*$/, '');
    return { title, state: a.state ? { kind: FACT[a.state] || 'info', word: a.state === 'unknown' ? 'Not known' : cap(a.state) } : null, meta: [] };
  }
  return { title: label, state: a.outcome ? { kind: RUN[a.outcome] || 'info', word: cap(a.outcome) } : null, meta: [cap(a.kind)] };
}

const dateOnly = (at) => /^\d{4}-\d\d-\d\d$/.test(at || '');
function dayOf(at) {
  if (dateOnly(at)) return at;
  const d = parseTs(at);
  return d ? isoDay(d) : '';
}
function dayName(day) {
  if (!day) return 'No recorded date';
  return fmtDay(day, true) + (parseDay(day).getFullYear() === new Date().getFullYear() ? '' : ' ' + day.slice(0, 4));
}
function clockOf(at) {
  const d = dateOnly(at) ? null : parseTs(at);
  return d ? pad(d.getHours()) + ':' + pad(d.getMinutes()) : '';
}

function facts(item) {
  const a = item.attrs || {}, applies = typeof a.applicability === 'string' ? a.applicability : (a.applicability || {}).text;
  return [['Path', item.type === 'code_change' && item.label], ['Command', item.type === 'test_run' && a.source !== 'ci' && describe(item).title],
    ['Counts', item.counts], ['Applies', applies], ['Commit', a.short], ['Branch', a.ref],
    ['Branches', a.source && a.target && item.type === 'pull_request' ? a.source + ' → ' + a.target : ''],
    ['Carries', a.carries != null && a.of ? a.carries + ' of ' + plural(a.of, 'commit') + ' recorded on this ticket' : ''],
    ['Review', cap(a.review)], ['CI', a.ci && a.ci !== 'unavailable' ? cap(a.ci) : ''], ['Environment', a.environment],
    ['Repository', item.repository], ['Recorded', item.at && (dateOnly(item.at) ? dayName(item.at) : dayName(dayOf(item.at)) + ' · ' + clockOf(item.at))]]
    .filter(([, v]) => v);
}

function Row({ item, ticket, publication }) {
  const [open, setOpen] = useState(false);
  const { title, under, state, meta } = describe(item), id = 'egx-e-' + item.id, shown = facts(item);
  const close = (e) => {
    if (e.key !== 'Escape' || !open) return;
    setOpen(false);
    e.currentTarget.querySelector('.egx-row-btn').focus();
  };
  return html`<li class="egx-row" onKeyDown=${close}>
    <button type="button" class="egx-row-btn" aria-expanded=${open ? 'true' : 'false'} aria-controls=${id} onClick=${() => setOpen(!open)}>
      <${Icon} name=${ICON[item.type]} size=${17} label=${cap(item.type)} />
      <span class="egx-row-what"><span class="egx-row-title">${title}</span>${under ? html`<small>${under}</small>` : null}</span>
      <span class="egx-row-meta">${state ? html`<${Status} kind=${state.kind} quiet=${true}>${state.word}</${Status}>` : null}
        ${item.lifecycle !== 'current' ? html`<${Status} kind="warn" quiet=${true}>${cap(item.lifecycle)}</${Status}>` : null}
        ${meta.filter(Boolean).map((m, i) => html`<span key=${i}>${m}</span>`)}${item.repository ? html`<span class="egx-row-repo">${item.repository}</span>` : null}</span>
      <span class="egx-row-time">${clockOf(item.at)}</span><${Icon} name="down" size=${15} /></button>
    <div id=${id} class="egx-row-more" hidden=${!open}>${open ? html`
      <dl class="kv">${shown.map(([k, v]) => [html`<dt key=${'t' + k}>${k}</dt>`, html`<dd key=${'d' + k}>${v}</dd>`])}</dl>
      <${Impact} ticket=${ticket} id=${item.id} publication=${publication} />` : null}</div>
  </li>`;
}

function Days({ data, ticket, publication, onData }) {
  useEffect(() => { if (onData) onData(data); }, [data.totals]);   // a shorter view of the page keeps its totals
  const days = [];
  for (const item of data.items) {
    const day = dayOf(item.at);
    if (!days.length || days[days.length - 1].day !== day) days.push({ day, items: [] });
    days[days.length - 1].items.push(item);
  }
  return days.map(({ day, items }) => html`<section key=${day || 'undated'} class="egx-day" aria-label=${dayName(day)}>
    <h3>${dayName(day)}</h3>
    <ul>${items.map((item) => html`<${Row} key=${item.id} item=${item} ticket=${ticket} publication=${publication} />`)}</ul></section>`);
}

// Release pull requests carry the ticket's commits with everyone else's, so they are counted and read on their own.
function Carriers({ ticket, publication, total, query }) {
  const [open, setOpen] = useState(false);
  return html`<details class="egx-carriers" onToggle=${(e) => { if (e.target === e.currentTarget) setOpen(e.currentTarget.open); }}>
    <summary>${plural(total, 'release PR')} that ${total === 1 ? 'carries' : 'carry'} this ticket<small>Opened for a release or a sync, with this ticket's commits in ${total === 1 ? 'it' : 'them'}</small></summary>
    ${open ? html`<${Projection} path=${graphPath('investigate', ticket, { kind: 'pull_request', scope: 'shared', query })} publication=${publication} step=${10}>
      ${(d) => (d.items.length ? html`<${Days} data=${d} ticket=${ticket} publication=${publication} />` : html`<p class="small muted">None of them matches the search.</p>`)}
    </${Projection}>` : null}</details>`;
}

// ------------------------------------------------------------------ the explorer
export function Explorer({ ticket, publication, kind, traced }) {
  const active = KINDS.some(([k]) => k === kind) ? kind : 'all';
  const [known, know] = useState(null);
  const [text, setText] = useState('');
  const [query, setQuery] = useState('');
  useEffect(() => {
    const timer = setTimeout(() => setQuery(text.trim()), 180);
    return () => clearTimeout(timer);
  }, [text]);
  const totals = known ? known.totals : {};
  const all = KINDS.reduce((n, [k]) => n + (totals[k] || 0), 0);
  const nothing = known && !all && !totals.shared;   // no search or tabs over an empty list
  const tabs = [{ id: 'all', label: 'All', count: known ? all : null }].concat(KINDS.filter(([k]) => totals[k] || k === active)
    .map(([id, label]) => ({ id, label, count: known ? totals[id] || 0 : null })));
  const name = active === 'all' ? 'evidence' : KINDS.find(([k]) => k === active)[1].toLowerCase();
  const tests = active === 'all' || active === 'test_run', prs = active === 'all' || active === 'pull_request';
  return html`<div class="egx-explorer">
    ${nothing ? null : html`<p class="small muted">${traced ? 'Everything recorded on this ticket, linked to a requirement or not. Open a record to see what it could affect.'
      : 'Ticket-level evidence: not linked to any requirement, so it is not implementation or verification coverage.'}</p>`}
    ${nothing ? null : html`<div class="egx-find"><label><${Icon} name="search" /><input type="search" aria-label="Search recorded evidence" maxlength="120"
      placeholder="Message, file, PR number or commit" value=${text} onInput=${(e) => setText(e.currentTarget.value)} /></label></div>
    <${Tabs} tabs=${tabs} active=${active} onChange=${(id) => setParams({ ev: id === 'all' ? '' : id })} label="Evidence by kind" idBase="egx-ev" />`}
    <div class="tabpanel" id="egx-ev-panel" ...${nothing ? {} : { role: 'tabpanel', tabindex: '0', 'aria-labelledby': 'egx-ev-tab-' + active }}>
      <${Projection} path=${graphPath('investigate', ticket, { kind: active, scope: 'own', query })} publication=${publication} step=${15}>${(d) => html`
        ${query ? html`<p role="status" class="small muted">${d.total ? plural(d.total, 'match', 'matches') : 'No ' + name + ' matching “' + query + '”'}</p>` : null}
        ${!d.total && !query ? html`<${Empty} title=${'No ' + name + ' recorded'}>${active === 'all' ? 'Commits, files, test runs and pull requests appear here as you work on the ticket.' : null}</${Empty}>` : null}
        <${Days} data=${d} ticket=${ticket} publication=${publication} onData=${know} />`}</${Projection}>
      ${prs && totals.shared ? html`<${Carriers} key=${ticket} ticket=${ticket} publication=${publication} total=${totals.shared} query=${query} />` : null}
      ${tests && known && known.not_tests ? html`<p class="small muted">${plural(known.not_tests, 'recorded command')} not counted as test runs: no test runner in ${known.not_tests === 1 ? 'it' : 'them'}.</p>` : null}
    </div>
  </div>`;
}

// The records the evidence graph does not hold, each on its own part of the ticket page.
const RECORDS = [['findings', 'Findings', 'info'], ['requests', 'Requests', 'api'], ['queries', 'Queries', 'search'],
  ['dbflow', 'Database flows', 'db'], ['traces', 'Endpoint traces', 'branch'], ['artifacts', 'Artifacts', 'file']];
export function Records({ ticket, counts = {} }) {
  const held = RECORDS.filter(([id]) => counts[id]);
  if (!held.length) return null;
  return html`<nav class="egx-records" aria-label="Other records on this ticket"><span>Also on the ticket page</span>
    ${held.map(([id, label, icon]) => html`<a key=${id} href=${href('tickets', ticket, id === 'findings' ? { item: 'all-findings' } : { tab: id === 'traces' ? 'dbflow' : id })}>
      <${Icon} name=${icon} size=${16} />${label} <strong>${counts[id]}</strong></a>`)}</nav>`;
}
