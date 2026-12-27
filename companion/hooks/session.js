// Session-local UI state and the one shared refresh coordinator (NFR-01, A06, A27, A53).
// Nothing here is workflow truth: durable state stays in the Python backend and is only read through the bridge.
// Reads happen only while an owned pane is open (and placed), at most once per 15 s unless the person acts or the
// profile generation changes; a reply from a superseded request or another profile generation is dropped.
//
// Selection is transactional: `S.select` is the committed selection, `S.pending` a lookup in flight. A new
// selection and its snapshot are committed together, only after the read succeeded for exactly that target in the
// current profile generation; a failure keeps the previous selection and the typed key; a late reply is dropped.
// Selecting changes only what is viewed: nothing here creates, approves, executes or acknowledges work.
import { BridgeError, navigate, read } from './bridge.js';
import { MODULES, NATIVE_PAGE, PANES, freshLocal, freshTask } from './panes.js';
import { ACCENTS, clean, dbArg, mark, ticketArg } from './text.js';

export const MIN_INTERVAL = 15000;
const COPY_PAGES = 4;
const COPY_MS = 30000;
export const MAIN = MODULES.companion.id;
const TOP = ['task', 'tasks', 'updates', 'more'];
const DETAIL = new Set(['evidence', 'changes', 'next_step', 'pr_status', 'alert', 'attempts', 'plan_details', 'database',
  'sources', 'appearance', 'help']);

function blank() {
  return {
    generation: null, snapshot: null, problem: null, notice: null,
    reads: new Map(), errors: new Map(), views: new Map(), local: new Map(), tasks: new Map(),
    select: null, pending: null, db: null, nav: null, copying: null, refreshing: false, sized: false, moved: new Set(),
    token: 0, selToken: 0, inflight: 0, lastReadAt: -Infinity, lastExplicitAt: null, timer: null, retry: false,
    dropped: 0, revoked: 0, override: {},
  };
}

export const S = { internal: false, interactive: true, options: {}, ...blank() };

export function configure(options) {
  S.options = options && typeof options === 'object' ? options : {};
}

/** MOD-06 preferences: the manifest's userConfig (defaults off) plus this session's appearance overrides. */
export function prefs() {
  const o = S.options || {};
  const m = mark(o.mark);
  return {
    privacy: S.override.privacy ?? o.privacy === true,
    density: S.override.density ?? (o.density === 'comfortable' ? 'comfortable' : 'compact'),
    accent: ACCENTS.includes(o.accent) ? o.accent : 'suggestion',
    mark: m.text, markValid: m.valid, markCustom: Boolean(o.mark) && m.valid && m.text !== 'CG',
    band: o.prompt_band === true,
    autoOpen: o.auto_open === true,
  };
}

function redraw($) {
  $.ui.invalidate('ui.render');
}

const anyOpen = () => [...S.views.values()].some(v => v.open);
const anyPlaced = () => [...S.views.values()].some(v => v.open && v.placed);

// ---------------------------------------------------------------- notices: one replaceable area

/** tone: info | success | error. Errors stay until resolved or hidden; others go on the next explicit action. */
export function setNotice(text, tone = 'info', extra = {}) {
  S.notice = { text: clean(text, 400), tone, ...extra };
}

function settle() {
  if (S.notice && S.notice.tone !== 'error') S.notice = null;
}

// ---------------------------------------------------------------- views, selection context and local state

/** What every pane reads for: the committed main selection and the independent database context. */
export function context() {
  return { workflow: S.select ? S.select.workflow || null : null, ticket: S.select ? S.select.ticket || null : null, db: S.db };
}

const taskKey = () => (S.select ? (S.select.ticket || '') + '|' + (S.select.workflow || '') : '');

export function taskState() {
  const key = taskKey();
  let t = S.tasks.get(key);
  if (!t) {
    t = freshTask();
    S.tasks.set(key, t);
  }
  return t;
}

export const peekTask = () => S.tasks.get(taskKey()) || freshTask();

export function localOf(view) {
  let l = S.local.get(view.id);
  if (!l) {
    l = freshLocal(MODULES[view.kind]);
    S.local.set(view.id, l);
  }
  return l;
}

/** Render's read-only access: never creates or changes state. */
export function peekLocal(view) {
  return S.local.get(view.id) || freshLocal(MODULES[view.kind]);
}

export function readKey(req) {
  return [req.operation, req.workflow, req.group, req.cursor, req.flow, req.investigation, (req.pinned || []).join(','),
    req.ticket, req.status].map(x => x || '').join('|');
}

export const cachedRead = req => (req ? S.reads.get(readKey(req)) || null : null);
export const readError = req => (req ? S.errors.get(readKey(req)) || null : null);

/** The module's reads for a view, as the coordinator issues them (pure; render uses it for cache keys). */
export function viewReads(view) {
  return MODULES[view.kind].reads(context(), peekLocal(view), peekTask(), prefs());
}

