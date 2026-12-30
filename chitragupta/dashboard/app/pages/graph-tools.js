// Dashboard projections share one paged reader. A new query remounts its own page state.
import { useEffect, useRef, useState } from '/vendor/hooks.module.js';
import { api, useApi, href, fmtTs, copyText, setParams } from '../lib/core.js';
import { html } from '../lib/html.js';

function clearDenied(path, error) {
  if (error?.status !== 403 || !path) return;
  const ticket = new URL(path, location.href).searchParams.get('ticket') || '';
  window.dispatchEvent(new CustomEvent('graph-denied', { detail: ticket }));
}

export function useGraphApi(path) {
  const res = useApi(path);
  useEffect(() => { if (res.path === path) clearDenied(path, res.error); }, [path, res.path, res.error]);
  return res.path === path && res.error ? { ...res, data: null } : res;
}

export async function graphRead(path) {
  try { return await api(path); }
  catch (error) { clearDenied(path, error); throw error; }
}

export function graphPath(view, ticket, options = {}) {
  const params = new URLSearchParams({ view });
  if (ticket) params.set('ticket', ticket);
  for (const [key, value] of Object.entries(options)) if (value !== '' && value != null) params.set(key, value);
  return '/api/graph?' + params;
}

export function Projection({ path, children, publication }) {
  const res = useGraphApi(path);
  if (res.path !== path || res.loading) return html`<p role="status" class="small muted">Reading evidence…</p>`;
  if (res.error) return html`<p role="alert">${res.error.message} <button class="btn quiet" onClick=${() => res.reload()}>Retry</button></p>`;
  const first = res.data;
  if (publication && (publication.snapshot !== first.graph?.snapshot || publication.content !== first.graph?.content))
    return html`<p role="alert">Evidence changed. <button class="btn" onClick=${() => location.reload()}>Reload ticket</button></p>`;
  if (!first.items) return html`<p class="muted">This view is unavailable for the current snapshot.</p>`;
  return html`<${Pages} key=${path + first.snapshot_id} path=${path} first=${first} render=${children} />`;
}

function Pages({ path, first, render }) {
  const [state, set] = useState(first);
  const load = async () => {
    set({ ...state, busy: true });
    try {
      const next = await graphRead(path + '&cursor=' + encodeURIComponent(state.next_cursor));
      if (!next.items || next.offset !== state.items.length || next.profile_generation !== first.profile_generation)
        throw new Error('Snapshot changed. Reload the page.');
      set({ ...first, items: state.items.concat(next.items), next_cursor: next.next_cursor });
    } catch (error) { set({ ...state, error }); }
  };
  if (state.error) return html`<p role="alert">${state.error.message} <button class="btn quiet" onClick=${() => location.reload()}>Reload</button></p>`;
  return html`${render(state)}
    ${state.next_cursor ? html`<button class="btn quiet" disabled=${state.busy} onClick=${load}>
      Load more · ${state.items.length} of ${state.total}</button>` : null}`;
}

export function Gaps({ ticket, requirement, publication }) {
  return html`<${Projection} path=${graphPath('gaps', ticket, { requirement })} publication=${publication}>${d =>
    html`<div class="egx-issues" role="status">
      <strong>${d.total ? 'What needs attention' : 'No outstanding requirement checks in this snapshot'}</strong>
      ${d.items.map(i => html`<div>${i.reason}
        ${i.workflow ? html`<a href=${href('tickets', ticket, { tab: 'plan', w: i.workflow, view: i.dimension === 'verification' ? 'verify' : 'plan' })}>Open task</a>` : null}</div>`)}
    </div>`}</${Projection}>`;
}

