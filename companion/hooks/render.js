// Pure drawing (ARCH-02, NFR-01): each function reads the session-local cache and returns a tree built from the
// surface's own element table. No bridge read, timer, focus move, write or other `$` call happens here; buttons carry
// handlers (`act`) that run later, on the person's press. Status is always words, never color alone.
//
// One main pane with four destinations (Task, Tasks, Updates, More) and detail screens drawn as replacement bodies.
// The one next step (its label, reason, place and what waits for it) comes from the projection (chitragupta/nextaction.py);
// the pane only gives it a press: a screen of its own, the approved copy, or an exact browser page. Buttons that open the
// browser say so; when a label does not fit, the step's own short label is used, never an ellipsis.
import { NATIVE_PAGE, SCREEN_NAME } from './panes.js';
import { S, cachedRead, landing, peekLocal, peekTask, prefs, readError, viewReads } from './session.js';
import { HIDDEN, clean, count, fit, measure, scrub, when } from './text.js';

const TYPING = new Set(['terminal', 'desktop', 'vscode']); // surfaces whose element table has Input
const DETAIL = new Set(['evidence', 'changes', 'next_step', 'pr_status', 'alert', 'attempts', 'plan_details', 'database',
  'sources', 'appearance', 'help']);
const VERIFIED = 'Verified within recorded scope';
const NOT_READY = { not_built: 'Evidence graph not built yet', rebuilding: 'Evidence graph rebuilding for the current profile' };
const FILTERS = [['all', 'All open'], ['new', 'Needs a plan'], ['plan_review', 'Plan review'], ['in_development', 'In development'],
  ['paused', 'Paused'], ['awaiting_verification', 'Testing'], ['pr_review', 'PR review'], ['completed', 'Closed']];
const SHORT = { 'Set up another repository': 'Another repository', 'Prepare continuation': 'Continuation',
  'Mark changes reviewed': 'Mark reviewed', 'Recheck saved evidence': 'Recheck evidence', 'Open full trace': 'Full trace',
  'Open delivery': 'Delivery' };

function kit(el, cols, p) {
  const gap = p.density === 'comfortable' ? 1 : 0;
  const narrow = cols < 30;
  const keep = list => list.filter(Boolean);
  const text = (s, style) => el.Text({ wrap: 'wrap', ...(style || {}), children: [s] });
  const line = (key, s, style) => el.Box({ key, flexDirection: 'column', children: [text(s, style)] });
  const accent = p.accent === 'none' ? { bold: true } : { bold: true, color: p.accent };
  const button = (key, label, onPress, extra) => el.Button({ key, label: clean(label, 200), onPress, ...(extra || {}) });
  const row = (key, children, wrap = false) => {
    const kids = keep(children);
    return kids.length ? el.Box({ key, flexDirection: narrow && !wrap ? 'column' : 'row', flexWrap: 'wrap', columnGap: 1, children: kids }) : null;
  };
  const col = (key, children) => el.Box({ key, flexDirection: 'column', rowGap: gap, children: keep(children) });
  return {
    cols, narrow, text, line, button, row, col,
    head: (key, s) => line(key, s, accent),
    strong: (key, s) => line(key, s, { bold: true }),
    dim: (key, s) => line(key, s, { dimColor: true }),
    /** A button that opens the browser: `Label (browser)`, or when that does not fit, `Opens in browser` above it. */
    browser: (key, label, onPress, extra, short) => {
      const full = label + ' (browser)';
      if (full.length + 4 <= cols) return button(key, full, onPress, extra);
      return col(key + '-wrap', [line(key + '-hint', 'Opens in browser', { dimColor: true }),
        button(key, fit(label, short || SHORT[label], cols), onPress, extra)]);
    },
  };
}

const masked = (p, data) => p.privacy || Boolean(data && data.privacy);
const titleOf = (p, data, value) => (masked(p, data) ? HIDDEN : scrub(value, 200) || 'Untitled');

function errorText(err) {
  if (!err) return '';
  if (err.kind === 'setup') return 'Identity not confirmed: ' + err.text + '. Set up your profile in the browser.';
  if (err.kind === 'denied') return 'Not available in this profile: ' + err.text + '. Nothing from an earlier read is shown.';
  if (err.kind === 'reload') return err.text;
  if (err.kind === 'shape') return 'Unsupported reply: ' + err.text + '.';
  return 'Could not read this section: ' + err.text + '.';
}

/** A paged slice: native pages of five over a backend page (`sub` -1 = the last native page). */
function pageOf(pages, name, rows, per = NATIVE_PAGE) {
  const p = (pages && pages[name]) || { cursors: [], sub: 0 };
  const last = Math.max(0, Math.ceil(rows.length / per) - 1);
  const sub = p.sub < 0 ? last : Math.min(p.sub, last);
  return { sub, slice: rows.slice(sub * per, sub * per + per), hasPrevLocal: sub > 0 || p.cursors.length > 0, last };
}

function pager(k, key, start, n, total, prev, next) {
  const shown = n ? 'Showing ' + start + '–' + (start + n - 1) + ' of ' + total : 'Showing 0 of ' + total;
  return k.col(key, [k.dim(key + '-count', shown),
    k.row(key + '-nav', [prev ? k.button(key + '-prev', 'Previous', prev) : null, next ? k.button(key + '-next', 'Next', next) : null])]);
}

// ---------------------------------------------------------------- the one next step, as the projection decided it

const BROWSER = { profile: 'Profile', setup: 'Setup', setup_ticket: 'Task setup', plan: 'Plan', review: 'Review', task: 'Overview',
  evidence: 'Evidence', handoff: 'Handoff', delivery: 'Branches & PRs' };
const SCREENS = new Set(['tasks', 'attempts', 'next_step', 'evidence', 'pr_status', 'changes']);
// Steps of an engine that sends no more than an ID and a destination, and the pane's own steps without a snapshot to name them:
// id: [label, short label, what a press does (a screen, "copy", "select" or a browser destination), section].
const KNOWN = {
  setup_profile: ['Set up profile', '', 'profile'], choose_task: ['Choose a task', '', 'tasks'],
  use_suggestion: ['Use this task', 'Use task', 'select'], choose_attempt: ['Choose an attempt', 'Choose attempt', 'attempts'],
  setup_task: ['Set up task', '', 'setup_ticket'], create_plan: ['Create plan', '', 'plan', 'manual'],
  plan_progress: ['View plan progress', 'View progress', 'plan', 'job'], review_plan: ['Review plan', '', 'review'],
  copy_handoff: ['Copy approved handoff', 'Copy handoff', 'copy'], review_handoff: ['Review handoff', '', 'handoff'],
  review_next_step: ['Review next step', '', 'next_step'], view_task: ['View task', '', 'task', 'recovery'],
  review_checks: ['Review checks', '', 'evidence'], review_pr: ['Review PR status', '', 'pr_status'],
  view_completion: ['View evidence', '', 'evidence'], review_changes: ['Review changes', '', 'changes'],
  review_requirements: ['Review changed requirements', 'Review criteria', 'plan', 'requirements'],
  resolve_recovery: ['Review task', '', 'task', 'recovery'], resolve_release: ['Resolve release mapping', 'Resolve release', 'delivery'],
};
const EXPLAIN = {
  setup_profile: 'Confirm who you are and which repositories count as yours. Nothing changes automatically.',
  choose_task: 'Choosing does not start work.', use_suggestion: 'Selects this task. Nothing starts.',
  choose_attempt: 'Several repository attempts are saved for this ticket.',
  setup_task: 'Confirm its requirements in the browser. Nothing is created until you save there.',
  view_task: 'Next step unavailable: no usable continuation is saved.',
  copy_handoff: 'Approved handoff ready; not submitted. You paste it into a Claude turn yourself.',
};