function paneReads() {
  const out = [];
  const seen = new Set();
  for (const view of S.views.values()) {
    if (!view.open || !view.placed) continue;
    for (const req of viewReads(view)) {
      const key = readKey(req);
      if (!seen.has(key)) {
        seen.add(key);
        out.push(req);
      }
    }
  }
  return out;
}

function snapshotArgs() {
  const a = { operation: 'snapshot' };
  if (S.select && S.select.workflow) a.workflow = S.select.workflow;
  else if (S.select && S.select.ticket) a.ticket = S.select.ticket;
  if (prefs().privacy) a.privacy = true;
  return a;
}

// ---------------------------------------------------------------- revocation and failures

/** Generation change or revoked access: remove old visible state first, then reconcile (ARCH-04, UX-03). */
function revoke(text) {
  S.reads.clear();
  S.errors.clear();
  S.tasks.clear();
  S.select = null;
  S.pending = null;
  S.db = null;
  S.snapshot = null; // the summary names the old task and its titles: it goes with everything read under the old access
  for (const l of S.local.values()) {
    Object.assign(l, { draft: '', pages: {}, packet: '', message: '', lookup: null, alert: null, attempts: null,
      dbDraft: '', dbNotice: '' });
    if (DETAIL.has(l.screen)) Object.assign(l, { screen: 'task', back: [] });
  }
  S.notice = null;
  if (text) setNotice(text, 'error');
  S.revoked += 1;
}

const kindOf = err => (err instanceof BridgeError ? err.kind : 'unavailable');
export const textOf = err => clean(err && err.message, 200) || 'Companion read unavailable';

function failSnapshot(err) {
  const kind = kindOf(err);
  if (kind === 'profile' || kind === 'reload') {
    revoke('Profile or scope changed; earlier details were removed.');
    S.generation = null;
    S.retry = true;
  } else if (kind === 'setup' || kind === 'denied') {
    revoke('');
    S.snapshot = null;
    S.generation = null;
    S.problem = { kind, text: textOf(err) };
  } else {
    S.problem = { kind, text: textOf(err) }; // keep the last safe cached state (ARCH-02)
  }
}

function failRead(err, key, req) {
  const kind = kindOf(err);
  if (kind === 'profile') {
    revoke('Profile or scope changed; earlier details were removed.');
    S.generation = null;
    S.retry = true;
  } else if (kind === 'reload') { // a cursor from an older listing: start that list again without it
    const reset = pages => {
      for (const [name, p] of Object.entries(pages || {})) {
        if (req.cursor && p.cursors.includes(req.cursor)) pages[name] = { cursors: [], sub: 0 };
      }
    };
    for (const l of S.local.values()) reset(l.pages);
    for (const t of S.tasks.values()) reset(t.pages);
    setNotice('The list changed; showing its first page again.', 'info');
    S.reads.delete(key);
    S.retry = true;
  } else if (kind === 'denied' || kind === 'setup') {
    S.reads.delete(key); // content removed immediately
    S.errors.set(key, { kind, text: textOf(err) });
  } else {
    S.errors.set(key, { kind, text: textOf(err) }); // the cached read stays, labelled with its own failure
  }
}
// ---------------------------------------------------------------- the coordinator

async function readOne($, token, req) {
  const key = readKey(req);
  try {
    const data = await read($, req);
    if (token !== S.token) {
      S.dropped += 1;
      return false;
    }
    if (data.profile_generation !== S.generation) { // never restore another generation's content
      S.dropped += 1;
      S.retry = true;
      return false;
    }
    S.reads.set(key, data);
    S.errors.delete(key);
  } catch (err) {
    if (token !== S.token) return false;
    failRead(err, key, req);
    if (S.retry) return false;
  }
  return true;
}

async function cycle($, token, only) {
  if (!only) {
    let snap;
    try {
      snap = await read($, snapshotArgs());
    } catch (err) {
      if (token === S.token) failSnapshot(err);
      else S.dropped += 1;
      return;
    }
    if (token !== S.token) { // A06: a newer request superseded this one
      S.dropped += 1;
      return;
    }
    if (S.generation !== null && snap.profile_generation !== S.generation) {
      revoke('Profile or scope changed; earlier details were removed.');
      S.generation = snap.profile_generation;
      S.snapshot = null;
      S.retry = true;
      return;
    }
    S.generation = snap.profile_generation;
    const ctx = snap.context || {};
    if (S.select && ctx.state === 'absent') { // the selected record was revoked or removed
      revoke('This task is no longer available in your profile. Choose a task.');
      S.snapshot = snap;
      S.problem = null;
      return;
    }
    if (S.select && !S.select.workflow && ctx.state === 'explicit' && ctx.ticket === S.select.ticket && ctx.workflow) {
      S.select = { ticket: ctx.ticket, workflow: ctx.workflow }; // the ticket's one workflow, saved meanwhile
    }
    S.snapshot = snap;
    S.problem = null;
  }
  for (const req of paneReads()) {
    if (only && S.reads.has(readKey(req))) continue;
    if (!(await readOne($, token, req))) return;
  }
}

/** One bounded read of the open views. `periodic` waits out the 15 s minimum; explicit reasons do not.
 *  `fill` reads only what the shown screens miss (no snapshot): a screen change. */