export function Citations({ ticket, requirement, publication }) {
  const [open, set] = useState(false);
  return html`<details class="egx-scopes egx-citations" onToggle=${e => set(e.currentTarget.open)}>
    <summary>Why these results?</summary>
    ${open ? html`<${Projection} path=${graphPath('explain', ticket, { requirement })} publication=${publication}>
      ${d => html`<p class="small">Only applicable ledger results verify the current wording. A file or PR alone cannot verify it.</p>
        ${d.items.length ? d.items.map(({ workflow, node, edge, at }) => {
          const scope = d.row.statuses.scopes.find(s => s.workflow === workflow);
          const head = node.attrs?.head;
          return html`<div class="egx-cite">
            <strong>${node.label}</strong>
            <div>${[node.attrs?.status, edge.basis, edge.applicability || edge.lifecycle, head && head.slice(0, 9), at].filter(Boolean).join(' · ')}</div>
            ${edge.reason ? html`<div>${edge.reason}</div>` : null}
            ${scope ? html`<a href=${href('tickets', ticket, { tab:'plan', w:workflow, view:'verify', section:'ledger' })}>${scope.repository} · Verification ledger</a>` : null}
          </div>`;
        }) : html`<p>No direct citations for this wording. Check the task baseline in Plan &amp; verify.</p>`}`}
    </${Projection}>` : null}
  </details>`;
}

export function Paths({ ticket, requirement, publication, filters, labels }) {
  const [node, expand] = useState('');
  const path = graphPath('subgraph', ticket, { requirement, history: filters.hist ? 1 : '', basis: filters.basis, node });
  return html`<section class="egx-network" aria-label="Recorded relationships">
    ${node ? html`<button class="btn quiet" onClick=${() => expand('')}>Back to full trace</button>` : null}
    <${Projection} path=${path} publication=${publication}>${d =>
      html`<${Diagram} key=${path} data=${d} labels=${labels} expand=${expand} gaps=${filters.gaps} ticket=${ticket} />`}
    </${Projection}>
  </section>`;
}

const columns = { requirement_revision: 0, plan_step: 1, test_case: 1, code_change: 2, commit: 3,
  test_run: 5, observation: 5, pull_request: 4, release_evidence: 5 };