/** The step to draw: the projection's own, or `id` in the pane's words. `ctx` is the committed selection. */
export function stepOf(na, id, ctx = {}) {
  const at = na && na.place && typeof na.place === 'object' ? na.place : null;
  if (at && !id) {
    const how = na.gesture === 'copy' || na.gesture === 'select' ? na.gesture : SCREENS.has(at.screen) ? 'screen' : 'browser';
    const to = how === 'screen' ? at.screen : how === 'browser' ? at.destination : '';
    if (how !== 'browser' || BROWSER[to]) {
      return { id: clean(na.id, 40), label: clean(na.label, 60), short: clean(na.short, 20), how, to, section: at.section || undefined,
        workflow: at.workflow || null, ticket: at.ticket || na.ticket || ctx.ticket || null, text: scrub(na.text, 300), then: scrub(na.then, 200),
        first: scrub(na.first, 200), waits: na.waits ? clean(na.waits.label, 60) : '',
        also: (Array.isArray(na.also) ? na.also : []).map(x => clean(x && x.label, 60)).filter(Boolean),
        job: na.job && typeof na.job === 'object' ? na.job : null, until: na.fresh && na.fresh.until ? na.fresh.until : null };
    }
  }
  const known = id || (na && KNOWN[na.id] ? na.id : 'view_task');
  const [label, short, does, section] = KNOWN[known];
  const how = does === 'copy' || does === 'select' ? does : SCREENS.has(does) ? 'screen' : 'browser';
  const to = how === 'browser' && !id && na && BROWSER[na.destination] ? na.destination : does;
  return { id: known, label: known === 'use_suggestion' && ctx.ticket ? 'Use ' + clean(ctx.ticket, 40) : label, short: short || undefined, how, to,
    section: to === does ? section : na.section || undefined, workflow: ctx.workflow || null, ticket: ctx.ticket || null,
    text: EXPLAIN[known] || (na && na.text ? scrub(na.text, 200) : ''), then: '', first: '', waits: '', also: [], job: null, until: null };
}

/** What one press does: this pane's own screen, the approved copy, a selection for viewing, or one exact browser page. */
function pressOf(n, act, view) {
  if (n.how === 'copy') return act.copyHandoff(view, n.workflow);
  if (n.how === 'select') return act.select({ ticket: n.ticket, workflow: n.workflow || null }, 'primary');
  if (n.how === 'screen') return act.go(view, n.to, 'primary');
  const ids = n.to === 'profile' || n.to === 'setup' ? {} : n.to === 'setup_ticket' || n.to === 'delivery' ? { ticket: n.ticket }
    : { workflow: n.workflow, ...(n.section ? { section: n.section } : {}) };
  return act.browser(n.to, ids, BROWSER[n.to]);
}

function primary(k, view, act, n, autoFocus) {
  const extra = { variant: 'primary', ...(autoFocus ? { autoFocus: true } : {}) };
  const press = pressOf(n, act, view);
  return n.how === 'browser' ? k.browser('primary', n.label, press, extra, n.short) : k.button('primary', fit(n.label, n.short, k.cols), press, extra);
}

/** Why this step, what follows it, why it comes first and what else waits: words around the one button. */
const reasonOf = (k, n) => [k.line('next-text', n.text || EXPLAIN[n.id] || ''),
  n.job && n.job.since ? k.dim('next-job', 'Started ' + when(n.job.since) + '.') : null];
const aroundOf = (k, n) => [n.then ? k.dim('next-then', n.then) : null,
  n.first ? k.dim('next-first', 'Why first: ' + n.first + (n.waits ? ' Then: ' + n.waits + '.' : '')) : null,
  n.also.length ? k.line('next-also', 'Also to settle: ' + n.also.join(', ')) : null,
  n.until ? k.dim('next-until', 'The approval holds until ' + when(n.until) + '.') : null];
// ---------------------------------------------------------------- frame: header, notice, navigation

function header(k, p, mod, screen) {
  const name = SCREEN_NAME[screen] || 'Task';
  const lead = (p.markCustom ? p.mark + ' · ' : '') + 'Chitragupta · ' + name;
  return k.col('header', [k.head('title', lead), p.privacy ? k.dim('privacy-on', 'Titles hidden for this session') : null]);
}

function noticeBlock(k, act, local) {
  const n = S.notice;
  const out = [];
  if (n) {
    out.push(k.col('notice', [
      k.line('notice-text', n.text, n.tone === 'error' ? { bold: true } : undefined),
      n.address ? k.line('notice-address', n.address) : null,
      k.row('notice-actions', [
        n.address ? k.button('copy-address', 'Copy address', act.copyAddress(n.address)) : null,
        n.retry ? (n.retryLabel ? k.browser('retry', n.retryLabel, act.retry()) : k.button('retry', 'Retry', act.retry())) : null,
        n.tone === 'error' ? k.button('hide-message', 'Hide message', act.hide()) : null,
        S.copying && !S.copying.writing ? k.button('stop-copy', 'Stop copying', act.hide()) : null,
      ]),
    ]));
  }
  if (local.packet) out.push(k.col('packet', [k.text(local.packet)]));
  return out;
}

function navRows(k, view, local, act) {
  const n = S.snapshot && S.snapshot.attention_summary ? S.snapshot.attention_summary.total || 0 : 0;
  const on = s => (local.screen === s ? '› ' : '');
  const refresh = S.refreshing ? 'Reading…' : fit('Refresh saved data', 'Refresh', k.cols);
  return [
    k.row('nav', [
      k.button('nav-task', on('task') + 'Task', act.go(view, 'task')),
      k.button('nav-tasks', on('tasks') + 'Tasks', act.go(view, 'tasks')),
      k.button('nav-updates', on('updates') + 'Updates' + (n ? ' (' + n + ')' : ''), act.go(view, 'updates')),
    ], true),
    k.row('utilities', [
      k.button('more', on('more') + 'More', act.go(view, 'more')),
      k.button('refresh', refresh, act.refresh()),
      k.button('close', 'Close', act.close(view)),
    ], true),
  ];
}

/** A ticket key and title: the key never shortened; a long key gets its own line. */
function ticketLines(k, key, ticket, title) {
  const t = clean(ticket, 60);
  if (t.length + 8 > k.cols) return [k.strong(key, t), title ? k.line(key + '-title', title) : null];
  return [k.strong(key, t + (title ? ' · ' + title : ''))];
}

// ---------------------------------------------------------------- Task

function detailRead(view) {
  const req = viewReads(view).find(r => r.operation === 'detail');
  return { req, data: cachedRead(req), error: readError(req) };
}

function noSelection(k, view, snap, p, act, af) {
  const out = [];
  const ctx = snap.context || {};
  const na = snap.next_action;
  const cands = ctx.state === 'ambiguous' && Array.isArray(ctx.candidates) ? ctx.candidates.slice(0, 5) : [];
  if (cands.length) {
    out.push(k.head('choose-head', 'Choose a task'), k.line('choose-why', scrub(ctx.reason, 160) || 'Several tasks match; choose one.'));
    cands.forEach((c, i) => out.push(k.col('candidate-' + i, [
      k.line('candidate-text-' + i, clean(c.ticket, 40) + ' · ' + clean(c.repository || 'repository unknown', 40) + ' · ' + clean(c.stage_label || c.stage, 40)),
      k.button(i === 0 ? 'primary' : 'candidate-use-' + i, 'Use this attempt', act.select({ ticket: c.ticket, workflow: c.workflow }, 'candidate-use-' + i),
        i === 0 ? { variant: 'primary', ...(af ? { autoFocus: true } : {}) } : undefined),
    ])));
    out.push(k.dim('choose-note', 'Selecting only changes what you view. Nothing starts.'));
    return out;
  }
  const sug = snap.suggestion || (na && (na.kind === 'planner' || na.id === 'use_suggestion') && na.ticket
    ? { ticket: na.ticket, workflow: na.workflow || null, legacy: !na.workflow } : null);
  if (sug) {
    const card = (Array.isArray(snap.items) ? snap.items : []).find(c => c && c.ticket === sug.ticket);
    const title = card ? titleOf(p, snap, card.title) : '';
    const target = { ticket: sug.ticket, workflow: sug.workflow || null };
    if (sug.legacy || (!sug.workflow && !sug.attempts)) {
      out.push(k.head('suggest-head', 'Choose work to view'), k.line('suggest-basis', 'Suggested from saved activity:'),
        ...ticketLines(k, 'suggest-ticket', sug.ticket, ''), k.line('suggest-plan', 'No Companion plan saved.'));
    } else {
      out.push(k.head('suggest-head', 'Pick up saved work?'), ...ticketLines(k, 'suggest-ticket', sug.ticket, title));
      const where = sug.attempts > 1 ? count(sug.attempts, 'repository attempt') : [sug.repository, sug.stage_label].filter(Boolean).map(x => clean(x, 60)).join(' · ');
      if (where) out.push(k.line('suggest-where', where));
      if (sug.saved_at) out.push(k.line('suggest-saved', 'Last saved: ' + when(sug.saved_at)));
      if (sug.basis) out.push(k.dim('suggest-why', 'Why: ' + scrub(sug.basis, 200)));
    }
    out.push(primary(k, view, act, stepOf(null, 'use_suggestion', target), af), k.dim('suggest-note', 'Selects this task. Nothing starts.'));
    return out;
  }
  out.push(k.head('first-head', 'Choose your first task'),
    k.line('first-why', 'Keep your plan and stopping point together across conversations.'));
  if (snap.state === 'empty' && snap.empty) out.push(k.dim('first-empty', scrub(snap.empty, 240)));
  if (na && na.id === 'open_setup' && na.place) {
    const n = stepOf(na);
    out.push(k.line('next-text', n.text), primary(k, view, act, n, af), k.button('to-tasks', 'Choose a task', act.go(view, 'tasks', 'to-tasks')));
    return out;
  }
  out.push(primary(k, view, act, stepOf(null, 'choose_task'), af), k.dim('first-note', EXPLAIN.choose_task));
  return out;
}