export async function refresh($, reason, depth = 0) {
  if (!anyOpen()) return;
  const now = await $.clock.now();
  if (reason === 'periodic' && (S.inflight > 0 || now - S.lastReadAt < MIN_INTERVAL)) return;
  const only = reason === 'fill' && S.snapshot !== null;
  const token = only ? S.token : ++S.token;
  if (!only) S.lastReadAt = now;
  S.inflight += 1;
  S.retry = false;
  redraw($);
  try {
    await cycle($, token, only);
  } finally {
    S.inflight -= 1;
    redraw($);
  }
  if (S.retry && token === S.token && depth < 1) {
    S.retry = false;
    await refresh($, 'generation', depth + 1);
  }
}

/** Refresh saved data: the cached read only (no collector, model or provider), duplicates ignored. */
export async function refreshSaved($) {
  if (S.refreshing) return;
  S.refreshing = true;
  const before = S.revoked;
  setNotice('Reading saved data…', 'info');
  redraw($);
  try {
    await refresh($, 'action');
  } finally {
    S.refreshing = false;
  }
  if (S.revoked !== before && S.notice && S.notice.tone === 'error') {
    redraw($); // a revocation's own message stands
    return;
  }
  S.lastExplicitAt = await $.clock.now();
  const failed = S.problem || paneReads().some(r => S.errors.has(readKey(r)));
  if (failed) {
    setNotice(S.snapshot ? 'Showing an earlier saved view. Could not reload.' : 'Could not read saved data.', 'error',
      { retry: { kind: 'refresh' } });
  } else setNotice('Saved data reloaded. External sources were not checked.', 'success');
  redraw($);
}

function ensureTimer($) {
  if (!S.timer && anyOpen()) {
    S.timer = $.clock.every(MIN_INTERVAL, () => {
      tick($).catch(() => {});
    });
  }
}

function stopIfIdle() {
  if (S.timer && !anyOpen()) {
    S.timer.cancel();
    S.timer = null;
  }
}

/** The engine's record of this plugin's own panes wins over ours (a person's close, an unload, a reload). */
function reconcile(panes) {
  const open = new Map(panes.filter(p => p && PANES.has(p.id)).map(p => [p.id, p]));
  for (const view of S.views.values()) {
    const p = open.get(view.id);
    view.open = Boolean(p);
    view.placed = Boolean(p && p.isPlaced);
  }
  for (const [id, p] of open) {
    if (!S.views.has(id)) {
      const mod = PANES.get(id);
      S.views.set(id, { id, kind: mod.kind, open: true, placed: Boolean(p.isPlaced) });
    }
  }
}

async function tick($) {
  try {
    const panes = await $.ui.panes();
    if (Array.isArray(panes)) reconcile(panes);
  } catch (_) {
    // keep our own record
  }
  if (!anyOpen()) return stopIfIdle();
  if (anyPlaced()) await refresh($, 'periodic');
}

// ---------------------------------------------------------------- focus (explicit handlers only, never render)

/** The person moved the ring in one of our panes (Tab, arrows, a click): a later read then leaves it alone. */
export function noteFocus(e) {
  if (e && PANES.has(e.requestId) && e.origin && e.origin.kind === 'person') S.moved.add(e.requestId);
}

export async function focus($, id, key) {
  if (!key) return;
  try {
    await $.ui.focus({ requestId: id, key });
  } catch (_) {
    // the site does not hold the keys: the person's own focus stands
  }
}

/** The key an explicit arrival on a screen focuses. */
export function landing(view) {
  const l = peekLocal(view);
  if (l.screen === 'tasks') return S.typing === false ? 'filter-toggle' : 'ticket-key';
  if (l.screen === 'task') return 'primary';
  if (l.screen === 'attempts') return 'attempt-0';
  if (l.screen === 'more') return 'more-database';
  if (l.screen === 'updates') return 'filter-all';
  return 'back';
}

// ---------------------------------------------------------------- pane lifecycle (MOD-02A)

/** Open or focus one pane. Reopening a fresh, unchanged view focuses it with no read (A53). */
export async function open($, kind, how = {}) {
  const mod = MODULES[kind];
  if (!mod) return { opened: false, reason: 'Unknown view' };
  let view = S.views.get(mod.id);
  const wasOpen = Boolean(view && view.open);
  if (!view) {
    view = { id: mod.id, kind, open: false, placed: false };
    S.views.set(mod.id, view);
  }
  const local = localOf(view);
  if (how.screen) Object.assign(local, { screen: how.screen, back: [] });
  const asked = how.asked !== false;
  const pane = { id: mod.id, title: mod.title };
  if (asked) pane.focus = true;
  if (!mod.persistent && asked) pane.closeOnEscape = true;
  if (asked && kind === 'companion' && !S.sized) Object.assign(pane, { columns: 40, rows: 24 });
  let res;
  try {
    res = await $.ui.open(pane);
  } catch (err) {
    return { opened: false, reason: clean(err && err.message, 120) || 'The host refused to open the pane' };
  }
  if (kind === 'companion' && asked) S.sized = true;
  if (asked) S.moved.delete(mod.id);
  view.open = true;
  view.placed = Boolean(res && res.isPlaced === true);
  ensureTimer($);
  const now = await $.clock.now();
  const fresh = wasOpen && !how.reread && S.snapshot && now - S.lastReadAt < MIN_INTERVAL;
  if (view.placed && !fresh) await refresh($, 'open');
  else if (view.placed) await refresh($, 'fill');
  else redraw($);
  // After the initial read: focus this screen's landing control, unless the person already moved the ring.
  if (asked && view.placed && !S.moved.has(mod.id)) await focus($, mod.id, how.focus || landing(view));
  return { opened: true, placed: view.placed, reason: res && res.reason ? clean(res.reason, 160) : '' };
}

