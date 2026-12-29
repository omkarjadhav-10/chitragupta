// Session drafts are local to this tab. Review a single form through the profile preview before a settings write.
// The masked profile drives the page. Unmasked records are fetched only to reveal or change an identity.
import { useEffect, useRef, useState } from '/vendor/hooks.module.js';
import { html } from '../lib/html.js';
import { api, useApi, write, runAction, toast, fmtTs, fmtDay, plural } from '../lib/core.js';
import { Icon, Status, Empty, Load, CopyButton, Dialog, TicketLink } from '../lib/ui.js';
import { Desk, pageKeys } from '../lib/shell.js';

const PROVIDERS = [['jira', 'Jira'], ['github', 'GitHub'], ['gitlab', 'GitLab'], ['azure', 'Azure DevOps'], ['bitbucket', 'Bitbucket']];
const PNAME = Object.fromEntries(PROVIDERS);
const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const IDENT = { ok: ['ok', 'Identity confirmed'], unconfigured: ['off', 'Not set up'], partial: ['warn', 'Partly set up'], error: ['bad', 'Problem'] };
const CONN = { ok: ['ok', 'Last read worked'], partial: ['warn', 'Partly read'], stale: ['warn', 'Not read recently'],
  failing: ['bad', 'Last read failed'], never: ['off', 'Not read yet'], off: ['off', 'Switched off'] };
const EMAIL = /^[^\s@]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$/;
const TICKET = /^[A-Z][A-Z0-9]{1,9}-\d{1,7}$/;
const LABEL = {
  'git_author_emails': 'Confirmed commit emails', 'profile.accounts': 'Confirmed accounts', 'profile.display_name': 'Display name',
  'profile.email': 'Primary work email', 'profile.repos': 'Repositories in scope', 'profile.jira_projects': 'Jira projects',
  'profile.focus': 'Current focus', 'profile.role': 'Role', 'profile.technologies': 'Technologies', 'profile.timezone': 'Time zone',
  'profile.working_style': 'Working style', 'profile.session_context': 'Include profile at session start',
  'progress.contribution_minutes': 'Ticket map threshold', 'jira_worklog.workdays': 'Working days', 'profile.tracking_start': 'Tracking starts', 'profile.backfill_days': 'Import history (days)',
  'profile.include_tickets': 'Collaborative tickets', 'profile.celebrations': 'Milestone messages', 'profile.animations': 'Animations',
  'profile.reflection': 'Daily reflection', 'progress.exclude_globs': 'Left out of line counts', 'progress.done_statuses': 'Statuses that mean done',
};
// the drafts each group owns: saving or discarding a group clears exactly these
const ABOUT = ['name', 'role', 'focus', 'tech', 'newTech', 'style', 'session'];
const GROUP_KEYS = {
  identity: [...ABOUT, 'email', 'addEmail', 'acct'],
  scope: ['only', 'sel', 'proj', 'collabKey', 'collabWhy'],
  tracking: [],
  prefs: ['minutes', 'tz', 'days', 'start', 'back', 'c', 'a', 'r', 'g', 's'],
};
const DRAFT_KEY = 'cg-profile-draft';

function words(s) { return String(s || '').split(',').map((x) => x.trim()).filter(Boolean); }
function lines(s) { return String(s || '').split(/\r?\n/).map((x) => x.trim()).filter(Boolean); }
function same(a, b) { return JSON.stringify(a) === JSON.stringify(b); }
// The unmasked profile, fetched only to build a change (the page itself shows masked values unless you ask).
function real() { return api('/api/profile?reveal=1', { fresh: true }); }
// the same identity profile.account_key uses: several accounts may share an instance, the same one twice may not
function akey(a) { return [a.provider, (a.instance || '').toLowerCase().replace(/\/+$/, ''), (a.id || '').trim() || 'login:' + (a.login || '').trim().toLowerCase()].join('|'); }

function readDraft() {
  try { const v = JSON.parse(sessionStorage.getItem(DRAFT_KEY) || '{}'); return v && typeof v === 'object' ? v : {}; } catch (e) { return {}; }
}
function keepDraft(d) {
  try { if (Object.keys(d).length) sessionStorage.setItem(DRAFT_KEY, JSON.stringify(d)); else sessionStorage.removeItem(DRAFT_KEY); } catch (e) { /* private window */ }
}

function Badge({ map, s }) {
  const x = map[s] || map.unconfigured || map.never;
  return html`<${Status} kind=${x[0]} quiet>${x[1]}</${Status}>`;
}

function sourceDetail(s) {
  const read = s.connection?.why || '';
  return s.why.toLowerCase().includes(read.toLowerCase().replace(/\.$/, '')) ? s.why : s.why + ' ' + read;
}

function Group({ id, title, sub, dirty, children, onDiscard }) {
  return html`<section class=${'pfgroup pf-' + id} aria-labelledby=${'pf-' + id} id=${'pfs-' + id}>
    <div class="pfgroup-head"><h2 class=${id === 'identity' ? 'sr' : ''} id=${'pf-' + id} tabindex="-1">${title}</h2>
      ${dirty ? html`<span class="pfdirty" role="status"><${Icon} name="wait" size=${14} />Unsaved changes
        <button type="button" class="btn quiet small" onClick=${onDiscard}>Discard</button></span>` : null}</div>
    ${sub ? html`<p class="sub">${sub}</p>` : null}${children}</section>`;
}

function Sub({ id, title, sub, hint, icon, children }) {
  if (!icon) return html`<section class="pf-section" id=${'pfs-' + id}>
    <h3>${title}</h3>${sub ? html`<p class="muted small">${sub}</p>` : null}${children}</section>`;
  return html`<details class="reveal pf-part" id=${'pfs-' + id}>
    <summary><${Icon} name=${icon} size=${18} /><span>${title}${hint ? html`<small>${hint}</small>` : null}</span></summary>
    <div class="reveal-body">${sub ? html`<p class="muted small">${sub}</p>` : null}${children}</div></details>`;
}

function Row({ id, label, help, err, children }) {
  return html`<div class="setrow"><div class="setlab"><label for=${id}>${label}</label>${help ? html`<p class="muted small" id=${id + '-help'}>${help}</p>` : null}</div>
    <div class="setctl">${children}${err ? html`<p class="field-err" role="alert"><${Icon} name="bad" size=${14} />${err}</p>` : null}</div></div>`;
}

function Err({ e }) { return e ? html`<p class="field-err" role="alert"><${Icon} name="bad" size=${14} />${e}</p>` : null; }

