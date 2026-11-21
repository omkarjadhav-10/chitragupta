// Chitragupta native companion (optional mod). Hooks are wiring only: commands open owned panes, the coordinator
// reads cached projections through the bridge, and `ui.render` draws from memory.
// Never here: $.prompt.submit or any prompt edit, $.command.run, permission/authorize/tool.check hooks, model calls,
// processes, network, files or settings. The one action beyond reading is `companion_open_workspace`, called only
// from an explicit button press to open an exact local dashboard page. Every other mod's panes and events pass through.
import { MODULES, PANES } from './panes.js';
import { band, pane } from './render.js';
import {
  S, appearance, back, chooseDb, close, closed, configure, copyHandoff, copyText, go, hide, leaveDb, localOf,
  newConversation, noteFocus, open, openBrowser, page, prefs, refreshSaved, reset, retry, select, setDraft, setGroup,
  setLocal, startup, submitTicket, toTask, trace, updates,
} from './session.js';
import { clean, ticketArg } from './text.js';

// Plain names: `$.command.register` takes letters, digits, `_` and `-`, so the core plugin's `/cg:` skills
// (including the global capture control `/cg:pause resume`) can never collide with these.
const ABOUT = {
  'cg-panel': 'Open or focus the Chitragupta companion (Task, Tasks, Updates); reads only',
  'cg-plan': 'Open Chitragupta Tasks to choose a task; reads only and never starts coding',
  'cg-resume': 'Select a saved Chitragupta task to view; reads only, capture is unaffected',
};

const HEADLESS = {
  'cg-panel': 'The Chitragupta companion pane needs a terminal or Desktop surface. Use /cg:resume, /cg:plan or /cg:dashboard.',
  'cg-plan': 'The Tasks pane needs a terminal or Desktop surface. Use /cg:plan, cli companion planner or /cg:dashboard.',
  'cg-resume': 'The resume pane needs a terminal or Desktop surface. Use /cg:resume <TICKET> or /cg:dashboard.',
};

const truthy = v => typeof v === 'string' && /^(1|true|yes|on)$/i.test(v.trim());

/** Chitragupta's own internal sessions (and the legacy name) get no commands, panes, polling or band. */
async function internal($) {
  try {
    if (truthy(await $.env.get('CHITRAGUPTA_INTERNAL'))) return true;
    return truthy(await $.env.get('WORKLOG_INTERNAL'));
  } catch (_) {
    return false; // unreadable environment: an ordinary session
  }
}

/** Button and input handlers. Each is created while drawing and runs only on the person's own act. */
function actions($) {
  return {
    go: (view, screen, from) => () => go($, view, screen, from),
    back: view => () => back($, view),
    toTask: view => () => toTask($, view),
    close: view => () => close($, view.id),
    select: (target, from) => () => select($, target, { from }),
    browser: (dest, ctx, label) => () => openBrowser($, dest, ctx, label),
    copyHandoff: (view, workflow) => press => copyHandoff($, view, workflow, press && press.surface),
    copyAddress: address => press => copyText($, address, press && press.surface, 'Copied the address. Paste it into your browser yourself.'),
    refresh: () => () => refreshSaved($),
    retry: () => () => retry($),
    hide: () => () => hide($),
    page: (view, name, dir, data, scope) => () => page($, view, name, dir, data, scope),
    updates: (view, patch) => () => updates($, view, patch),
    group: (view, group) => () => setGroup($, view, group),
    setLocal: (view, patch) => () => setLocal($, view, patch),
    trace: id => () => trace($, id), // Previous / Next requirement: session state only, by stable ID, no read
    alert: (view, item, from) => () => {
      localOf(view).alert = item; // viewing an alert changes nothing else: not the selection, not its state
      return go($, view, 'alert', from);
    },
    draft: view => value => setDraft(view, value),
    submitTicket: view => value => submitTicket($, view, value),
    filterText: view => value => {
      const l = localOf(view);
      const tasks = l.pages.tasks || { cursors: [], sub: 0 };
      setLocal($, view, { filterText: String(value || '').slice(0, 60), pages: { ...l.pages, tasks: { ...tasks, sub: 0 } } });
    },
    dbDraft: view => value => {
      localOf(view).dbDraft = String(value || '').slice(0, 60);
    },
    chooseDb: view => value => chooseDb($, view, value),
    leaveDb: () => () => leaveDb($),
    appearance: patch => () => appearance($, patch),
  };
}