function Diagram({ data, labels, expand, gaps, ticket }) {
  const [selected, pick] = useState('');
  const [list, setList] = useState(() => matchMedia('(max-width: 760px)').matches);
  const [zoom, scale] = useState(1);
  const pane = useRef(null);
  const links = data.items.filter(i => !gaps || i.review);
  const nodes = new Map([[data.root.id, data.root]]);
  for (const i of links) { nodes.set(i.source.id, i.source); nodes.set(i.target.id, i.target); }
  const groups = [...new Set(Array.from(nodes.values(), n => columns[n.type]))].sort((a,b) => a-b);
  const places = new Map(), counts = [];
  for (const n of nodes.values()) {
    const col = groups.indexOf(columns[n.type]), row = counts[col] || 0;
    counts[col] = row + 1;
    places.set(n.id, { x: 18 + col * 210, y: 48 + row * 108 });
  }
  const tallest = Math.max(...counts);
  for (const n of nodes.values()) {
    const col = groups.indexOf(columns[n.type]);
    places.get(n.id).y += Math.min(150, (tallest - counts[col]) * 54);
  }
  const width = groups.length * 210 + 6, height = tallest * 108 + 44;
  const active = nodes.get(selected);
  const adjacent = links.filter(i => [i.edge.src, i.edge.dst].includes(selected));
  const marked = new Set([selected]);
  for (const dir of ['src', 'dst']) {
    const visited = new Set([selected]);
    for (const id of visited) for (const { edge } of links) if (edge[dir] === id) {
      const other = edge[dir === 'src' ? 'dst' : 'src'];
      visited.add(other); marked.add(other);
    }
  }
  const edgeName = item => labels[item.edge.type] || item.edge.type;
  const nodeName = n => n.repository ? n.label + ' · ' + n.repository : n.label;
  const edgeRow = item => html`<li class="egx-line" key=${item.edge.id}>
    <button class="btn quiet" onClick=${() => pick(item.source.id)}>${nodeName(item.source)}</button>
    <span>${edgeName(item)} · ${item.edge.basis} →</span>
    <button class="btn quiet" onClick=${() => pick(item.target.id)}>${nodeName(item.target)}</button>
    ${item.edge.reason || item.edge.applicability ? html`<small>${item.edge.reason || item.edge.applicability}</small>` : null}</li>`;
  if (!links.length && !data.next_cursor) return html`<p class="egx-issues">${gaps ? 'No matching recorded links need review.' :
    'No recorded relationships in this view. Check other ticket evidence or review the mapping in Plan & verify.'}</p>`;
  return html`<div onKeyDown=${e => { if (e.key === 'Escape') pick(''); }}>
    <div class="egx-map-tools">
      <strong>${links.length} of ${data.total} links</strong>
      <button class="btn quiet" onClick=${() => setList(!list)}>${list ? 'Diagram' : 'Link list'}</button>
      ${!list ? html`<button class="btn quiet" aria-label="Zoom out" onClick=${() => scale(Math.max(.5,zoom-.15))}>−</button>
        <button class="btn quiet" onClick=${() => scale(Math.max(.5,Math.min(1,pane.current.clientWidth / width, 456 / height)))}>Fit</button>
        <button class="btn quiet" aria-label="Zoom in" onClick=${() => scale(Math.min(2,zoom+.15))}>+</button>
        <button class="btn quiet" onClick=${() => { scale(1); pick(''); pane.current.scrollTo(0,0); }}>Reset</button>` : null}
    </div>
    ${list ? html`<ul class="egx-lines">${links.map(edgeRow)}</ul>` : html`
      <div class="egx-canvas" ref=${pane} role="region" aria-label="Evidence paths" tabindex="0">
        <div style=${{ width: width*zoom, height: height*zoom, overflow:'hidden' }}>
          <div class="egx-plane" style=${{ width, height, transform:'scale(' + zoom + ')' }}>
            <svg aria-hidden="true" width=${width} height=${height}>
              <defs><marker id="egx-tip" markerWidth="6" markerHeight="6" refX="5" refY="3" orient="auto">
                <path d="M0 0 L6 3 L0 6 Z" fill="var(--accent-ink)" /></marker></defs>
              ${links.map(({ edge }, index) => {
                const a = places.get(edge.src), b = places.get(edge.dst);
                const right = a.x < b.x, same = a.x === b.x;
                const x = a.x + (right || same ? 168 : 0), y = a.y + 38;
                const u = b.x + (right ? 0 : 168), v = b.y + 38;
                const bend = same ? x+40 : (x+u)/2, shift = (index%3-1)*8;
                const lane = 12 + index % 4 * 8, exit = x + (right ? 18 : -18), entry = u + (right ? -18 : 18);
                const path = Math.abs(x-u)>210 && !same
                  ? 'M'+x+' '+(y-12)+' H'+exit+' V'+lane+' H'+entry+' V'+(v-12)+' H'+u
                  : 'M'+x+' '+y+' C'+bend+' '+(y+shift)+' '+bend+' '+(v+shift)+' '+u+' '+v;
                return html`<path marker-end="url(#egx-tip)" key=${edge.id} class=${'egx-wire ' + edge.basis}
                  opacity=${active && !(marked.has(edge.src) && marked.has(edge.dst)) ? .12 : 1}
                  d=${path} />`;
              })}
            </svg>
            ${Array.from(nodes.values(), n => {
              const p = places.get(n.id);
              return html`<button key=${n.id} class="egx-point" aria-pressed=${String(selected === n.id)}
                style=${{ left:p.x, top:p.y, opacity:active && !marked.has(n.id) ? .52 : 1 }}
                onClick=${() => pick(n.id)} title=${nodeName(n)}>
                <small>${n.type.replace(/_/g,' ')}${n.repository ? ' · ' + n.repository : ''}</small><span>${n.label}</span></button>`;
            })}
          </div>
        </div>
      </div>
      <p class="small muted">Solid · declared　 Short dash · inferred　 Long dash · observed　 Dots · unknown</p>`}
    ${active ? html`<div class="egx-issues egx-selected" aria-live="polite">
      <strong>${nodeName(active)}</strong> · ${active.lifecycle} ${active.at}
      <ul class="egx-lines">${adjacent.map(edgeRow)}</ul>
      ${active.type !== 'requirement_revision' ? html`<${Impact} ticket=${ticket} id=${active.id} publication=${data.graph} />` : null}
      <button class="btn quiet" onClick=${() => pick('')}>Clear selection</button>
    </div>` : null}
    ${data.pending?.length ? html`<p>Partial diagram. Inspect direct links from</p>
      ${data.pending.map(id => nodes.has(id) && html`<button class="btn quiet" onClick=${() => expand(id)}>${nodeName(nodes.get(id))}</button>`)}` : null}
    ${data.omitted_revisions ? html`<p>${data.omitted_revisions} older revisions omitted</p>` : null}
  </div>`;
}