// ------------------------------------------------------------------ the review step: effect first, then save
function Effect({ p }) {
  const out = [];
  const add = (cond, text) => { if (cond) out.push(text); };
  const acct = (a) => (PNAME[a.provider] || a.provider) + ' ' + (a.instance || '') + ' ' + (a.login || a.id);
  add(p.aliases.added.length, 'Commit emails added: ' + p.aliases.added.join(', '));
  add(p.aliases.removed.length, 'Commit emails removed: ' + p.aliases.removed.join(', '));
  add(p.accounts.added.length, 'Accounts added: ' + p.accounts.added.map(acct).join('; '));
  add(p.accounts.removed.length, 'Accounts removed: ' + p.accounts.removed.map(acct).join('; '));
  add(p.repos.added.length, 'Repositories entering your scope: ' + p.repos.added.join(', '));
  add(p.repos.removed.length, 'Repositories leaving your scope: ' + p.repos.removed.join(', '));
  add(p.tickets.entering.length, 'Tickets that become yours: ' + p.tickets.entering.join(', '));
  add(p.tickets.leaving.length, 'Tickets no longer yours: ' + p.tickets.leaving.join(', '));
  add(p.leaving.commits || p.leaving.prs, 'Counted now and leaving: ' + plural(p.leaving.commits, 'commit') + ', ' + plural(p.leaving.prs, 'PR') + '.');
  return html`<ul class="pfeffect">${out.map((t, i) => html`<li key=${'e' + i}>${t}</li>`)}${p.notes.map((t, i) => html`<li key=${'n' + i}>${t}</li>`)}
    ${!out.length && !p.notes.length ? html`<li>Nothing that counts as yours changes.</li>` : null}</ul>`;
}

// Show the exact values for preferences and project keys. Identity additions/removals are masked by Effect.
function ChangeList({ changes }) {
  const rows = Object.entries(changes).filter(([key]) => !['profile.accounts', 'git_author_emails', 'profile.email',
    'profile.include_tickets', 'profile.repos'].includes(key));
  const format = x => typeof x === 'boolean' ? (x ? 'On' : 'Off')
    : (Array.isArray(x) ? x.join(', ') : String(x).trim()) || 'Default';
  if (!rows.length) return null;
  return html`<dl class="pf-changes">${rows.map(([key, x]) => html`<div key=${key}>
    <dt>${LABEL[key] || key}</dt><dd>${format(x)}</dd></div>`)}</dl>`;
}

function Review({ pending, onClose, onSaved, setErrs }) {
  const [prev, setPrev] = useState(null);
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    setPrev(null); setErr('');
    if (!pending) return;
    let active = true;
    api('/api/profile/preview?changes=' + encodeURIComponent(JSON.stringify(pending.changes)), { fresh: true })
      .then((p) => {
        if (!active) return;
        setPrev(p);
        if (p.fields) setErrs(p.fields);
      }, (e) => { if (active) setErr(e.message); });
    return () => { active = false; };
  }, [pending]);
  const save = () => {
    setBusy(true);
    write('PATCH', '/api/settings', { changes: pending.changes }).then((r) => {
      toast('Profile changes saved', 'ok');
      setErrs({});
      onSaved(pending, r);
    }, (e) => {
      if (e.fields) { setErrs(e.fields); setPrev({ ok: false, fields: e.fields }); }
      toast('Not saved: ' + e.message, 'bad');
    }).finally(() => setBusy(false));
  };
  const fields = prev && prev.ok === false ? prev.fields || {} : null;
  return html`<${Dialog} open=${!!pending} title=${pending ? pending.title : ''} onClose=${onClose}>
    ${pending ? html`<div class="pfreview">
      ${err ? html`<p class="field-err" role="alert"><${Icon} name="bad" size=${14} />${err}</p>`
        : !prev ? html`<p class="muted" aria-live="polite">Working out what this changes…</p>`
          : fields ? html`<div role="alert"><p><strong>Not saved: some values aren't allowed.</strong> Your edits are kept; fix them and review again.</p>
            <ul class="pfeffect">${Object.keys(fields).map((k) => html`<li key=${k}>${LABEL[k] || k}: ${fields[k]}</li>`)}</ul></div>`
            : html`<h3 class="small">What this changes</h3><${ChangeList} changes=${pending.changes} /><${Effect} p=${prev} />
              ${pending.keys.some(k => ABOUT.includes(k)) || prev.signature_changes ? html`<${Context} text=${prev.context} enabled=${prev.session_context} draft />` : null}`}
      <div class="btnline"><button type="button" class="btn primary" disabled=${busy || !prev?.ok || !!err} onClick=${save}>${busy ? 'Saving…' : 'Save these changes'}</button>
        <button type="button" class="btn" onClick=${onClose}>Back to editing</button></div></div>` : null}
  </${Dialog}>`;
}

// ------------------------------------------------------------------ identity
function ProfileHeader({ d }) {
  const sv = d.values, name = d.display_name;
  const initials = name.split(/\s+/).filter(Boolean).slice(0, 2).map(w => Array.from(w)[0]).join('').toUpperCase();
  const tech = sv['profile.technologies'];
  const days = sv['jira_worklog.workdays'];
  const week = same(days, DAYS.slice(0, 5)) ? 'Mon – Fri' : same(days, DAYS) ? 'Every day' : days.join(', ');
  return html`<header class="pf-banner">
    <div class="pf-avatar" aria-hidden="true">${initials || html`<${Icon} name="api" size=${38} />`}</div>
    <div class="pf-summary">
      <div class="pf-overline">Developer profile</div>
      <h1 id="page-title" tabindex="-1">${name || 'Your profile'}</h1>
      <div class="pf-meta">
        ${sv['profile.role'] ? html`<strong>${sv['profile.role']}</strong>` : null}
        <span><${Icon} name="wait" size=${15} />${d.status.timezone.state === 'ok' && sv['profile.timezone'] || 'Local time'}</span>
        <span><${Icon} name="timesheet" size=${15} />${week}</span>
      </div>
      ${tech.length ? html`<div class="pf-stack">${tech.slice(0, 6).map((t, i) => html`<span key=${i}>${t}</span>`)}
        ${tech.length > 6 ? html`<span>+${tech.length - 6}</span>` : null}</div>` : null}
    </div>
  </header>`;
}

