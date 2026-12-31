// Search: everything in the worklog — tickets, findings, queries, requests, artifacts, branches, PRs, APIs, tables, DB
// links, integrations and daily files — grouped by type, with the matching words highlighted, narrowed by ticket, repo
// and dates (kept in the address). Up and Down move between results. Before a query it offers Browse links (Knowledge,
// Evidence, Team notes); Back from a result focuses that result again.
import { useEffect, useRef, useState } from '/vendor/hooks.module.js';
import { html } from '../lib/html.js';
import { api, setParams, fmtDay, plural } from '../lib/core.js';
import { Icon, Empty, Skeleton, ErrorBox, PageHead, Chip } from '../lib/ui.js';
import { Desk, pageKeys } from '../lib/shell.js';

const TYPE_ICON = { ticket: 'tickets', finding: 'info', query: 'db', request: 'api', api: 'api', table: 'db', dblink: 'db', integration: 'plug',
  artifact: 'file', branch: 'branch', pr: 'branch', day: 'day' };
const FILTERS = ['ticket', 'repo', 'from', 'to'];

function Filters({ p }) {
  const [open, setOpen] = useState(FILTERS.some((k) => p[k]));
  const on = FILTERS.filter((k) => p[k]).length;
  const field = (k, label, type, extra) => html`<label class="filt"><span class="small">${label}</span>
    <input type=${type} value=${p[k] || ''} ...${extra || {}} onChange=${(e) => setParams({ show: '', [k]: k === 'ticket' ? e.currentTarget.value.trim().toUpperCase() : e.currentTarget.value.trim() })} /></label>`;
  return html`<div class="filters"><button type="button" class="btn quiet" aria-expanded=${open ? 'true' : 'false'} aria-controls="search-filters" onClick=${() => setOpen(!open)}>
      <${Icon} name=${open ? 'up' : 'down'} size=${15} />Filters${on ? ' (' + on + ')' : ''}</button>
    ${on ? html`<button type="button" class="btn quiet" onClick=${() => setParams({ ticket: '', repo: '', from: '', to: '', show: '' })}>Clear filters</button>` : null}
    ${open ? html`<div id="search-filters" class="filtrow">
      ${field('ticket', 'Ticket', 'text', { placeholder: 'ABC-1001', autocomplete: 'off', spellcheck: 'false', style: 'text-transform:uppercase' })}
      ${field('repo', 'Repo', 'text', { autocomplete: 'off', spellcheck: 'false' })}
      ${field('from', 'From', 'date')}${field('to', 'To', 'date')}</div>` : null}</div>`;
}

// Browse before you type: the catalogs, the evidence graph and the team's notes, each with its own page, so
// none needs its name known first. Plain links (no request): the first view of Search stays one page load.
const BROWSE = [
  { id: 'knowledge', title: 'Knowledge', icon: 'knowledge', links: [
    ['#/knowledge', 'Ask about your work', 'How services work and which tables they use across your tickets'],
    ['#/knowledge?tab=db', 'Database', 'Tables, saved SQL, readers, writers and investigations'],
    ['#/knowledge?tab=apis', 'APIs', 'Endpoints seen in your requests and code'],
    ['#/knowledge?tab=integrations', 'Integrations', 'Systems your tickets talked to'],
    ['#/knowledge?tab=connections', 'Connections', 'One-hop links between endpoints, handlers and tables']] },
  { id: 'evidence', title: 'Evidence', icon: 'branch', links: [
    ['#/graph', 'Evidence graph', 'Requirements traced to plans, code, tests and releases']] },
  { id: 'team', title: 'Team notes', icon: 'chat', links: [
    ['#/team', 'Shared notes', 'Bundles you and your teammates shared; share a ticket from its Actions menu']] },
];
function Browse() {
  return html`<section class="browse" aria-labelledby="browse-title"><h2 id="browse-title">Browse</h2>
    <div class="browse-grid">${BROWSE.map((b) => html`<section key=${b.id} class="browse-group" aria-labelledby=${'browse-' + b.id}>
      <h3 id=${'browse-' + b.id}><${Icon} name=${b.icon} size=${17} />${b.title}</h3>
      <ul class="results">${b.links.map(([to, t, sub]) => html`<li key=${to}><a href=${to} title=${sub}><span class="rt">${t}</span></a></li>`)}</ul></section>`)}</div></section>`;
}

// The result opened last, so Back lands on it again (the query is already in the address).
let lastOpened = null;

