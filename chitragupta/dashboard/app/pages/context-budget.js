import { useEffect } from '/vendor/hooks.module.js';
import { html } from '../lib/html.js';
import { useApi, setParams, fmtDay, fmtTs } from '../lib/core.js';
import { Load, PageHead, Reveal, Scene, Icon } from '../lib/ui.js';
import { Desk, pageKeys } from '../lib/shell.js';

const labels = {
  extract: 'Session extraction', extract_delta: 'Incremental extraction', consolidate: 'Daily summary',
  brief: 'Ticket brief', curate: 'Request curation', supersede: 'Finding review', worklog_condense: 'Worklog summary',
  dbflow: 'Database flow', dbflow_explain: 'Flow explanation', mcp: 'Background MCP jobs',
  companion_plan: 'Companion plan', companion_improve: 'Plan improvement', companion_continuation: 'Plan continuation',
  companion_verification: 'Plan verification', other: 'Other model calls',
  'jira-card': 'Jira ticket', 'jira-completions': 'Jira completions', 'jira-active': 'Active tickets',
  'jira-worklog-tickets': 'Jira worklog tickets', 'jira-user': 'Jira profile', 'jira-versions': 'Jira versions',
  'jira-release-scope': 'Jira release scope', 'jira-evening': 'Jira evening check',
  'jira-worklog-check': 'Jira worklog check', 'jira-worklog-post': 'Jira worklog post',
  'database-schema': 'Database schema', 'database-trace': 'Database trace', 'database-linkmap': 'Database links',
  'database-discovery': 'Database discovery', 'db-trace': 'Row trace', 'git-host-prs': 'Pull requests',
  session_start: 'Session start', ticket_recall: 'Ticket recall', debug: 'Similar bugs', knowledge: 'Knowledge search',
};
const label = op => labels[op] || (op.startsWith('cli_') ? '/cg:' + op.slice(4) : op);
const num = n => n == null ? '—' : n.toLocaleString();
const avg = row => row.calls ? num(Math.round(row.tokens / row.calls)) : '—';
const range = d => d.days === 1 ? fmtDay(d.to) : fmtDay(d.from, true) + ' – ' + fmtDay(d.to, true);
const saving = n => n < 0 ? num(-n) + ' extra' : num(n);

// Both numbers also appear as text. Never show a negative improvement as savings.
function Bar({ first, second, max, kind }) {
  return html`<span class=${'cb-bar ' + kind} aria-hidden="true">
    <span style=${{ width: (max ? 100 * first / max : 0) + '%' }}></span>
    <span style=${{ width: (max ? 100 * second / max : 0) + '%' }}></span>
  </span>`;
}

function Overview({ models: m, retrieval: r }) {
  const more = r.saved < 0;
  const amount = r.saved == null ? '—' : (more ? '+' : r.saved ? '−' : '') + num(Math.abs(r.saved));
  return html`<div class="cb-overview landscape" aria-live="polite">
    <${Scene} name="budget" />
    <div><strong class="cb-amount">${num(m.tokens)}</strong>Tokens used across ${num(m.calls)} ${m.calls === 1 ? 'call' : 'calls'}</div>
    <div><strong class="cb-amount">${amount}${more && r.full ? ' · ' + Number((-100 * r.saved / r.full).toFixed(1)) + '% more' : ''}</strong>${r.saved == null ? 'No full-file comparison' : more ? 'Estimated extra tokens retrieved' : 'Estimated tokens saved by retrieval'}</div>
  </div>`;
}

function Operations({ data }) {
  const maximum = Math.max(1, ...data.operations.map(row => row.tokens));
  return html`<section class="operations">
    <div class="h-section"><h2>Usage by operation</h2><span class="muted small">Tokens</span></div>
    ${data.operations.map(row => html`<details key=${row.operation}>
      <summary><strong>${label(row.operation)}</strong>
        <span>${num(row.calls)} ${row.calls === 1 ? 'call' : 'calls'}</span>
        <span class="h-track"><i style=${{width: row.tokens * 100 / maximum + '%'}}></i></span>
        <span>${num(row.tokens)}</span><${Icon} name="right" size=${16} /></summary>
      <p>${num(row.input)} input · ${num(row.output)} output · ${avg(row)} per call</p>
    </details>`)}
    <div class="h-note"><${Icon} name="info" size=${24} /><span><strong>How savings are estimated</strong>
      <small>Returned text is compared with reading the full files. Estimates are separate from reported usage.</small></span>
      <a class="h-link" href="#/settings">View settings ›</a></div>
  </section>`;
}