function Context({ text, enabled, draft }) {
  return html`<div class="pf-context">
    <div class="pf-heading"><h3><${Icon} name="chat" />${draft ? 'Session preview' : 'Saved session context'}</h3>
      ${text ? html`<${CopyButton} text=${text} label="Copy" what="session context" />` : null}</div>
    ${text ? html`<p class="pf-line">${text}</p>` : null}
    <p class="muted small">${!enabled ? 'Automatic sharing with Claude Code is off. You can still copy this summary.'
      : !text ? 'Add a role, focus or technology to give Claude Code context for new sessions.'
        : 'The next background run prepares this summary for new Claude Code sessions.'}</p>
  </div>`;
}

// Include unfinished text when reviewing, even when the developer skipped Enter. Old drafts used a comma list.
function technologies(tags, input) {
  const out = [...tags];
  for (const t of input.split(/[,\n]/).map(x => x.trim()).filter(Boolean)) {
    if (!out.some(v => v.toLowerCase() === t.toLowerCase())) out.push(t);
  }
  return out;
}

function StackEditor({ tags, input, put, error }) {
  const field = useRef(null);
  const commit = () => {
    if (!input.trim()) return;
    put('tech', technologies(tags, input));
    put('newTech', '');
    field.current.focus();
  };
  return html`<div class="pf-field">
    <label for="pf-tech">Tech stack</label>
    <div class="pf-tags">
      ${tags.map((t, i) => html`<button type="button" key=${i} aria-label=${'Remove ' + t} onClick=${() => {
        put('tech', tags.filter((_, n) => n !== i)); field.current.focus();
      }}>${t}<${Icon} name="close" size=${14} /></button>`)}
      <input id="pf-tech" ref=${field} type="text" placeholder=${tags.length ? 'Add a technology' : 'Python, TypeScript, PostgreSQL'}
        aria-describedby="pf-tech-help" autocomplete="off" spellcheck="false" value=${input}
        onInput=${e => put('newTech', e.currentTarget.value)}
        onKeyDown=${e => {
          if (!e.isComposing && (e.key === 'Enter' || e.key === ',')) { e.preventDefault(); commit(); }
        }} />
      <button type="button" class="btn quiet icon" disabled=${!input.trim()} aria-label="Add technology" onClick=${commit}><${Icon} name="plus" /></button>
    </div>
    <div class="muted small" id="pf-tech-help">Press Enter or use commas. The summary includes up to eight.</div>
    <${Err} e=${error} />
  </div>`;
}

function About({ d, v, put, propose, errs }) {
  const sv = d.values;
  const { name, role, focus, style, tech, newTech: input, session } = v;
  const tags = Array.isArray(tech) ? tech : words(tech);
  const values = { 'profile.display_name': name.trim(), 'profile.role': role.trim(), 'profile.focus': focus,
    'profile.working_style': style, 'profile.technologies': technologies(tags, input), 'profile.session_context': session };
  const changes = Object.fromEntries(Object.entries(values).filter(([k, x]) => !same(x, sv[k])));
  const submit = (e) => {
    e.preventDefault();
    if (Object.keys(changes).length) propose('Review developer profile', changes, ABOUT);
  };
  return html`<form class="pf-card pf-about" onSubmit=${submit}>
    <h2>About you</h2>
    <div class="pf-pair">
      <${Row} id="pf-name" label="Display name" err=${errs['profile.display_name']}>
        <input id="pf-name" type="text" maxlength="80" placeholder="Your name" value=${name} onInput=${e => put('name', e.currentTarget.value)} /></${Row}>
      <${Row} id="pf-role" label="Role" err=${errs['profile.role']}>
        <input id="pf-role" type="text" maxlength="80" placeholder="Backend developer" value=${role} onInput=${e => put('role', e.currentTarget.value)} /></${Row}>
    </div>
    <${StackEditor} tags=${tags} input=${input} put=${put} error=${errs['profile.technologies']} />
    <div class="pf-field">
      <label for="pf-focus">Current focus <small>${focus.length} / 400</small></label>
      <textarea id="pf-focus" maxlength="400" rows="2" aria-describedby="pf-focus-help" placeholder="What are you building or learning right now?" value=${focus} onInput=${e => put('focus', e.currentTarget.value)}></textarea>
      <span class="muted small" id="pf-focus-help">Focus and tech stack help prioritize topics in <a href="#/knowledge">Knowledge</a>.</span>
      <${Err} e=${errs['profile.focus']} />
    </div>
    <div class="pf-field">
      <label for="pf-style">Working style <small>${style.length} / 160</small></label>
      <textarea id="pf-style" maxlength="160" rows="2" placeholder="Start with a failing test. Explain trade-offs before refactoring." value=${style} onInput=${e => put('style', e.currentTarget.value)}></textarea>
      <div class="pf-examples">${[['Test first', 'Start with a failing test.'], ['Small changes', 'Keep changes small and focused.'],
        ['Trade-offs', 'Explain trade-offs before refactoring.']].map(([label, line]) => {
        const next = [style.trim(), line].filter(Boolean).join(' ');
        return html`<button type="button" class="btn quiet" key=${label} title=${line}
          disabled=${style.includes(line) || next.length > 160} onClick=${() => put('style', next)}>
          <${Icon} name=${style.includes(line) ? 'check' : 'plus'} size=${14} />${label}</button>`;
      })}</div>
      <${Err} e=${errs['profile.working_style']} />
    </div>
    <label class="check"><input type="checkbox" checked=${session} onChange=${e => put('session', e.currentTarget.checked)} />Include my profile when Claude Code starts a session</label>
    <div class="btnline"><button type="submit" class="btn primary" disabled=${!Object.keys(changes).length}>Review changes <${Icon} name="arrow" size=${16} /></button></div>
  </form>`;
}