/** Our own bookkeeping for a close: the plugin's own `$.ui.close` does not raise its own `ui.close` hook. */
export function closed(id) {
  const view = S.views.get(id);
  if (view) {
    view.open = false;
    view.placed = false;
  }
  stopIfIdle();
}

export async function close($, id) {
  if (!PANES.has(id)) return;
  closed(id);
  try {
    await $.ui.close({ id });
    const panes = await $.ui.panes();
    if (Array.isArray(panes) && panes.some(p => p && p.id === id)) reconcile(panes); // a hook kept it open
    ensureTimer($);
  } catch (_) {
    // a refused close leaves our record closed; reopening reads again
  }
  redraw($);
}

/** session.start: panes that survived a hot reload come back; auto-open applies to the companion only. */
export async function startup($, e) {
  S.interactive = Boolean(e && e.isInteractive === true && e.surface);
  let panes = [];
  try {
    panes = await $.ui.panes();
  } catch (_) {
    panes = [];
  }
  if (Array.isArray(panes) && panes.some(p => p && PANES.has(p.id))) {
    reconcile(panes);
    ensureTimer($);
    $.clock.after(0, () => {
      refresh($, 'open').catch(() => {});
    });
  }
  if (!prefs().autoOpen || !S.interactive || (S.views.get(MAIN) || {}).open) return;
  let res;
  try {
    res = await $.ui.open({ id: MAIN, title: MODULES.companion.title }); // unasked: no focus, no size request
  } catch (_) {
    return;
  }
  const view = { id: MAIN, kind: 'companion', open: true, placed: Boolean(res && res.isPlaced) };
  S.views.set(view.id, view);
  localOf(view);
  ensureTimer($);
  if (view.placed) {
    $.clock.after(0, () => {
      refresh($, 'open').catch(() => {});
    });
  }
}

/** Close every owned compatibility pane (a committed task switch: none keeps an older task's context). */
async function closeTemporary($) {
  for (const view of [...S.views.values()]) if (view.open && view.id !== MAIN) await close($, view.id);
}

/** /clear or /resume: a new conversation. The valid selection stays and is revalidated; transient state goes.
 *  Durable execution ownership is untouched and never associated with the new conversation. */
export function newConversation($) {
  S.pending = null;
  S.nav = null;
  S.db = null;
  for (const l of S.local.values()) Object.assign(l, { packet: '', dbDraft: '', dbNotice: '', lookup: null });
  if (S.select) setNotice('New conversation. Still viewing ' + clean(S.select.ticket, 40) + '.', 'info');
  else settle();
  if (anyOpen()) {
    $.clock.after(0, () => {
      refresh($, 'generation').catch(() => {});
    });
  }
}

export function reset() {
  if (S.timer) S.timer.cancel();
  Object.assign(S, blank());
}
// ---------------------------------------------------------------- explicit actions (handlers only)

/** Hide message; while a copy is being read, Stop copying: it ends before the clipboard, with nothing copied. */
export function hide($) {
  const copying = S.copying && !S.copying.writing;
  if (copying) S.copying = null;
  S.notice = null;
  if (copying) setNotice('Copying stopped. Nothing was copied.', 'info');
  redraw($);
}

export function setLocal($, view, patch) {
  settle();
  Object.assign(localOf(view), patch);
  redraw($);
}

/** Show another screen of this pane. Top-level destinations clear the Back trail; detail screens push onto it. */
export async function go($, view, screen, from) {
  settle();
  const l = localOf(view);
  if (TOP.includes(screen)) l.back = [];
  else if (l.screen !== screen) l.back.push({ screen: l.screen, focus: from || null });
  l.screen = screen;
  redraw($);
  await refresh($, 'fill');
  await focus($, view.id, landing(view));
}

export async function back($, view) {
  settle();
  const l = localOf(view);
  const prev = l.back.pop() || { screen: 'task', focus: null };
  l.screen = prev.screen;
  redraw($);
  await refresh($, 'fill');
  await focus($, view.id, prev.focus || landing(view)); // Back returns to the control it came from
}

/** A compatibility pane's Back: the main pane at Task, for the current selection; this pane closes. */
export async function toTask($, view) {
  settle();
  await open($, 'companion', { screen: 'task' });
  if (view.id !== MAIN) await close($, view.id);
}

