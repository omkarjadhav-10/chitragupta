// MOD-02A: the registry of Chitragupta's own panes. The mod opens, focuses, closes and draws only these namespaced
// pane IDs; any other pane or event belongs to another mod and passes through untouched.
//
// One main pane, `cg-companion` (title Chitragupta), holds every destination as a replacement body: Task, Tasks,
// Updates, More and their detail screens. The four older pane IDs stay registered for compatibility (a pane that
// survived a reload, an old binding); each draws the matching new body for the MAIN selection, never a separate one,
// and its Back returns to Task. A screen declares the bounded projection reads it needs while it is shown.

const OK = Object.freeze({ ok: true });
const withPrivacy = (req, prefs) => (prefs.privacy ? { ...req, privacy: true } : req);

export const NAV = ['task', 'tasks', 'updates'];
export const SCREEN_NAME = {
  task: 'Task', tasks: 'Tasks', updates: 'Updates', more: 'More', evidence: 'Evidence', changes: 'Changes',
  next_step: 'Next step', pr_status: 'PR status', alert: 'Alert', attempts: 'Choose an attempt',
  plan_details: 'Plan details', database: 'Database', sources: 'Source status', appearance: 'Appearance', help: 'Advanced help',
};
export const NATIVE_PAGE = 5;     // cards / rows per native page
export const ALERT_PAGE = 10;     // the attention read's own page

/** The backend cursor of a paged list's current backend page (a stack, so Previous can return). */
export const pageCursor = (pages, name) => {
  const p = pages && pages[name];
  return p && p.cursors.length ? p.cursors[p.cursors.length - 1] : undefined;
};

/** The reads one screen needs for the committed selection `ctx` ({ workflow, ticket, db }). */
export function screenReads(screen, ctx, local, task, prefs) {
  const wf = ctx.workflow || null;
  const t = ctx.ticket || null;
  const p = req => withPrivacy(req, prefs);
  switch (screen) {
    case 'task':
    case 'next_step':
    case 'pr_status':
      return wf ? [p({ operation: 'detail', workflow: wf })] : [];
    case 'evidence':
      return [
        ...(wf ? [p({ operation: 'detail', workflow: wf }), { operation: 'verification', workflow: wf, cursor: pageCursor(task.pages, 'verification') }] : []),
        ...(t ? [p({ operation: 'graph_summary', ticket: t, cursor: pageCursor(task.pages, 'graph') })] : []),
      ];
    case 'changes':
      return wf ? [{ operation: 'changes', workflow: wf, cursor: pageCursor(task.pages, 'changes') }] : [];
    case 'tasks':
      return [p({ operation: 'planner', group: local.group && local.group !== 'all' ? local.group : undefined,
        cursor: pageCursor(local.pages, 'tasks') })];
    case 'updates':
      return [p({ operation: 'attention', status: local.status === 'quiet' ? 'quiet' : undefined,
        ticket: local.filter === 'task' && t ? t : undefined, cursor: pageCursor(local.pages, 'updates') })];
    case 'plan_details':
      return wf ? [p({ operation: 'review', workflow: wf })] : [];
    case 'database':
      return ctx.db && (ctx.db.flow || ctx.db.investigation) ? [p({ operation: 'database', ...ctx.db })] : [];
    default:
      return [];
  }
}

const reads = (ctx, local, task, prefs) => screenReads(local.screen, ctx, local, task, prefs);

export const MODULES = Object.freeze({
  companion: {
    kind: 'companion', id: 'cg-companion', title: 'Chitragupta', persistent: true, home: 'task',
    applicable: () => OK, reads,
    fallback: 'Text and dashboard: /cg:resume or /cg:plan, or /cg:dashboard then Companion',
  },
  // Compatibility IDs: the same bodies, bound to the main selection.
  planner: { kind: 'planner', id: 'cg-planner', title: 'Chitragupta', home: 'tasks', applicable: () => OK, reads,
    fallback: 'Text: /cg:plan; dashboard: /cg:dashboard then Companion' },
  review: { kind: 'review', id: 'cg-review', title: 'Chitragupta', home: 'plan_details', applicable: () => OK, reads,
    fallback: 'Dashboard: /cg:dashboard then Companion, Review' },
  database: { kind: 'database', id: 'cg-database', title: 'Chitragupta', home: 'database', applicable: () => OK, reads,
    fallback: 'Dashboard: /cg:dashboard then Database (#/db)' },
  pr: { kind: 'pr', id: 'cg-pr', title: 'Chitragupta', home: 'pr_status', applicable: () => OK, reads,
    fallback: 'Dashboard: /cg:dashboard then the ticket\'s Branches & PRs tab' },
});

/** Own pane ID -> module. Nothing outside this map is ever opened, closed, focused or drawn. */
export const PANES = new Map(Object.values(MODULES).map(m => [m.id, m]));

export const own = id => PANES.has(id);

/** The session-local UI state of one pane (never workflow truth, never persisted to disk). */
export function freshLocal(mod) {
  return { screen: mod.home, back: [], pages: {}, group: null, status: 'active', filter: 'all', filtersOpen: false,
    draft: '', filterText: '', taskDetails: null, message: '', lookup: null, alert: null, attempts: null, dbDraft: '', dbNotice: '',
    packet: '' };
}

/** Per-task detail state (requirement by stable ID, paged positions), kept for the session per workflow/ticket. */
export function freshTask() {
  return { traceId: null, pages: {} };
}
