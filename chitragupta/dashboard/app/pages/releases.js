// Personal release board. Ticket actions are local. Git and Jira evidence comes from the scheduled check.
import { useEffect, useState, useRef } from '/vendor/hooks.module.js';
import { html } from '../lib/html.js';
import { runAction, write, toast, useApi, setParams, monthName, pad, fmtDay, fmtTs, plural } from '../lib/core.js';
import { Icon, Status, CopyButton, Load, PageHead, TicketLink } from '../lib/ui.js';
import { Desk, pageKeys } from '../lib/shell.js';
import { ROLES, StageMark, PrRef, ReadyStatus, Reminders, Freshness, CodeText, since } from '../lib/release.js';

import { Checklist, Decisions, Targets, Commits, yes } from '../lib/release-work.js';

const MONTH_RE = /^\d{4}-(0[1-9]|1[0-2])$/;
function thisMonth() { const d = new Date(); return d.getFullYear() + '-' + pad(d.getMonth() + 1); }
function shiftMonth(ym, n) { const p = ym.split('-').map(Number); const d = new Date(p[0], p[1] - 1 + n, 1); return d.getFullYear() + '-' + pad(d.getMonth() + 1); }

// The first stage of a repository that isn't done, in the order the work goes: release, QA, then UAT when it applies.
function pending(x) {
  for (const [k, l] of ROLES) {
    const st = (x[k] || {}).state;
    if (st && st !== 'present' && st !== 'not_applicable') return { role: k, label: l, state: st };
  }
  return null;
}

function RepoBlock({ x, act, heads, req }) {
  const f = x.freshness || {};
  return html`<section class="relrepo-b" aria-label=${'Repository ' + x.repo}>
    <h4>${x.repo}${f.stale ? html` <${Status} kind="warn" quiet>refs stale</${Status}>` : null}</h4>
    <dl class="kv relkv">
      <dt>Release branch</dt><dd>${x.branch ? html`<span class="mono wrap">${x.branch}</span>` : html`<${Status} kind="warn" quiet>not confirmed</${Status}>`}${x.branch_state && !x.branch ? html` <span class="muted small">${x.branch_state}</span>` : null}</dd>
      ${req === 'required' ? html`<dt>UAT branch</dt><dd>${x.uat_target || 'Choose a target'}</dd>` : null}
    </dl>
    ${act ? html`<${Targets} x=${x} act=${act} heads=${heads} req=${req} />` : null}
    <ul class="relstages rb-stages" aria-label=${'Stages in ' + x.repo}>${ROLES.map(([k, label]) => html`<li key=${k}><span class="lab">${label}</span>
      <span class="stg-cell"><${StageMark} s=${x[k]} />${(x.prs || []).filter((p) => p.role === k).map((p) => html` <${PrRef} key=${(p.shared ? 's' : '') + p.number} p=${p} />`)}
        ${x[k] && x[k].detail && x[k].state !== 'present' ? html`<span class="muted small stg-detail">${x[k].detail}</span>` : null}</span></li>`)}</ul>
    ${(x.flags || []).map((fl, i) => html`<p key=${i} class="relflag small"><${Status} kind="warn" quiet>Flag:</${Status}> ${fl.text}</p>`)}
    ${x.next ? html`<p class="relnext small"><span class="lab">Next:</span> <${CodeText} text=${x.next} /></p>` : null}
    ${(f.errors || []).length ? html`<p class="small muted">${f.errors.join('; ')}</p>` : null}
  </section>`;
}

function stageLabel(r, role) {
  if (r.commit_count) {
    const stage = r.commit_stages[role];
    if (stage.in === r.commit_count) return ['Present', 'rw-good'];
    if (stage.missing) return [stage.in ? 'Partial' : 'Missing', 'rw-bad'];
    return ['Verify', 'rw-warn'];
  }
  const stages = r.repos.map(x => x[role]?.state || 'unknown');
  if (r.pending_check) return ['Checking', 'muted'];
  if (r.stale) return ['Verify', 'rw-warn'];
  if (!stages.length) return ['Unknown', 'muted'];
  if (stages.every(s => s === 'present')) return ['Present', 'rw-good'];
  if (stages.includes('partial') || stages.includes('present')) return ['Partial', 'rw-warn'];
  return stages.includes('missing') ? ['Missing', 'rw-bad'] : ['Unverified', 'muted'];
}