export function setDraft(view, value) {
  localOf(view).draft = String(value || '').slice(0, 80);
}

const sameTarget = (a, b) => Boolean(a && b) && (b.workflow ? a.workflow === b.workflow : a.ticket === b.ticket && !a.workflow);

/** Use: look the target up, then commit it with its snapshot (or keep everything as it was). Only the view changes. */
export async function select($, target, how = {}) {
  settle();
  const key = (target.workflow || '') + '|' + (target.ticket || '');
  if (S.pending && S.pending.key === key) return; // a repeated press while it is opening
  const main = S.views.get(MAIN) || { id: MAIN, kind: 'companion' };
  if (!how.force && S.select && sameTarget(S.select, target)) {
    Object.assign(localOf(main), { screen: 'task', back: [], message: '' });
    setNotice('Viewing ' + clean(S.select.ticket, 40) + '. Saved work is unchanged.', 'success');
    if (!(S.views.get(MAIN) || {}).open) await open($, 'companion', { screen: 'task' });
    else redraw($);
    await focus($, MAIN, 'primary');
    return;
  }
  const token = ++S.selToken;
  S.pending = { key, ticket: target.ticket || null, workflow: target.workflow || null, token };
  redraw($);
  const args = { operation: 'snapshot' };
  if (target.workflow) args.workflow = target.workflow;
  else args.ticket = target.ticket;
  if (prefs().privacy) args.privacy = true;
  let snap;
  try {
    snap = await read($, args);
  } catch (err) {
    if (!S.pending || S.pending.token !== token) {
      S.dropped += 1; // superseded by a later choice or a reset
      return;
    }
    S.pending = null;
    failSelect($, target, err);
    return;
  }
  if (!S.pending || S.pending.token !== token) {
    S.dropped += 1;
    return;
  }
  S.pending = null;
  if (S.generation !== null && snap.profile_generation !== S.generation) {
    revoke('Profile or scope changed; earlier details were removed.');
    S.generation = null;
    redraw($);
    await refresh($, 'generation');
    return;
  }
  const ctx = snap.context || {};
  if (!target.workflow && ctx.state === 'ambiguous' && ctx.ticket === target.ticket) {
    // Several repository attempts: nothing is committed until the person names one.
    const l = localOf(main);
    l.attempts = { ticket: ctx.ticket, candidates: (Array.isArray(ctx.candidates) ? ctx.candidates : []).slice(0, 10) };
    if (l.screen !== 'attempts') l.back.push({ screen: l.screen, focus: how.from || null });
    l.screen = 'attempts';
    l.message = '';
    if (!(S.views.get(MAIN) || {}).open) await open($, 'companion', {});
    else redraw($);
    await focus($, MAIN, 'attempt-0');
    return;
  }
  const ok = ctx.state === 'explicit' && (target.workflow ? ctx.workflow === target.workflow : ctx.ticket === target.ticket);
  if (!ok) {
    failSelect($, target, new BridgeError('denied', 'unavailable'));
    return;
  }
  const switching = !S.select || S.select.ticket !== ctx.ticket || (S.select.workflow || null) !== (ctx.workflow || null);
  S.select = { ticket: ctx.ticket, workflow: ctx.workflow || null };
  S.generation = snap.profile_generation;
  S.snapshot = snap;
  S.problem = null;
  S.token += 1; // an older in-flight cycle can no longer overwrite this commit
  if (switching) {
    S.db = null; // an independently chosen database view never follows a task switch; its saved record stays
    for (const l of S.local.values()) Object.assign(l, { packet: '', dbNotice: '' });
    await closeTemporary($);
  }
  const l = localOf(main);
  Object.assign(l, { screen: 'task', back: [], message: '', lookup: null, attempts: null });
  if (how.via === 'tasks') l.draft = '';
  setNotice('Viewing ' + clean(ctx.ticket, 40) + '. Saved work is unchanged.', 'success');
  if (!(S.views.get(MAIN) || {}).open) await open($, 'companion', { screen: 'task' });
  else await refresh($, 'fill');
  await focus($, MAIN, 'primary');
}

function failSelect($, target, err) {
  const t = clean(target.ticket || 'that task', 40);
  const main = S.views.get(MAIN) || { id: MAIN, kind: 'companion' };
  const l = localOf(main);
  const kind = kindOf(err);
  if (kind === 'denied' || kind === 'setup') {
    l.lookup = { ticket: target.ticket || null, state: 'unavailable' };
    if (l.screen === 'tasks') l.message = 'This ticket is not available in your saved work.';
    else setNotice('This ticket is not available in your saved work.', 'error');
  } else if (kind === 'profile' || kind === 'reload') {
    revoke('Profile or scope changed; earlier details were removed.');
    S.generation = null;
  } else if (S.select) {
    setNotice('Could not open ' + t + '. Still viewing ' + clean(S.select.ticket, 40) + '.', 'error',
      { retry: { kind: 'select', target } });
  } else {
    setNotice('Could not open ' + t + '.', 'error', { retry: { kind: 'select', target } });
  }
  redraw($);
}

