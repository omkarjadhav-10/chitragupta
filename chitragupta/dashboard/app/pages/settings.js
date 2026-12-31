// Settings: every setting from the server's schema, grouped into four sections (identity and scope, connections and
// capture, worklog delivery, appearance) plus Other settings; a failing connection has its repair beside it (only the
// existing allowlisted actions, or a link). Edits collect into a review (old → new) before "Save changes"; saves go
// through the same write path as /cg:setup and are recorded, and the last one can be undone.
// Appearance is per browser. Locked items (safety rules, MCP tools, secrets, data folder, GitHub repo) are only shown.
import { useEffect, useMemo, useState } from '/vendor/hooks.module.js';
import { html } from '../lib/html.js';
import { useStore, useApi, write, runAction, toast, fmtTs, setParams, plural } from '../lib/core.js';
import { Icon, Status, PageHead, Dialog, Load, Empty, themeMode, Scroll, Reveal } from '../lib/ui.js';
import { Desk, pageKeys, appearance } from '../lib/shell.js';
import { McpStatusPanel } from '../lib/mcpstatus.js';
import { SchedulerPanel, schedulerState } from '../lib/scheduler.js';
import { healthIssues } from '../lib/health.js';

const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const TIME = /^([01]\d|2[0-3]):[0-5]\d$/;
const PREFIX = /^[A-Z][A-Z0-9]{1,9}$/;
const BRANCH = /^[A-Za-z0-9*][A-Za-z0-9._\/*-]{0,99}$/;
const MODEL_ID = /^claude-[a-z0-9][a-z0-9.-]{1,60}$/;
const EMAIL = /^[^\s@]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$/;
const REL = { cut_from: 'is cut from', merges_into: 'merges into', syncs_from: 'syncs from' };
function words(s) { return String(s || '').split(',').map((x) => x.trim()).filter(Boolean); }

// The same rules the server applies (chitragupta/settings.py check); the server stays the judge.
function problem(it, v) {
  switch (it.type) {
    case 'bool': return typeof v === 'boolean' ? null : 'Choose on or off.';
    case 'int': case 'number':
      if (typeof v !== 'number' || isNaN(v) || (it.type === 'int' && !Number.isInteger(v))) return it.type === 'int' ? 'Enter a whole number.' : 'Enter a number.';
      return v < it.min || v > it.max ? 'Use a value from ' + it.min + ' to ' + it.max + '.' : null;
    case 'time':
      if (!TIME.test(v || '')) return 'Use 24-hour time, for example 20:00.';
      return (it.min && v < it.min) || (it.max && v > it.max) ? 'Use a time from ' + it.min + ' to ' + it.max + '.' : null;
    case 'choice': return it.choices.some((c) => c[0] === v) ? null : 'Pick one of the listed options.';
    case 'model': return (v === '' && it.optional) || (typeof v === 'string' && (it.choices.indexOf(v) >= 0 || MODEL_ID.test(v))) ? null
      : 'Use ' + it.choices.join(', ') + ', or a model id such as claude-haiku-4-5.';
    case 'days': return Array.isArray(v) && v.length ? null : 'Pick at least one day.';
    case 'prefixes': return (v || []).every((p) => PREFIX.test(p)) ? null : 'Use uppercase project keys of 2 to 10 letters or digits, starting with a letter.';
    case 'names': return (v || []).length <= 20 && (v || []).every((n) => /^[A-Za-z0-9][A-Za-z0-9 -]{0,39}$/.test(n)) ? null : 'Use one name per line: letters, digits, spaces or -, at most 40 characters.';
    case 'paths': return (v || []).every((p) => /^([A-Za-z]:[\\/]|\/)/.test(p)) ? null : 'Use full paths, one per line.';
    case 'envs_narrow': return (v || []).length ? null : 'Keep at least one environment.';
    case 'name': return typeof v === 'string' && v.length <= 80 && !/[\x00-\x1f]/.test(v) ? null : 'Use one line of at most 80 characters.';
    case 'line': return typeof v === 'string' && v.length <= (it.maxlen || 80) && !/[\x00-\x1f]/.test(v) ? null : 'Use one line of at most ' + (it.maxlen || 80) + ' characters.';
    case 'longtext': return typeof v === 'string' && v.length <= (it.maxlen || 400) ? null : 'Use at most ' + (it.maxlen || 400) + ' characters.';
    case 'email': return v === '' || EMAIL.test(v || '') ? null : 'Use an email address such as developer@acme.test, or leave it empty.';
    case 'emails': {
      const seen = new Set();
      for (const e of v || []) {
        if (!EMAIL.test(e)) return e + " isn't an email address.";
        if (seen.has(e.toLowerCase())) return e + ' is listed twice.';
        seen.add(e.toLowerCase());
      }
      return (v || []).length <= 20 ? null : 'Use a list of at most 20 email addresses.';
    }
    case 'date': return v === '' || /^\d{4}-\d{2}-\d{2}$/.test(v || '') ? null : 'Use a date such as 2026-01-31, or leave it empty.';
    case 'tags': return (v || []).length <= 20 && (v || []).every((x) => x.length <= 40) ? null : 'Use at most 20 entries of 40 characters.';
    case 'regexes': case 'globs': return (v || []).every((x) => x.length <= 200) ? null : 'Use one pattern of at most 200 characters per line.';
    case 'share_targets': {
      const names = new Set();
      for (let i = 0; i < (v || []).length; i++) {
        const t = v[i];
        if (!/^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$/.test(t.name || '')) return 'Target ' + (i + 1) + ': a name of letters, digits, - or _.';
        if (names.has(t.name)) return 'Target ' + (i + 1) + ': the name ' + t.name + ' is used twice.';
        names.add(t.name);
        if (t.kind === 'folder' && !/^([A-Za-z]:[\\/]|\/)/.test(t.path || '')) return 'Target ' + (i + 1) + ': a full folder path.';
        if (t.kind === 'git' && !(t.url || '').trim()) return 'Target ' + (i + 1) + ': the repo URL.';
        if (/slack/i.test((t.url || '') + (t.path || ''))) return 'Target ' + (i + 1) + ': sharing never posts to Slack.';
      }
      return null;
    }
    case 'bases': {
      const bad = Object.keys(v || {}).find((r) => !(v[r] || []).length || v[r].some((p) => !BRANCH.test(p)));
      return bad ? bad + ': use branch names or patterns (letters, digits, . _ / * -), separated by commas.' : null;
    }
    case 'relations': {
      if ((v || []).length > 30) return 'Use at most 30 relations.';
      for (let i = 0; i < (v || []).length; i++) {
        const r = v[i];
        if (!r.from || !BRANCH.test(r.from)) return 'Relation ' + (i + 1) + ': give the branch or pattern it starts from.';
        if (!(r.to || []).length || r.to.some((t) => !BRANCH.test(t))) return 'Relation ' + (i + 1) + ': give the branch or branches it relates to.';
        if (r.to.indexOf(r.from) >= 0) return 'Relation ' + (i + 1) + ': ' + r.from + " can't relate to itself.";
      }
      return null;
    }
    default: return null;
  }
}
function show(v) {
  if (v === null || v === undefined || v === '') return '(not set)';
  if (typeof v === 'boolean') return v ? 'On' : 'Off';
  if (Array.isArray(v) && v.length && typeof v[0] === 'object' && v[0].provider) return v.map((a) => a.provider + ' ' + (a.instance || '') + ' ' + (a.login || a.id || '')).join('; ');
  if (Array.isArray(v) && v.length && typeof v[0] === 'object') return v.map((r) => r.from + ' ' + (REL[r.rel] || r.rel) + ' ' + (r.to || []).join(', ')).join('; ');
  if (Array.isArray(v)) return v.length ? v.join(', ') : '(none)';
  if (typeof v === 'object') return Object.keys(v).map((k) => k + ': ' + [].concat(v[k]).join(', ')).join('; ');
  return String(v);
}
function cap(s) { return s.charAt(0).toUpperCase() + s.slice(1); }
function same(a, b) { return JSON.stringify(a) === JSON.stringify(b); }

// A comma-separated list in a text field that keeps what you type (a trailing comma, spaces) while it reports the list.
function ListInput({ value, onChange, ...rest }) {
  const [txt, setTxt] = useState((value || []).join(', '));
  useEffect(() => { if (!same(words(txt), value || [])) setTxt((value || []).join(', ')); }, [JSON.stringify(value || [])]);
  return html`<input type="text" spellcheck="false" autocomplete="off" ...${rest} value=${txt}
    onInput=${(e) => { setTxt(e.currentTarget.value); onChange(words(e.currentTarget.value)); }} />`;
}

function BasesEditor({ it, value, onChange, common }) {
  const v = value || {};
  return html`<fieldset class="baseedit" ...${common}><legend class="sr">${it.label}</legend>
    ${it.roles.map((r) => html`<label key=${r} class="baserow"><span class="small">${r}</span>
      <${ListInput} class="mono" value=${[].concat(v[r] || [])} aria-label=${it.repo + ' ' + r + ' branch names'}
        onChange=${(list) => onChange(Object.assign({}, v, { [r]: list }))} /></label>`)}</fieldset>`;
}

function ShareTargetsEditor({ it, value, onChange, common }) {
  const rows = value || [];
  const put = (i, patch) => onChange(rows.map((r, j) => {
    if (j !== i) return r;
    const n = Object.assign({}, r, patch);
    if (n.kind === 'folder') { delete n.url; delete n.branch; } else { delete n.path; }
    Object.keys(n).forEach((k) => { if (n[k] === '' && k !== 'name') delete n[k]; });
    return n;
  }));
  const lab = (i, f) => 'Share target ' + (i + 1) + ': ' + f;
  return html`<fieldset class="reledit" ...${common}><legend class="sr">${it.label}</legend>
    ${rows.length ? html`<ol class="targetlist">${rows.map((r, i) => html`<li key=${i}>
      <input type="text" class="mono" aria-label=${lab(i, 'name')} placeholder="name" value=${r.name || ''} onInput=${(e) => put(i, { name: e.currentTarget.value.trim() })} />
      <select aria-label=${lab(i, 'kind')} value=${r.kind} onChange=${(e) => put(i, { kind: e.currentTarget.value })}>
        <option value="folder">Folder</option><option value="git">Git repo</option></select>
      ${r.kind === 'git'
        ? html`<input type="text" class="mono" aria-label=${lab(i, 'repo URL')} placeholder="repo URL" value=${r.url || ''} onInput=${(e) => put(i, { url: e.currentTarget.value.trim() })} />
          <input type="text" class="mono" aria-label=${lab(i, 'branch')} placeholder="main" value=${r.branch || ''} onInput=${(e) => put(i, { branch: e.currentTarget.value.trim() })} />`
        : html`<input type="text" class="mono wide" aria-label=${lab(i, 'folder')} placeholder="full folder path" value=${r.path || ''} onInput=${(e) => put(i, { path: e.currentTarget.value.trim() })} />`}
      <button type="button" class="btn quiet icon" aria-label=${'Remove share target ' + (i + 1)} onClick=${() => onChange(rows.filter((_, j) => j !== i))}><${Icon} name="close" size=${15} /></button></li>`)}</ol>`
      : html`<p class="muted small">None yet: /cg:share needs one.</p>`}
    <div class="btnline"><button type="button" class="btn" onClick=${() => onChange(rows.concat([{ name: rows.length ? 'target' + (rows.length + 1) : 'team', kind: 'folder', path: '' }]))}>
      <${Icon} name="plus" size=${15} />Add a target</button></div></fieldset>`;
}

function RelationsEditor({ it, value, onChange, common }) {
  const rows = value || [];
  const [found, setFound] = useState(null);
  const [busy, setBusy] = useState(false);
  const put = (i, patch) => onChange(rows.map((r, j) => (j === i ? Object.assign({}, r, patch) : r)));
  const detect = () => {
    setBusy(true);
    runAction('relations-detect', { repo: it.repo }).then((r) => setFound(r.proposals), (e) => toast(e.message, 'bad')).finally(() => setBusy(false));
  };
  const n = (i) => it.repo + ' relation ' + (i + 1);
  return html`<fieldset class="reledit" ...${common}><legend class="sr">${it.label}</legend>
    ${rows.length ? html`<ol class="rellist">${rows.map((r, i) => html`<li key=${i}>
      <${ListInput} class="mono" value=${r.from ? [r.from] : []} aria-label=${n(i) + ': from'} onChange=${(l) => put(i, { from: l.join(',') })} />
      <select aria-label=${n(i) + ': kind'} value=${r.rel} onChange=${(e) => put(i, { rel: e.currentTarget.value })}>
        ${it.kinds.map((k) => html`<option key=${k[0]} value=${k[0]}>${k[1]}</option>`)}</select>
      <${ListInput} class="mono" value=${r.to || []} aria-label=${n(i) + ': to'} onChange=${(l) => put(i, { to: l })} />
      <button type="button" class="btn quiet icon" aria-label=${'Remove ' + n(i)} onClick=${() => onChange(rows.filter((_, j) => j !== i))}><${Icon} name="close" size=${15} /></button></li>`)}</ol>`
      : html`<p class="muted small">None: the graph forks every base from the first one.</p>`}
    <div class="btnline"><button type="button" class="btn" onClick=${() => onChange(rows.concat([{ from: '', rel: 'merges_into', to: [] }]))}><${Icon} name="plus" size=${15} />Add a relation</button>
      <button type="button" class="btn" disabled=${busy} onClick=${detect}><${Icon} name="search" size=${15} />${busy ? 'Reading the repo…' : 'Detect from the repo'}</button></div>
    ${found ? html`<div class="note" role="status"><p><strong>${found.length ? 'Detected from local branches (read-only, no fetch):' : 'Nothing could be detected from the local branches.'}</strong></p>
      ${found.length ? html`<ul>${found.map((p, i) => html`<li key=${i}><span class="mono">${p.from}</span> ${REL[p.rel] || p.rel} <span class="mono">${[].concat(p.to).join(', ')}</span>
        <span class="muted small"> · ${p.evidence}</span></li>`)}</ul>
        <button type="button" class="btn" onClick=${() => { onChange(found.map((p) => ({ from: p.from, rel: p.rel, to: [].concat(p.to) }))); setFound(null); }}>Use these (review before saving)</button>` : null}</div>` : null}
  </fieldset>`;
}

function Control({ it, value, onChange, err }) {
  const id = 'set-' + it.key.replace(/[^a-z0-9]/gi, '-');
  const descr = (it.help ? id + '-help ' : '') + (err ? id + '-err' : '');
  const common = { id, 'aria-describedby': descr.trim() || null, 'aria-invalid': err ? 'true' : null };
  if (!it.editable) {
    return html`<span class="locked"><${Icon} name="off" size=${15} />${show(value)}</span>`;
  }
  const off = it.available === false;
  switch (it.type) {
    case 'bool':
      return html`<button type="button" role="switch" class=${'switch' + (value ? ' on' : '')} aria-checked=${value ? 'true' : 'false'}
        disabled=${off} ...${common} onClick=${() => onChange(!value)}><span class="knob" aria-hidden="true"></span>${value ? 'On' : 'Off'}</button>`;
    case 'int': case 'number':
      return html`<input type="number" ...${common} min=${it.min} max=${it.max} step=${it.type === 'int' ? 1 : 0.5} value=${value == null ? '' : value}
        onInput=${(e) => onChange(e.currentTarget.value === '' ? null : Number(e.currentTarget.value))} />`;
    case 'time':
      return html`<input type="time" ...${common} value=${value || ''} onInput=${(e) => onChange(e.currentTarget.value)} />`;
    case 'choice':
      return html`<select ...${common} value=${value == null ? '' : value} onChange=${(e) => onChange(e.currentTarget.value)}>
        ${it.choices.map((c) => html`<option key=${c[0]} value=${c[0]}>${c[1]}</option>`)}</select>`;
    case 'model':
      return html`<input type="text" ...${common} list=${id + '-list'} maxlength="64" spellcheck="false" value=${value || ''}
        placeholder=${it.optional ? 'not set' : null} onInput=${(e) => onChange(e.currentTarget.value.trim())} />
        <datalist id=${id + '-list'}>${it.choices.map((c) => html`<option key=${c} value=${c} />`)}</datalist>`;
    case 'days':
      return html`<fieldset class="daypick" ...${common}><legend class="sr">${it.label}</legend>${DAYS.map((d) => html`<label key=${d} class="check">
        <input type="checkbox" checked=${(value || []).indexOf(d) >= 0} onChange=${(e) => onChange(DAYS.filter((x) => (x === d ? e.currentTarget.checked : (value || []).indexOf(x) >= 0)))} />${d}</label>`)}</fieldset>`;
    case 'envs_narrow':
      return html`<fieldset class="daypick" ...${common}><legend class="sr">${it.label}</legend>${(it.value || []).map((env) => html`<label key=${env} class="check">
        <input type="checkbox" checked=${(value || []).indexOf(env) >= 0} onChange=${(e) => onChange((it.value || []).filter((x) => (x === env ? e.currentTarget.checked : (value || []).indexOf(x) >= 0)))} />${env}</label>`)}</fieldset>`;
    case 'bases': return html`<${BasesEditor} it=${it} value=${value} onChange=${onChange} common=${common} />`;
    case 'share_targets': return html`<${ShareTargetsEditor} it=${it} value=${value} onChange=${onChange} common=${common} />`;
    case 'name':
      return html`<input type="text" ...${common} maxlength="80" value=${value || ''} onInput=${(e) => onChange(e.currentTarget.value)} />`;
    case 'line': case 'email': case 'timezone':
      return html`<input type=${it.type === 'email' ? 'email' : 'text'} ...${common} maxlength=${it.maxlen || 254} spellcheck="false" value=${value || ''}
        placeholder=${it.type === 'timezone' ? "this machine's zone" : null} onInput=${(e) => onChange(e.currentTarget.value.trim())} />`;
    case 'date':
      return html`<input type="date" ...${common} value=${value || ''} onInput=${(e) => onChange(e.currentTarget.value)} />`;
    case 'longtext':
      return html`<textarea ...${common} rows="3" maxlength=${it.maxlen || 400} onInput=${(e) => onChange(e.currentTarget.value)}>${value || ''}</textarea>`;
    case 'accounts': case 'ticket_reasons':
      return html`<span>${show(value)} <a href="#/profile">Edit on the Profile page</a></span>`;
    case 'relations': return html`<${RelationsEditor} it=${it} value=${value} onChange=${onChange} common=${common} />`;
    case 'prefixes': case 'names': case 'paths': case 'emails': case 'tags': case 'regexes': case 'globs': case 'repo_paths':
      return html`<textarea ...${common} rows=${Math.min(6, Math.max(2, (value || []).length + 1))} spellcheck="false"
        onInput=${(e) => onChange(e.currentTarget.value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean))}>${(value || []).join('\n')}</textarea>`;
    default:
      return html`<span>${show(value)}</span>`;
  }
}

function Item({ it, value, onChange, err }) {
  const id = 'set-' + it.key.replace(/[^a-z0-9]/gi, '-');
  const changed = !same(value, it.value);
  return html`<div class=${'setrow' + (changed ? ' changed' : '') + (it.type === 'relations' || it.type === 'share_targets' ? ' stack' : '')}>
    <div class="setlab"><label for=${['days', 'envs_narrow', 'bases', 'relations', 'share_targets', 'accounts', 'ticket_reasons'].indexOf(it.type) >= 0 || !it.editable ? null : id} id=${id + '-lab'}>${it.repo ? cap(it.label.slice(it.repo.length + 2)) : it.label}</label>
      ${it.help ? html`<p class="muted small" id=${id + '-help'}>${it.help}</p>` : null}
      ${it.available === false ? html`<p class="small"><${Status} kind="off" quiet>Set this up with /cg:setup first</${Status}></p>` : null}
      ${!it.editable ? html`<p class="small muted">Change with /cg:setup.</p>` : null}</div>
    <div class="setctl"><${Control} it=${it} value=${value} onChange=${onChange} err=${err} />
      ${changed ? html`<span class="small muted">was ${show(it.value)}</span>` : null}
      ${err ? html`<p class="field-err" id=${id + '-err'} role="alert"><${Icon} name="bad" size=${14} />${err}</p>` : null}</div>
  </div>`;
}

function Choice({ legend, value, options, onChange, hint }) {
  return html`<div class="setrow"><div class="setlab"><span id=${'ap-' + legend}>${legend}</span>${hint ? html`<p class="muted small">${hint}</p>` : null}</div>
    <div class="setctl"><div class="seg" role="radiogroup" aria-labelledby=${'ap-' + legend} onKeyDown=${(e) => {
      const i = options.findIndex(([v]) => v === value);
      const d = e.key === 'ArrowRight' || e.key === 'ArrowDown' ? 1 : e.key === 'ArrowLeft' || e.key === 'ArrowUp' ? -1 : 0;
      if (!d) return;
      e.preventDefault();
      const n = (i + d + options.length) % options.length;
      onChange(options[n][0]);
      const btns = e.currentTarget.querySelectorAll('[role="radio"]');
      setTimeout(() => btns[n] && btns[n].focus(), 0);
    }}>${options.map(([v, l]) => html`<button key=${v} type="button" role="radio" aria-checked=${value === v ? 'true' : 'false'}
      tabindex=${value === v ? 0 : -1} onClick=${() => onChange(v)}>${l}</button>`)}</div></div></div>`;
}

function Appearance() {
  const theme = useStore(themeMode);
  const density = document.documentElement.getAttribute('data-density') || 'comfortable';
  const motion = document.documentElement.getAttribute('data-motion') || 'system';
  const [, refresh] = useState(0);
  const rerender = () => refresh(n => n + 1);
  const values = { Theme: theme, Density: density, Motion: motion, Landscape: document.documentElement.dataset.landscape || 'on' };
  const [initial, setInitial] = useState(values);
  const [review, setReview] = useState(false);
  const changes = Object.keys(values).filter(key => initial[key] !== values[key]);
  const restore = () => {
    changes.forEach(key => appearance['set' + key](initial[key]));
    setReview(false);
    rerender();
  };
  return html`<section class="sec setgroup" id="g-appearance" aria-labelledby="h-appearance"><h2 id="h-appearance" tabindex="-1">Appearance</h2>
    <div class="landscape appearance-preview">
      <img class="scene" src="/app/scenes/settings.svg" alt="" />
      <strong>Horizon</strong><span>${theme === 'system' ? 'System theme' : theme === 'dark' ? 'Dark mode' : 'Light mode'}</span>
    </div>
    <p class="muted small">Changes apply immediately in this browser.</p>
    <${Choice} legend="Theme" value=${theme} options=${[['system', 'System'], ['light', 'Light'], ['dark', 'Dark']]} onChange=${appearance.setTheme} />
    <${Choice} legend="Density" value=${density} options=${[['comfortable', 'Comfortable'], ['compact', 'Compact']]} onChange=${(v) => { appearance.setDensity(v); rerender(); }} />
    <${Choice} legend="Motion" value=${motion} hint="Reduce turns off animations, including the fireflies."
      options=${[['system', 'System'], ['reduce', 'Reduce'], ['full', 'Full']]} onChange=${(v) => { appearance.setMotion(v); rerender(); }} />
    <${Choice} legend="Landscape" value=${document.documentElement.dataset.landscape || 'on'}
      options=${[['on', 'On'], ['off', 'Off']]} onChange=${v => { appearance.setLandscape(v); rerender(); }} />
    ${changes.length > 0 && html`<button class="h-link" type="button" onClick=${() => setReview(true)}>Review changes<${Icon} name="right" size=${16} /></button>`}
    <${Dialog} open=${review} title="Review changes" className="review-settings" wide onClose=${() => setReview(false)}>
      <h2>Appearance</h2>
      ${changes.map(key => html`<div class="appearance-change" key=${key}><strong>${key}</strong>
        <span>${initial[key]}</span><${Icon} name="arrow" size=${16} /><span>${values[key]}</span></div>`)}
      <p class="muted">These changes apply only in this browser.</p>
      <div class="btnline"><button class="btn primary" type="button" onClick=${() => { setInitial(values); setReview(false); }}>Keep changes</button>
        <button class="btn quiet" type="button" onClick=${restore}>Discard changes</button></div>
    </${Dialog}></section>`;
}

const IDENTITY_KEYS = ['git_author_emails', 'profile.email', 'profile.accounts', 'mcp.jira.account_id'];
function maskOne(v) {
  const s = String(v || '');
  if (!s) return s;
  if (s.indexOf('@') > 0) { const at = s.indexOf('@'); const dom = s.slice(at + 1); const tld = dom.lastIndexOf('.') > 0 ? dom.slice(dom.lastIndexOf('.')) : ''; const loc = s.slice(0, at); return s[0] + '•••' + (loc.length >= 4 ? loc.slice(-1) : '') + '@' + dom[0] + '•••' + tld; }
  return s.length > 10 ? s.slice(0, 4) + '•••' + s.slice(-4) : s[0] + '•••';
}
function masked(key, v) {
  if (IDENTITY_KEYS.indexOf(key) < 0 || v == null) return v;
  if (Array.isArray(v)) return v.map((x) => (x && typeof x === 'object' ? Object.assign({}, x, { id: maskOne(x.id), node_id: undefined }) : maskOne(x)));
  return maskOne(v);
}
function History({ rows, onUndo, busy }) {
  const mine = rows.filter((r) => r.source === 'dashboard' && !r.undo_of && r.kind !== 'action');
  return html`<section class="sec setgroup" id="g-history" aria-labelledby="h-history"><div class="sec-head"><h2 id="h-history" tabindex="-1">Change history</h2><span class="grow"></span>
    <button type="button" class="btn" disabled=${!mine.length || busy} onClick=${onUndo}><${Icon} name="reset" size=${16} />Undo last change</button></div>
    <p class="muted small">Every change from this page, from /cg:setup and from the engine is recorded in settings-history.jsonl in your Chitragupta folder.</p>
    ${rows.length ? html`<${Scroll} label="Change history"><table><caption class="sr">Recent changes</caption>
      <thead><tr><th scope="col">When</th><th scope="col">By</th><th scope="col">Setting</th><th scope="col">Change</th></tr></thead>
      <tbody>${rows.map((r, i) => html`<tr key=${i}><td class="nowrap">${fmtTs(r.at)}</td><td>${r.undo_of ? 'undo' : r.source}</td>
        <td class="mono small">${r.key}</td><td>${r.kind === 'action' ? r.new : show(masked(r.key, r.old)) + ' → ' + show(masked(r.key, r.new))}</td></tr>`)}</tbody></table></${Scroll}>`
      : html`<${Empty} title="No changes recorded yet" icon="settings" />`}</section>`;
}

// The page in four sections, as the daily questions come (identity and scope, connections and capture, worklog
// delivery, appearance), and Other settings for the rest. A server group not named here lands in Other settings, so a
// new group is never out of reach. `#/settings?group=<section or group>` opens a section (and scrolls to the group).
const SECTIONS = [
  { id: 'identity', label: 'Identity and scope', groups: ['profile'], about: 'Who you are and which work counts as yours.' },
  { id: 'connections', label: 'Connections and capture', groups: ['connections', 'capture', 'jira', 'database', 'mcp', 'scheduler', 'push'],
    about: 'What Chitragupta reads, with the repair beside anything that is failing.' },
  { id: 'delivery', label: 'Worklog delivery', groups: ['worklog'], about: 'When and how the evening Jira worklog is composed and sent.' },
  { id: 'appearance', label: 'Appearance', groups: ['appearance', 'dashboard'], about: 'How this dashboard looks and starts.' },
  { id: 'other', label: 'Other settings', groups: null, about: 'Branches, releases, artifacts, models and budget, data, sharing and the locked rules.' },
];
const PAGE_GROUPS = { connections: 'Connection status', mcp: 'MCP status', scheduler: 'Background job', appearance: 'Appearance', history: 'Change history' };

// One row per connection: its state in words and an icon, why, and, only when it is failing, the repair beside it:
// an allowlisted action (Resume capture, Check again, Repair) or a link to the page that fixes it. Optional
// integrations that are switched off are not failures.
export function connectionRows(s, sched) {
  const rows = [];
  const add = (id, name, kind, word, why, fix) => rows.push({ id, name, kind, word, why, fix });
  const hk = (s.hooks || {}).minutes_ago;
  if (s.paused) add('capture', 'Capture', 'warn', 'Paused', 'New work is not recorded until you resume.', { action: 'capture-resume', label: 'Resume capture', done: 'Capture resumed.' });
  else if (hk == null) add('capture', 'Capture', 'bad', 'No events yet', 'No Claude Code session has been captured. Start one in a work repo.', { href: '#/setup', label: 'Open setup' });
  else add('capture', 'Capture', 'ok', 'Recording', 'Last event ' + fmtTs(s.hooks.last_event) + '.');
  const tk = (s.tick || {}).minutes_ago;
  const sst = schedulerState(sched);
  if (sched && sst[0] !== 'ok') {
    add('tick', 'Background job', 'bad', sst[1], sched.detail || 'The job that turns events into your worklog is not registered as setup would write it.',
      { action: 'scheduler-repair', label: 'Repair', done: 'Background job checked and registered.' });
  } else if (tk == null || tk > 15) {
    add('tick', 'Background runs', tk == null ? 'bad' : 'warn', tk == null ? 'Never ran' : 'Late',
      tk == null ? 'No background run has been recorded.' : 'The last run was ' + fmtTs(s.tick.last_tick) + '.', { href: '#/health', label: 'Diagnostics on Health' });
  } else add('tick', 'Background runs', 'ok', 'Running', 'Last run ' + fmtTs(s.tick.last_tick) + '.');
  const mc = s.mcp || {};
  const live = (mc.live && (mc.live.servers || mc.live.rows)) || [];
  (mc.configured || []).forEach((c) => {
    const name = c.role === 'database' ? 'Database MCP' : 'Jira MCP';
    if (!c.enabled) { add('mcp-' + c.role, name, 'off', 'Switched off', 'Optional: your worklog is recorded without it.'); return; }
    const hit = live.find((x) => (x.name || x.server) === c.server) || (mc.servers || []).find((x) => x.server === c.server);
    if (hit && hit.status === 'connected') { add('mcp-' + c.role, name, 'ok', 'Connected', 'Server ' + (c.server || '—') + '.'); return; }
    const st = hit ? String(hit.status || 'unknown') : 'not seen by the last check';
    const why = /sign|auth/i.test(st) ? 'Signed out: sign in again in Claude Code with /mcp, then check again.'
      : !hit || /not listed|missing/i.test(st) ? 'Not found: add it with /cg:setup, then check again.' : 'Connection: ' + st + '.';
    add('mcp-' + c.role, name, 'bad', 'Needs a look', why, { action: 'mcp-check', label: 'Check again', done: 'MCP check done.' });
  });
  const sl = s.slack || {};
  if (sl.send_warning) add('slack', 'Slack worklog', 'bad', 'Failing', sl.send_warning, { href: '#/worklog', label: 'Resend from the Worklog' });
  else if (sl.enabled === false || sl.status === 'not_connected' || !sl.configured) {
    add('slack', 'Slack worklog', 'off', sl.enabled === false ? 'Off' : 'Not connected', 'Optional: the worklog is still written to the daily file. Connect it with /cg:setup.');
  } else add('slack', 'Slack worklog', 'ok', 'Connected', sl.send_at ? 'Sends at ' + sl.send_at + '.' : '');
  const pu = s.push || {};
  if (pu.error) add('push', 'Daily push', 'bad', 'Failing', pu.error, { href: '#/health', label: 'Diagnostics on Health' });
  else if (!pu.remote_set) add('push', 'Daily push', 'off', 'Off', 'No GitHub remote set; everything stays on this machine.');
  else add('push', 'Daily push', 'ok', 'Working', pu.last_push ? 'Last push ' + fmtTs(pu.last_push) + '.' : '');
  const ps = s.personal || {};
  [['git', 'Your commits', ps.git]].concat((ps.hosts || []).map((h, i) => ['host-' + i, 'Your pull requests on ' + h.instance, h])).forEach(([id, name, c]) => {
    if (!c) return;
    if (c.state === 'failing') {
      add(id, name, 'bad', 'Last read failed', (c.why ? c.why + ' ' : '') + 'Earlier results are kept and marked; run /cg:check after fixing the sign-in.',
        { href: '#/profile?section=identity', label: 'Review on Profile' });
    } else if (c.state === 'stale' || c.state === 'partial') add(id, name, 'warn', c.state === 'stale' ? 'Not read recently' : 'Partly read', c.why || 'The next background run reads it again.');
    else if (c.state === 'ok') add(id, name, 'ok', 'Last read worked', '');
  });
  return rows;
}

function ConnectionStatus({ st }) {
  const sched = useApi('/api/scheduler');
  const [busy, setBusy] = useState('');
  const s = st.data;
  if (!s) return html`<p class="muted">Reading the connection status…</p>`;
  const rows = connectionRows(s, sched.data);
  const failing = rows.filter((r) => r.fix);
  const run = (r) => {
    setBusy(r.id);
    runAction(r.fix.action).then(() => { toast(r.fix.done, 'ok'); st.reload(); sched.reload(); }, (e) => toast(e.message, 'bad')).finally(() => setBusy(''));
  };
  return html`<p class="muted small">${failing.length ? (failing.length === 1 ? 'One connection needs' : failing.length + ' connections need') + ' a look; the repair is beside it.' : 'Nothing is failing. Optional integrations may be switched off.'}</p>
    <ul class="conn-list">${rows.map((r) => html`<li key=${r.id} class=${'conn-row' + (r.fix ? ' failing' : '')}>
      <div class="conn-name"><strong id=${'conn-' + r.id}>${r.name}</strong><${Status} kind=${r.kind}>${r.word}</${Status}></div>
      ${r.why ? html`<p class="conn-why">${r.why}</p>` : null}
      ${r.fix ? html`<div class="conn-fix">${r.fix.action
        ? html`<button type="button" class="btn" aria-describedby=${'conn-' + r.id} disabled=${busy === r.id} onClick=${() => run(r)}><${Icon} name="reset" size=${15} />${busy === r.id ? 'Working…' : r.fix.label}</button>`
        : html`<a href=${r.fix.href}>${r.fix.label}<span class="sr"> for ${r.name}</span></a>`}</div>` : null}</li>`)}</ul>
    <${Reveal} label="Database coverage" hint="Saved metadata and missing connections"><${DatabaseCoverage} /></${Reveal}>
    <p class="muted small">Every component's detail and the diagnostics to copy are on <a href="#/health">Health</a>.</p>`;
}

function DatabaseCoverage() {
  const res = useApi('/api/db/workspace');
  return html`<${Load} res=${res} lines=${2}>${w => html`
    <p class="small wrapname">${w.data.environment} · ${w.data.coverage_line}</p>
    ${w.states.map(s => html`<p class="small wrapname" key=${s.id}><strong>${s.title}</strong> ${s.text} ${s.next}</p>`)}
    <a href="#/knowledge?tab=db">Browse saved database evidence</a>
  `}</${Load}>`;
}

function IdentitySummary({ g }) {
  const v = {};
  (g.items || []).forEach((it) => { v[it.key] = it.value; });
  const n = (x) => (Array.isArray(x) ? x.length : 0);
  return html`<p>Review changes to your identity and tracking on the <a href="#/profile">Profile page</a>.</p>
    <dl class="kv identity-kv">
      <dt>Display name</dt><dd>${v['profile.display_name'] || '(not set)'}</dd>
      ${v['profile.role'] ? html`<dt>Role</dt><dd>${v['profile.role']}</dd>` : null}
      ${n(v['profile.technologies']) ? html`<dt>Tech stack</dt><dd>${v['profile.technologies'].join(', ')}</dd>` : null}
      <dt>Profile at session start</dt><dd>${v['profile.session_context'] ? 'On' : 'Off'}</dd>
      <dt>Commit emails</dt><dd>${n(v.git_author_emails) ? plural(n(v.git_author_emails), 'confirmed email') : 'None confirmed yet'}</dd>
      <dt>Accounts</dt><dd>${n(v['profile.accounts']) ? plural(n(v['profile.accounts']), 'confirmed account') : 'None confirmed yet'}</dd>
      <dt>Repositories</dt><dd>${n(v['profile.repos']) ? plural(n(v['profile.repos']), 'selected repository', 'selected repositories') : 'All watched repositories'}</dd>
      <dt>Jira projects</dt><dd>${n(v['profile.jira_projects']) ? v['profile.jira_projects'].join(', ') : 'Use ticket prefixes'}</dd>
      <dt>Time zone</dt><dd>${v['profile.timezone'] || "This machine's zone"}</dd></dl>
    <p class="small identity-links"><a href="#/profile?section=identity">Edit identity</a> · <a href="#/profile?section=scope">Edit scope</a> · <a href="#/profile?section=prefs">Preferences</a> · <a href="#/profile?section=tracking">Tracking</a> · <a href="#/setup">Setup checklist</a></p>`;
}

export function SettingsPage({ route, status: st }) {
  const res = useApi('/api/settings');
  const [pending, setPending] = useState({});
  const [errors, setErrors] = useState({});
  const [review, setReview] = useState(false);
  const [busy, setBusy] = useState(false);
  const want = ((route && route.params) || {}).group || '';
  useEffect(() => { document.title = 'Settings · Chitragupta'; pageKeys.set({}); }, []);
  const d = res.data;
  const items = useMemo(() => {
    const m = {};
    ((d && d.groups) || []).forEach((g) => g.items.forEach((it) => { m[it.key] = it; }));
    return m;
  }, [d]);
  const keys = Object.keys(pending).filter((k) => items[k] && !same(pending[k], items[k].value));
  const set = (k, v) => {
    setPending((p) => Object.assign({}, p, { [k]: v }));
    setErrors((e) => Object.assign({}, e, { [k]: problem(items[k], v) }));
  };
  const local = keys.map((k) => [k, problem(items[k], pending[k])]).filter((x) => x[1]);
  // every group, server and page-made, by id; the sections hold them in order and Other settings takes the rest
  const groups = useMemo(() => {
    const m = {};
    ((d && d.groups) || []).forEach((g) => { m[g.id] = g; });
    Object.keys(PAGE_GROUPS).forEach((id) => { if (!m[id]) m[id] = { id, label: PAGE_GROUPS[id], page: true }; });
    return m;
  }, [d]);
  const sections = useMemo(() => {
    const named = new Set();
    SECTIONS.forEach((x) => (x.groups || []).forEach((id) => named.add(id)));
    return SECTIONS.map((x) => Object.assign({}, x, {
      groups: (x.groups || Object.keys(groups).filter((id) => !named.has(id) && id !== 'history').concat(['history'])).filter((id) => groups[id]) }));
  }, [groups]);
  const sectionOf = (id) => (sections.find((x) => x.id === id) || sections.find((x) => x.groups.indexOf(id) >= 0) || {}).id;
  const cur = want === 'all' ? 'all' : sectionOf(want) || 'identity';
  const section = sections.find((x) => x.id === cur);
  const topic = section && (section.groups.includes(want) ? want : section.groups[0]);
  const focusGroup = (id) => setTimeout(() => {
    const el = document.getElementById(id === 'all' || sections.some((x) => x.id === id) ? 'page-title' : 'g-' + id);
    if (!el) return;
    el.scrollIntoView({ block: 'start' });
    (el.id === 'page-title' ? el : el.querySelector('h2') || el).focus({ preventScroll: true });
  }, 0);
  const pick = (id) => { setParams({ group: id === 'identity' ? '' : id }); focusGroup(id); };
  // a link to one group (a repair link, a refused value) scrolls to that group once the settings have loaded
  useEffect(() => { if (d && want && want !== 'all' && !sections.some((x) => x.id === want)) focusGroup(want); }, [!!d, want]);
  const save = () => {
    setBusy(true);
    const changes = {};
    keys.forEach((k) => { changes[k] = pending[k] === '' ? null : pending[k]; });
    write('PATCH', '/api/settings', { changes }).then((r) => {
      setPending({}); setErrors({}); setReview(false);
      toast('Saved ' + r.changes.length + ' change' + (r.changes.length === 1 ? '' : 's'), 'ok');
      res.reload();
    }, (e) => {
      setReview(false);
      if (e.fields) {
        setErrors(Object.assign({}, errors, e.fields));
        const g = d.groups.find((x) => x.items.some((it) => it.key in e.fields));  // show the refused value's group
        if (g && cur !== 'all') setParams({ group: g.id });
      }
      toast(e.message, 'bad');
    }).finally(() => setBusy(false));
  };
  const undo = () => {
    setBusy(true);
    write('POST', '/api/settings/undo', {}).then(() => { toast('Undid the last change', 'ok'); res.reload(); },
      (e) => toast(e.message, 'bad')).finally(() => setBusy(false));
  };
  const problems = healthIssues(st.data);
  const unsaved = (x) => (x.id === 'all' ? keys.length > 0 : x.groups.some((id) => (groups[id].items || []).some((it) => keys.indexOf(it.key) >= 0)));
  const rail = d ? html`<h2>Sections</h2><ul class="rlist">${sections.concat([{ id: 'all', label: 'All settings', groups: [] }]).map((x) => html`<li key=${x.id}>
    <a href=${'#/settings' + (x.id === 'identity' ? '' : '?group=' + x.id)} aria-current=${cur === x.id ? 'true' : null} onClick=${(e) => { e.preventDefault(); pick(x.id); }}>
      <span class="sw" style=${{ background: unsaved(x) ? 'var(--accent)' : x.id === 'connections' && problems.length ? 'var(--bad)' : 'var(--rule)' }}></span>
      <span><span class="k" style="font-weight:500">${x.label}</span></span>
      <span class="m">${x.id === 'connections' && problems.length ? html`<span class="sr">, </span>${problems.length}<span class="sr"> ${problems.length === 1 ? 'problem' : 'problems'}</span>`
        : unsaved(x) ? html`<span class="sr">, unsaved changes</span>` : ''}</span></a></li>`)}</ul>` : null;
  const settingGroup = (g) => html`<section class="sec setgroup" key=${g.id} id=${'g-' + g.id} aria-labelledby=${'h-' + g.id}>
        <h2 id=${'h-' + g.id} tabindex="-1">${g.label}</h2>
        ${g.items.filter((it) => !it.repo).map((it) => html`<${Item} key=${it.key} it=${it} value=${it.key in pending ? pending[it.key] : it.value}
          onChange=${(v) => set(it.key, v)} err=${errors[it.key]} />`)}
        ${[...new Set(g.items.filter((it) => it.repo).map((it) => it.repo))].map((repo) => {
          const rows = g.items.filter((it) => it.repo === repo);
          const busyRepo = rows.some((it) => keys.indexOf(it.key) >= 0 || errors[it.key]);
          return html`<details class="repobox" key=${repo} open=${busyRepo || null}><summary><h3 id=${'repo-' + repo} class="mono">${repo}</h3>
            ${busyRepo ? html`<span class="small muted">unsaved changes</span>` : null}</summary>
          <div role="group" aria-labelledby=${'repo-' + repo}>${rows.map((it) => html`<${Item} key=${it.key} it=${it} value=${it.key in pending ? pending[it.key] : it.value}
            onChange=${(v) => set(it.key, v)} err=${errors[it.key]} />`)}</div></details>`;
        })}</section>`;
  const pageGroup = (id, body, sub) => html`<section class="sec setgroup" key=${id} id=${'g-' + id} aria-labelledby=${'h-' + id}>
    <h2 id=${'h-' + id} tabindex="-1">${groups[id].label}</h2>${sub ? html`<p class="muted small">${sub}</p>` : null}${body}</section>`;
  const render = (d, id) => {
    const g = groups[id];
    if (id === 'profile') return pageGroup(id, html`<${IdentitySummary} g=${g} />`);
    if (id === 'connections') return pageGroup(id, html`<${ConnectionStatus} st=${st} />`);
    if (id === 'mcp') return pageGroup(id, st.data ? html`<${McpStatusPanel} mc=${st.data.mcp || {}} onChecked=${st.reload} headingLevel=${3} />` : null);
    if (id === 'scheduler') return pageGroup(id, html`<${SchedulerPanel} />`, 'Status and Repair only: setup registers it, uninstall removes it.');
    if (id === 'appearance') return html`<${Appearance} key=${id} />`;
    if (id === 'history') return html`<${History} key=${id} rows=${d.history || []} onUndo=${undo} busy=${busy} />`;
    return g.items ? settingGroup(g) : null;
  };
  return html`<${Desk} rail=${rail} railLabel="Setting sections" className="settings-desk">
    <${PageHead} title="Settings"><a class="h-link" href="#/health"><${Icon} name="health" size=${16} />System health<${Icon} name="right" size=${16} /></a></${PageHead}>
    <p class="sr" aria-live="polite">${keys.length ? keys.length + ' unsaved changes' : ''}</p>
    ${problems.length && cur !== 'connections' ? html`<p class="note settings-alert"><${Icon} name="warn" size=${15} />
      <span>${problems.length === 1 ? 'One thing needs' : problems.length + ' things need'} a look: ${problems.map((p) => p.title).join('; ')}.
      <a href="#/settings?group=connections" onClick=${(e) => { e.preventDefault(); pick('connections'); }}>Repair in Connections and capture</a></span></p>` : null}
    ${section && section.groups.length > 1 ? html`<label class="topic-select">Topic
      <select value=${topic} onChange=${e => pick(e.currentTarget.value)}>
        ${section.groups.map(id => html`<option key=${id} value=${id}>
          ${groups[id].label}${(groups[id].items || []).some(it => errors[it.key]) ? ' · Check value'
            : (groups[id].items || []).some(it => keys.includes(it.key)) ? ' · Unsaved' : ''}</option>`)}
      </select></label>` : null}
    <${Load} res=${res} lines=${5}>${data => cur === 'all'
      ? sections.map(x => x.groups.map(id => render(data, id))) : topic ? render(data, topic) : null}</${Load}>
    ${keys.length ? html`<div class="settings-save" role="region" aria-label="Unsaved changes"><div><strong>${keys.length} unsaved change${keys.length === 1 ? '' : 's'}</strong>
      ${local.length ? html`<button class="btn quiet" type="button" onClick=${() => pick(d.groups.find(g => g.items.some(it => it.key === local[0][0])).id)}>Check invalid value</button>`
        : html`<p class="muted small">Review before saving.</p>`}</div><span class="grow"></span>
      <button type="button" class="btn quiet" onClick=${() => { setPending({}); setErrors({}); }}>Discard</button>
      <button type="button" class="btn primary" disabled=${!!local.length} onClick=${() => setReview(true)}>Review ${keys.length} change${keys.length === 1 ? '' : 's'}</button></div>` : null}
    <${Dialog} open=${review} className="review-settings" title="Review changes" onClose=${() => setReview(false)} wide>
      <p>These settings change when you save. Nothing is saved until then.</p>
      <${Scroll} label="Changes to save"><table><caption class="sr">Changes to save</caption><thead><tr><th scope="col">Setting</th><th scope="col">Now</th><th scope="col">After saving</th></tr></thead>
        <tbody>${keys.map((k) => html`<tr key=${k}><td>${items[k].label}</td><td>${show(items[k].value)}</td><td><strong>${show(pending[k])}</strong></td></tr>`)}</tbody></table></${Scroll}>
      <div class="pagehead-act" style="margin-top:16px;justify-content:flex-end">
        <button type="button" class="btn" onClick=${() => setReview(false)}>Keep editing</button>
        <button type="button" class="btn primary" disabled=${busy} onClick=${save}>${busy ? 'Saving…' : 'Save changes'}</button></div>
    </${Dialog}>
  </${Desk}>`;
}