function taskScreen(k, el, view, local, p, act, af) {
  const snap = S.snapshot;
  if (!snap) {
    if (S.problem) return [k.line('load-problem', errorText(S.problem)), k.button('primary', 'Retry', act.refresh(), { variant: 'primary' })];
    return [k.line('loading', 'Loading saved work…')];
  }
  if (snap.state === 'identity_unconfirmed') {
    return [k.head('setup-head', 'Set up your work profile'),
      k.line('setup-why', 'Chitragupta shows only work it can tell is yours; your identity and repositories decide that.'),
      k.head('next-head', 'Next step'), k.line('next-text', EXPLAIN.setup_profile),
      primary(k, view, act, stepOf(null, 'setup_profile'), af)];
  }
  const out = [];
  if (S.pending) {
    out.push(k.line('pending', 'Opening ' + clean(S.pending.ticket || 'the task', 40) + '…'));
    if (!S.select) return out;
    out.push(k.dim('pending-still', 'Still viewing ' + clean(S.select.ticket, 40) + ' until it opens.'));
  }
  if (!S.select) return out.concat(noSelection(k, view, snap, p, act, af));
  const sel = S.select;
  const ctx = snap.context || {};
  const f = snap.focus || {};
  const w = snap.workflow_context;
  const c = { ticket: sel.ticket, workflow: sel.workflow };
  out.push(k.dim('selected-label', 'Selected task'), ...ticketLines(k, 'ticket', sel.ticket, f.ticket === sel.ticket && f.title ? titleOf(p, snap, f.title) : ''));
  if (w) out.push(k.line('where', clean(w.repository || f.repository || 'repository unknown', 60) + ' · ' + clean(w.stage_label || w.situation_label || w.stage, 60)));
  else if (ctx.state === 'ambiguous') out.push(k.line('where', 'Several repository attempts are saved'));
  else out.push(k.line('where', 'No Companion plan saved'));
  if (w) {
    out.push(k.head('left-head', 'Where you left off'));
    if (w.summary) out.push(k.line('left-summary', scrub(w.summary, 300)), k.dim('left-at', 'Recorded: ' + when(w.saved_at)));
    else out.push(k.line('left-summary', 'No saved checkpoint yet.'));
  }
  if (S.pending) return out; // the previous selection stays labelled; its primary waits for the switch
  const na = snap.next_action;
  // The projection answers for the selected task. Only a card of another task, or no answer, is replaced by a safe view.
  const id = ctx.state === 'ambiguous' ? 'choose_attempt' : !sel.workflow ? 'setup_task'
    : !na || (na.ticket && na.ticket !== sel.ticket) || ['use_suggestion', 'choose_task', 'setup_task'].includes(na.id) ? 'view_task' : null;
  const n = stepOf(na, id && !(na && na.id === id && na.place) ? id : null, c);
  out.push(k.head('next-head', 'Next step'), ...reasonOf(k, n), primary(k, view, act, n, af), ...aroundOf(k, n));
  if (w) {
    const advisory = (Array.isArray(w.recovery) ? w.recovery : []).filter(r => r && !r.blocking)[0];
    if (advisory) out.push(k.dim('advisory', 'Note: ' + clean(advisory.label, 80) + ' (advisory)'));
    if (w.unread && n.id !== 'review_changes') out.push(k.row('unread', [k.text(count(w.unread, 'saved change') + ' to review'),
      k.button('changes', 'Review changes', act.go(view, 'changes', 'changes'))]));
  }
  out.push(k.button('evidence', 'Evidence', act.go(view, 'evidence', 'evidence')));
  return out;
}

// ---------------------------------------------------------------- Tasks: select without starting anything

function cardStage(c) {
  const attempts = Array.isArray(c.attempts) ? c.attempts : [];
  if (c.stage === 'legacy') return 'Recorded activity; no saved plan';
  if (!c.workflow && !attempts.length) return 'No Companion plan saved';
  if (attempts.length > 1) return count(attempts.length, 'repository attempt');
  return [attempts[0] && attempts[0].repository, c.group === 'completed' && c.stage_label ? c.stage_label : c.group_label || c.stage]
    .filter(Boolean).map(x => clean(x, 40)).join(' · ');
}

function tasksScreen(k, el, view, local, p, act, af) {
  const out = [k.head('tasks-head', 'Choose a task')];
  if (el.typing) {
    out.push(el.Input({ key: 'ticket-key', label: 'Ticket key', placeholder: 'ABC-1001', value: local.draft, submitLabel: 'Find',
      ...(af ? { autoFocus: true } : {}), onInput: act.draft(view), onSubmit: act.submitTicket(view) }));
  } else out.push(k.dim('ticket-key-hint', 'This surface has no text field: use /cg-resume ABC-1001, or choose below.'));
  if (S.pending && local.screen === 'tasks') out.push(k.line('lookup-pending', 'Opening ' + clean(S.pending.ticket, 40) + '…'));
  if (local.message) out.push(k.line('lookup-message', local.message));
  if (local.lookup && local.lookup.state === 'unavailable') {
    out.push(k.dim('lookup-why', 'Only tickets recorded in your profile can be opened. Jira is not searched from here.'),
      k.browser('connections', 'Connections', act.browser('setup', {}, 'Setup')));
  }
  const group = local.group || 'all';
  out.push(k.button('filter-toggle', local.filtersOpen ? 'Hide filters' : 'Filter tasks', act.setLocal(view, { filtersOpen: !local.filtersOpen }),
    !el.typing && af ? { autoFocus: true } : undefined));
  if (local.filtersOpen) {
    out.push(k.row('filters', FILTERS.map(([id, label]) => k.button('filter-' + id, (group === id ? '› ' : '') + label,
      act.group(view, id === 'all' ? null : id)))));
  }
  const req = viewReads(view).find(r => r.operation === 'planner');
  const d = cachedRead(req);
  const err = readError(req);
  if (err) out.push(k.line('tasks-error', errorText(err)));
  if (!d) return out.concat([k.line('tasks-loading', S.inflight > 0 ? 'Loading saved tasks…' : 'No tasks read yet.')]);
  if (d.empty) out.push(k.dim('tasks-empty', scrub(d.empty, 240)));
  if (el.typing) {
    out.push(el.Input({ key: 'filter-loaded', label: 'Filter loaded tasks', placeholder: 'key, title or repository', value: local.filterText,
      onInput: act.filterText(view), onSubmit: act.filterText(view) }));
  }
  const needle = String(local.filterText || '').trim().toLowerCase();
  const all = Array.isArray(d.items) ? d.items : [];
  const items = needle ? all.filter(c => [c.ticket, masked(p, d) ? '' : c.title || '', ...(c.attempts || []).map(a => a.repository || '')].join(' ').toLowerCase().includes(needle)) : all;
  if (needle) out.push(k.line('search-count', count(items.length, 'match') + ' in ' + count(all.length, 'loaded task')),
    k.button('clear-search', 'Clear search', () => act.filterText(view)('')));
  if (d.more) out.push(k.dim('search-more', 'More tasks available; search covers this loaded page.'));
  const pg = pageOf(local.pages, 'tasks', items);
  pg.slice.forEach((c, i) => {
    const t = clean(c.ticket, 60);
    const label = fit('Use ' + t, 'Use task', k.cols);
    const press = c.workflow ? act.select({ ticket: c.ticket, workflow: c.workflow }, 'use-' + i) : act.select({ ticket: c.ticket }, 'use-' + i);
    out.push(k.col('card-' + i, [
      ...ticketLines(k, 'card-title-' + i, c.ticket, titleOf(p, d, c.title)),
      k.line('card-stage-' + i, cardStage(c)),
      c.next ? k.dim('card-next-' + i, 'Next: ' + clean(c.next.gesture === 'copy' ? c.next.opens : c.next.label, 60)) : null,
      k.button('details-' + i, local.taskDetails === c.ticket ? 'Hide details' : 'Task details',
        act.setLocal(view, { taskDetails: local.taskDetails === c.ticket ? null : c.ticket })),
      local.taskDetails === c.ticket && c.why ? k.dim('card-why-' + i, scrub(c.why, 200)) : null,
      local.taskDetails === c.ticket && c.criteria ? k.dim('card-criteria-' + i, scrub(c.criteria.label, 200)) : null,
      ...(local.taskDetails === c.ticket ? (c.blockers || []).map((b, j) => k.line('card-blocker-' + i + '-' + j, scrub(b, 200))) : []),
      k.button('use-' + i, label, press),
    ]));
  });
  if (!items.length) out.push(k.line('tasks-none', needle ? 'No loaded task matches. Try a key, title or repository, or clear search.' : 'No tasks in this view.'));
  const start = (needle ? 0 : d.offset || 0) + pg.sub * NATIVE_PAGE + 1;
  const total = needle ? items.length : Number.isInteger(d.total) ? d.total : items.length;
  const more = (pg.sub + 1) * NATIVE_PAGE < items.length || (!needle && d.more && d.cursor);
  out.push(pager(k, 'tasks-page', start, pg.slice.length, total + (needle ? ' loaded matches' : ''),
    pg.hasPrevLocal ? act.page(view, 'tasks', 'prev', d) : null, more ? act.page(view, 'tasks', 'next', d) : null));
  if (group !== 'completed' && d.completed && d.completed.count) {
    out.push(k.dim('tasks-completed', count(d.completed.count, 'closed task') + ' hidden; Filter tasks, Closed shows them.'));
  }
  return out;
}