export function Highlight({ text, hits }) {
  const s = String(text || '');
  const hs = (hits || []).slice().sort((a, b) => a[0] - b[0]);
  const out = [];
  let at = 0;
  hs.forEach(([start, len], i) => {
    if (start < at || start >= s.length) return;
    if (start > at) out.push(s.slice(at, start));
    out.push(html`<mark key=${i}>${s.slice(start, start + len)}</mark>`);
    at = start + len;
  });
  if (at < s.length) out.push(s.slice(at));
  return out;
}

export function SearchPage({ route }) {
  const q = route.params.q || '';
  const type = route.params.type || '';
  const p = route.params;
  const fq = FILTERS.filter((k) => p[k]).map((k) => '&' + k + '=' + encodeURIComponent(k === 'ticket' ? p[k].toUpperCase() : p[k])).join('');
  const [text, setText] = useState(q);
  const query = q.trim().length < 2 ? '' : '/api/search?q=' + encodeURIComponent(q.trim()) + fq
    + (type ? '&type=' + encodeURIComponent(type) + '&facets=1' : '');
  const requested = Number(p.show);
  const limit = Number.isSafeInteger(requested) && requested > 8 ? requested : 8;
  const [st, setSt] = useState({});
  const list = useRef(null);
  const focusNext = useRef(null);
  const d = query && st.query === query ? st.data : null;
  useEffect(() => { document.title = (q ? q + ' · ' : '') + 'Search · Chitragupta'; pageKeys.set({}); }, [q]);
  useEffect(() => { setText(q); }, [q]);
  useEffect(() => {
    if (!query) { setSt({}); return; }
    let live = true;
    // Append only the missing rows. A bookmarked or restored list can span several server pages.
    async function load() {
      // A larger restored page is grouped by type. Its first eight rows may differ from the first page.
      let rows = d && d.rows.length < limit ? d.rows : [];
      if (!rows.length) setSt({ query });
      let data;
      do {
        const size = Math.min(200, limit - rows.length);
        data = await api(query + '&limit=' + size + '&offset=' + rows.length);
        if (!live) return;
        const more = data.groups.flatMap(g => g.results);
        if (!more.length) break;
        rows = rows.concat(more);
      } while (data.has_more && rows.length < limit);
      setSt({ query, data: { ...data, rows } });
    }
    load().catch(error => { if (live) setSt({ query, error }); });
    return () => { live = false; };
  }, [query, limit]);
  useEffect(() => {
    const t = setTimeout(() => { if (text !== q) setParams({ q: text, show: '' }); }, 220);
    return () => clearTimeout(t);
  }, [text]);
  const total = d?.total || 0, shown = d?.rows.length || 0;
  const facets = d?.facets || [];
  const byType = new Map();
  (d?.rows || []).forEach((row, i) => {
    if (!byType.has(row.type)) byType.set(row.type, []);
    byType.get(row.type).push({ ...row, index: i });
  });
  const groups = facets.filter(g => byType.has(g.type)).map(g => ({ ...g, results: byType.get(g.type) }));
  const loading = shown < Math.min(limit, total);
  useEffect(() => {
    if (!d || loading) return;
    const next = focusNext.current;
    focusNext.current = null;
    if (next?.query === query) list.current?.querySelector('[data-hit="' + next.index + '"]')?.focus();
    // Several results can share one ticket URL. Restore the exact row on Back.
    if (lastOpened?.query !== query) return;
    const want = lastOpened.id;
    const t = setTimeout(() => {
      const a = Array.from(list.current?.querySelectorAll('.results a') || []).find(x => x.dataset.result === want);
      lastOpened = null;
      if (a) { a.focus({ preventScroll: true }); a.scrollIntoView({ block: 'center' }); }
    }, 120);
    return () => clearTimeout(t);
  }, [d, loading]);
  const move = (e) => {
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
    const links = Array.from(list.current ? list.current.querySelectorAll('.results a') : []);
    if (!links.length) return;
    e.preventDefault();
    let i = links.indexOf(document.activeElement);
    i = e.key === 'ArrowDown' ? Math.min(links.length - 1, i + 1) : Math.max(-1, i - 1);
    if (i < 0) document.getElementById('search-q').focus(); else links[i].focus();
  };
  const rail = d ? html`<div class="facet-t">Show</div><ul class="rlist">
      <li><a href="#" aria-current=${!type ? 'true' : null} onClick=${(e) => { e.preventDefault(); setParams({ type: '', show: '' }); }}><span class="sw"></span><span class="k" style="font-weight:500">Everything</span><span class="m">${facets.reduce((n, g) => n + g.count, 0)}</span></a></li>
      ${facets.map((g) => html`<li key=${g.type}><a href="#" aria-current=${type === g.type ? 'true' : null} onClick=${(e) => { e.preventDefault(); setParams({ type: type === g.type ? '' : g.type, show: '' }); }}>
        <span class="sw"></span><span class="k" style="font-weight:500"><${Icon} name=${TYPE_ICON[g.type] || 'info'} size=${15} />${g.label}</span><span class="m">${g.count}</span></a></li>`)}</ul>
    <p class="muted small" style="margin-top:16px">${d.engine === 'fts5' ? 'Full-text index' : 'Simple scan (this Python has no full-text search)'} · ${d.took_ms} ms</p>` : null;
  return html`<${Desk} className="search-desk">
    <div onKeyDown=${move} ref=${list}>
    <${PageHead} scene="search" title="Search" sub=${html`<a class="h-link" href="#/knowledge"><${Icon} name="knowledge" size=${16} />Browse knowledge<${Icon} name="right" size=${16} /></a>`} />
    <div class="search-entry"><div class="pagehead-act"><label class="sr" for="search-q">Search the worklog</label>
      <input id="search-q" type="search" style="flex:1;min-width:240px;font-size:16px" placeholder="Search everything you have worked on" value=${text}
        onInput=${(e) => setText(e.currentTarget.value)} autocomplete="off" spellcheck="false" />
    </div>
    <${Filters} p=${p} /></div>
    ${rail && html`<nav class="search-types" aria-label="Result types">${rail}</nav>`}
    <p class="sr" aria-live="polite">${d ? plural(d.total, 'result') + (type ? ', showing ' + type : '') : ''}</p>
    ${q.trim().length < 2 ? html`<p class="muted search-hint">${q.trim() ? 'Type at least two letters. ' : ''}Try a ticket, endpoint, table or keyword.</p><${Browse} />`
      : st.query === query && st.error ? html`<${ErrorBox} error=${st.error} />`
        : !d ? html`<${Skeleton} lines=${6} />`
          : !groups.length ? html`<${Empty} title=${'Nothing found for “' + q + '”'} icon="search">Check the spelling, use fewer words, or search for the start of a word.</${Empty}>`
            : groups.map((g) => html`<section class="sec" key=${g.type} aria-labelledby=${'sg-' + g.type}>
              <div class="sec-head"><h2 id=${'sg-' + g.type}><${Icon} name=${TYPE_ICON[g.type] || 'info'} size=${18} /> ${g.label}</h2><span class="tabcount">${g.count}</span></div>
              <ul class="results">${g.results.map(r => html`<li key=${r.index}><a href=${r.href} data-hit=${r.index}
                data-result=${r.type + '/' + r.ref} onClick=${e => { lastOpened = { query, id: e.currentTarget.dataset.result }; }}>
                <span class="rt">${r.title}${r.ticket && r.type !== 'ticket' ? html`<${Chip}>${r.ticket}</${Chip}>` : null}${r.repo ? html`<${Chip} icon="branch">${r.repo}</${Chip}>` : null}</span>
                ${r.snippet ? html`<span class="rs" style="display:block"><${Highlight} text=${r.snippet} hits=${r.hits} /></span>` : null}
                ${r.date ? html`<span class="rm">${fmtDay(String(r.date).slice(0, 10), true)}</span>` : null}</a></li>`)}</ul></section>`)}
    ${q.trim().length >= 2 && total > 8 ? html`<div class="results-more">
      <span role="status" class="muted small">Showing ${shown} of ${total}</span>
      ${shown < total ? html`<button class="btn" type="button" disabled=${loading} onClick=${() => {
        focusNext.current = { query, index: shown };
        setParams({ show: shown + 12 });
      }}>${loading ? 'Loading…' : 'Show ' + Math.min(12, total - shown) + ' more'}</button>` : null}
      ${limit > 8 ? html`<button type="button" class="btn quiet" onClick=${() => { focusNext.current = null; setParams({ show: '' }); document.getElementById('search-q').focus(); }}>Show fewer</button>` : null}
    </div>` : null}
    </div>
  </${Desk}>`;
}
