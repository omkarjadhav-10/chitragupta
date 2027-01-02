// Search is local. Refresh and paid questions require separate, explicit actions.
import { useEffect, useRef, useState } from '/vendor/hooks.module.js';
import { html } from '../lib/html.js';
import { useApi, href, runAction, fmtTs, plural, toast } from '../lib/core.js';
import { Icon, Load, PageHead, Dialog } from '../lib/ui.js';
import { Desk, pageKeys } from '../lib/shell.js';
import { TeamNote } from '../lib/share.js';

const settings = '#/settings?group=share';
const link = n => href('team', '', { target: n.target, dir: n.dir });

function Setup({ data, reload }) {
  const [kind, setKind] = useState('folder');
  const [author, setAuthor] = useState(data.author);
  const [folder, setFolder] = useState('');
  const [url, setURL] = useState('');
  const [branch, setBranch] = useState('main');
  const [sync, setSync] = useState(true);
  const [hints, setHints] = useState(data.debug_hints);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const git = kind === 'git';
  const connect = async e => {
    e.preventDefault();
    const target = { name: 'team', kind, ...(git ? { url: url.trim(), branch: branch.trim() || 'main' } : { path: folder.trim() }) };
    setBusy(true);
    setError('');
    try {
      await runAction('team-connect', { target, author: author.trim(), auto_sync: git && sync, debug_hints: hints });
      if (git) {
        try { await runAction('team-sync', { target: target.name }); }
        catch (err) { toast('Destination saved. ' + err.message, 'bad'); }
      }
      reload({ fresh: true });
    } catch (err) { setError(err.message); setBusy(false); }
  };
  return html`<form class="tn-setup" onSubmit=${connect}>
    <h2>Connect your team’s notes</h2>
    <p>Choose the same folder or private repository as your teammates. You decide which ticket sections to publish.</p>
    <fieldset class="tn-kinds"><legend class="sr">Destination type</legend>
      ${[['folder', 'Shared folder', 'Use a folder your team already syncs.'], ['git', 'Git repository', 'Keep notes in a dedicated team repo.']].map(([id, name, desc]) =>
        html`<label key=${id}><input type="radio" name="kind" checked=${kind === id} onChange=${() => { setKind(id); setError(''); }} />
          <span><strong>${name}</strong><span class="small muted">${desc}</span></span></label>`)}
    </fieldset>
    <label>Your name on shared notes<input type="text" required maxlength="80" value=${author}
       onInput=${e => setAuthor(e.currentTarget.value)} placeholder="Display name" /></label>
    ${git ? html`<div class="tn-git">
      <label>Repository URL<input type="text" required value=${url} onInput=${e => setURL(e.currentTarget.value)}
        placeholder="https://example.test/team/notes.git" /></label>
      <label>Branch<input type="text" value=${branch} onInput=${e => setBranch(e.currentTarget.value)} placeholder="main" /></label></div>
      <p class="small muted">Use your existing Git credentials. Keep access tokens out of the URL.</p>
      <label class="check"><input type="checkbox" checked=${sync} onChange=${e => setSync(e.currentTarget.checked)} />
        Refresh automatically in the background</label>` :
      html`<label>Existing folder path<input type="text" required value=${folder} onInput=${e => setFolder(e.currentTarget.value)}
        placeholder="Full path to your synced folder" /></label>`}
    <label class="check"><input type="checkbox" checked=${hints} onChange=${e => setHints(e.currentTarget.checked)} />
      Suggest matching team ticket IDs in Claude Code when a command fails</label>
    ${error ? html`<p class="field-err" role="alert">${error}</p>` : null}
    <div class="btnline"><button class="btn primary" disabled=${busy || !author.trim()} type="submit">${busy ? 'Connecting…' : git ? 'Save and sync' : 'Connect folder'}</button>
      <a class="btn quiet" href=${settings}>Advanced settings</a></div>
  </form>`;
}