function uatLabel(r) {
  const u = r.uat;
  if (u.requirement?.state === 'not_required') return ['Not needed', 'muted'];
  if (u.requirement?.state !== 'required') return ['Decide', 'rw-warn'];
  if (r.stale || r.pending_check) return ['Verify', 'rw-warn'];
  if (yes(u, 'deployed') && yes(u, 'accepted')) return ['Accepted', 'rw-good'];
  if (yes(u, 'deployed')) return ['Deployed', 'rw-warn'];
  return u.revision?.rev ? ['In branch', 'rw-warn'] : ['Required', 'rw-warn'];
}

function nextAction(r) {
  if (r.gaps) {
    const where = ['release', 'uat'].filter(k => r.personal.some(c => c.missing.includes(k)));
    return 'Review ' + plural(r.gaps, 'commit') + ' missing from ' + where.map(k => k === 'uat' ? 'UAT' : 'Release').join(' or ');
  }
  if (!r.tracked) return 'Start tracking';
  if (r.pending_check) return 'Waiting for the next branch check';
  if (r.unresolved) return r.unresolved_why || 'Choose a release';
  if (r.stale) return 'Refresh delivery evidence';
  const task = r.reminders.find(m => m.kind === 'task');
  if (task) return task.text;
  const open = r.repos.map(x => [x, pending(x)]).filter(([, p]) => p);
  if (open.length) return 'Pending: ' + open.map(([x, p]) => x.repo + ' ' + p.label + ' ' + p.state.replace('_', ' ')).join(' · ');
  return r.ready ? 'All checks complete' : r.reminders[0]?.text || r.missing[0] || 'Review release';
}

