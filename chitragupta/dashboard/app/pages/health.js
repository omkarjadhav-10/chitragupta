// Health: capture, background runs, the daily push, Slack, MCP servers (the cached `claude mcp list` check and what the
// last jobs saw), the scheduled task, safety violations and recent errors. "Copy diagnostics" gives codes, versions and
// times only (readiness.py); the page as text, with its names and paths, is a separate button beside the details.
import { useEffect, useState } from '/vendor/hooks.module.js';
import { html } from '../lib/html.js';
import { fmtTs, fmtDay, ago, plural, runAction, toast } from '../lib/core.js';
import { Reveal, Icon, Status, CopyButton, Empty, Load, PageHead, Scroll } from '../lib/ui.js';
import { Desk, pageKeys } from '../lib/shell.js';
import { McpStatusPanel } from '../lib/mcpstatus.js';
import { SchedulerPanel } from '../lib/scheduler.js';
import { healthIssues } from '../lib/health.js';

function Card({ title, status, big, lines, id }) {
  return html`<section class="card" aria-labelledby=${id}><h2 id=${id}>${title}${status}</h2>${big != null ? html`<div class="big">${big}</div>` : null}
    ${(lines || []).filter(Boolean).map((l, i) => html`<p key=${i}>${l}</p>`)}</section>`;
}

// Your own sources, worded as on the Profile page: whether the last read worked, never just whether an identity is set.
const CONN = { ok: ['ok', 'Last read worked'], partial: ['warn', 'Partly read'], stale: ['warn', 'Not read recently'],
  failing: ['bad', 'Last read failed'], never: ['off', 'Not read yet'], off: ['off', 'Switched off'] };
function PersonalCard({ p }) {
  if (!p || !p.git) return null;
  const rows = [['Commits', p.git], ['Jira', p.jira]].concat((p.hosts || []).map((h) => ['PRs on ' + h.instance, h]));
  const worst = rows.some(([, c]) => c && c.state === 'failing') ? 'failing' : rows.some(([, c]) => c && ['stale', 'partial'].includes(c.state)) ? 'stale' : 'ok';
  return html`<${Card} id="h-personal" title="Your sources" status=${html`<${Status} kind=${CONN[worst][0]}>${worst === 'ok' ? 'Current' : CONN[worst][1]}</${Status}>`}
    lines=${rows.map(([n, c]) => n + ': ' + ((CONN[(c || {}).state] || CONN.never)[1]) + ((c || {}).why ? ' · ' + c.why : ''))} />`;
}

function slackState(sl) {
  const last = (sl.recent || [])[0];
  if (sl.enabled === false) return ['off', 'Off'];
  if (sl.status === 'not_connected' || (!sl.configured && !last)) return ['off', 'Not connected'];
  if (sl.send_warning) return ['bad', 'Failing'];
  if (last && last.status === 'failed') return ['warn', 'Retrying'];
  if (last && (last.status === 'sent' || last.status === 'nudged')) return ['ok', 'Sent'];
  return ['wait', 'Waiting'];
}

// Everything the page shows, with names, paths and error texts: for you, not for a public report.
function pageText(s) {
  const L = [];
  const ds = s.dashboard || {};
  L.push('Chitragupta ' + (ds.version || '?') + ' · dashboard pid ' + (ds.pid || '?') + ' port ' + (ds.port || '?'));
  L.push('Checked ' + s.now + (s.paused ? ' · capture PAUSED' : ''));
  L.push('Hooks: last event ' + (s.hooks.last_event || 'never') + ' (' + ago(s.hooks.minutes_ago) + ')');
  L.push('Tick: last ' + (s.tick.last_tick || 'never') + ', last good ' + (s.tick.last_tick_ok || 'never'));
  L.push('Push: ' + (s.push.remote_set ? 'last ' + (s.push.last_push || 'never') + (s.push.error ? ' ERROR ' + s.push.error : '') : 'no remote'));
  L.push('Slack: enabled=' + s.slack.enabled + ' status=' + (s.slack.status || '-') + (s.slack.send_warning ? ' warning=' + s.slack.send_warning : ''));
  const mc = s.mcp || {};
  (mc.configured || []).forEach((c) => L.push('MCP ' + c.role + ': ' + (c.enabled ? 'on' : 'off') + ' (' + (c.server || '-') + ')'));
  ((mc.live && (mc.live.servers || mc.live.rows)) || []).forEach((x) => L.push('  live ' + (x.name || x.server) + ': ' + x.status));
  const md = s.models || {};
  L.push('Model spend today: $' + (md.usd || 0) + ' of $' + md.cap + ' (' + (md.calls || 0) + ' calls, in ' + (md.in || 0) + ' out ' + (md.out || 0) + ')');
  L.push('MCP today: ' + (mc.calls_today || 0) + ' jobs' + (mc.budget ? ' of ' + mc.budget : '') + ', tokens in ' + (mc.tokens_in_today || 0) + ' out ' + (mc.tokens_out_today || 0));
  ((s.readiness || {}).capabilities || []).forEach((c) => L.push('Setup ' + c.label + ': ' + c.state + ' (' + c.reason + ')'));
  const sf = s.safety || {};
  L.push('Safety: ' + (sf.enforced ? 'enforced' : 'NOT enforced ' + (sf.problems || []).join('; ')) + ', blocked 24h ' + (sf.blocks_24h || 0) + ', 7d ' + (sf.blocks_7d || 0));
  (sf.recent || []).forEach((e) => L.push('  [' + e.layer + '] ' + e.reason + ' :: ' + e.what));
  L.push('Errors all time: ' + (s.errors_total || 0));
  (s.errors || []).forEach((e) => L.push('  [' + e.source + '] ' + e.text));
  return L.join('\n');
}