function attemptsScreen(k, view, local, act, af) {
  const a = local.attempts;
  const snap = S.snapshot;
  const ctx = (snap && snap.context) || {};
  const ticket = a ? a.ticket : ctx.ticket;
  const cands = a ? a.candidates : Array.isArray(ctx.candidates) ? ctx.candidates : [];
  const out = [k.head('attempts-head', 'Choose a repository attempt')];
  if (ticket) out.push(k.strong('attempts-ticket', clean(ticket, 60)));
  if (!cands.length) out.push(k.line('attempts-none', 'No saved attempts to choose from.'));
  cands.forEach((c, i) => out.push(k.col('attempt-row-' + i, [
    k.line('attempt-text-' + i, clean(c.repository || 'repository unknown', 60) + ' · ' + clean(c.stage_label || String(c.stage || '').replace(/_/g, ' '), 60)),
    k.line('attempt-branch-' + i, (c.branch ? 'Branch ' + clean(c.branch, 80) : 'No branch recorded') + (c.next ? ' · Next: ' + clean(c.next.opens || c.next.label, 60) : '')),
    k.dim('attempt-saved-' + i, 'Last saved: ' + when(c.saved_at)),
    k.button('attempt-' + i, 'Use this attempt', act.select({ ticket: c.ticket || ticket, workflow: c.workflow }, 'attempt-' + i),
      i === 0 && af ? { autoFocus: true } : undefined),
  ])));
  if (ticket) {
    out.push(k.dim('attempts-another', 'Working in a different repository? Set up a separate attempt; the saved ones stay as they are.'),
      k.browser('another', 'Set up another repository', act.browser('new_attempt', { ticket }, 'Another repository')));
  }
  return out;
}
// ---------------------------------------------------------------- Updates: every recorded alert, ten a page

function sourceStatus(k, key, sources) {
  const src = Array.isArray(sources) ? sources : [];
  const counts = {};
  for (const s of src) counts[s.state || 'Unknown'] = (counts[s.state || 'Unknown'] || 0) + 1;
  const summary = Object.entries(counts).map(([state, n]) => n + ' ' + clean(state, 30).toLowerCase()).join(' · ');
  return k.col(key, [k.head(key + '-head', 'Source status'), k.line(key + '-summary', summary || 'No sources recorded'),
    ...src.filter(s => s.freshness !== 'current').slice(0, 8).map((s, i) => k.dim(key + '-' + i, clean(s.label, 40) + ': '
      + clean(s.state, 30) + (s.recovery ? ' · ' + scrub(s.recovery, 160) : '')))]);
}

function updatesScreen(k, view, local, p, act, af) {
  const snap = S.snapshot;
  const req = viewReads(view).find(r => r.operation === 'attention');
  const d = cachedRead(req);
  const err = readError(req);
  const active = d && Number.isInteger(d.active_total) ? d.active_total : snap && snap.attention_summary ? snap.attention_summary.total || 0 : 0;
  const out = [k.head('updates-head', 'Alerts across your tasks'), k.strong('updates-count', count(active, 'active alert')),
    k.dim('updates-scope', 'Recorded alerts only; some sources may be missing.')];
  const sel = S.select;
  const filter = local.filter === 'task' && sel ? 'task' : 'all';
  const status = local.status === 'quiet' ? 'quiet' : 'active';
  out.push(k.row('updates-filter', [
    k.button('filter-all', (filter === 'all' ? '› ' : '') + 'All tasks', act.updates(view, { filter: 'all' }), af ? { autoFocus: true } : undefined),
    sel ? k.button('filter-task', (filter === 'task' ? '› ' : '') + 'This task', act.updates(view, { filter: 'task' })) : null,
  ]));
  out.push(k.row('updates-status', [
    k.button('status-active', (status === 'active' ? '› ' : '') + 'Active', act.updates(view, { status: 'active' })),
    k.button('status-quiet', (status === 'quiet' ? '› ' : '') + 'Acknowledged & snoozed', act.updates(view, { status: 'quiet' })),
  ]));
  if (err) out.push(k.line('updates-error', errorText(err)));
  if (!d) return out.concat([k.line('updates-loading', S.inflight > 0 ? 'Reading recorded alerts…' : 'No alerts read yet.')]);
  if (filter === 'task' || status === 'quiet') {
    out.push(k.line('updates-filtered', (filter === 'task' ? clean(sel.ticket, 40) + ': ' : '')
      + count(d.total, status === 'quiet' ? 'acknowledged or snoozed alert' : 'active alert') + ' in this view'));
  }
  const items = Array.isArray(d.items) ? d.items : [];
  if (!items.length) out.push(k.line('updates-none', status === 'active' ? 'No active recorded alerts' : 'No acknowledged or snoozed alerts'));
  items.forEach((it, i) => out.push(k.col('alert-' + i, [
    k.text(clean(it.ticket || 'Profile', 40) + ' · ' + clean(it.label, 60) + (it.required ? ' (required)' : ''), { bold: true }),
    k.text(scrub(it.text, 200)),
    it.next ? k.dim('alert-next-' + i, 'Next: ' + clean(it.next.opens || it.next.label, 60)) : null,
    it.presentation && it.presentation.label ? k.dim('alert-state-' + i, clean(it.presentation.label, 120)) : null,
    k.button('view-' + i, 'View issue', act.alert(view, it, 'view-' + i)),
  ])));
  const pages = (local.pages || {}).updates || { cursors: [] };
  out.push(pager(k, 'updates-page', (d.offset || 0) + 1, items.length, d.total,
    pages.cursors.length ? act.page(view, 'updates', 'prev', d) : null, d.more && d.cursor ? act.page(view, 'updates', 'next', d) : null));
  if (status === 'active' && d.required_quiet) out.push(k.dim('updates-required', count(d.required_quiet, 'required alert') + ' acknowledged or snoozed stay listed under Acknowledged & snoozed.'));
  if (d.left_out) out.push(k.dim('updates-left-out', count(d.left_out, 'alert') + ' outside your personal scope are not counted.'));
  out.push(k.browser('manage-all', 'Manage alerts', act.browser('updates', filter === 'task' ? { ticket: sel.ticket } : {}, 'Updates')));
  out.push(sourceStatus(k, 'updates-sources', snap && snap.sources));
  return out;
}