function TicketRow({ r, board }) {
  const { ov, reload, ticket, showRelease } = board;
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  const detail = useRef(null), article = useRef(null);
  const [visited, setVisited] = useState(ticket === r.key);
  useEffect(() => {
    if (ticket === r.key && article.current) {
      if (detail.current) detail.current.open = true;
      article.current.scrollIntoView({ block: 'start' });
    }
  }, [ticket, r.key]);
  const act = async (op, data) => {
    if (busy) return false;
    setBusy(true); setError('');
    try {
      const result = await runAction('release-work', { key: r.key, op, token: r.token, ...data });
      toast(result.pending ? 'Saved · Branch check pending' : 'Saved for ' + r.key, 'ok');
      if (result.date && result.date.slice(0, 7) !== ov.month && ['date', 'pick', 'start'].includes(op)) {
        setParams({ month: result.date.slice(0, 7), ticket: r.key, release: '' });
      } else {
        if (['date', 'pick', 'start'].includes(op)) setParams({ ticket: r.key, release: '' });
        reload({ fresh: true });
      }
      return true;
    } catch (e) { setError(e.message); toast(e.message, 'bad'); return false; }
    finally { setBusy(false); }
  };
  const id = 'rr-' + r.key, w = r.work, req = r.uat.requirement?.state;
  const stages = [stageLabel(r, 'release'), stageLabel(r, 'qa'), uatLabel(r),
    [w.total ? w.done + '/' + w.total : w.reviewed ? 'None' : 'Review', w.reviewed && w.total === w.done ? 'rw-good' : 'muted']];
  const labels = ['Release', 'QA', 'UAT', 'Checklist'];
  return html`<article ref=${article} class="relrow" aria-labelledby=${id}>
    <div class="rw-row">
      <div class="rw-title">
        <div class="rw-line"><h3 id=${id}>${r.tracked ? html`<${TicketLink} k=${r.key} />` : r.key}</h3>
          <span class="rw-jira">${r.status || 'No status'}</span>
          ${r.contributor ? html`<span class="rw-by">My commits only</span>` : r.assigned ? html`<span class="muted">Assigned to me</span>` : null}
          ${r.overdue ? html`<span class="rw-bad">Past due</span>` : null}
          ${r.scope_stale ? html`<span class="rw-warn">Assignment unverified</span>` : null}</div>
        <strong>${r.title || 'Untitled ticket'}</strong>
        ${showRelease && r.release ? html`<div class="small muted">${r.release} · ${r.planned_date || 'No date'}</div>` : null}
      </div>
      ${r.contributor ? html`<span class="muted small">Outside my assignments</span>` : html`<div class="rw-stages">${stages.map(([text, tone], i) => html`<div key=${i}><small>${labels[i]}</small><span class=${tone}>${text}</span></div>`)}</div>`}
      ${r.contributor ? html`<strong class=${r.gaps ? 'rw-bad' : 'muted'}>${r.gaps ? r.gaps + ' missing' : r.unverified ? 'Verify' : 'In branches'}</strong>` :
        html`<${ReadyStatus} ready=${r.ready} started=${r.tracked} />`}
    </div>
    <${Commits} r=${r} />
    ${!r.contributor ? html`<details class="rw-detail" ref=${detail} onToggle=${e => { if (e.currentTarget.open) setVisited(true); }}>
      <summary><span>${nextAction(r)}</span><span class="rw-open">${r.tracked ? 'Review' : 'Plan'} <${Icon} name="down" size=${16} /></span><span class="sr"> ${r.key}</span></summary>
      ${visited ? html`<fieldset class="rw-body" disabled=${busy} aria-label=${r.key + ' release review'}>
        ${error ? html`<p role="alert" class="rw-bad">${error} <button class="btn" onClick=${() => reload({ fresh: true })}>Refresh</button></p>` : null}
        ${ov.enabled && !r.tracked ? html`<button class="btn primary" disabled=${r.scope_stale} onClick=${() => act('start')}>Start tracking ${r.key}</button>` : null}
        ${ov.enabled && r.tracked ? html`<div class="rw-columns">
          <${Decisions} r=${r} act=${act} /><${Checklist} r=${r} act=${act} environments=${ov.environments} />
        </div>` : null}
        ${r.tracked ? html`<div class="rw-line rw-section"><h4>Delivery by repository</h4>
          <${CopyButton} label="Copy check command" text=${'/cg:check ' + r.key} /></div>` : null}
        ${!r.repos.length && r.tracked ? html`<p>No repository linked yet. Check the ticket’s branches or use <code>/cg:branch release-repos ${r.key} &lt;repo&gt;</code>.</p>` : null}
        <div class="relrepos">${r.repos.map(x => html`<${RepoBlock} key=${x.repo} x=${x} req=${req} heads=${ov.heads[x.repo]} act=${ov.enabled && act} />`)}</div>
        <${Reminders} list=${r.reminders.filter(m => !r.repos.some(x => x.flags.some(f => m.text.includes(f.text))))} />
        ${!r.ready && r.missing.length ? html`<div class="relmiss"><p class="lab">Outstanding checks</p><ul>${r.missing.map((m, i) => html`<li key=${i}>${m}</li>`)}</ul></div>` : null}
        <p class="small muted">${r.why}${r.date_source ? ' · Planned date from ' + r.date_source : ''}</p>
        <${Freshness} computed=${r.computed_at} jira=${r.jira} repos=${r.repos.map(x => [x.repo, x.freshness])} />
      </fieldset>` : null}
    </details>` : null}
  </article>`;
}

function handoff(title, rows) {
  const lines = [title, ''];
  for (const r of rows) {
    lines.push([r.key, r.title, r.status, r.planned_date, r.contributor ? 'My commits only' : r.ready ? 'Ready' : 'Needs review'].filter(Boolean).join(' · '));
    for (const c of r.personal) {
      lines.push('  ' + c.repo + ' · ' + c.sha + ' · ' + c.subject, '    ' +
        ['release', 'uat'].map(k => (c.targets[k] || k) + ' · ' + c.states[k]).join(' / '));
    }
    if (r.contributor) continue;
    lines.push('  UAT · ' + uatLabel(r)[0]);
    for (const x of r.repos) {
      lines.push('  ' + x.repo + ' · ' + (x.branch || 'Unconfirmed branch') + (r.stale ? ' · Stale evidence' : ''));
    }
    for (const i of r.work.items) lines.push('  ' + i.label + ' · ' + i.runs.map(run => run.env + (run.done ? ' done' : ' pending')).join(', '));
    lines.push(...r.missing.map(m => '  • ' + m), '');
  }
  return lines.join('\n');
}