// Pause or resume capture: the allowlisted capture-pause / capture-resume actions (the same as /cg:pause on|off).
function CaptureToggle({ paused, onDone }) {
  const [busy, setBusy] = useState(false);
  const go = () => {
    setBusy(true);
    runAction(paused ? 'capture-resume' : 'capture-pause').then(
      (r) => { toast(r.paused ? 'Capture paused: new work is not recorded until you resume.' : 'Capture resumed.', 'ok'); onDone(); },
      (e) => toast(e.message, 'bad')).finally(() => setBusy(false));
  };
  return html`<button type="button" class="btn quiet" disabled=${busy} onClick=${go}>${busy ? 'Saving…' : paused ? 'Resume capture' : 'Pause capture'}</button>`;
}

const VIEW = { disk: 'read from the file', memory: 'an up-to-date copy in memory' };
function SearchCard({ st, onDone }) {
  const [busy, setBusy] = useState(false);
  const rebuild = () => {
    setBusy(true);
    runAction('search-rebuild').then((r) => { toast('Search index rebuilt: ' + plural(r.stats.docs, 'entry', 'entries'), 'ok'); onDone(); },
      (e) => toast(e.message, 'bad')).finally(() => setBusy(false));
  };
  const s = st || {};
  return html`<section class="card" aria-labelledby="h-search"><h2 id="h-search">Search index${!st ? html`<${Status} kind="bad">Unavailable</${Status}>`
    : s.built_at ? html`<${Status} kind="ok">${s.engine === 'fts5' ? 'Full-text' : 'Simple scan'}</${Status}>` : html`<${Status} kind="wait">Not built yet</${Status}>`}</h2>
    <div class="big">${s.built_at && s.docs != null ? plural(s.docs, 'entry', 'entries') : '—'}</div>
    ${s.built_at ? html`<p>Built ${fmtTs(s.built_at)}${s.build_ms != null ? ' in ' + s.build_ms + ' ms' : ''} from ${plural(s.sources || 0, 'file')}</p>` : html`<p>The background run builds it after its next pass.</p>`}
    ${s.updated_at ? html`<p>Updated ${fmtTs(s.updated_at)}${s.update_ms != null ? ' in ' + s.update_ms + ' ms' : ''}${s.view ? ' · this page uses ' + (VIEW[s.view] || s.view) : ''}</p>` : null}
    <p><button type="button" class="btn" disabled=${busy} onClick=${rebuild}><${Icon} name="reset" size=${15} />${busy ? 'Rebuilding…' : 'Rebuild index'}</button></p></section>`;
}