/** Tasks → Ticket key → Find: validate, look up in saved authorized data, select only after it succeeds. */
export async function submitTicket($, view, value) {
  const l = localOf(view);
  l.draft = String(value || '').slice(0, 80);
  const ticket = ticketArg(value);
  if (!ticket) {
    settle();
    l.message = 'Enter a ticket key such as ABC-1001.';
    l.lookup = null;
    redraw($);
    return;
  }
  l.message = '';
  l.lookup = null;
  await select($, { ticket }, { via: 'tasks', from: 'ticket-key' });
}

/** Retry the action an error message names. */
export async function retry($) {
  const r = S.notice && S.notice.retry;
  if (!r) return;
  S.notice = null;
  if (r.kind === 'refresh') await refreshSaved($);
  else if (r.kind === 'select') await select($, r.target, { force: true });
  else if (r.kind === 'nav') await openBrowser($, r.dest, r.ctx, r.label);
}

/** Paged lists: `scope` local (Tasks, Updates) or task (Changes, criteria, trace). Native pages of five rows over a
 *  backend page; the backend cursor stack lets Previous return. Moving a page reads only the missing page. */
export async function page($, view, name, dir, data, scope = 'local') {
  settle();
  const pages = scope === 'task' ? taskState().pages : localOf(view).pages;
  const p = pages[name] || (pages[name] = { cursors: [], sub: 0 });
  const whole = name === 'updates' || name === 'graph';
  const rows = data ? data.items || data.rows : null;
  const loaded = Array.isArray(rows) ? rows.length : 0;
  const sub = p.sub < 0 ? Math.max(0, Math.ceil(loaded / NATIVE_PAGE) - 1) : p.sub;
  const next = data ? data.cursor || data.next_cursor : null;
  if (dir === 'next') {
    if (!whole && (sub + 1) * NATIVE_PAGE < loaded) p.sub = sub + 1;
    else if (next) {
      p.cursors.push(next);
      p.sub = 0;
    }
  } else if (dir === 'prev') {
    if (sub > 0) p.sub = sub - 1;
    else if (p.cursors.length) {
      p.cursors.pop();
      p.sub = whole ? 0 : -1; // the last native page of the previous backend page
    }
  } else {
    pages[name] = { cursors: [], sub: 0 };
  }
  redraw($);
  await refresh($, 'fill');
}

/** Updates filters (presentation only; the main selection never changes). */
export async function updates($, view, patch) {
  settle();
  const l = localOf(view);
  Object.assign(l, patch);
  l.pages.updates = { cursors: [], sub: 0 };
  redraw($);
  await refresh($, 'fill');
}

/** Tasks stage filter. */
export async function setGroup($, view, group) {
  settle();
  const l = localOf(view);
  l.group = group;
  l.pages.tasks = { cursors: [], sub: 0 };
  redraw($);
  await refresh($, 'fill');
}

/** Requirement trace: select a requirement by its stable ID (never an array index). */
export function trace($, id) {
  settle();
  taskState().traceId = id;
  redraw($);
}

export async function chooseDb($, view, value) {
  settle();
  const l = localOf(view);
  const arg = dbArg(value);
  if (!arg) {
    l.dbDraft = String(value || '').slice(0, 60);
    l.dbNotice = 'Enter a saved flow ID (f_…) or investigation ID (i_…).';
    redraw($);
    return;
  }
  S.db = arg;
  l.dbDraft = '';
  l.dbNotice = '';
  redraw($);
  await refresh($, 'fill');
}

export function leaveDb($) {
  settle();
  S.db = null; // the ticket selection is untouched (FLOW-11)
  redraw($);
}

/** Session appearance overrides; `null` is Reset spacing (density only: identity, records and privacy stay). */
export function appearance($, patch) {
  settle();
  if (patch === null) delete S.override.density;
  else Object.assign(S.override, patch);
  redraw($);
}

export async function copyText($, text, surface, done) {
  let res;
  try {
    res = await $.ui.copy({ text, surface });
  } catch (_) {
    res = { isCopied: false, reason: 'refused' };
  }
  if (res && res.isCopied) setNotice(done, 'success');
  else setNotice('Copy is unavailable here (' + clean(res && res.reason, 40) + '). Select the text yourself: ' + clean(text, 200), 'error');
  redraw($);
}

/** Open one exact local dashboard destination in the browser (explicit presses only; never a read, render, timer
 *  or lifecycle hook). A repeated press while one is opening is coalesced. */