function alertScreen(k, local, act) {
  const it = local.alert;
  if (!it) return [k.line('alert-none', 'This alert is no longer shown. Go back to Updates.')];
  const pr = it.presentation || {};
  const state = pr.state === 'snoozed' ? 'Snoozed until ' + when(pr.until) : pr.state === 'acknowledged' ? 'Acknowledged' : 'Active';
  return [
    k.strong('alert-title', clean(it.ticket || 'Profile', 40) + ' · ' + clean(it.label, 80)),
    k.line('alert-text', scrub(it.text, 300)),
    k.line('alert-source', 'Source: ' + clean(it.source || 'unknown', 60)),
    k.line('alert-state', 'State: ' + state + (pr.changed ? ' (changed since you last acted)' : '')),
    k.line('alert-time', 'Time: not recorded for this alert'),
    it.next ? k.line('alert-next', 'Next step of its task: ' + clean(it.next.opens || it.next.label, 60) + (it.next.text ? '. ' + scrub(it.next.text, 200) : '')) : null,
    it.required ? k.dim('alert-required', 'Required: it stays listed until its evidence resolves it.') : null,
    k.browser('manage', 'Manage alert', act.browser('updates', { alert: it.id }, 'Updates')),
    k.dim('alert-note', 'Viewing changes nothing: the selected task, its evidence and delivery stay as they are.'),
  ];
}

// ---------------------------------------------------------------- More and its screens

function moreScreen(k, view, act, af) {
  const snap = S.snapshot;
  const w = snap && snap.workflow_context;
  const wid = S.select && S.select.workflow;
  const out = [];
  if (wid) {
    if (w && w.has_plan) out.push(k.button('more-plan', 'Plan details', act.go(view, 'plan_details', 'more-plan')));
    out.push(k.browser('more-drafts', 'Drafts', act.browser('handoff', { workflow: wid, section: 'drafts' }, 'Handoff drafts')),
      k.browser('more-actions', 'Task actions', act.browser('task', { workflow: wid, section: 'actions' }, 'Task actions')));
  } else out.push(k.dim('more-task-hint', 'Choose a saved task to see its plan, drafts and actions.'));
  out.push(k.button('more-database', 'Database', act.go(view, 'database', 'more-database'), af ? { autoFocus: true } : undefined),
    k.button('more-sources', 'Source status', act.go(view, 'sources', 'more-sources')),
    k.button('more-appearance', 'Appearance', act.go(view, 'appearance', 'more-appearance')),
    k.button('more-help', 'Advanced help', act.go(view, 'help', 'more-help')));
  return out;
}

function planScreen(k, view, p, act) {
  const req = viewReads(view).find(r => r.operation === 'review');
  const r = cachedRead(req);
  const err = readError(req);
  const out = [k.head('plan-head', 'Plan details')];
  if (err) out.push(k.line('plan-error', errorText(err)));
  if (!S.select || !S.select.workflow) return out.concat([k.line('plan-none', 'Choose a task with a saved plan first.')]);
  if (!r) return out.concat([k.line('plan-loading', S.inflight > 0 ? 'Reading the saved plan review…' : 'No plan review read yet.')]);
  const versions = Array.isArray(r.versions) ? r.versions : [];
  const sel = versions.find(v => v && v.selected);
  const ev = r.evaluation || {}, q = r.quality;
  const first = q && (q.errors[0] || q.gaps[0]);
  if (first) out.push(k.strong('plan-open', q.errors_total ? count(q.errors_total, 'problem') + ' to repair before an approval' : count(q.gaps_total, 'open gap')),
    k.line('plan-first', scrub(first.text + ' ' + first.repair, 300)));
  if (q && q.parts_total > 1) out.push(k.dim('plan-parts', 'Larger than one session: ' + count(q.parts_total, 'part') + ' to choose from in the browser.'));
  out.push(k.line('plan-version', sel ? 'Plan version ' + sel.number + ' of ' + versions.length : 'No plan selected'),
    k.line('plan-approved', r.approved_plan ? 'An exact version is approved' : 'Not approved'),
    k.line('plan-eval', 'Automated evaluation: ' + clean(ev.label || 'Evaluation unavailable', 80) + (ev.reason ? '. ' + scrub(ev.reason, 200) : '')),
    k.line('plan-assessment', 'Your assessment: ' + (r.assessment ? clean(r.assessment.label, 60) : 'not recorded')),
    k.browser('plan-review', 'Review plan', act.browser('review', { workflow: S.select.workflow }, 'Review')),
    k.dim('plan-note', 'Manual assessment and approval happen in the browser; nothing here evaluates or approves.'));
  return out;
}

function nextStepScreen(k, view, act) {
  const { data: d, error } = detailRead(view);
  const out = [k.head('step-head', 'Next step')];
  if (error) out.push(k.line('step-error', errorText(error)));
  if (!d) return out.concat([k.line('step-loading', S.inflight > 0 ? 'Reading the saved continuation…' : 'No continuation read yet.')]);
  const c = d.continuation;
  const wid = S.select && S.select.workflow;
  if (!c) {
    return out.concat([k.line('step-none', 'Next step unavailable: no usable continuation is saved for this stage.'),
      k.browser('step-task', 'View task', act.browser('task', { workflow: wid, section: 'recovery' }, 'Overview'))]);
  }
  const list = (key, label, xs) => (Array.isArray(xs) && xs.length
    ? k.line(key, label + ': ' + xs.slice(0, 6).map(x => clean(typeof x === 'object' ? x.step || x.id : x, 40)).join(', ')
      + (xs.length > 6 ? ' (+' + (xs.length - 6) + ' more)' : '')) : null);
  out.push(k.line('step-carry', 'Carried forward: ' + count((c.carry_forward || []).length, 'completed step')),
    list('step-remaining', 'Remaining', c.remaining), list('step-revalidate', 'Revalidate', c.revalidate),
    list('step-checks', 'Checks still needed', c.verification), list('step-criteria', 'Criteria not yet verified', c.criteria),
    c.scope ? k.dim('step-scope', scrub(c.scope, 200)) : null,
    k.browser('step-prepare', 'Prepare continuation', act.browser('task', { workflow: wid, section: 'continuation' }, 'Overview')),
    k.dim('step-note', 'Nothing is submitted or run. You paste an approved continuation into a Claude turn yourself.'));
  return out;
}

function prLine(pr, p) {
  const m = /^pr:([^:]+):(\d+)$/.exec(String(pr.id || ''));
  const name = m ? clean(m[1], 40) + ' #' + m[2] : clean(pr.id, 60);
  return [name, clean(pr.outcome || 'state unknown', 20), pr.review ? 'review: ' + clean(pr.review, 30).replace(/_/g, ' ') : null,
    pr.head ? 'head ' + clean(pr.head, 40).slice(0, 12) : null, pr.label ? (p.privacy ? HIDDEN : scrub(pr.label, 120)) : null]
    .filter(Boolean).join(' · ');
}

function prScreen(k, view, p, act) {
  const { data: d, error } = detailRead(view);
  const out = [k.head('pr-head', 'PR status')];
  if (error) out.push(k.line('pr-error', errorText(error)));
  if (!d) return out.concat([k.line('pr-loading', S.inflight > 0 ? 'Reading recorded pull requests…' : 'No pull requests read yet.')]);
  const prs = Array.isArray(d.prs) ? d.prs : [];
  if (!prs.length) out.push(k.line('pr-none', 'No pull request is recorded for this task yet.'));
  prs.slice(0, 10).forEach((x, i) => out.push(k.line('pr-' + i, prLine(x, p))));
  const ci = Array.isArray(d.ci) ? d.ci.slice(0, 5) : [];
  if (ci.length) ci.forEach((x, i) => out.push(k.line('ci-' + i, scrub(x.text, 200))));
  else out.push(k.line('ci', 'CI checks unavailable'));
  const c = d.continuation || {};
  if (Array.isArray(c.requested_changes) && c.requested_changes.length) out.push(k.line('pr-asked', 'Changes requested on: ' + c.requested_changes.map(x => clean(x, 60)).join(', ')));
  if (Array.isArray(c.head_gaps) && c.head_gaps.length) out.push(k.line('pr-gaps', 'Not checked at the current head: ' + c.head_gaps.map(x => clean(x, 60)).join(', ')));
  out.push(k.browser('pr-delivery', 'Open delivery', act.browser('delivery', { ticket: S.select.ticket }, 'Branches & PRs')),
    k.dim('pr-note', 'Recorded data only. Nothing here comments on, approves or creates a pull request.'));
  return out;
}
// ---------------------------------------------------------------- Evidence: attempt scope, then ticket-wide trace