export function Attention({ list }) {
  const [queue, choose] = useState('all');
  const titles = new Map(list.map(t => [t.key,t.title]));
  return html`<section>
    <div class="egx-map-tools"><strong>Review queue</strong>
      <select aria-label="Queue filter" value=${queue} onChange=${e => choose(e.currentTarget.value)}>
        ${[['all','All tickets'],['failure','Failed'],['changed','Changed wording'],['implementation','Unlinked'],
          ['stale','Stale evidence'],['recent','Verified in last 7 days'],['unknown','Check source'],['verified','Verified in scope']].map(([v,l]) => html`<option value=${v}>${l}</option>`)}
      </select>
    </div>
    <${Projection} path=${graphPath('overview', '', { queue })}>${d => html`
      <p class="small muted">${queue === 'recent' ? 'Based on successful checks in retained history.' : 'Ranked by the first matching issue.'}
        Open a ticket to check freshness. ${d.unavailable} without a current index.</p>
      <div class="egx-recent-list">${d.items.map(t => html`<a class="egx-queue" key=${t.ticket}
        href=${href('graph', '', { ticket:t.ticket, req:t.requirement || '' })}>
        <strong>${t.ticket}</strong><span>${titles.get(t.ticket)}<small>${t.action}</small></span>
        <span class="small muted">${t.count ? t.count + ' to review' : t.built_at ? fmtTs(t.built_at) : 'Not indexed'}</span></a>`)}</div>
      ${!d.total ? html`<p>No tickets in this view.</p>` : null}`}</${Projection}>
  </section>`;
}

function ReviewText({ d, path }) {
  const [message, say] = useState('');
  const lines = [d.ticket + ' · Review before PR · ' + fmtTs(d.graph.built_at),
    'Source · ' + d.source + (d.graph.stale ? ' · inputs changed since indexing' : ''),
    ...d.source_gaps, d.eligible + ' eligible requirements · ' + d.skipped + ' removed or excluded',
    'Plan covered ' + d.counts.plan_coverage + ' · Linked ' + d.counts.implementation + ' · Verified in recorded scope ' + d.counts.verification,
    ...d.items.map(i => '• ' + i.text),
    d.next_cursor ? 'Incomplete preview. Load the remaining records.' : 'Recorded evidence only. Confirm delivery separately.'];
  const preview = lines.join('\n');
  const copy = async () => {
    say('Checking snapshot…');
    try {
      const now = await graphRead(path);
      if (now.snapshot_id !== d.snapshot_id || now.graph.stale) return say('Evidence changed. Reload and review before copying.');
      await copyText(preview);
      say('Copied');
    } catch { say('Could not confirm or copy this review. Reload to check access.'); }
  };
  return html`<div class="egx-review">
    <pre role="region" aria-label="PR review preview" tabindex="0">${preview}</pre>
    <div class="egx-map-tools">
      <button class="btn" disabled=${!!d.next_cursor || d.graph.stale || message === 'Checking snapshot…'} onClick=${copy}>Copy review</button>
      <span role="status">${message}</span>
    </div>
    ${Array.from(new Set(d.items.map(i => i.requirement).filter(Boolean))).map(id =>
      html`<a class="btn quiet" href=${href('graph','',{ticket:d.ticket, req:id, gaps:'1'})}>
        ${d.items.find(i => i.requirement === id).text.split(' · ')[0]}</a>`)}
  </div>`;
}

export function Review({ ticket, publication }) {
  const path = graphPath('review',ticket);
  return html`<${Projection} path=${path} publication=${publication}>${d =>
    html`<${ReviewText} d=${d} path=${path} />`}</${Projection}>`;
}