function RunList({ rows, environments }) {
  const [env, setEnv] = useState('');
  const runs = rows.flatMap(r => r.work.items.flatMap(i => i.runs.map(run => ({ r, i, run }))));
  if (!runs.length) return null;
  const visible = runs.filter(x => !env || x.run.env === env);
  const pending = visible.filter(x => !x.run.done).length;
  const jump = key => {
    const detail = document.getElementById('rr-' + key)?.closest('article')?.querySelector('details');
    if (!detail) return;
    detail.open = true;
    detail.querySelector('summary').focus();
    detail.closest('article').scrollIntoView({ block: 'start' });
  };
  return html`<details class="rw-runlist"><summary>Work by environment · ${runs.filter(x => !x.run.done).length} pending</summary>
    <div class="rw-line">
      <select aria-label="Filter checklist by environment" value=${env} onChange=${e => setEnv(e.target.value)}>
        <option value="">All environments</option>
        ${environments.map(e => html`<option value=${e} key=${e}>${e}</option>`)}
      </select>
      <span>${pending} of ${visible.length} pending</span>
    </div>
    ${visible.map(({ r, i, run }) => html`<div class="rw-line rw-job" key=${r.key + i.id + run.env}>
      <button class="btn quiet" onClick=${() => jump(r.key)}>${r.key}</button>
      <span>${run.env}</span><strong>${i.label}</strong>
      <span class=${run.done ? 'rw-good' : 'rw-warn'}>${run.done ? 'Confirmed ' + fmtTs(run.at) :
        (run.at ? 'Recheck' : 'Due') + ' · ' + (i.due || r.planned_date)}</span>
    </div>`)}
  </details>`;
}

function Group({ title, sub, rows, board, aside }) {
  const body = rows.map(r => html`<${TicketRow} key=${r.key} r=${r} board=${board} />`);
  if (aside) return html`<details class="relgroup attn" open=${rows.some(r => r.key === board.ticket) || !!board.search || board.expand}>
    <summary><h2>${title}</h2><span>${rows.length}</span><${Icon} name="down" /></summary>${body}</details>`;
  return html`<section class="relgroup"><div class="sec-head"><div><h2>${title}</h2><div class="sub">${sub}</div></div>
    <${CopyButton} label="Copy checklist" text=${handoff(title, rows)} /></div>
    <${RunList} rows=${rows} environments=${board.ov.environments} />${body}</section>`;
}

function ScopeLine({ sc }) {
  if (!sc) return null;
  if (sc.unconfigured) return html`<span><${Status} kind="info" quiet>Jira scope search not run:</${Status}> ${sc.unconfigured} (<a href="#/profile">Profile</a>)</span>`;
  if (!sc.fetched_at && !sc.error) return html`<span class="muted">Jira scope search: not run yet</span>`;
  const when = sc.fetched_at ? fmtTs(sc.fetched_at) + (since(sc.fetched_at) ? ' (' + since(sc.fetched_at) + ')' : '') : 'never';
  if (sc.error) return html`<span><${Status} kind="warn" quiet>Jira scope search failed:</${Status}> ${String(sc.error).slice(0, 160)}. Showing what was known at ${when}; nothing is treated as gone.</span>`;
  if (!sc.complete) return html`<span><${Status} kind="warn" quiet>Jira scope search partial:</${Status}> ${sc.partial_reason || 'not every page read yet'}; earlier tickets stay listed.</span>`;
  return html`<span class="muted">Jira scope search complete, read ${when}</span>`;
}

function hasCommitGap(r) { return r.gaps > 0; }