const statusOf = (r, dim) => {
  const s = ((r.statuses || {}).combined || {})[dim] || {};
  return { state: clean(s.state, 40) || 'Unknown', basis: s.basis };
};
function qualified(r, dim) {
  const s = statusOf(r, dim);
  const q = s.state === 'Linked' ? 'a recorded relationship, not tested'
    : s.state === 'Covered' && s.basis === 'declared' ? 'declared, not evaluated' : '';
  return s.state + (q ? ' (' + q + ')' : '');
}

/** The first critical requirement, else the first not verified, else the first (by ID, never by position). */
function firstTrace(rows, critical) {
  const r = rows.find(x => critical.includes(x.id)) || rows.find(x => statusOf(x, 'verification').state !== VERIFIED) || rows[0];
  return r ? r.id : null;
}

function traceBlock(k, view, task, req, p, act) {
  if (!req) return null;
  const d = cachedRead(req);
  const err = readError(req);
  const head = 'Ticket-wide trace · All repository attempts';
  if (!d) return k.col('trace', [k.head('trace-head', head), k.line('trace-state', err ? errorText(err) : 'Reading the evidence graph…')]);
  const parts = [k.head('trace-head', head)];
  if (err) parts.push(k.line('trace-error', errorText(err) + ' Showing the earlier read.'));
  const graph = d.graph || {};
  const state = graph.state || 'not_built';
  if (NOT_READY[state]) return k.col('trace', parts.concat([k.line('trace-state', NOT_READY[state])]));
  const stale = state === 'behind' || graph.stale === true;
  if (stale) {
    parts.push(k.strong('trace-stale', 'Evidence may be out of date'),
      k.dim('trace-built', 'Built: ' + when(graph.built_at) + '. Newer saved records are not in it yet; it catches up on a background run.'));
  }
  const rows = Array.isArray(d.rows) ? d.rows : [];
  const total = Number.isInteger(d.total) ? d.total : rows.length;
  if (!rows.length) {
    const why = d.source_diagnostic && d.source_diagnostic.summary ? scrub(d.source_diagnostic.summary, 200) : '';
    return k.col('trace', parts.concat([k.line('trace-state', 'No requirements read from Jira yet' + (why ? ': ' + why : ''))]));
  }
  const critical = Array.isArray(d.critical && d.critical.ids) ? d.critical.ids : [];
  const ids = rows.map(r => r.id);
  const id = ids.includes(task.traceId) ? task.traceId : firstTrace(rows, critical);
  const i = ids.indexOf(id);
  const r = rows[i];
  const c = r.compact || {};
  const name = clean(r.alias, 20) || (Number.isInteger(r.ordinal) ? 'R' + r.ordinal : 'requirement');
  const hidden = masked(p, d);
  const offset = Number.isInteger(d.offset) ? d.offset : 0;
  parts.push(k.line('trace-which', 'Requirement ' + (offset + i + 1) + ' of ' + total + ' · ' + name));
  if (!stale && rows.every(x => statusOf(x, 'verification').state === VERIFIED) && total === rows.length) {
    parts.push(k.line('trace-all', 'All ' + count(total, 'requirement') + ' verified within recorded scope'));
  }
  const scopes = Array.isArray((r.statuses || {}).scopes) ? r.statuses.scopes : [];
  parts.push(k.line('trace-text', hidden ? 'Requirement text hidden (privacy mode)' : scrub(r.text, 300) || 'No wording recorded'),
    k.line('trace-plan', 'Plan: ' + qualified(r, 'plan_coverage') + (c.plan && !hidden ? ' · ' + scrub(c.plan, 60) : '')),
    k.line('trace-impl', 'Implementation: ' + qualified(r, 'implementation') + (c.commit ? ' · commit ' + clean(c.commit, 12)
      + (c.commits > 1 ? ' (+' + (c.commits - 1) + ' more)' : '') : '')),
    k.line('trace-verify', 'Verification: ' + statusOf(r, 'verification').state + (c.run ? ' · ' + scrub(c.run, 120) : '')),
    scopes.length > 1 ? k.dim('trace-scopes', 'Combined across ' + scopes.length + ' repository attempts; the least favorable applies.') : null,
    c.pr && Number.isInteger(c.pr.number) ? k.line('trace-pr', 'PR #' + c.pr.number + ' ' + clean(c.pr.state, 20) + (c.pr.ci ? ' · CI ' + clean(c.pr.ci, 20) : '')) : null,
    c.gap ? k.line('trace-gap', 'Gap: ' + scrub(c.gap, 200)) : null);
  const pages = task.pages.graph || { cursors: [] };
  const prev = i > 0 ? act.trace(ids[i - 1]) : pages.cursors.length ? act.page(view, 'graph', 'prev', d, 'task') : null;
  const next = i < rows.length - 1 ? act.trace(ids[i + 1]) : d.next_cursor ? act.page(view, 'graph', 'next', d, 'task') : null;
  parts.push(k.row('trace-nav', [prev ? k.button('trace-prev', 'Previous requirement', prev) : null,
    next ? k.button('trace-next', 'Next requirement', next) : null]),
  k.browser('trace-full', 'Open full trace', act.browser('trace', { ticket: d.ticket, requirement: r.id }, 'Evidence graph')));
  return k.col('trace', parts);
}

/** What closing this task may claim, from the server's decision: never more than is known, and always what stays open. */
function closingBlock(k, d, act, sel) {
  const c = d && d.closure;
  if (!c) return [];
  const done = c.closed;
  const left = (done ? done.limits : c.limits) || [];
  const against = (done && done.contradicted) || [];
  const cut = c.more || {};
  const hiddenLimits = Math.max(0, left.length - 3) + ((done ? cut.closed_limits : cut.limits) || 0);
  const hiddenNews = Math.max(0, against.length - 2) + (cut.contradicted || 0);
  const aside = (c.scope && c.scope.left_out) || [];
  const asideMore = Math.max(0, aside.length - 1) + (cut.left_out || 0);
  return [k.strong('closing-label', scrub((done && done.label) || c.label || c.reason, 200)),
    ...against.slice(0, 2).map((x, i) => k.line('closing-against-' + i, (x.contradicts ? 'Speaks against it: ' : 'Came in since: ') + scrub(x.text, 200))),
    hiddenNews ? k.line('closing-news', count(hiddenNews, 'more result') + ' came in since; see them in the browser.') : null,
    ...left.slice(0, 3).map((x, i) => k.dim('closing-limit-' + i, 'Unconfirmed: ' + scrub(x.text, 200))),
    hiddenLimits ? k.dim('closing-more', count(hiddenLimits, 'more limit') + ' in the browser.') : null,
    aside.length ? k.dim('closing-aside', 'Left out on purpose: ' + scrub(aside[0].what + ' (' + (aside[0].ids || []).join(', ') + ')', 200)
      + (asideMore ? '. ' + count(asideMore, 'more entry', 'more entries') + ' in the browser.' : '')) : null,
    k.browser('closing', done ? 'View closing details' : 'Open closing', act.browser('evidence', { workflow: sel.workflow, section: 'closure' }, 'Evidence'), undefined, 'Closing')];
}