export function Timeline({ ticket, active, publication, children }) {
  const [mode, setMode] = useState('latest');
  const [task, setTask] = useState('');
  const [dates, setDates] = useState({});
  const [lost, setLost] = useState(false);
  const scopes = active?.statuses.scopes || [];
  const scoped = ['verified','checkpoint'].includes(mode);
  const options = { window:mode, workflow:scoped ? task || scopes[0]?.workflow : '',
    requirement:['wording','verified'].includes(mode) ? active?.id : '', ...(mode === 'range' ? dates : {}) };
  return html`<div class="egx-map-tools">
    <select aria-label="History window" value=${mode} onChange=${e => setMode(e.currentTarget.value)}>
      <option value="latest">Latest update</option><option value="yesterday">Since yesterday</option>
      <option value="range">Date range</option><option value="checkpoint">Last task checkpoint</option>
      <option value="verified">Last successful verification</option><option value="wording">Last wording change</option>
      <option value="sequence">Journal position</option>
    </select>
    ${mode === 'range' ? ['start','end'].map(k => html`<input type="date" aria-label=${'Range ' + k} value=${dates[k] || ''}
      onChange=${e => setDates({ ...dates,[k]:e.currentTarget.value })} />`) : null}
    ${scoped && scopes.length ? html`<select aria-label="History task" value=${options.workflow}
      onChange=${e => setTask(e.currentTarget.value)}>${scopes.map(s => html`<option value=${s.workflow}>${s.repository} · ${s.alias}</option>`)}</select>` : null}
    ${mode !== 'sequence' ? html`<label class="egx-check"><input type="checkbox" checked=${lost}
      onChange=${e => setLost(e.currentTarget.checked)} />Lost coverage</label>` : null}
  </div>
  ${mode === 'sequence' ? children : mode === 'range' && !(dates.start && dates.end) ? 'Choose both dates.' :
    (scoped && !scopes.length || mode === 'wording' && !active) ? 'Choose a requirement with a recorded task first.' :
    html`<${Projection} path=${graphPath('history', ticket, options)} publication=${publication}>${d => {
      const visible = d.items.filter(i => !lost || i.category === 'gaps' && i.state === 'opened');
      return d.reason || (visible.length ? html`<ol class="egx-events">${visible.map(i => html`<li>
        <small>${fmtTs(i.at)} · ${i.category}</small>
        <div>${i.label || ''} ${i.kind.replace(/_/g,' ')} ${i.from !== undefined ? (i.from || '—') + ' → ' + (i.to || '—') : i.state || ''}</div>
        ${i.wording ? html`<del>${i.wording[0]}</del> <ins>${i.wording[1]}</ins>` : null}</li>`)}</ol>`
        : html`<p>${d.next_cursor ? 'No matches on loaded pages.' : 'Nothing changed in this window.'}</p>`);
    }}</${Projection}>`}`;
}

export function Impact({ ticket, id, publication, initial = false }) {
  const [open, show] = useState(initial);
  const [history, setHistory] = useState(false);
  const path = graphPath('impact',ticket,{node:id,history:history ? 1 : ''});
  return html`<div class="egx-impact">
    <button class="btn quiet" aria-expanded=${String(open)}
      onClick=${() => initial ? setParams({node:''}) : show(!open)}>
      ${open ? 'Close impact' : 'What could this affect?'}</button>
    ${open ? html`<label class="egx-check"><input type="checkbox" checked=${history}
      onChange=${e => setHistory(e.currentTarget.checked)} />Earlier links</label>
      <${Projection} path=${path} publication=${publication}>${d => html`
        <h3>${d.root.label}</h3>
        <p class="small">Recorded associations only. A relationship does not establish a regression.</p>
        ${d.requirements.length ? d.requirements.map(r => html`<a class="btn quiet"
          href=${href('graph','',{ticket,req:r.id,hist:r.historical?'1':'',mode:'paths'})}>${r.label}${r.historical?' · historical':''}</a>`)
          : html`<p>No recorded requirement link. Impact is unknown.</p>`}
        ${d.checks.length ? html`<h4>Recorded checks to review</h4>
          <ul>${d.checks.map(n => html`<li>${n.label} · ${n.lifecycle}</li>`)}</ul>` : null}
        ${d.items.length ? html`<details class="more"><summary>How it connects (${d.items.length} of ${d.total})</summary>
          ${d.items.map(i => html`<p>${i.source.label} → ${i.target.label} · ${i.edge.type.replace(/_/g,' ').toLowerCase()} · ${i.edge.basis}</p>`)}</details>` : null}
        ${d.related.map(t => html`<p><a href=${href('graph','',{ticket:t.ticket,node:t.node})}>${t.ticket}</a> · ${t.basis}</p>`)}
        ${d.pending || d.limited ? html`<p>Partial results. More relationships may exist.</p>` : null}`}</${Projection}>` : null}
  </div>`;
}