/** One explicit command: open or focus the pane. Never forwards to another command or the prompt. */
async function command($, name, args) {
  if (S.internal) return {};
  if (!S.interactive) return { text: HEADLESS[name] };
  const raw = String(args || '').trim();
  const ticket = raw ? ticketArg(raw) : null;
  if (name === 'cg-panel' && /^close$/i.test(raw)) {
    await close($, MODULES.companion.id);
    return {};
  }
  if (raw && !ticket) return { text: 'Use /' + name + ' [TICKET], for example /' + name + ' ABC-1001.' };
  let result;
  if (ticket && name === 'cg-plan') {
    // Tasks with the key typed in: Find looks it up; nothing is selected or started by the command itself.
    result = await open($, 'companion', { screen: 'tasks' });
    localOf(S.views.get(MODULES.companion.id)).draft = ticket;
  } else if (ticket) {
    // Look the ticket up and select it for viewing only after the read succeeds; nothing starts.
    result = await open($, 'companion', { screen: 'task' });
    if (result.opened) await select($, { ticket }, {});
  } else if (name === 'cg-plan' || name === 'cg-resume') {
    result = await open($, 'companion', { screen: 'tasks' });
  } else {
    result = await open($, 'companion', {});
  }
  if (!result.opened) return { text: clean(result.reason, 160) + '. ' + MODULES.companion.fallback + '.' };
  if (!result.placed) return { text: 'The pane is open but not shown here (' + (result.reason || 'no surface places it') + '). ' + MODULES.companion.fallback + '.' };
  return {};
}

export function register(on, options) {
  configure(options);

  on('session.start', async ($, e, next) => {
    S.internal = await internal($);
    if (!S.internal) {
      await $.command.register({ name: 'cg-panel', description: ABOUT['cg-panel'], argumentHint: '[TICKET | close]' });
      await $.command.register({ name: 'cg-plan', description: ABOUT['cg-plan'], argumentHint: '[TICKET]' });
      await $.command.register({ name: 'cg-resume', description: ABOUT['cg-resume'], argumentHint: '[TICKET]' });
      await startup($, e);
    }
    return next(e);
  }).catch(($, e, next) => next(e));

  on('session.end', ($, e, next) => {
    if (e.reason === 'clear' || e.reason === 'resume') newConversation($);
    else reset();
    return next(e);
  }).catch(($, e, next) => next(e));

  // Literal names, so `claude plugin validate` reads each as a command this module answers itself.
  on('command.run', { command: 'cg-panel' }, ($, e) => command($, 'cg-panel', e.args));
  on('command.run', { command: 'cg-plan' }, ($, e) => command($, 'cg-plan', e.args));
  on('command.run', { command: 'cg-resume' }, ($, e) => command($, 'cg-resume', e.args));

  // A person's close mark, Escape, or an unload: bookkeeping for our own IDs only; the close always goes on.
  on('ui.close', ($, e, next) => {
    if (PANES.has(e.id)) closed(e.id);
    return next(e);
  }).catch(($, e, next) => next(e));

  // Where the person moves the focus ring in our panes: a later read leaves it there. Observed only; never moved.
  on('ui.focus', { component: 'Pane' }, ($, e, next) => {
    noteFocus(e);
    return next(e);
  }).catch(($, e, next) => next(e));

  on('ui.render', { component: 'Pane' }, ($, e, next) => {
    const mod = PANES.get(e.requestId);
    if (!mod || S.internal) return next(e);
    return pane($.ui.resolve(e), e, mod, actions($));
  }).catch(($, e, next) => {
    if (next.called || !PANES.has(e.requestId)) return next(e);
    const { Box, Text } = $.ui.resolve(e); // a broken view never takes the pane or the session down
    return Box({ key: 'render-failed', children: [Text({ wrap: 'wrap', children: [
      'Chitragupta could not draw this view. Use /cg:dashboard, /cg:resume or /cg:plan meanwhile.'] })] });
  });

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    if (S.internal || !prefs().band || e.props.hasSurvey) return next(e);
    const below = await next(e);
    return band($.ui.resolve(e), e, below);
  });
}