export function HealthPage({ status: res }) {
  useEffect(() => { document.title = 'Health · Chitragupta'; pageKeys.set({}); }, []);
  return html`<${Desk} className="health-desk">
    <${Load} res=${res} lines=${10}>${(s) => {
      const hk = s.hooks.minutes_ago, tk = s.tick.minutes_ago, pu = s.push, sl = s.slack, mc = s.mcp || {};
      const last = (sl.recent || [])[0];
      const ss = slackState(sl);
      const live = (mc.live && (mc.live.servers || mc.live.rows)) || [];
      const sf = s.safety || {};
      const blocks = sf.blocks_24h || 0;
      const budgetHit = mc.budget && mc.calls_today >= mc.budget;
      const md = s.models || {};
      const problems = healthIssues(s);
      return html`
      <${PageHead} scene="health" title="Health" sub=${html`<a class="h-link" href="#/settings?group=connections"><${Icon} name="settings" size=${16} />Connection settings<${Icon} name="right" size=${16} /></a>`}>
      </${PageHead}>
      <section class="health-summary" aria-labelledby="health-summary-title">
        <h2 id="health-summary-title">${problems.length ? problems.length === 1 ? 'One issue to review.' : problems.length + ' issues to review.' : 'No current problems reported.'}</h2>
        <p class="muted">${problems.length ? 'Your worklog stays on this machine.' : 'Capture, background runs and enabled integrations are monitored here. Optional integrations may be switched off.'}</p>
        ${s.readiness ? html`<p>${s.readiness.summary} <a href="#/setup">See your next step in Setup</a></p>` : null}
        ${problems.map((p, i) => html`<article class="health-problem" key=${i}><h3>${p.title}</h3><p>${p.detail}</p>
          <p class="health-links">${p.href !== '#/health' ? html`<a href=${p.href}>Review setup</a> · ` : null}<a href="#/settings?group=connections">Repair in Settings<span class="sr">: ${p.title}</span></a></p></article>`)}
      </section>
      <div class="h-section"><h2>Sources</h2><span class="small muted">Checked ${fmtTs(s.now)}</span></div>
      ${[
        ['Local capture', s.paused ? 'Paused' : hk == null ? 'No events' : hk <= 1440 ? 'Recording' : 'Quiet', hk == null ? '' : ago(hk), '#/settings?group=capture'],
        ['Background runs', tk == null ? 'Never ran' : tk <= 15 ? 'Running' : tk <= 60 ? 'Late' : 'Stopped', tk == null ? '' : ago(tk), '#/setup'],
        ['Slack', ss[1], last?.at ? fmtTs(last.at) : '', '#/settings?group=connections'],
        ['Safety checks', blocks ? plural(blocks, 'block') : sf.enforced ? 'Enabled' : 'Check settings', 'Last 24 hours', '#/settings']
      ].map(([label, state, detail, link]) => html`<a class="context-row" key=${label} href=${link}>
        <${Icon} name="health" size=${20} /><span>${label}<small>${detail}</small></span>${state}<${Icon} name="right" size=${16} /></a>`)}
      <div class="h-section"><h2>Diagnostics</h2><a class="h-link" href="#/context-budget">Context budget ›</a></div>
      ${s.readiness ? html`<${CopyButton} text=${s.readiness.export} label="Copy diagnostics" what="the diagnostics: codes, versions and times only" />` : null}
      <${Reveal} className="health-details" label="All components and diagnostics">
      <p class="small"><${CopyButton} text=${pageText(s)} label="Copy this page as text" what="this page, with its names and paths" /> <span class="muted">Contains names, paths and error texts.</span></p>
      <div class="grid" style="margin-bottom:28px">
        <${Card} id="h-cap" title="Capture" status=${s.paused ? html`<${Status} kind="warn">Paused</${Status}>` : hk == null ? html`<${Status} kind="bad">No events</${Status}>` : hk <= 24 * 60 ? html`<${Status} kind="ok">Recording</${Status}>` : html`<${Status} kind="warn">Quiet</${Status}>`}
          big=${hk == null ? '—' : ago(hk)} lines=${[s.hooks.last_event ? 'Last captured event ' + fmtTs(s.hooks.last_event) : 'No hook event captured yet. Start a Claude Code session in a repo.',
            html`<${CaptureToggle} paused=${!!s.paused} onDone=${res.reload} />`]} />
        <${Card} id="h-tick" title="Background runs" status=${tk == null ? html`<${Status} kind="bad">Never ran</${Status}>` : tk <= 15 ? html`<${Status} kind="ok">Running</${Status}>` : tk <= 60 ? html`<${Status} kind="warn">Late</${Status}>` : html`<${Status} kind="bad">Stopped</${Status}>`}
          big=${tk == null ? '—' : ago(tk)} lines=${[s.tick.last_tick ? 'Last run ' + fmtTs(s.tick.last_tick) : '', s.tick.last_tick_ok ? 'Last good run ' + fmtTs(s.tick.last_tick_ok) : '',
            s.processing?.pending ? 'Sessions awaiting an AI summary · ' + s.processing.pending : '',
            s.processing?.retrying ? 'Summaries waiting to retry · ' + s.processing.retrying : '',
            s.processing?.recovered ? 'Events recovered last run · ' + s.processing.recovered : '',
            s.processing?.deferred ? 'Some activity is delayed. If it persists, check free space and run /cg:doctor.' : '',
            s.processing?.skipped ? 'Events that could not be processed, last 7 days · ' + s.processing.skipped : '',
            s.processing?.damaged || s.processing?.unresolved ? 'Some records could not be recovered. Check the day before posting.' : '',
            Object.keys(s.tick.last_hour || {}).length ? 'Last hour: ' + Object.entries(s.tick.last_hour).map(([k, v]) => v + ' ' + k).join(', ') : '',
            tk != null && tk > 60 ? 'Check the background job below, or run /cg:doctor.' : '']} />
        <${Card} id="h-push" title="Daily push" status=${!pu.remote_set ? html`<${Status} kind="off">Off</${Status}>` : pu.error ? html`<${Status} kind="bad">Failing</${Status}>` : pu.minutes_ago == null ? html`<${Status} kind="wait">Not yet</${Status}>` : html`<${Status} kind="ok">Working</${Status}>`}
          big=${pu.minutes_ago == null ? '—' : ago(pu.minutes_ago)} lines=${[!pu.remote_set ? 'No GitHub remote set; everything stays on this machine.' : '', pu.error || '', pu.last_commit ? 'Last commit ' + fmtTs(pu.last_commit) : '']} />
        <${Card} id="h-slack" title="Slack worklog" status=${html`<${Status} kind=${ss[0]}>${ss[1]}</${Status}>`} big=${last ? fmtDay(last.day, true) + ' · ' + (last.status || '—') : '—'}
          lines=${[sl.send_at ? 'Sends at ' + sl.send_at : '', last && last.sent_at ? 'Sent ' + fmtTs(last.sent_at) : '', sl.send_warning || '', last && last.last_error ? last.last_error : '',
            ss[1] === 'Not connected' ? "Slack isn't connected; the worklog is still written to the daily file. Connect it with /cg:setup." : '']} />
        <${SchedulerPanel} card />
        <${PersonalCard} p=${s.personal} />
        <${Card} id="h-model" title="Model spend today" status=${md.over ? html`<${Status} kind="warn">Cap reached</${Status}>` : html`<${Status} kind="ok">Within cap</${Status}>`}
          big=${'$' + (md.usd || 0).toFixed(2) + (md.cap != null ? ' of $' + Number(md.cap).toFixed(2) : '')}
          lines=${[plural(md.calls || 0, 'model call') + ' · ' + (md.in || 0).toLocaleString() + ' tokens in · ' + (md.out || 0).toLocaleString() + ' out',
            Object.keys(md.by_purpose || {}).length ? Object.entries(md.by_purpose).map(([k, v]) => k + ' $' + Number(v.usd || 0).toFixed(2)).join(', ') : '',
            md.over ? 'Supersession and briefs wait until tomorrow; extraction continues.' : '',
            html`<a href="#/context-budget?days=1">View tokens and retrieval savings</a>`,
            Object.keys(md.skipped || {}).length ? 'Skipped today: ' + Object.entries(md.skipped).map(([k, v]) => v + ' ' + k).join(', ') : '']} />
        <${Card} id="h-safe" title="Safety" status=${!sf.enforced ? html`<${Status} kind="bad">Not enforced</${Status}>` : blocks ? html`<${Status} kind="warn">${plural(blocks, 'blocked action')}</${Status}>` : html`<${Status} kind="ok">Enforced</${Status}>`}
          big=${sf.enforced ? 'Read-only' : '—'}
          lines=${[...(sf.problems || []), blocks ? plural(blocks, 'action') + ' blocked in the last 24 h (' + Object.entries(sf.by_layer_24h || {}).map(([k, v]) => k + ' ' + v).join(', ') + '); latest: ' + ((sf.recent || []).slice(-1)[0] || {}).reason : 'Nothing blocked in the last 24 h (' + (sf.blocks_7d || 0) + ' in 7 days).',
            sf.skipped_7d ? plural(sf.skipped_7d, "other plugin's tool call") + ' skipped during /cg: commands in 7 days (not counted as blocks).' : '',
            sf.database_read_only === false ? "The database MCP's read-only login isn't confirmed (mcp.database.read_only_login)." : '', sf.log ? 'Log: ' + sf.log : '']} />
        <${SearchCard} st=${s.search} onDone=${res.reload} />
      </div>

      ${(s.pr_sources || []).length ? html`<section class="sec" aria-labelledby="h-prs"><div class="sec-head"><h2 id="h-prs">Pull-request data</h2>
        <p class="sub">Where each watched repo's PRs come from</p></div>
        <${Scroll} label="PR sources"><table><caption class="sr">PR source per repo</caption>
          <thead><tr><th scope="col">Repo</th><th scope="col">Source</th><th scope="col">Last refresh</th><th scope="col">Problem</th></tr></thead>
          <tbody>${s.pr_sources.map((r) => html`<tr key=${r.repo}><td class="mono small">${r.repo}</td><td>${r.label}${r.pref && r.pref !== 'auto' ? html` <span class="muted small">(set to ${r.pref})</span>` : null}</td>
            <td class="nowrap">${r.refreshed_at ? fmtTs(r.refreshed_at) : '—'}</td><td class="small">${r.error ? String(r.error).replace(/^\S+ /, '') : '—'}</td></tr>`)}</tbody></table></${Scroll}></section>` : null}
      <section class="sec" aria-labelledby="h-mcp"><div class="sec-head"><h2 id="h-mcp">MCP servers</h2>
        <p class="sub">Live status and what the last background job saw</p></div>
        <${McpStatusPanel} mc=${mc} onChecked=${res.reload} headingLevel=${3} />
        <div class="grid" style="margin-top:12px">
        <section class="card" aria-labelledby="mc-use"><h2 id="mc-use">Today's use${budgetHit ? html`<${Status} kind="warn">Budget reached</${Status}>` : html`<${Status} kind="ok">Within budget</${Status}>`}</h2>
          <div class="big">${mc.calls_today || 0}${mc.budget ? ' of ' + mc.budget : ''} jobs</div>
          <p>${(mc.tokens_in_today || 0).toLocaleString()} tokens in · ${(mc.tokens_out_today || 0).toLocaleString()} out${mc.cost_today ? ' · about $' + mc.cost_today : ''}</p>
          ${typeof mc.last_skip_reason === 'string' && mc.last_skip_reason.trim() ? html`<p>Last skip: ${mc.last_skip_reason}</p>` : null}</section>
        ${Object.keys(mc.job_errors || {}).length ? html`<section class="card" aria-labelledby="mc-jerr"><h2 id="mc-jerr">Job problems<${Status} kind="warn">${Object.keys(mc.job_errors).length}</${Status}></h2>
          <p class="sub">The last background job of each kind that failed; it clears when that job next succeeds</p>
          <ul class="small">${Object.entries(mc.job_errors).sort().map(([job, e]) => html`<li key=${job}><span class="mono">${job}</span>${e && e.at ? ' · ' + fmtTs(e.at) : ''}: ${(e && e.error) || 'failed'}</li>`)}</ul></section>` : null}</div>
        ${live.length ? html`<details class="more"><summary>All servers Claude Code knows (${live.length})</summary><${Scroll} label="All MCP servers"><table><caption class="sr">MCP servers</caption>
          <thead><tr><th scope="col">Server</th><th scope="col">Status</th></tr></thead><tbody>${live.map((x) => html`<tr key=${x.name || x.server}><td class="mono">${x.name || x.server}</td>
          <td><${Status} kind=${x.status === 'connected' ? 'ok' : 'bad'}>${x.status}</${Status}></td></tr>`)}</tbody></table></${Scroll}></details>` : null}
      </section>

      ${(s.warnings || []).length ? html`<section class="sec" aria-labelledby="h-warn"><div class="sec-head"><h2 id="h-warn">Warnings</h2></div>
        <ul class="findings">${s.warnings.map((w, i) => html`<li key=${i}><${Status} kind="warn" quiet>${w}</${Status}></li>`)}</ul></section>` : null}
      <section class="sec" aria-labelledby="h-err"><div class="sec-head"><h2 id="h-err">Recent errors</h2><p class="sub">${plural(s.errors_total || 0, 'error')} all time</p></div>
        ${(s.errors || []).length ? html`<ul class="findings">${s.errors.slice().reverse().map((e, i) => html`<li key=${i}><span class="chip">${e.source}</span> <span class="mono small" style="overflow-wrap:anywhere">${e.text}</span></li>`)}</ul>`
          : html`<${Empty} title="No recent errors" icon="ok" />`}</section>
      <p class="muted small">Dashboard ${(s.dashboard || {}).version || ''} · port ${(s.dashboard || {}).port || ''} · started ${fmtTs((s.dashboard || {}).started_at)} · data home <span class="mono">${s.home}</span></p></${Reveal}>`;
    }}</${Load}></${Desk}>`;
}
