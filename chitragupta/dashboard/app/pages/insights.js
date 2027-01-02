import { useEffect, useState } from '/vendor/hooks.module.js';
import { html } from '../lib/html.js';
import { fmtDay, href, setParams, useApi } from '../lib/core.js';
import { Empty, Icon, Load, PageHead } from '../lib/ui.js';
import { Desk, pageKeys } from '../lib/shell.js';

const periods = ['7', '30', '90', 'all'];
const when = day => fmtDay(day, true) + ' ' + day.slice(0, 4);
const sources = {
  error: 'Error', root_cause: 'Root cause', bug: 'Bug report', finding: 'Finding',
  question: 'Question', repro_test: 'Reproduction', query: 'Query', file: 'Changed file', folder: 'Changed folder',
};

function ticketLink({ key, source, id }) {
  if (source === 'query') return href('tickets', key, { tab: 'evidence', open: 'queries', item: id && 'q-' + id });
  if (source === 'file' || source === 'folder') return href('tickets', key, { open: 'notes', item: 'code-files' });
  return href('tickets', key, source === 'bug' ? {} : { item: id ? 'i-' + id : 'all-findings' });
}

function Pattern({ row, scale, module, years, featured }) {
  const date = day => years ? when(day) : fmtDay(day, true);
  const recent = row.count > row.evidence.length;
  return html`<li><details class="ins-pattern" open=${featured}>
    <summary>
      <span class=${module ? 'ins-name mono' : 'ins-name'}>${row.label}</span>
      <span class="ins-meter" aria-hidden="true"><span style=${{ width: 100 * row.count / scale + '%' }}></span></span>
      <strong>${row.count.toLocaleString()} tickets</strong>
      <span class="ins-last">Last seen <time datetime=${row.last}>${date(row.last)}</time></span>
      <${Icon} name="down" size=${17} />
    </summary>
    <div class="ins-proof">
      <p>${recent ? 'Latest ' + row.evidence.length + ' of ' + row.count.toLocaleString() + ' tickets' : 'Matching tickets'}
        ${row.first !== row.last ? ' · ' + date(row.first) + ' – ' + date(row.last) : ''}</p>
      <ul>${row.evidence.map(e => html`<li key=${e.key}>
        <a href=${ticketLink(e)}>${e.key}<${Icon} name="arrow" size=${14} /></a>
        <time datetime=${e.day}>${date(e.day)}</time>
        <span>${sources[e.source]}${e.label !== row.label ? ' · ' + e.label : ''}</span>
      </li>`)}</ul>
    </div>
  </details></li>`;
}

function Section({ id, title, icon, summary, data, scale, years, children }) {
  const [expanded, setExpanded] = useState(false);
  const rows = expanded ? data.rows : data.rows.slice(0, 3);
  return html`<section aria-labelledby=${'ins-' + id} class=${'ins-block ins-' + id}>
    <div class="ins-heading">
      <div><h2 id=${'ins-' + id}><${Icon} name=${icon} size=${21} />${title}</h2><p>${summary}</p></div>
      ${children}
    </div>
    ${rows.length ? html`<ol>${rows.map((r, i) => html`<${Pattern} key=${i + '-' + r.label}
      row=${r} scale=${scale} years=${years} featured=${id === 'bugs' && i === 0} module=${id === 'modules'} />`)}</ol>` : html`<p class="ins-empty">No matches across two or more tickets.</p>`}
    ${data.rows.length > 3 ? html`<button class="btn quiet ins-show" type="button" aria-expanded=${String(expanded)}
      onClick=${() => setExpanded(!expanded)}>${expanded ? 'Show fewer' : data.more ? 'Show top ' + data.rows.length
        : 'Show all ' + data.rows.length}<${Icon} name=${expanded ? 'up' : 'down'} size=${15} /></button>` : null}
  </section>`;
}