function PersonalSummary({ rows }) {
  const commits = rows.flatMap(r => r.personal);
  const assigned = rows.filter(r => r.assigned).length;
  const contributions = rows.filter(r => r.contributor).length;
  const missing = k => commits.filter(c => c.missing.includes(k)).length;
  const unknown = rows.reduce((n, r) => n + r.unverified, 0);
  return html`<div class="rw-line rw-counts">
    <strong>${assigned} assigned to me</strong>
    ${contributions ? html`<span>${contributions} contributed</span>` : null}
    <strong>My commits · ${rows.reduce((n, r) => n + r.commit_count, 0)}</strong>
    ${['release', 'uat'].map(k => html`<span key=${k} class=${missing(k) ? 'rw-bad' : 'muted'}>
      ${missing(k)} missing from ${k === 'uat' ? 'UAT' : 'Release'}</span>`)}
    ${unknown ? html`<span class="rw-warn">${unknown} to verify</span>` : null}
  </div>`;
}

const FILTERS = [
  ['My work', () => true, 'tickets'], ['Commit gaps', hasCommitGap, 'branch'],
  ['UAT pending', r => !r.contributor && !['Not needed', 'Accepted'].includes(uatLabel(r)[0]), 'wait'],
  ['Checklist open', r => !r.contributor && (r.work.done < r.work.total || !r.work.reviewed), 'setup'], ['Ready', r => r.ready, 'ok']
];

function Enable({ reload }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const enable = async () => {
    setBusy(true);
    try {
      await write('PATCH', '/api/settings', { changes: { 'releases.enabled': true } });
      reload({ fresh: true });
      toast('Release tracking enabled', 'ok');
    } catch (e) { setError(e.message); }
    finally { setBusy(false); }
  };
  return html`<section class="rw-enable"><${Icon} name="release" size=${27} /><div>
    <h2>Track your next release</h2>
    <p>Match assigned Jira tickets to release branches, check commits and record each environment’s work.
    Scheduled Jira reads use your existing daily budget.</p>
    <div class="rw-line"><button class="btn primary" disabled=${busy} onClick=${enable}>Enable release tracking</button>
      <a href="#/settings?group=releases">Review settings</a></div>
    ${error ? html`<p role="alert">${error}</p>` : null}</div></section>`;
}

function Active({ rows, board }) {
  const [busy, setBusy] = useState('');
  if (!rows.length) return null;
  const add = async key => {
    setBusy(key);
    try {
      await runAction('planner-add', { key, generation: board.ov.generation });
      toast('Queued for the next Jira check', 'ok');
      board.reload({ fresh: true });
    } catch (e) { toast(e.message, 'bad'); }
    finally { setBusy(''); }
  };
  return html`<details class="relgroup attn" open=${!!board.search}>
    <summary><h2>Assigned without a release record</h2><span>${rows.length}</span><${Icon} name="down" /></summary>
    <p class="small">Add a ticket to the planner to import its details after the next Jira check.</p>
    ${rows.map(r => html`<div class="rw-line rw-job" key=${r.key}>
      <strong>${r.key} · ${r.title}</strong><span>${r.status}</span>
      <button class="btn" disabled=${!!busy || r.add !== 'offer'} onClick=${() => add(r.key)}>
        ${r.add === 'queued' ? 'Queued' : r.add === 'offer' ? 'Add to planner' : 'Awaiting verification'}</button>
    </div>`)}
  </details>`;
}