function Breakdown({ data, retrieval = false }) {
  const columns = retrieval ? ['Calls', 'Avg / call', 'Returned', 'Compared', 'Full → reply', 'Saved']
    : ['Calls', 'Input', 'Output', 'Avg / call', 'Total tokens'];
  const max = data.operations[0]?.tokens;
  const title = retrieval ? 'Context retrieval' : 'Model operations';
  return html`<section class="cb-section" aria-label=${title}>
    <div class="cb-heading"><h2>${title}</h2>
      <span>${retrieval ? 'Estimated' : 'Reported'}</span>
    </div>
    ${retrieval ? html`<p>${num(data.tokens)} tokens returned. ${num(data.compared)} of ${num(data.calls)} calls had a full file for comparison.</p>`
      : html`<p>Internal calls recorded by Chitragupta. Input includes cache reads and writes.</p>`}
    ${!data.calls && !data.tokens ? html`<div class="cb-empty">${retrieval
      ? 'No retrievals recorded. Start a captured session or look up a ticket in Claude Code.'
      : 'No model usage recorded for these dates.'}</div>` : html`
    <table class="cb-table" aria-label=${title}>
      <thead><tr><th scope="col">Operation</th>${columns.map(c => html`<th scope="col" key=${c}>${c}</th>`)}</tr></thead>
      <tbody>${data.operations.map(row => {
        const values = retrieval ? [num(row.calls), avg(row), num(row.tokens), num(row.compared) + ' / ' + num(row.calls),
          row.compared ? num(row.full) + ' → ' + num(row.matched) : '—', saving(row.saved)]
          : [num(row.calls), num(row.input), num(row.output), avg(row), num(row.tokens)];
        return html`<tr key=${row.operation}>
          <th scope="row">${label(row.operation)}
            <${Bar} first=${retrieval ? row.tokens : row.input} second=${retrieval ? 0 : row.output} max=${max}
              kind=${retrieval ? 'cb-recall' : 'cb-model'} />
          </th>
          ${values.map((v, i) => html`<td key=${i} data-label=${columns[i]}
            class=${retrieval && i === values.length - 1 && row.saved != null ? row.saved < 0 ? 'cb-extra' : 'cb-net' : ''}>${v}</td>`)}
        </tr>`;
      })}</tbody>
    </table>`}
  </section>`;
}

function Recent({ rows }) {
  return html`<${Reveal} label="Recent operations" hint=${'Latest ' + rows.length}>
    <p class="muted small">Individual calls can appear here before the background run saves the model totals.</p>
    <ol class="cb-recent">${rows.map((row, i) => html`<li key=${i}>
      <time datetime=${row.at}>${fmtTs(row.at)}</time>
      <b>${label(row.operation)}</b>
      <span>${row.input != null ? num(row.input) + ' in · ' + num(row.output) + ' out'
        : row.full == null ? 'No comparison' : num(row.full) + ' in full · ' + (row.saved < 0 ? saving(row.saved) : num(row.saved) + ' saved')}</span>
      <strong>${row.input == null ? '≈ ' : ''}${num(row.tokens)} tokens</strong>
    </li>`)}</ol>
  </${Reveal}>`;
}

export function ContextBudgetPage({ route }) {
  useEffect(() => { document.title = 'Context budget · Chitragupta'; pageKeys.set({}); }, []);
  const days = ['1', '7', '30'].includes(route.params.days) ? route.params.days : '7';
  const res = useApi('/api/context-budget?days=' + days);
  return html`<${Desk} className="cb-desk">
    <${PageHead} title="Context budget">
      <div class="seg" role="group" aria-label="Date range">
        ${['1', '7', '30'].map(n => html`<button type="button" key=${n} aria-pressed=${days === n ? 'true' : 'false'}
          onClick=${() => setParams({ days: n })}>${n === '1' ? 'Today' : n + ' days'}</button>`)}
      </div>
    </${PageHead}>
    <${Load} res=${res} lines=${5}>${d => html`<div>
      ${d.partial ? html`<p class="cb-extra" role="status">Some local measurements could not be read. Totals may be incomplete.</p>` : null}
      <${Overview} ...${d} />
      ${d.models.operations.length ? html`<${Operations} data=${d.models} />` : null}
      <p class="muted small">${range(d)} · Input ${num(d.models.input)} · Output ${num(d.models.output)} · Full files ${num(d.retrieval.full)}</p>
      <${Breakdown} data=${d.models} />
      <${Breakdown} data=${d.retrieval} retrieval />
      ${d.recent.length ? html`<${Recent} rows=${d.recent} />` : null}
      <${Reveal} label="How savings are estimated">
        <p>Each text reply and file is estimated at one token per ${d.bytes_per_token} UTF-8 bytes, rounded up. Actual token counts vary by model and language.</p>
        <p>We compare ticket summaries and similar bugs with the full ticket notes, daily summaries with daily notes, and search results with linked ticket files. Repeated links count once per reply. We subtract returned tokens from the full-file estimate, so longer replies reduce net savings. A dash means no comparison was available.</p>
        <p>These figures describe context returned by Chitragupta. They exclude the rest of your conversation. Savings are an estimate of avoided reading and do not change your model ledger or bill.</p>
      </${Reveal}>
    </div>`}</${Load}>
  </${Desk}>`;
}