function Insights({ data, grouping }) {
  const [current, select] = useState(data.bugs.rows.length ? 'bugs'
    : data.files.rows.length || data.folders.rows.length ? 'modules' : 'investigations');
  const fallback = !data.files.rows.length && data.folders.rows.length ? 'folders' : 'files';
  const by = ['files', 'folders'].includes(grouping) ? grouping : fallback;
  const years = !data.from || data.from.slice(0, 4) !== data.to.slice(0, 4);
  const warning = data.partial ? html`<p role="status" class="ins-warning">Some tickets could not be read. Counts may be incomplete.</p>` : null;
  if (![data.bugs, data.files, data.folders, data.investigations].some(section => section.rows.length)) {
    return html`<div>${warning}
      <${Empty} title="No repeated patterns in this period" icon="insights">
        A pattern appears once two of your tickets share a bug, a changed path or an investigation.
      </${Empty}>
      ${data.from ? html`<button type="button" class="btn" onClick=${() => setParams({ days: 'all' })}>Check all time</button>`
        : html`<a href="#/tickets">Browse your tickets</a>`}
    </div>`;
  }
  const scale = Math.max(...[data.bugs, data[by], data.investigations].map(section => section.rows[0]?.count || 1));
  return html`<div>
    ${warning}
    <div class="h-tabs"><nav aria-label="Insights">
      ${[['bugs', 'Recurring bugs'], ['modules', 'Changed modules'], ['investigations', 'Investigations']].map(([id, title]) =>
        html`<button type="button" key=${id} aria-current=${current === id ? 'page' : null} onClick=${() => select(id)}>${title}</button>`)}
    </nav></div>
    ${current === 'bugs' && html`<${Section} id="bugs" title="Recurring bugs" icon="history" data=${data.bugs} scale=${scale} years=${years}
      summary="Similar error messages, root causes and bug reports. Check the tickets to confirm a shared cause." />`}
    ${current === 'modules' && html`<${Section} id="modules" title="Frequently modified modules" icon="branch" data=${data[by]} scale=${scale} years=${years}
      summary="Files marked as changed, grouped by repository. Dates show when each path was last recorded.">
      <div class="seg" role="group" aria-label="Group changes by">
        ${['files', 'folders'].map(id => html`<button type="button" key=${id} aria-pressed=${String(by === id)}
          onClick=${() => setParams({ by: id })}>${id === 'files' ? 'Files' : 'Folders'}</button>`)}
      </div>
    </${Section}>`}
    ${current === 'investigations' && html`<${Section} id="investigations" title="Repeated investigations" icon="search" data=${data.investigations} scale=${scale} years=${years}
      summary="Matching questions, findings, reproduction steps or queries with the same structure." />`}
    <a class="h-link" href="#/context-budget">Review token usage<${Icon} name="arrow" size=${16} /></a>
  </div>`;
}

export function InsightsPage({ route }) {
  useEffect(() => { document.title = 'Engineering insights · Chitragupta'; pageKeys.set({}); }, []);
  const days = periods.includes(route.params.days) ? route.params.days : '30';
  const res = useApi('/api/insights?days=' + days);
  const data = res.data?.days === days && !res.error && !res.loading ? res.data : null;
  const range = data && (data.from ? when(data.from) + ' – ' + when(data.to) : 'All history');
  return html`<${Desk} className="ins-desk">
    <${PageHead} scene="insights" title="Engineering insights" sub=${html`<label class="ins-period" title=${range}>
      <${Icon} name="day" size=${16} />
      <select aria-label="Date range" value=${days} onChange=${e => setParams({ days: e.currentTarget.value })}>
        ${periods.map(n => html`<option key=${n} value=${n}>${n === 'all' ? 'All time' : 'Last ' + n + ' days'}</option>`)}
      </select></label>`} />
    <${Load} res=${{ ...res, data }} lines=${6}>${d => html`<${Insights} key=${days} data=${d} grouping=${route.params.by} />`}</${Load}>
  </${Desk}>`;
}