// Readiness is recorded locally. A past date alone cannot tell us that a release shipped.
function ReleaseOverview({ ov }) {
  const rows = ov.groups.flatMap(group => group.tickets);
  const pending = rows.filter(r => !r.ready);
  const [ready, setReady] = useState(!pending.length);
  const urgent = ov.overdue.length + ov.unresolved.length;
  const message = urgent ? plural(urgent, 'ticket') + ' overdue or without a release date'
    : pending.length ? plural(pending.length, 'ticket') + ' to review before release' : 'Ready for release';
  return html`<section class="rw-overview" aria-label="Release overview">
    <div class="rw-brief"><${Icon} name="release" size=${24} />
      <div><strong>${message}</strong><p>${urgent ? 'Review the release dates before continuing.'
        : pending.length ? nextAction(pending[0]) : 'All scheduled tickets have passed their checks.'}</p></div>
      <button class="h-link" type="button" onClick=${() => setParams({ view: 'review' })}>
        Review evidence <${Icon} name="right" size=${16} /></button></div>
    <div class="h-tabs"><nav aria-label="Release readiness">
      <button type="button" aria-current=${!ready ? 'page' : null} onClick=${() => setReady(false)}>Upcoming　${pending.length}</button>
      <button type="button" aria-current=${ready ? 'page' : null} onClick=${() => setReady(true)}>Ready　${rows.length - pending.length}</button>
    </nav></div>
    ${ov.groups.map(g => {
      const shown = g.tickets.filter(r => !!r.ready === ready);
      return shown.length ? html`<section key=${g.id} class="rw-batch">
        <div class="h-section"><h2>${g.release || 'Release'}</h2>
          <button type="button" class="h-link" onClick=${() => setParams({ view: 'review', release: g.id })}>Review release <${Icon} name="right" size=${16} /></button></div>
        <p>${fmtDay(g.planned_date)} · ${plural(shown.length, 'ticket')}</p>
        ${shown.map(r => html`<a class="rw-item" key=${r.key} href=${'#/releases?month=' + ov.month + '&ticket=' + encodeURIComponent(r.key)}>
          <${Icon} name=${r.ready ? 'ok' : 'branch'} size=${24} />
          <span><strong>${r.title || 'Untitled ticket'}</strong><small>${r.key} · ${r.status || 'No status'}</small></span>
          <${ReadyStatus} ready=${r.ready} started=${r.tracked} /><${Icon} name="right" size=${16} /></a>`)}
      </section>` : null;
    })}
    ${!rows.some(r => !!r.ready === ready) && html`<p>${ready ? 'No tickets have passed all checks yet.' : 'No scheduled tickets need review.'}</p>`}
  </section>`;
}