function evidenceScreen(k, view, p, act) {
  const sel = S.select;
  if (!sel) return [k.line('evidence-none', 'Choose a task to see its evidence.')];
  const task = peekTask();
  const reqs = viewReads(view);
  const detReq = reqs.find(r => r.operation === 'detail');
  const verReq = reqs.find(r => r.operation === 'verification');
  const grReq = reqs.find(r => r.operation === 'graph_summary');
  const d = cachedRead(detReq);
  const v = cachedRead(verReq);
  const out = [];
  if (sel.workflow) {
    out.push(k.head('attempt-head', 'This repository attempt' + (d && d.repository ? ' · ' + clean(d.repository, 40) : '')));
    const dErr = readError(detReq);
    if (dErr) out.push(k.line('detail-error', errorText(dErr) + (d ? ' Showing the earlier read.' : '')));
    out.push(...closingBlock(k, d, act, sel));
    const m = (v && v.measures) || (d && d.measures) || null;
    if (m) {
      out.push(k.line('m-plan', 'Plan coverage (advisory): ' + measure(m.plan_coverage, 'Evaluation unavailable')),
        k.line('m-impl', 'Implementation steps: ' + measure(m.implementation_progress, 'No approved steps evidenced yet')),
        k.line('m-verify', 'Functional verification (weighted): ' + measure(m.functional_verification, 'Not verified yet')),
        k.dim('m-note', 'Three separate measures. Plan coverage is advice; only functional verification counts mapped checks.'));
    } else if (!dErr) out.push(k.line('m-loading', S.inflight > 0 ? 'Reading this task\'s evidence…' : 'No evidence read yet.'));
    const vErr = readError(verReq);
    if (vErr) out.push(k.line('criteria-error', errorText(vErr) + (v ? ' Showing the earlier read.' : '')));
    const rows = v && Array.isArray(v.rows) ? v.rows : d && d.verification && Array.isArray(d.verification.rows) ? d.verification.rows : null;
    if (rows) {
      const pg = pageOf(task.pages, 'verification', rows);
      out.push(k.head('criteria-head', 'Criteria'));
      pg.slice.forEach((r, i) => out.push(k.col('criterion-' + i, [
        k.text(clean(r.criterion, 20) + ' · ' + clean(r.status, 30) + (r.text && !masked(p, d) ? ' · ' + scrub(r.text, 160) : '')),
        k.dim('criterion-basis-' + i, scrub(r.applicability, 200)),
      ])));
      const total = v && Number.isInteger(v.total) ? v.total : rows.length;
      const more = (pg.sub + 1) * NATIVE_PAGE < rows.length || (v && v.more && v.cursor);
      out.push(pager(k, 'criteria-page', ((v && v.offset) || 0) + pg.sub * NATIVE_PAGE + 1, pg.slice.length, total,
        pg.hasPrevLocal ? act.page(view, 'verification', 'prev', v, 'task') : null, more ? act.page(view, 'verification', 'next', v, 'task') : null));
    }
    out.push(k.browser('recheck', 'Recheck saved evidence', act.browser('evidence', { workflow: sel.workflow }, 'Evidence')),
      k.dim('recheck-note', 'Recomputes from recorded evidence; it never runs tests.'));
    if (d && d.changes) out.push(k.button('changes', 'Changes (' + (d.changes.total || 0) + ')', act.go(view, 'changes', 'changes')));
  } else out.push(k.line('no-workflow', 'No Companion plan saved: there is no attempt-level evidence yet.'));
  out.push(traceBlock(k, view, task, grReq, p, act));
  if (d) {
    const dl = d.delivery || {};
    const rem = Array.isArray(dl.reminders) ? dl.reminders : [];
    out.push(k.col('delivery', [k.head('delivery-head', 'Delivery'),
      k.line('delivery-release', 'Release: ' + (dl.release ? scrub(dl.release, 160) : 'not resolved')),
      ...rem.map((r, i) => k.line('delivery-' + i, clean(r.label, 60) + ': ' + scrub(r.text, 200))),
      k.browser('delivery-open', 'Open delivery', act.browser('delivery', { ticket: sel.ticket }, 'Branches & PRs'))]));
    const dec = Array.isArray(d.decisions) ? d.decisions : [];
    if (dec.length) out.push(k.col('decisions', [k.head('decisions-head', 'Decisions and impact'), ...dec.slice(-3).map((x, i) => k.line('decision-' + i, scrub(x.text, 200)))]));
  }
  return out;
}

function changesScreen(k, view, p, act) {
  const req = viewReads(view).find(r => r.operation === 'changes');
  const d = cachedRead(req);
  const err = readError(req);
  const out = [k.head('changes-head', 'Changes')];
  if (err) out.push(k.line('changes-error', errorText(err) + (d ? ' Showing the earlier read.' : '')));
  if (!S.select || !S.select.workflow) return out.concat([k.line('changes-none', 'Choose a task with a saved workflow first.')]);
  if (!d) return out.concat([k.line('changes-loading', S.inflight > 0 ? 'Reading saved changes…' : 'No changes read yet.')]);
  const items = Array.isArray(d.items) ? d.items : [];
  out.push(k.line('changes-count', d.total ? count(d.total, 'saved change') + ' to review' : clean(d.label || 'No new changes since your last review', 80)));
  const task = peekTask();
  const pg = pageOf(task.pages, 'changes', items);
  // This read can't ask for a masked answer, so the pane itself leaves the wording out.
  pg.slice.forEach((c, i) => out.push(k.line('change-' + i, (p.privacy ? clean(c.kind, 20) || 'change' : scrub(c.label || c.id, 160)) + ' · ' + when(c.observed_at))));
  if (d.total) {
    out.push(pager(k, 'changes-page', (d.offset || 0) + pg.sub * NATIVE_PAGE + 1, pg.slice.length, d.total,
      pg.hasPrevLocal ? act.page(view, 'changes', 'prev', d, 'task') : null,
      (pg.sub + 1) * NATIVE_PAGE < items.length || (d.more && d.cursor) ? act.page(view, 'changes', 'next', d, 'task') : null));
  }
  if (d.unprocessed_total) out.push(k.dim('changes-unprocessed', count(d.unprocessed_total, 'newer record') + ' not processed yet; they are not counted above.'));
  out.push(k.dim('changes-note', 'Reading never marks changes reviewed.'));
  if (d.total) out.push(k.browser('changes-ack', 'Mark changes reviewed', act.browser('task', { workflow: S.select.workflow, section: 'changes' }, 'Overview')));
  return out;
}

function databaseScreen(k, el, view, local, p, act) {
  const out = [k.head('db-head', 'Database')];
  const req = viewReads(view).find(r => r.operation === 'database');
  const d = req ? cachedRead(req) : null;
  const err = req ? readError(req) : null;
  const ctx = d && d.database_context;
  const ticket = S.select ? S.select.ticket : null;
  out.push(k.line('db-binding', !S.db ? 'No database view chosen. It is separate from the selected task.'
    : ctx && ctx.ticket && ctx.ticket === ticket ? 'Bound to ' + clean(ticket, 40) : 'Independent database context'));
  out.push(k.browser('db-browse', 'Browse flows', act.browser('database', {}, 'Database')));
  if (el.typing) {
    out.push(el.Input({ key: 'db-id', label: 'Use saved ID (advanced)', placeholder: 'f_… or i_…', value: local.dbDraft,
      submitLabel: 'Open', onInput: act.dbDraft(view), onSubmit: act.chooseDb(view) }));
  }
  if (local.dbNotice) out.push(k.line('db-notice', local.dbNotice));
  if (S.db) {
    if (err) out.push(k.line('db-error', errorText(err)));
    if (!d) out.push(k.line('db-loading', S.inflight > 0 ? 'Reading saved database context…' : 'No database context read yet.'));
    else if (!ctx || !ctx.available) out.push(k.line('db-unavailable', 'Database context unavailable: ' + scrub(ctx && ctx.reason, 200)));
    else {
      out.push(k.col('db-overview', [k.head('db-overview-head', 'Overview'),
        k.line('db-op', scrub(ctx.operation_label, 120) + ' · ' + clean(ctx.environment || 'environment unknown', 40)),
        k.line('db-last', 'Last observed: ' + scrub(ctx.last_evidenced_step || 'nothing observed yet', 200)),
        k.line('db-gap', 'Unresolved: ' + scrub(ctx.largest_gap || 'no gap recorded', 240))]));
      const obs = Array.isArray(ctx.observations) ? ctx.observations : [];
      out.push(k.col('db-observations', [k.head('db-obs-head', 'Observations'),
        ...(obs.length ? obs.slice(0, 3).map((o, i) => k.line('db-obs-' + i, scrub(o.step, 120) + ' · ' + clean(o.status_label || o.status, 40) + ' · ' + when(o.observed_at)))
          : [k.line('db-obs-none', 'No observation saved. Not observed is not failed.')])]));
      out.push(k.col('db-source', [k.head('db-source-head', 'Source status'),
        k.line('db-fresh', 'Freshness: ' + clean(ctx.freshness || 'unknown', 30) + (ctx.freshness === 'stale' ? ' (needs revalidation)' : '')
          + ' · coverage: ' + clean(ctx.coverage || 'unknown', 30) + ' · saved ' + when(ctx.updated_at))]));
      const dbctx = S.db.flow ? { flow: S.db.flow } : { investigation: S.db.investigation };
      out.push(k.browser('db-open', 'Open flow', act.browser('database', dbctx, 'Database')));
      if (S.db.flow) {
        out.push(k.browser('db-evidence', 'Evidence', act.browser('database', { ...dbctx, section: 'evidence' }, 'Database evidence')),
          k.browser('db-journey', 'Record journey', act.browser('database', { ...dbctx, section: 'journey' }, 'Record journey')));
      }
    }
    out.push(k.button('db-clear', 'Clear database view', act.leaveDb()));
  }
  out.push(k.dim('db-never', 'Reads saved evidence only; never queries a database or starts a trace. A trace needs a reviewed plan in the browser.'));
  return out;
}