function IdentityGroup({ d, show, v, put, propose, errs, dirty, discard, onFound, reveal, toggle }) {
  const st = d.status;
  const { email, addEmail: add, acct: f } = v;
  const submit = (e) => {
    e.preventDefault();
    if (email.trim()) propose('Change primary email', { 'profile.email': email.trim() }, ['email']);
  };
  const current = () => real().then(r => {
    if (r.status.signature !== st.signature) throw new Error('Your identities changed. Refresh and try again.');
    return r;
  });
  const removeAlias = (i) => propose('Remove a commit email', current().then((r) => ({ git_author_emails: r.aliases.filter((_, j) => j !== i) })), []);
  const addAlias = (e) => {
    e.preventDefault();
    const x = add.trim();
    if (!EMAIL.test(x)) { toast('Use an email address such as developer@acme.test.', 'bad'); return; }
    propose('Add a commit email', real().then((r) => ({ git_author_emails: r.aliases.concat([x]) })), ['addEmail']);
  };
  const removeAcct = (a) => propose('Remove an account', current().then((r) => {
    const raw = r.accounts_raw || [];
    // Match the exact row even when several accounts on this host have no login and identical masked IDs.
    const m = r.accounts[show.accounts.indexOf(a)];
    const target = m ? raw.find((x) => akey(x) === akey(m)) : null;
    if (!target) throw new Error('That account changed; reload the page.');
    return { 'profile.accounts': raw.filter((x) => akey(x) !== akey(target)) };
  }), []);
  const addAcct = (e) => {
    e.preventDefault();
    const n = { provider: f.provider, instance: f.instance.trim().toLowerCase(), id: f.id.trim(), login: f.login.trim(), source: 'entered on the Profile page', confirmed_at: new Date().toISOString() };
    if (!n.instance || !(n.id || n.login)) { toast('Give the instance and the account id or login.', 'bad'); return; }
    // added next to your other accounts on that instance; only the very same account is replaced
    propose('Add an account', real().then((r) => ({ 'profile.accounts': (r.accounts_raw || []).filter((x) => akey(x) !== akey(n)).concat([n]) })), ['acct']);
  };
  const accts = (prov, inst) => show.accounts.filter((a) => a.provider === prov && (prov === 'jira' || a.instance === inst));
  const rows = [{ key: 'git', name: 'Git commits', s: st.git, who: plural(st.git.aliases || 0, 'confirmed email'), list: [] },
    { key: 'jira', name: 'Jira', s: st.jira, list: accts('jira') }]
    .concat((st.hosts || []).map((h) => ({ key: h.provider + h.instance, name: (PNAME[h.provider] || h.provider) + ' · ' + h.instance, s: h, list: accts(h.provider, h.instance) })));
  // Keep manually added accounts manageable even if no watched repository uses that host.
  for (const a of show.accounts) {
    if (!rows.some(r => r.list.includes(a))) {
      rows.push({ key: a.provider + a.instance, name: (PNAME[a.provider] || a.provider) + ' · ' + a.instance,
        list: accts(a.provider, a.instance), s: { state: 'ok', why: 'No repository in scope uses this host.' } });
    }
  }
  const suggestions = (show.candidates?.candidates || []).filter(x => !x.confirmed && !x.bot);
  return html`<${Group} id="identity" title="Identity" dirty=${dirty} onDiscard=${discard}>
    <div class="pf-grid">
      <${About} d=${d} v=${v} put=${put} propose=${propose} errs=${errs} />
      <div class="pf-side">
        <section class="pf-card pf-connections">
          <div class="pf-heading"><h2>Work identity</h2>
            <button type="button" class="btn quiet" aria-pressed=${reveal ? 'true' : 'false'} onClick=${toggle}
              aria-label=${reveal ? 'Hide emails and ids' : 'Show emails and ids'}>
              <${Icon} name=${reveal ? 'off' : 'eye'} size=${16} />${reveal ? 'Hide' : 'Reveal'}</button>
          </div>
          <${Sub} id="primary" icon="mail" title="Primary email" hint=${show.email || 'Add your work email'} sub="Used for Jira lookups. Confirm commit emails separately.">
            <form onSubmit=${submit}>
              <label class="sr" for="pf-email">Primary work email</label>
              <input id="pf-email" type="email" autocomplete="off" required spellcheck="false" placeholder=${d.email ? 'New work email' : 'developer@acme.test'}
                value=${email} onInput=${e => put('email', e.currentTarget.value)} />
              <${Err} e=${errs['profile.email']} />
              <div class="btnline"><button type="submit" class="btn">Review email</button>
              ${d.email ? html`<button type="button" class="btn quiet" onClick=${() => propose('Remove the primary email', { 'profile.email': '' }, [])}>Remove</button>` : null}</div>
            </form>
          </${Sub}>
          <${Sub} id="emails" icon="branch" title="Commit emails" hint=${show.aliases.length ? show.aliases.length + ' confirmed' : 'Confirm an author email'}
            sub="Only commits authored with one of these exact addresses count.">
            ${show.aliases.length ? html`<ul class="other-list pflist">${show.aliases.map((e, i) => html`<li key=${i}><span class="mono wrap">${e}</span>
              <button type="button" class="btn quiet" onClick=${() => removeAlias(i)} aria-label=${'Remove commit email ' + e}>Remove</button></li>`)}</ul>`
              : html`<p class="note">No commit email is confirmed, so no commit is counted as yours. Confirm a suggestion below or add one.</p>`}
            <${Err} e=${errs.git_author_emails} />
            <form class="btnline pfadd" onSubmit=${addAlias}><label class="sr" for="pf-add-email">Add a commit email</label>
              <input id="pf-add-email" type="email" autocomplete="off" spellcheck="false" placeholder="Add an email you commit with" value=${add} onInput=${(e) => put('addEmail', e.currentTarget.value)} />
              <button type="submit" class="btn">Review adding it</button></form>
            <p class="muted small">Dots and plus tags matter. Bot and service addresses are excluded.</p></${Sub}>
          <${Sub} id="accounts" icon="plug" title="Provider accounts"
            hint=${show.accounts.length ? show.accounts.length + ' confirmed' : 'Add Jira or a Git host'}
            sub="Identity tells you whose work counts. The last read shows whether collection worked.">
            <ul class="acctlist">${rows.map((r) => { const c = r.s.connection || {}; return html`<li key=${r.key}>
              <div class="acct-h"><strong>${r.name}</strong><span class="acct-b"><${Badge} map=${IDENT} s=${r.s.state} /><${Badge} map=${CONN} s=${c.state} /></span></div>
              ${r.who ? html`<p class="small">${r.who}</p>` : r.list.length ? html`<ul class="acct-ids">${r.list.map((a, i) => html`<li key=${i}><span class="mono wrap">${[a.login, a.id].filter(Boolean).join(' · ')}</span>${a.provider === 'jira' && a.instance ? html`<span class="small wrap">${a.instance}</span>` : null}
                  <span class="muted small">${a.legacy ? 'from the older mcp.jira.account_id setting' : a.source || ''}</span>
                  ${a.legacy ? null : html`<button type="button" class="btn quiet" onClick=${() => removeAcct(a)} aria-label=${'Remove the ' + r.name + ' account ' + (a.login || a.id)}>Remove</button>`}</li>`)}</ul>`
                : html`<p class="small muted">None confirmed.</p>`}
              <p class="small muted">${sourceDetail(r.s)}</p></li>`; })}</ul>
            <${Err} e=${errs['profile.accounts']} />
            <details class="more" open=${!!(f.instance || f.id || f.login)}><summary>Add an account by hand</summary>
              <form class="pfacct" onSubmit=${addAcct}>
                <label class="field">Provider<select value=${f.provider} onChange=${(e) => put('acct', Object.assign({}, f, { provider: e.currentTarget.value }))}>
                  ${PROVIDERS.map((p) => html`<option key=${p[0]} value=${p[0]}>${p[1]}</option>`)}</select></label>
                <label class="field">Instance<input type="text" spellcheck="false" placeholder="github.com or acme.atlassian.net" value=${f.instance} onInput=${(e) => put('acct', Object.assign({}, f, { instance: e.currentTarget.value }))} /></label>
                <label class="field">Account id (preferred)<input type="text" spellcheck="false" value=${f.id} onInput=${(e) => put('acct', Object.assign({}, f, { id: e.currentTarget.value }))} /></label>
                <label class="field">Login or sign-in name<input type="text" spellcheck="false" value=${f.login} onInput=${(e) => put('acct', Object.assign({}, f, { login: e.currentTarget.value }))} /></label>
                <div class="btnline"><button type="submit" class="btn">Review adding the account</button></div></form>
              <p class="muted small">You can add multiple accounts on one instance. Use a stable ID when available. Keep tokens and passwords out of your profile.</p></details></${Sub}>
          <${Suggestions} count=${suggestions.length} show=${show} propose=${propose} onFound=${onFound} />
        </section>
        <${Context} text=${d.context} enabled=${d.values['profile.session_context']} />
      </div>
    </div>
  </${Group}>`;
}