function Board({ ov, route, reload }) {
  const [filter, setFilter] = useState(0);
  const [search, setSearch] = useState('');
  const [assigned, setAssigned] = useState(false);
  const ticket = route.params.ticket, id = route.params.release, sync = ov.personal_sync;
  useEffect(() => {
    if (ticket) { setFilter(0); setAssigned(false); setSearch(''); }
  }, [ticket]);
  const next = ov.schedule.find(g => g.date >= ov.today);
  const groups = id && ov.groups.some(g => g.id === id) ? ov.groups.filter(g => g.id === id) : ov.groups;
  const rows = groups.flatMap(g => g.tickets);
  const overview = ov.enabled && ov.groups.some(g => g.tickets.length);
  if (overview && !ticket && !id && route.params.view !== 'review') return html`<${ReleaseOverview} ov=${ov} />`;
  const q = search.trim().toLowerCase();
  const match = r => (!assigned || r.assigned) && (!q || [r.key, r.title, r.status, r.release, ...r.work.items.map(i => i.label),
    ...r.personal.flatMap(c => [c.repo, c.sha, c.subject, ...Object.values(c.targets)]),
    ...r.repos.flatMap(x => [x.repo, x.branch])].join(' ').toLowerCase().includes(q));
  const scoped = rows.filter(match), visible = r => match(r) && FILTERS[filter][1](r);
  const board = { ov, reload, ticket, search: q };
  const chosen = groups.find(g => g.planned_date >= ov.today) || groups.at(-1);
  const date = chosen?.planned_date;
  const delta = date && Math.round((Date.parse(date) - Date.parse(ov.today)) / 86400000);
  const countdown = delta === 0 ? 'Today' : delta > 0 ? 'In ' + plural(delta, 'day') : plural(-delta, 'day') + ' ago';
  const select = (month, release) => { setParams({ month, release, ticket: '' }); setFilter(0); setSearch(''); };
  const other = [['Overdue', ov.overdue], ['Release date unresolved', ov.unresolved], ['Other tickets to plan', ov.choices]];
  const firstToPlan = !rows.length && !ticket && other.find(([, list]) => list.some(match))?.[0];
  return html`
    ${!ov.enabled ? html`<${Enable} reload=${reload} />` : null}
    ${overview && html`<button type="button" class="h-link" onClick=${() => setParams({ view: '', ticket: '', release: '' })}>
      <${Icon} name="left" size=${16} /> Back to releases</button>`}
    <section class="rw-summary" aria-label="Release readiness">
      <div class="rw-top">
        <div><p class="rw-eyebrow"><${Icon} name="release" size=${17} />${date ? (delta < 0 ? 'Last scheduled' : 'Upcoming release') : 'Release calendar'}</p>
          <h2>${date ? fmtDay(date) : 'No release scheduled'}</h2>
          <div class="rw-line">${date ? html`<strong>${countdown}</strong> · ${chosen.release}` : monthName(ov.month)}</div>
        </div>
        <div class="rw-switch">
          <select aria-label="Choose a release" value=${id || ''} onChange=${e => {
            const slot = ov.schedule.find(g => g.id === e.target.value);
            select(slot ? slot.date.slice(0, 7) : ov.month, e.target.value);
          }}>
            <option value="">All releases · ${monthName(ov.month)}</option>
            ${ov.schedule.map(g => html`<option key=${g.id} value=${g.id}>${g.date} · ${g.name} · ${g.assigned} assigned · ${g.commits} commits</option>`)}
          </select>
          ${next && (id !== next.id && (next.date.slice(0, 7) !== ov.month || ov.groups.length > 1)) ?
            html`<button class="btn quiet" onClick=${() => select(next.date.slice(0, 7), next.id)}>Next release · ${fmtDay(next.date, true)} <${Icon} name="arrow" /></button>` : null}
        </div>
      </div>
      <${PersonalSummary} rows=${scoped} />
      <div class="rw-metrics" aria-label="Filter scheduled tickets">${FILTERS.map(([label, fn, icon], i) => html`<button type="button" key=${label}
        aria-pressed=${String(i === filter)} onClick=${() => setFilter(filter === i ? 0 : i)}>
        <span><${Icon} name=${icon} size=${17} />${label}</span><strong>${fn === hasCommitGap ? scoped.reduce((n, r) => n + r.gaps, 0) : scoped.filter(fn).length}</strong></button>`)}</div>
    </section>
    <div class="rw-tools">
      <label class="rw-search"><${Icon} name="search" /><input type="search" aria-label="Find a release ticket" placeholder="Ticket, branch, missing commit or script" value=${search}
        onInput=${e => setSearch(e.target.value)} /></label>
      <label><input type="checkbox" checked=${assigned} onChange=${e => setAssigned(e.target.checked)} /> Assigned to me</label>
      <button class="btn quiet" onClick=${() => reload({ fresh: true })}><${Icon} name="reset" />Refresh view</button>
      <a class="btn quiet" href="#/settings?group=releases"><${Icon} name="settings" />Settings</a>
    </div>
    <div class="relscope">
      ${sync.checked ? html`<span class="muted">Personal sync · Git ${fmtTs(sync.checked)} · Jira ${sync.jira_at ? fmtTs(sync.jira_at) : 'pending'}</span>` :
        html`<${ScopeLine} sc=${ov.scope} />${ov.enabled ? ' · Personal commit check pending' : ''}`}
      ${sync.warning ? html` <span class="rw-warn">${sync.warning}</span>` : null}
      ${sync.failures?.length ? html` <span class="rw-warn">Incomplete Git check · ${sync.failures.join(', ')}</span>` : null}
    </div>
    ${scoped.some(r => r.personal.some(c => c.local)) ? html`<p class="small rw-warn">
      Local-only changes may have been replaced. Check their contents before promoting them.</p>` : null}
    ${Object.keys(sync.alerts).length ? html`<div class="rw-line rw-alerts">
      <strong>My missing commits across releases</strong>
      ${Object.entries(sync.alerts).map(([key, n]) => html`<a key=${key} href=${'#/releases?ticket=' + encodeURIComponent(key)}
        onClick=${() => { setAssigned(false); setSearch(''); setFilter(0); }}>${key} · ${n}</a>`)}
    </div>` : null}
    ${groups.map(g => {
      const list = g.tickets.filter(visible).sort((a, b) =>
        Number(hasCommitGap(b)) - Number(hasCommitGap(a)) || Number(b.assigned) - Number(a.assigned));
      return list.length ? html`<${Group} key=${g.id} rows=${list} board=${board} title=${g.release || 'Release'}
        sub=${fmtDay(g.planned_date, true) + ' · ' + list.filter(r => r.assigned).length + ' assigned to me · ' + plural(list.reduce((n, r) => n + r.commit_count, 0), 'commit') + ' by me · ' + list.reduce((n, r) => n + r.gaps, 0) + ' missing'} />` : null;
    })}
    ${!rows.some(visible) && ov.enabled ? html`<div class="rw-blank">
      ${rows.length ? html`<p>No scheduled tickets match these filters.</p>
        <button class="btn" onClick=${() => { setSearch(''); setFilter(0); setAssigned(false); }}>Clear filters</button>` :
        html`<p>${next ? 'Next scheduled release · ' + next.date : 'No dated tickets yet. Review unplanned tickets below or check the release settings.'}</p>
        <a href="#/today">Check active assignments</a>`}
    </div>` : null}
    ${other.map(([label, list]) => {
      const found = list.filter(match);
      return found.length && (ov.enabled || label !== 'Other tickets to plan') ? html`<${Group} key=${label} title=${label} rows=${found}
        board=${ { ...board, showRelease: true, expand: label === firstToPlan } } aside />` : null;
    })}
    <${Active} board=${board} rows=${(ov.unplanned || []).filter(r => [r.key, r.title, r.status].join(' ').toLowerCase().includes(q))} />`;
}