function Sources({ data, reload, clear }) {
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const refresh = async name => {
    setBusy(name);
    setError('');
    try {
      await runAction('team-sync', { target: name });
      clear();
      toast('Refreshed ' + name, 'ok');
    } catch (err) { setError(err.message); }
    finally { setBusy(''); reload({ fresh: true }); }
  };
  return html`<section class="tn-sources" aria-label="Destinations">
    <a class="btn quiet tn-settings" href=${settings}>Team sharing settings</a>
    ${data.destinations.map(t => html`<div class="tn-source" key=${t.name}>
      <span><strong>${t.name}</strong> · ${t.kind === 'git' ? (data.auto_sync ? 'Automatic sync' : 'Manual sync') : 'Shared folder'}
        ${t.last ? ' · Last checked ' + fmtTs(t.last) : !t.ready && !t.problem ? ' · Sync to load notes' : ''}
        ${t.problem || t.error ? html`<span class="field-err"> ${t.problem || t.error} <a href=${settings}>Check settings</a></span>` : null}</span>
      ${!t.problem ? html`<button type="button" class="btn" disabled=${!!busy} onClick=${() => refresh(t.name)}>
        ${busy === t.name ? 'Refreshing…' : t.kind === 'git' ? 'Sync now' : 'Refresh'}</button>` : null}
    </div>`)}
    ${error && !data.destinations.some(t => t.error === error) ? html`<p role="alert" class="field-err">${error}</p>` : null}
  </section>`;
}

function Ask({ preview, request }) {
  const [review, setReview] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [claims, setClaims] = useState(null);
  const { estimate, payload, token, refs } = preview;
  const ask = async () => {
    setBusy(true);
    setError('');
    try {
      const result = await runAction('team-answer', { ...request, token });
      setClaims(result.claims);
      setReview(false);
    } catch (err) { setError(err.message); }
    finally { setBusy(false); }
  };
  if (!payload.sources.length || !payload.question) return null;
  if (claims) return html`<section class="tn-answer"><h2>Claude’s answer</h2>
    ${claims.length ? claims.map(c => html`<p>${c.text} <a href=${link(c)}>${c.key}</a></p>`) : html`<p>The notes didn’t support an answer.</p>`}
    <p class="small muted">Check the source and verify the fix against your current code.</p></section>`;
  return html`<div class="tn-ask">
    ${estimate.fits ? html`<button class="btn" type="button" onClick=${() => setReview(true)}>Ask Claude</button>
      <span class="small muted">Review the excerpts before sending.</span>` :
      html`<span class="small muted">Local results · ${estimate.reserve_usd ? estimate.text : 'AI answers are off.'} <a href=${settings}>Manage AI budget</a></span>`}
    <${Dialog} open=${review} onClose=${() => { if (!busy) setReview(false); }} title="Review what Claude will receive" wide>
      <p>${estimate.text} Only this question and these excerpts go to Claude. No tools are enabled.</p>
      <strong>${payload.question}</strong>
      ${payload.sources.map((s, i) => html`<div key=${s.id}><h3>${s.id} · ${refs[i].key}</h3><p class="tn-excerpt">${s.text}</p></div>`)}
      ${error ? html`<p role="alert" class="field-err">${error}</p>` : null}
      <div class="btnline"><button class="btn primary" type="button" disabled=${busy} onClick=${ask}>${busy ? 'Asking Claude…' : 'Send to Claude'}</button>
        <button class="btn" type="button" disabled=${busy} onClick=${() => setReview(false)}>Cancel</button></div>
    </${Dialog}>
  </div>`;
}