function sourcesScreen(k, act) {
  const snap = S.snapshot;
  const out = [k.head('sources-head', 'Source status')];
  if (!snap) return out.concat([k.line('sources-none', 'Nothing read yet.')]);
  out.push(k.line('sources-read', 'Last read: ' + when(snap.generated_at)),
    k.dim('sources-read-note', 'When saved data was last read here, not when each source was checked.'));
  const src = Array.isArray(snap.sources) ? snap.sources : [];
  src.forEach((s, i) => out.push(k.col('source-' + i, [
    k.line('source-line-' + i, clean(s.label, 40) + ': ' + clean(s.state, 30) + ' · observed ' + (s.observed_at ? when(s.observed_at) : 'never')),
    s.recovery ? k.dim('source-fix-' + i, scrub(s.recovery, 160)) : null,
  ])));
  out.push(k.browser('sources-health', 'Health', act.browser('health', {}, 'Health')));
  return out;
}

function appearanceScreen(k, p, act) {
  return [
    k.head('appearance-head', 'Appearance'),
    k.button('privacy', p.privacy ? 'Show titles' : 'Hide titles for this session', act.appearance({ privacy: !p.privacy })),
    k.dim('privacy-note', 'Hides titles and everything you, Jira or a tool wrote, in this pane only; your transcript is unchanged.'),
    k.row('density', [
      k.button('density-compact', (p.density === 'compact' ? '› ' : '') + 'Compact', act.appearance({ density: 'compact' })),
      k.button('density-comfortable', (p.density === 'comfortable' ? '› ' : '') + 'Comfortable', act.appearance({ density: 'comfortable' })),
    ]),
    k.button('reset-spacing', 'Reset spacing', act.appearance(null)),
    k.dim('mark', 'Header mark: ' + p.mark + (p.markValid ? '' : ' (the custom mark was rejected: use at most 12 plain characters)')),
    k.dim('config-note', 'The prompt band and opening at start are set in /config under cg-companion; both are off by default.'),
  ];
}

function helpScreen(k) {
  return [
    k.head('help-head', 'Advanced help'),
    k.line('help-panel', '/cg-panel opens this pane; /cg-panel ABC-1001 looks a ticket up and selects it for viewing.'),
    k.line('help-plan', '/cg-plan opens Tasks. /cg-resume ABC-1001 selects a saved task; it never starts work.'),
    k.line('help-dash', '/cg:dashboard opens the full dashboard; buttons here open its exact page.'),
    k.line('help-config', 'Persistent preferences: /config, cg-companion. Disable only this pane with /plugin; capture keeps running.'),
    k.dim('help-boundary', 'Selecting, reading and refreshing never start coding, approve a plan, acknowledge an alert or change saved work.'),
  ];
}

// ---------------------------------------------------------------- entry points

/** One owned pane, drawn from the cache. */
export function pane(table, e, mod, act) {
  const el = { ...table, typing: TYPING.has(e.surface) };
  const view = S.views.get(mod.id) || { id: mod.id, kind: mod.kind, open: true, placed: true };
  const p = prefs();
  const vp = e.viewport && e.viewport.columns ? e.viewport.columns - 4 : 40;
  const cols = Math.max(16, Number(e.props && e.props.bodyColumns) || vp);
  const k = kit(el, cols, p);
  const local = peekLocal(view);
  const screen = local.screen;
  const target = landing(view);
  const af = key => key === target;
  const parts = [header(k, p, mod, screen)];
  if (S.problem && S.snapshot) parts.push(k.dim('stale', 'Showing an earlier saved view. ' + errorText(S.problem)));
  parts.push(...noticeBlock(k, act, local));
  let body;
  if (screen === 'tasks') body = tasksScreen(k, el, view, local, p, act, af('ticket-key') || af('filter-toggle'));
  else if (screen === 'updates') body = updatesScreen(k, view, local, p, act, af('filter-all'));
  else if (screen === 'more') body = moreScreen(k, view, act, af('more-database'));
  else if (screen === 'evidence') body = evidenceScreen(k, view, p, act);
  else if (screen === 'changes') body = changesScreen(k, view, p, act);
  else if (screen === 'next_step') body = nextStepScreen(k, view, act);
  else if (screen === 'pr_status') body = prScreen(k, view, p, act);
  else if (screen === 'alert') body = alertScreen(k, local, act);
  else if (screen === 'attempts') body = attemptsScreen(k, view, local, act, af('attempt-0'));
  else if (screen === 'plan_details') body = planScreen(k, view, p, act);
  else if (screen === 'database') body = databaseScreen(k, el, view, local, p, act);
  else if (screen === 'sources') body = sourcesScreen(k, act);
  else if (screen === 'appearance') body = appearanceScreen(k, p, act);
  else if (screen === 'help') body = helpScreen(k);
  else body = taskScreen(k, el, view, local, p, act, af('primary'));
  parts.push(...body.filter(Boolean));
  if (mod.kind === 'companion') {
    if (DETAIL.has(screen) && local.back.length) parts.push(k.button('back', 'Back', act.back(view), af('back') ? { autoFocus: true } : undefined));
    else if (DETAIL.has(screen)) parts.push(k.button('back', 'Back to Task', act.go(view, 'task'), af('back') ? { autoFocus: true } : undefined));
    parts.push(...navRows(k, view, local, act));
  } else {
    parts.push(k.row('legacy-nav', [k.button('to-task', 'Back to Task', act.toTask(view)), k.button('close', 'Close', act.close(view))]));
  }
  return k.col('root', parts);
}

/** MOD-05: one opt-in line above the prompt: the selected task and its true next action, from the cache. */
export function band(el, e, below) {
  const p = prefs();
  const cols = Math.max(20, Number(e.props && e.props.bodyColumns) || 80);
  const snap = S.snapshot;
  let text;
  if (!snap) text = p.mark + ' · Chitragupta · /cg-panel opens the companion';
  else {
    const t = S.select ? clean(S.select.ticket, 40) : null;
    const n = t && snap.next_action ? stepOf(snap.next_action, null, S.select) : null;
    const next = n && !['use_suggestion', 'choose_task'].includes(n.id) ? n.label : null;
    const att = snap.attention_summary ? snap.attention_summary.total || 0 : 0;
    text = cols < 60
      ? [p.mark, t || 'no task selected', att ? count(att, 'alert') : null].filter(Boolean).join(' · ')
      : [p.mark, t ? 'Selected ' + t : 'No task selected', next ? 'next: ' + next : null, att ? count(att, 'active alert') : null,
        'read ' + when(snap.generated_at)].filter(Boolean).join(' · ');
  }
  return el.Box({ flexDirection: 'column', children: [
    el.Box({ key: 'cg-band', children: [el.Text({ dimColor: true, wrap: 'truncate-end', children: [clean(text, cols)] })] }),
    below,
  ].filter(Boolean) });
}