export function ReleasesPage({ route }) {
  const want = MONTH_RE.test(route.params.month || '') ? route.params.month : '';
  const res = useApi('/api/releases' + (want ? '?month=' + want : ''));
  const d = res.data;
  const ym = want || (d && d.month) || thisMonth();
  const now = d && d.today ? d.today.slice(0, 7) : thisMonth();
  const reviewing = route.params.view === 'review' || route.params.ticket || route.params.release;
  const to = m => {
    if (MONTH_RE.test(m || '')) setParams({ month: m, ticket: '', release: '', view: reviewing ? 'review' : '' });
  };
  useEffect(() => { document.title = 'Releases · Chitragupta'; }, []);
  useEffect(() => {
    pageKeys.set({ p: { label: 'Previous month', run: () => to(shiftMonth(ym, -1)) }, n: { label: 'Next month', run: () => to(shiftMonth(ym, 1)) } });
    return () => pageKeys.set({});
  }, [ym]);
  useEffect(() => {
    if (!d || d.month !== ym) return;
    const target = route.params.ticket ? d.locations?.[route.params.ticket] :
      !want && d.schedule.find(g => g.date >= d.today)?.date.slice(0, 7);
    if (target && target !== ym) setParams({ month: target, release: '' });
  }, [d, ym, want, route.params.ticket]);
  const prev = shiftMonth(ym, -1), next = shiftMonth(ym, 1);
  return html`<${Desk} className="releases-desk">
    <${PageHead} scene="releases" title="Releases" sub=${html`<label class="release-month">
      <${Icon} name="day" size=${16} />${monthName(ym)}<${Icon} name="down" size=${16} />
      <input aria-label="Select release month" type="month" value=${ym} onChange=${e => to(e.currentTarget.value)}
        onClick=${e => e.currentTarget.showPicker?.()} /></label>`}>
      ${(reviewing || (d && (!d.enabled || !d.groups.some(g => g.tickets.length)))) && html`<div class="month-actions">
        <button type="button" class="btn quiet" onClick=${() => to(prev)} aria-label=${'Previous month: ' + monthName(prev)}><${Icon} name="left" /><span class="mlabel">${monthName(prev)}</span></button>
        <label class="field"><span class="sr">Show a month</span>
          <input type="month" value=${ym} onChange=${(e) => to(e.currentTarget.value)} /></label>
        <button type="button" class="btn quiet" onClick=${() => to(next)} aria-label=${'Next month: ' + monthName(next)}><span class="mlabel">${monthName(next)}</span><${Icon} name="right" /></button>
        ${ym !== now ? html`<button type="button" class="btn" onClick=${() => to(now)}>This month</button>` : null}
      </div>`}
    </${PageHead}>
    <${Load} res=${res} lines=${8}>${ov => html`<${Board} key=${ov.month} ov=${ov} route=${route} reload=${res.reload} />`}</${Load}>
  </${Desk}>`;
}