export async function openBrowser($, dest, ctx = {}, label = 'the dashboard') {
  settle();
  const key = dest + '|' + JSON.stringify(ctx);
  if (S.nav && S.nav.pending && S.nav.key === key) return;
  const again = { kind: 'nav', dest, ctx, label };
  S.nav = { key, pending: true };
  setNotice('Opening ' + label + ' in your browser…', 'info');
  redraw($);
  let r;
  try {
    r = await navigate($, { destination: dest, ...ctx, profile_generation: S.generation || undefined });
  } catch (err) {
    S.nav = { key, pending: false };
    const kind = kindOf(err);
    const refused = kind === 'denied' || kind === 'setup' || kind === 'profile' || kind === 'invalid';
    setNotice((refused ? 'Could not open ' + label + ': ' : 'Could not open your browser: ') + textOf(err) + '.', 'error',
      kind === 'invalid' ? {} : { retry: again });
    redraw($);
    return;
  }
  S.nav = { key, pending: false };
  const who = (r.ticket ? r.ticket + ' · ' : '') + label;
  if (r.state === 'requested') setNotice('Browser requested for ' + who + '.', 'success');
  else if (r.state === 'launch_failed') setNotice('Could not open your browser.', 'error', { address: r.address, retry: again });
  else setNotice('The local dashboard is not available: ' + (r.reason || 'unknown reason') + '.', 'error', { retry: again });
  redraw($);
}

// ---------------------------------------------------------------- the approved handoff (docs/handoff-integrity.md)
// One complete, current copy or none: every press reads the text again, checks that all pages belong to one approval,
// checks length and SHA-256, and asks once more whether the approval still stands directly before the clipboard call.

const SAME = ['workflow', 'ticket', 'revision', 'profile_generation', 'scope_generation', 'plan', 'plan_digest', 'baseline',
  'context_digest', 'attempt', 'approved_at', 'expires_at', 'packet_digest', 'length', 'length_unit', 'state'];

/** Characters as the server counts them: Unicode code points, not JavaScript's UTF-16 units. */
export function codePoints(s) {
  let n = s.length;
  for (let i = 0; i < s.length - 1; i++) {
    const c = s.charCodeAt(i);
    if (c >= 0xd800 && c <= 0xdbff) {
      const d = s.charCodeAt(i + 1);
      if (d >= 0xdc00 && d <= 0xdfff) {
        n -= 1;
        i += 1;
      }
    }
  }
  return n;
}

const ROUND = (() => { // the SHA-256 constants, from the first primes as the standard defines them
  const frac = x => ((x - Math.floor(x)) * 0x100000000) | 0;
  const primes = [];
  for (let n = 2; primes.length < 64; n++) if (primes.every(p => n % p)) primes.push(n);
  return { h: primes.slice(0, 8).map(p => frac(Math.sqrt(p))), k: primes.map(p => frac(Math.cbrt(p))) };
})();

/** SHA-256 of a text's UTF-8 bytes, hexadecimal. The mod's runtime promises no crypto API, so this is plain code. */
export function sha256(text) {
  const src = new TextEncoder().encode(text);
  const data = new Uint8Array(((src.length + 72) >> 6) << 6);
  data.set(src);
  data[src.length] = 0x80;
  const view = new DataView(data.buffer);
  view.setUint32(data.length - 8, Math.floor(src.length / 0x20000000));
  view.setUint32(data.length - 4, (src.length << 3) >>> 0);
  const h = [...ROUND.h];
  const w = new Int32Array(64);
  const r = (x, n) => (x >>> n) | (x << (32 - n));
  for (let at = 0; at < data.length; at += 64) {
    for (let i = 0; i < 16; i++) w[i] = view.getInt32(at + i * 4);
    for (let i = 16; i < 64; i++) {
      const a = w[i - 15];
      const b = w[i - 2];
      w[i] = (w[i - 16] + (r(a, 7) ^ r(a, 18) ^ (a >>> 3)) + w[i - 7] + (r(b, 17) ^ r(b, 19) ^ (b >>> 10))) | 0;
    }
    let [a, b, c, d, e, f, g, z] = h;
    for (let i = 0; i < 64; i++) {
      const t = (z + (r(e, 6) ^ r(e, 11) ^ r(e, 25)) + ((e & f) ^ (~e & g)) + ROUND.k[i] + w[i]) | 0;
      const u = ((r(a, 2) ^ r(a, 13) ^ r(a, 22)) + ((a & b) ^ (a & c) ^ (b & c))) | 0;
      [z, g, f, e, d, c, b, a] = [g, f, e, (d + t) | 0, c, b, a, (t + u) | 0];
    }
    [a, b, c, d, e, f, g, z].forEach((x, i) => {
      h[i] = (h[i] + x) | 0;
    });
  }
  return h.map(x => (x >>> 0).toString(16).padStart(8, '0')).join('');
}

/** Why a copy ends without a clipboard call. `text` is shown; an empty one means the copy no longer matters. */
class CopyStop extends Error {
  constructor(code, text, how) {
    super(text);
    this.code = code;
    this.how = how;
  }
}