function Suggestions({ count, show, propose, onFound }) {
  const c = show.candidates || { candidates: [], errors: {} };
  const [busy, setBusy] = useState('');
  const find = (what, body) => {
    setBusy(what);
    runAction('profile-discover', body).then((r) => {
      if (!r.ok) toast('Not looked up: ' + r.skipped, 'info');
      else toast(plural(r.candidates, 'suggestion') + (Object.keys(r.errors || {}).length ? '; some sources failed' : ''), 'ok');
      onFound();
    }, (e) => toast(e.message, 'bad')).finally(() => setBusy(''));
  };
  const confirm = (x) => propose(x.kind === 'email' ? 'Confirm a commit email' : 'Confirm an account', real().then((r) => {
    const got = ((r.candidates || {}).candidates || []).find((y) => y.cid === x.cid);
    if (!got) throw new Error('That suggestion is gone; look again.');
    if (got.kind === 'email') return { git_author_emails: r.aliases.concat([got.value]) };
    const n = { provider: got.provider, instance: got.instance, id: got.id || '', login: got.login || '', source: got.source || '', confirmed_at: new Date().toISOString() };
    if (got.node_id) n.node_id = got.node_id;
    return { 'profile.accounts': (r.accounts_raw || []).filter((a) => akey(a) !== akey(n)).concat([n]) };
  }), []);
  const errs = Object.keys(c.errors || {});
  return html`<${Sub} id="suggestions" icon="search" title="Identity suggestions" hint=${count ? count + ' to review' : 'Check Git and Jira'} sub="Only confirm identities that belong to you.">
    <div class="btnline">
      <button type="button" class="btn" disabled=${!!busy} onClick=${() => find('git', {})}><${Icon} name="reset" size=${15} />${busy === 'git' ? 'Looking…' : 'Check git config again'}</button>
      <button type="button" class="btn" disabled=${!!busy} onClick=${() => find('hosts', { hosts: true })}><${Icon} name="search" size=${15} />${busy === 'hosts' ? 'Asking the Git host tools…' : 'Find my Git host accounts'}</button>
      <button type="button" class="btn" disabled=${!!busy} onClick=${() => find('jira', { jira: true })}><${Icon} name="search" size=${15} />${busy === 'jira' ? 'Asking Jira…' : 'Look up my Jira account'}</button></div>
    <p class="muted small">Git hosts use the signed-in CLI account. Jira looks up your primary email within the daily MCP budget.${c.at ? ' Last looked: ' + fmtTs(c.at) + '.' : ''}</p>
    ${c.candidates.length ? html`<ul class="acctlist cands">${c.candidates.map((x) => html`<li key=${x.cid}>
        <div class="acct-h"><span>${x.kind === 'email' ? html`<span class="mono wrap">${x.value}</span>` : html`${PNAME[x.provider] || x.provider} · ${x.instance} · <span class="mono wrap">${x.login || x.id}</span>${x.handle ? html` <span class="muted small">(${x.handle})</span>` : null}`}</span>
          <span>${x.confirmed ? html`<${Status} kind="ok" quiet>Confirmed</${Status}>` : x.bot ? html`<${Status} kind="off" quiet>Bot or service identity: can't be yours</${Status}>`
            : html`<button type="button" class="btn" onClick=${() => confirm(x)} aria-label=${'Review confirming ' + (x.kind === 'email' ? x.value : (x.login || x.id) + ' on ' + x.instance)}>Review and confirm</button>`}</span></div>
        <p class="small muted">From ${x.source}</p></li>`)}</ul>`
      : html`<${Empty} title="No suggestions yet" icon="search">Check git config, or find your Git host accounts. You can also add emails and accounts by hand above.</${Empty}>`}
    ${errs.length ? html`<p class="small"><${Status} kind="warn" quiet>Couldn't look:</${Status}> ${errs.map((k) => k + ': ' + c.errors[k]).join('; ')}</p>` : null}</${Sub}>`;
}

// ------------------------------------------------------------------ scope
function ScopeGroup({ d, v, saved, put, propose, errs, dirty, discard }) {
  const sv = d.values;
  const { only, sel, proj, collabKey: ck, collabWhy: cw } = v;
  const [filter, setFilter] = useState('');
  const matches = d.watched_repos.filter(r => r.path.toLowerCase().includes(filter.trim().toLowerCase()));
  const toggleMatches = (checked) => {
    const paths = new Set(matches.map(r => r.path));
    put('sel', checked ? [...new Set([...sel, ...paths])] : sel.filter(p => !paths.has(p)));
  };
  const cur = sv['profile.include_tickets'] || {};
  const submit = (e) => {
    e.preventDefault();
    const ch = {};
    const repos = only ? sel : [];
    // A Jira-only edit must preserve the saved path spelling and any temporarily unwatched repositories.
    if (only !== d.status.scope.selected || (only && !same([...sel].sort(), [...saved.sel].sort()))) ch['profile.repos'] = repos;
    const p = words(proj).map((x) => x.toUpperCase());
    if (!same(p, sv['profile.jira_projects'] || [])) ch['profile.jira_projects'] = p;
    if (only && !repos.length && 'profile.repos' in ch) { toast('Pick at least one repository, or track every watched one.', 'bad'); return; }
    if (!Object.keys(ch).length) { toast('Nothing changed in your repositories or projects.', 'info'); return; }
    propose('Change your repositories and projects', ch, ['only', 'sel', 'proj']);
  };
  const include = (e) => {
    e.preventDefault();
    const k = ck.trim().toUpperCase();
    if (!TICKET.test(k) || !cw.trim()) { toast('Give a ticket key such as ABC-1001 and why it counts as yours.', 'bad'); return; }
    propose(cur[k] ? 'Change the reason for ' + k : 'Include a collaborative ticket', { 'profile.include_tickets': Object.assign({}, cur, { [k]: cw.trim() }) }, ['collabKey', 'collabWhy']);
  };
  const stop = (k) => { const n = Object.assign({}, cur); delete n[k]; propose('Stop including ' + k, { 'profile.include_tickets': n }, []); };
  const keys = Object.keys(cur).sort();
  return html`<${Group} id="scope" title="Work scope" sub="Choose which repositories and projects contribute to your worklog." dirty=${dirty} onDiscard=${discard}>
    <form onSubmit=${submit}>
      <fieldset class="pfscope"><legend>Repositories</legend>
        <label class="check"><input type="radio" name="pf-scope" checked=${!only} onChange=${() => put('only', false)} />Every watched repository (${d.watched_repos.length})</label>
        <label class="check"><input type="radio" name="pf-scope" checked=${only} onChange=${() => put('only', true)} />Only the ones I pick</label>
        ${!d.watched_repos.length ? html`<p class="note">No watched repositories yet. Add one through <code>/cg:setup</code>.</p>` : null}
        ${only && d.status.scope.missing.length ? html`<p class="note">No longer watched: ${d.status.scope.missing.join(', ')}. Changing your repository selection drops these paths.</p>` : null}
        ${only && d.watched_repos.length ? html`<div class="pf-filter">
          <input type="search" aria-label="Filter repositories" placeholder="Filter by name or path" value=${filter} onInput=${e => setFilter(e.currentTarget.value)} />
          <span class="small muted" role="status">${matches.length} shown · ${sel.length} selected</span>
          <button type="button" class="btn quiet" disabled=${!matches.length} onClick=${() => toggleMatches(true)}>Select shown</button>
          <button type="button" class="btn quiet" disabled=${!matches.length} onClick=${() => toggleMatches(false)}>Clear shown</button>
        </div>
        <div class="pfrepos">${matches.map(r => html`<label class="check" key=${r.path}><input type="checkbox" checked=${sel.includes(r.path)}
          onChange=${e => put('sel', e.currentTarget.checked ? sel.concat([r.path]) : sel.filter(x => x !== r.path))} /><span>${r.name} <span class="muted small mono wrap">${r.path}</span></span></label>`)}
          ${!matches.length ? html`<p class="muted small">No repositories match this filter.</p>` : null}
        </div>` : null}
        <${Err} e=${errs['profile.repos']} /></fieldset>
      <${Row} id="pf-proj" label="Jira projects" help=${'Enter comma-separated keys or leave blank to use your ticket prefixes (' + (d.ticket_prefixes.join(', ') || 'none') + ').'} err=${errs['profile.jira_projects']}>
        <input id="pf-proj" type="text" spellcheck="false" value=${proj} onInput=${(e) => put('proj', e.currentTarget.value)} /></${Row}>
      <div class="btnline"><button type="submit" class="btn primary">Review repositories and projects</button></div></form>
    <${Sub} id="collab" title="Collaborative tickets" sub="Include a ticket assigned to someone else and explain your part. Only your own activity counts.">
      ${keys.length ? html`<ul class="other-list pflist">${keys.map((k) => html`<li key=${k}><span><${TicketLink} k=${k} /> <span class="muted small">${cur[k]}</span></span>
        <button type="button" class="btn quiet" aria-label=${'Edit reason for ' + k} onClick=${() => {
          put('collabKey', k); put('collabWhy', cur[k]); document.getElementById('pf-reason').focus();
        }}>Edit reason</button>
        <button type="button" class="btn quiet" onClick=${() => stop(k)} aria-label=${'Stop including ' + k}>Remove</button></li>`)}</ul>` : html`<p class="muted small">None. Tickets assigned to someone else are not yours just because they are on the same board.</p>`}
      <${Err} e=${errs['profile.include_tickets']} />
      <form class="pfacct" onSubmit=${include}>
        <label class="field">Ticket<input type="text" spellcheck="false" placeholder="ABC-1001" value=${ck} onInput=${(e) => put('collabKey', e.currentTarget.value)} /></label>
        <label class="field">Why it counts as yours<input id="pf-reason" type="text" maxlength="120" value=${cw} onInput=${(e) => put('collabWhy', e.currentTarget.value)} /></label>
        <div class="btnline"><button type="submit" class="btn">${cur[ck.trim().toUpperCase()] ? 'Review reason' : 'Review including it'}</button></div></form></${Sub}>
  </${Group}>`;
}

// ------------------------------------------------------------------ preferences and tracking
function PrefsGroup({ d, v, draft, put, propose, errs, dirty, discard }) {
  const sv = d.values;
  const { minutes, tz, days, start, back, c, a, r, g, s } = v;
  const submit = (e) => {
    e.preventDefault();
    const ch = {};
    if (Number(minutes) !== sv['progress.contribution_minutes']) ch['progress.contribution_minutes'] = Number(minutes);
    if (tz.trim() !== (sv['profile.timezone'] || '')) ch['profile.timezone'] = tz.trim();
    if (!same(days, sv['jira_worklog.workdays'] || [])) ch['jira_worklog.workdays'] = days;
    if (start !== (sv['profile.tracking_start'] || '')) ch['profile.tracking_start'] = start;
    if (Number(back) !== sv['profile.backfill_days']) ch['profile.backfill_days'] = Number(back);
    if (c !== sv['profile.celebrations']) ch['profile.celebrations'] = c;
    if (a !== sv['profile.animations']) ch['profile.animations'] = a;
    if (r !== sv['profile.reflection']) ch['profile.reflection'] = r;
    if (!same(lines(g), sv['progress.exclude_globs'] || [])) ch['progress.exclude_globs'] = lines(g);
    if (!same(words(s), sv['progress.done_statuses'] || [])) ch['progress.done_statuses'] = words(s);
    if (!Object.keys(ch).length) { toast('Nothing changed in your preferences.', 'info'); return; }
    propose('Change preferences and tracking', ch, GROUP_KEYS.prefs);
  };
  return html`<${Group} id="prefs" title="Preferences" sub="Set your workweek, history window and progress display." dirty=${dirty} onDiscard=${discard}>
    <form onSubmit=${submit}>
      <${Sub} id="time" title="Schedule and history">
        <${Row} id="pf-tz" label="Time zone" help="Leave blank to follow this device. You can also use a zone name or UTC offset such as +05:30." err=${errs['profile.timezone']}>
          <input id="pf-tz" type="text" spellcheck="false" placeholder="this machine's zone" value=${tz} onInput=${(e) => put('tz', e.currentTarget.value)} /></${Row}>
        <div class="setrow"><div class="setlab"><span id="pf-days-l">Working days</span><p class="muted small">Next steps stay quiet on days off.</p></div>
          <div class="setctl"><fieldset class="daypick" aria-labelledby="pf-days-l"><legend class="sr">Working days</legend>${DAYS.map((x) => html`<label key=${x} class="check">
            <input type="checkbox" checked=${days.indexOf(x) >= 0} onChange=${(e) => put('days', DAYS.filter((y) => (y === x ? e.currentTarget.checked : days.indexOf(y) >= 0)))} />${x}</label>`)}</fieldset>
            <div class="btnline"><button class="btn quiet" type="button" onClick=${() => put('days', DAYS.slice(0, 5))}>Mon – Fri</button>
              <button class="btn quiet" type="button" onClick=${() => put('days', DAYS)}>Every day</button></div>
            <${Err} e=${errs['jira_worklog.workdays']} /></div></div>
        <${Row} id="pf-start" label="Tracking starts" help="History before this day isn't collected. Empty: the day Chitragupta first ran." err=${errs['profile.tracking_start']}>
          <input id="pf-start" type="date" value=${start} onInput=${(e) => put('start', e.currentTarget.value)} /></${Row}>
        <${Row} id="pf-back" label="Import history (days)" help="At most this many days back, whatever the start (1 to 365)." err=${errs['profile.backfill_days']}>
          <input id="pf-back" required type="number" min="1" max="365" value=${back} onInput=${(e) => put('back', e.currentTarget.value)} /></${Row}></${Sub}>
      <${Sub} id="display" title="On the progress pages">
        <fieldset class="pfchecks"><legend class="sr">On the progress pages</legend>
          <label class="check"><input type="checkbox" checked=${c} onChange=${(e) => put('c', e.currentTarget.checked)} />Milestone messages (short, factual)</label>
          <label class="check"><input type="checkbox" checked=${a} onChange=${(e) => put('a', e.currentTarget.checked)} />Animations (reduced motion is always respected)</label>
          <label class="check"><input type="checkbox" checked=${r} onChange=${(e) => put('r', e.currentTarget.checked)} />Daily reflection box</label></fieldset>
        <${Row} id="pf-minutes" label="Ticket map threshold (minutes)" help="For completed tickets you were never assigned, this much session time counts as your work. Your commits or Jira worklogs also qualify." err=${errs['progress.contribution_minutes']}>
          <input id="pf-minutes" type="number" required min="1" max="480" value=${minutes} onInput=${e => put('minutes', e.currentTarget.value)} /></${Row}>
        <details class="more" open=${('g' in draft || 's' in draft)}><summary>Line-count exclusions and done statuses</summary>
          <${Row} id="pf-globs" label="Left out of line counts" help="Glob patterns, one per line: lockfiles, vendored, generated and build output. Shown separately, never hidden." err=${errs['progress.exclude_globs']}>
            <textarea id="pf-globs" rows="5" spellcheck="false" value=${g} onInput=${(e) => put('g', e.currentTarget.value)}></textarea></${Row}>
          <${Row} id="pf-done" label="Jira statuses that mean done" help="Comma-separated, any case. A move into one counts as completing the ticket that day." err=${errs['progress.done_statuses']}>
            <input id="pf-done" type="text" value=${s} onInput=${(e) => put('s', e.currentTarget.value)} /></${Row}></details></${Sub}>
      <div class="btnline"><button type="submit" class="btn primary">Review preferences</button></div></form>
  </${Group}>`;
}

function Tracking({ d }) {
  const st = d.status;
  return html`<${Group} id="tracking" title="Tracking" sub="Last collection for your saved profile.">
    <div class="pf-heading"><h3>Activity sources</h3><a href="#/health">Open Health</a></div>
    <ul class="acctlist">${[st.git, st.jira, ...st.hosts].map((s, i) => html`<li key=${i}>
      <div class="acct-h"><strong>${i === 0 ? 'Git commits' : i === 1 ? 'Jira' : s.instance}</strong>
      <span class="acct-b"><${Badge} map=${IDENT} s=${s.state} /><${Badge} map=${CONN} s=${s.connection.state} /></span></div>
    <p class="small muted">${sourceDetail(s)}</p></li>`)}</ul>
    <h3>History and coverage</h3>
    <dl class="kv">
      <dt>History</dt><dd>${st.coverage.label}</dd>
      <dt>Time zone</dt><dd>${st.timezone.state === 'ok' ? st.timezone.why : html`<${Status} kind="warn" quiet>${st.timezone.why}</${Status}>`}</dd>
      <dt>Commits read</dt><dd>${d.last.commits ? fmtTs(d.last.commits) : 'not yet'}</dd>
      <dt>PRs read</dt><dd>${d.last.prs ? fmtTs(d.last.prs) : 'not yet'}</dd>
      ${d.reconciled ? html`<dt>Last profile change</dt><dd>${fmtTs(d.reconciled.at)}: ${plural(d.reconciled.archived || 0, 'commit record')} archived, ${d.reconciled.restored || 0} restored${d.reconciled.unverified ? ', ' + d.reconciled.unverified + ' whose author couldn\'t be verified kept apart' : ''}</dd>` : null}
    </dl>
    ${d.collected.length ? html`<ul class="acctlist">${d.collected.map((r) => html`<li key=${r.repo}><div class="acct-h"><strong>${r.repo}</strong><span class="small">${r.state}${r.since ? ', since ' + fmtDay(r.since, true) : ''}</span></div>
      <p class="small">Commits: ${r.commits || '—'}${r.commits_why ? html` <span class="muted">· ${r.commits_why}</span>` : null}</p>
      <p class="small">Pull requests: ${r.prs || '—'}${r.prs_why ? html` <span class="muted">· ${r.prs_why}</span>` : null}</p></li>`)}</ul>` : null}
    <details class="more"><summary>How work is attributed</summary><ul class="small pfrules">
      <li>A commit: its author email is exactly one of your confirmed emails (never the committer, never a name or domain). Merge commits are left out.</li>
      <li>A pull request: one of your confirmed accounts on that Git host opened it. Reviewing or merging someone else's PR doesn't make it yours.</li>
      <li>A ticket: Jira assigns it to one of your confirmed Jira accounts (in your Jira projects), or you included it with a reason. A reassigned ticket stops being yours; your earlier work on it is kept. A ticket with none of your work on it isn't shown, searched or exported as yours.</li>
      <li>Bot and service identities are never yours. With nothing confirmed for a provider, nothing from it counts: never everyone's work.</li></ul></details></${Group}>`;
}