export function Investigate({ ticket, publication, counts = {} }) {
  const [kind, choose] = useState('all');
  const path = graphPath('investigate', ticket, { kind });
  return html`<div class="egx-map-tools">
    <select aria-label="Investigate by source" value=${kind} onChange=${e => choose(e.currentTarget.value)}>
      ${[['all','All evidence'],['code_change','Files'],['commit','Commits'],['test_run','Test runs'],
        ['pull_request','Pull requests'],['release_evidence','Releases'],['observation','Observations']]
        .map(([v,label]) => html`<option value=${v}>${label}</option>`)}
    </select>
    ${[['findings','Findings'],['requests','Requests'],['queries','Queries'],['dbflow','Database flows'],['traces','Endpoint traces']]
      .map(([tab,label]) => counts[tab] ? html`<a class="btn quiet" href=${href('tickets',ticket,{tab:tab==='traces'?'dbflow':tab})}>
        ${label} · ${counts[tab]}</a>` : null)}
  </div>
  <${Projection} path=${graphPath('catalog',ticket)} publication=${publication}>${d => d.total ? html`
    <details class="more"><summary>Database relationships (${d.total})</summary>
      <p>Related tickets share the same authorized database object. Review the evidence in <a href=${href('knowledge', '', { tab: 'db', start: 'ticket:' + ticket })}>Knowledge → Database</a>.</p>
      ${d.items.map(i => html`<div class="egx-cite"><strong>${i.object} · ${i.environment}</strong>
        <div>${i.neighbor} · ${i.kind} · ${i.basis}</div>
        ${i.tickets.map(t => html`<a class="btn quiet" href=${href('graph','',{ticket:t})}>${t}</a>`)}
        ${i.more ? 'More related tickets omitted' : null}</div>`)}
    </details>` : null}</${Projection}>
  <${Projection} path=${path} publication=${publication}>${d => html`
    ${!d.items.length ? html`<p>No recorded evidence of this kind.</p>` : null}
    ${d.items.map(n => html`<div class="egx-cite" key=${n.id}>
      <strong>${n.label}</strong> · ${n.type.replace(/_/g,' ')} ${n.at && fmtTs(n.at)}
      <${Impact} ticket=${ticket} id=${n.id} publication=${publication} /></div>`)}`}</${Projection}>`;
}

export function Suggestions({ ticket, publication }) {
  const [hidden, dismiss] = useState([]);
  return html`<${Projection} path=${graphPath('suggestions',ticket)} publication=${publication}>${d => {
    const items = d.items.filter(i => !hidden.includes(i.proposal));
    return html`<p>Suggestions do not count toward coverage. Review each mapping in Plan &amp; verify.</p>
      ${d.graph.stale ? html`<p>Inputs changed. Wait for the next graph refresh before mapping.</p>` : null}
      ${!items.length ? html`<p>${d.reason || 'No suggestions to review on this page.'}</p>` : null}
      ${items.map(i => html`<div class="egx-cite">
        <strong>${i.repository} · ${i.label}</strong> → ${i.criterion} ${i.target}
        <div>${i.reason} · ${i.outcome}</div>
        ${!d.graph.stale ? html`<a class="btn" href=${href('tickets', ticket, {tab:'plan',w:i.workflow,
          view:'verify',section:'mapping',proposal:i.proposal})}>Review mapping</a>` : null}
        <button class="btn quiet" onClick=${() => dismiss([...hidden,i.proposal])}>Dismiss</button>
      </div>`)}`;
  }}</${Projection}>`;
}