function Library({ data, reload, params }) {
  const [q, setQ] = useState('');
  const [target, setTarget] = useState('');
  const [mine, setMine] = useState(false);
  const [result, show] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const seq = useRef(0);
  const clear = () => { seq.current++; show(null); setError(''); setBusy(false); };
  const find = async e => {
    e.preventDefault();
    if (!q.trim()) return clear();
    const request = { q: q.trim(), target, mine };
    const id = ++seq.current;
    setBusy(true);
    setError('');
    show(null);
    try {
      const preview = await runAction('team-search', request);
      if (id === seq.current) show({ preview, request });
    } catch (err) { if (id === seq.current) setError(err.message); }
    finally { if (id === seq.current) setBusy(false); }
  };
  const notes = result ? result.preview.notes : data.notes.filter(n => (!target || target === n.target) && (!mine || n.mine));
  if (params.dir) {
    const n = data.notes.find(x => x.target === params.target && x.dir === params.dir);
    return html`<article class="tn-detail">
      <a href="#/team">← All team notes</a>
      ${n ? html`<h2>${n.key} · ${n.title || 'Investigation'}</h2>
        <p class="small muted">${[n.by, fmtTs(n.at), n.target, n.level].filter(Boolean).join(' · ')}</p>
        <${TeamNote} key=${link(n)} target=${n.target} dir=${n.dir} />` :
        html`<p>This note is no longer available. Check the destination and refresh the notes.</p>`}
    </article>`;
  }
  return html`<${Sources} data=${data} reload=${reload} clear=${clear} />
    ${!data.notes.length ? html`<div class="tn-empty"><h2>Share your first investigation</h2>
      <p>Open a ticket and choose Actions → Share. Pick the sections to include and check the preview.</p>
      <a class="btn primary" href="#/tickets">Browse tickets</a></div>` :
      html`<form class="tn-search" onSubmit=${find}>
        <label for="tn-search">Find a fix or ask a question</label>
        <div class="tn-box"><input id="tn-search" type="search" maxlength="500" value=${q}
          placeholder="Paste an error, describe a symptom, or enter a ticket or author"
          onInput=${e => { setQ(e.currentTarget.value); clear(); }} />
          <button class="btn primary" type="submit" disabled=${busy || !q.trim()}><${Icon} name="search" size=${17} />${busy ? 'Searching…' : 'Search'}</button></div>
        <div class="btnline">
          ${data.targets.length > 1 ? html`<select aria-label="Destination" value=${target} onChange=${e => { setTarget(e.currentTarget.value); clear(); }}>
            <option value="">All destinations</option>${data.targets.map(t => html`<option value=${t}>${t}</option>`)}</select>` : null}
          ${data.author ? html`<label class="check"><input type="checkbox" checked=${mine} onChange=${e => { setMine(e.currentTarget.checked); clear(); }} />Shared by me</label>` : null}
          ${q || mine || target ? html`<button type="button" class="btn quiet" onClick=${() => { setQ(''); setMine(false); setTarget(''); clear(); }}>Clear filters</button>` : null}
        </div>
      </form>
      ${error ? html`<p role="alert" class="field-err">${error}</p>` : null}
      ${result ? html`<${Ask} key=${result.preview.token} ...${result} />` : null}
      <h2 class="tn-heading" aria-live="polite">${result ? plural(result.preview.total, 'match', 'matches') + (result.preview.total > 50 ? ' · Top 50' : '') : 'Latest notes'}</h2>
      ${!notes.length ? html`<p>No matching notes. Try a shorter error message or clear the filters.</p>` : null}
      <ul class="tn-list">${notes.map(n => html`<li key=${link(n)}>
        <a href=${link(n)}><span class="tn-key">${n.key}</span><strong>${n.title || 'Investigation'}</strong>
          <${Icon} name="arrow" size=${17} /></a>
        <p class="small muted">${[n.mine ? 'You' : n.by, fmtTs(n.at), data.targets.length > 1 && n.target, n.level === 'public' ? 'Public redaction' : 'Team redaction'].filter(Boolean).join(' · ')}</p>
        ${n.evidence?.length ? html`<p><b>${n.evidence[0].section}</b> · ${n.evidence[0].text}</p>` : null}
      </li>`)}</ul>`}
  `;
}

export function TeamPage({ route }) {
  const res = useApi('/api/team-notes');
  const d = res.data;
  useEffect(() => { document.title = 'Team notes · Chitragupta'; pageKeys.set({}); }, []);
  return html`<${Desk} className="tn-desk team-desk">
    <${PageHead} scene="team" title="Team notes" sub=${d?.destinations.length ? plural(d.notes.length, 'shared note') : 'Share fixes, investigations and test steps.'}><a class="btn" href="#/companion?view=handoff">Prepare handoff</a></${PageHead}>
    <${Load} res=${res} lines=${5}>${data => data.destinations.length ?
      html`<${Library} key=${JSON.stringify([data.destinations, data.author, data.notes.map(n => n.dir)])} data=${data} reload=${res.reload} params=${route.params} />` :
      html`<${Setup} data=${data} reload=${res.reload} />`}</${Load}>
  </${Desk}>`;
}