// ------------------------------------------------------------------ the page
// Use the same saved values for rendering and for dropping edits that have been reverted.
function formValues(d) {
  const sv = d.values;
  return {
    name: sv['profile.display_name'], role: sv['profile.role'], tech: sv['profile.technologies'],
    focus: sv['profile.focus'], style: sv['profile.working_style'], session: sv['profile.session_context'],
    newTech: '', addEmail: '', email: '', acct: { provider: 'github', instance: '', id: '', login: '' },
    only: d.status.scope.selected, sel: d.watched_repos.filter(r => r.selected).map(r => r.path),
    collabKey: '', collabWhy: '', proj: sv['profile.jira_projects'].join(', '),
    days: sv['jira_worklog.workdays'], tz: sv['profile.timezone'], start: sv['profile.tracking_start'],
    back: String(sv['profile.backfill_days']), minutes: String(sv['progress.contribution_minutes']),
    c: sv['profile.celebrations'], a: sv['profile.animations'], r: sv['profile.reflection'],
    g: sv['progress.exclude_globs'].join('\n'), s: sv['progress.done_statuses'].join(', '),
  };
}

function groupDirty(draft, g) { return GROUP_KEYS[g].some((k) => k in draft); }

export function ProfilePage({ route }) {
  // the page's data is always the masked profile: showing emails and ids reads a second copy and never reloads this one
  const res = useApi('/api/profile');
  const section = ['scope', 'prefs', 'tracking'].includes(route.params.section) ? route.params.section : 'identity';
  const [reveal, setReveal] = useState(false);
  const shown = useApi(reveal && section === 'identity' ? '/api/profile?reveal=1' : null);
  useEffect(() => { if (reveal && shown.error) { toast(shown.error.message, 'bad'); setReveal(false); } }, [shown.error]);
  const [draft, setDraftState] = useState(readDraft);
  const restored = useRef(Object.keys(draft).length > 0);
  const [pending, setPending] = useState(null);
  const [errs, setErrs] = useState({});
  useEffect(() => { setReveal(false); setPending(null); }, [section]);
  useEffect(() => { document.title = 'Profile · Chitragupta'; pageKeys.set({}); }, []);
  useEffect(() => { if (restored.current) { toast('Your unsaved profile edits are back.', 'info'); restored.current = false; } }, []);
  useEffect(() => keepDraft(draft), [draft]);
  useEffect(() => {
    const warn = (e) => { if (Object.keys(draft).length) { e.preventDefault(); e.returnValue = ''; } };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [draft]);
  useEffect(() => {
    const g = route.params.section;
    if (!g || !res.data) return;
    const h = document.getElementById('pf-' + g);
    if (h) h.focus({ preventScroll: true });
  }, [route && route.params && route.params.section, !!res.data]);
  useEffect(() => {
    // Keep validation feedback visible even when the affected form is in a closed section.
    for (const field of document.querySelectorAll('.pfgroup [aria-invalid="true"], .pfgroup [role="alert"]')) {
      for (let parent = field.closest('details'); parent; parent = parent.parentElement?.closest('details')) parent.open = true;
    }
  }, [errs, section]);
  const saved = res.data ? formValues(res.data) : {};
  const put = (k, val) => {
    setErrs({});
    setDraftState(d => {
      const next = { ...d, [k]: val };
      if (same(val, saved[k])) delete next[k];
      if (k === 'only' && !val && !saved.only) delete next.sel;
      return next;
    });
  };
  const clear = keys => setDraftState(d => {
    const next = { ...d };
    keys.forEach(k => { delete next[k]; });
    return next;
  });
  // a change: its title, the settings it sets (or a promise of them, when it needs the unmasked values) and the drafts
  // it settles once saved
  const propose = (title, changes, keys) => Promise.resolve(changes).then((c) => { setPending({ title, changes: c, keys: keys || [] }); },
    (e) => { toast(e.message || String(e), 'bad'); });
  const view = dd => reveal && shown.data?.status.signature === dd.status.signature ? shown.data : dd;
  const refresh = () => { res.reload({ fresh: true }); if (reveal) shown.reload({ fresh: true }); };
  const form = { saved, v: { ...saved, ...draft }, put, propose, errs, dirty: groupDirty(draft, section), discard: () => { clear(GROUP_KEYS[section]); setErrs({}); } };
  return html`<${Desk} className="profile-desk">
    <${Load} res=${res} lines=${10}>${(dd) => html`
      <${ProfileHeader} d=${dd} />
      <nav class="view-links" aria-label="Profile sections">
        ${[['identity', 'Identity', 'profile'], ['scope', 'Scope', 'branch'], ['prefs', 'Preferences', 'settings'], ['tracking', 'Tracking', 'health']].map(([id, label, icon]) =>
          html`<a key=${id} href=${'#/profile?section=' + id} aria-current=${section === id ? 'page' : null}>
            <${Icon} name=${icon} size=${17} />${label}${groupDirty(draft, id) ? html`<span class="pf-dot" title="Unsaved changes"><span class="sr">Unsaved</span></span>` : null}</a>`)}
        <a class="pf-progress" href="#/progress">My progress <${Icon} name="arrow" size=${16} /></a>
      </nav>
      ${section === 'identity' ? html`<${IdentityGroup} d=${dd} show=${view(dd)} ...${form}
        onFound=${refresh} reveal=${reveal} toggle=${() => setReveal(!reveal)} />` : null}
      ${section === 'scope' ? html`<${ScopeGroup} d=${dd} ...${form} />` : null}
      ${section === 'prefs' ? html`<${PrefsGroup} d=${dd} draft=${draft} ...${form} />` : null}
      ${section === 'tracking' ? html`<${Tracking} d=${dd} />` : null}`}</${Load}>
    <${Review} pending=${pending} onClose=${() => setPending(null)} setErrs=${setErrs}
      onSaved=${p => { clear(p.keys); setPending(null); refresh(); }} />
  </${Desk}>`;
}