/** Copy approved handoff. Never submits, dispatches or records a copy. A repeated press joins the one under way. */
export async function copyHandoff($, view, workflow, surface) {
  if (S.copying && S.copying.workflow === workflow) return;
  settle();
  localOf(view).packet = '';
  const me = { workflow, generation: S.generation, selection: S.selToken, revoked: S.revoked };
  S.copying = me;
  setNotice('Checking the approval and reading the whole handoff…', 'info');
  redraw($);
  const nav = { kind: 'nav', dest: 'handoff', ctx: { workflow }, label: 'Handoff' };
  const review = { retry: nav, retryLabel: 'Review handoff' };
  const inBrowser = { retry: nav, retryLabel: 'Open Handoff' };
  const until = (await $.clock.now()) + COPY_MS;
  const incomplete = () => new CopyStop('incomplete', 'The approved handoff did not arrive whole. Nothing was copied. Press Copy again.');
  const mixed = () => new CopyStop('mixed', 'The approved handoff changed while it was read. Nothing was copied. Press Copy again.');
  const long = () => new CopyStop('too_long', 'The approved handoff is longer than this pane copies; nothing was copied. Copy it from Handoff in the browser, '
    + 'or save a plan version with fewer steps.', inBrowser);

  /** One fresh page, or a stop when this copy no longer matters or can't go on. */
  const page = async cursor => {
    let d;
    try {
      d = await read($, { operation: 'handoff', workflow, cursor });
    } catch (err) {
      stillWanted();
      if (kindOf(err) === 'profile' || kindOf(err) === 'denied') {
        throw new CopyStop('profile', 'This handoff is no longer available: ' + textOf(err) + '. Nothing was copied.');
      }
      throw new CopyStop('unreadable', 'Could not read the approved handoff: ' + textOf(err) + '. Nothing was copied.');
    }
    stillWanted();
    if (d.profile_generation !== me.generation) {
      throw new CopyStop('profile', 'Your profile changed. Nothing was copied. Refresh saved data, then choose the task again.');
    }
    if ((await $.clock.now()) > until) {
      throw new CopyStop('slow', 'Reading the approved handoff took too long. Nothing was copied. Press Copy again.');
    }
    if (d.state !== 'prepared_not_submitted' || typeof d.text !== 'string') {
      throw new CopyStop(d.code || 'unavailable', 'No approved handoff is ready to copy: ' + clean(d.reason || d.label, 300).replace(/\.$/, '')
        + '. Nothing was copied.', review);
    }
    if (!d.text || d.length_unit !== 'code_points') throw incomplete();
    return d;
  };
  const stillWanted = () => {
    const shown = S.views.get(view.id);
    if (S.copying !== me || S.revoked !== me.revoked) throw new CopyStop('superseded', '');
    if (!shown || !shown.open) throw new CopyStop('closed', 'Copying stopped because the pane was closed. Nothing was copied.');
    if (S.selToken !== me.selection || S.generation !== me.generation) {
      throw new CopyStop('selection', 'Copying stopped because you chose another task. Nothing was copied.');
    }
  };

  let reached = false;
  let refused = false;
  try {
    let first = null;
    let text = '';
    let points = 0;
    let cursor;
    const seen = new Set();
    for (let n = 0; ; n++) {
      if (n >= COPY_PAGES) throw long();
      const d = await page(cursor);
      first = first || d;
      if (first.length > COPY_PAGES * 65536) throw long(); // no page holds more characters than bytes
      if (SAME.some(k => d[k] !== first[k])) throw mixed();
      if (d.offset !== points) throw incomplete();
      text += d.text;
      points += codePoints(d.text);
      if (points > first.length) throw incomplete();
      if (!d.cursor) break;
      if (d.next !== points || seen.has(d.cursor)) throw incomplete();
      seen.add(d.cursor);
      cursor = d.cursor;
    }
    if (points !== first.length || sha256(text) !== first.packet_digest) throw incomplete();
    const asked = await $.clock.now();
    const last = await page();
    if (SAME.some(k => last[k] !== first[k]) || last.text !== first.text) throw mixed();
    const left = Date.parse(last.expires_at) - Date.parse(last.generated_at);
    const spent = (await $.clock.now()) - asked;
    stillWanted();
    if (!(spent < left)) {
      throw new CopyStop('expired', 'No approved handoff is ready to copy: the approval expired. Nothing was copied.', review);
    }
    reached = true;
    me.writing = true; // from here on Stop comes too late
    redraw($);
    let res;
    try {
      res = await $.ui.copy({ text, surface });
    } catch (_) {
      res = { isCopied: false, reason: 'refused' };
    }
    if (S.revoked !== me.revoked) return; // the notice about the changed profile stands
    if (res && res.isCopied) {
      setNotice(clean(first.ticket, 40) + ': Copied. Prepared; not submitted. Paste it into an ordinary Claude turn yourself; normal '
        + 'permissions apply. Nothing was sent or recorded.', 'success');
    } else {
      setNotice('The clipboard refused the handoff (' + (clean(res && res.reason, 40) || 'no reason given') + '). Nothing was copied. Prepared; not '
        + 'submitted. Press Copy again, or copy it from Handoff in the browser.', 'error', inBrowser);
    }
  } catch (err) {
    if (!(err instanceof CopyStop)) {
      if (!reached && S.copying === me) setNotice('Could not copy the approved handoff. Nothing was copied.', 'error', review);
    } else if (err.message) {
      setNotice(err.message, 'error', err.how || {});
      refused = err.how === review;
    }
  } finally {
    if (S.copying === me) S.copying = null;
    redraw($);
  }
  if (refused) await refresh($, 'action'); // the approval is gone: the step says so at once, not at the next poll
}
