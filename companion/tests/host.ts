// Shared synthetic host for the companion's kit tests: a fake backend behind the plugin's own MCP server (reads and
// the one navigation action), the pane/clipboard/focus host ops, and tripwires for everything the mod must never do.
// Synthetic data only.
import { expect, mock } from 'claude-code/testing';
import { codePoints, sha256 } from '../hooks/session.js';

export const PLUGIN = 'cg-companion';
export const SERVER = 'plugin:cg-companion:companion';
export const W1 = 'w_' + '1'.repeat(64);
export const W2 = 'w_' + '2'.repeat(64);
export const W3 = 'w_' + '3'.repeat(64);
export const W4 = 'w_' + '4'.repeat(64);
export const P1 = 'p_' + 'a'.repeat(64);
export const FLOW = 'f_abcdef12';
export const LOCATION = 'C:\\Users\\dev\\src\\shop-api';
export const CURSOR = 'eyJwYWdlIjoxfQ.' + '0123456789abcdef'.repeat(2);
export const OPS = ['snapshot', 'planner', 'detail', 'review', 'plan', 'changes', 'verification', 'jobs', 'handoff', 'database',
  'graph_summary', 'attention'];
export const DESTS = ['profile', 'setup', 'health', 'setup_ticket', 'new_attempt', 'task', 'plan', 'review', 'evidence', 'handoff',
  'updates', 'delivery', 'trace', 'database'];
const AT = '2026-11-09T10:42:00Z';
const cursorAt = (n: number) => 'o' + n + '.' + '0'.repeat(32);
const offsetOf = (c: any) => (typeof c === 'string' && /^o\d+\./.test(c) ? Number(c.slice(1, c.indexOf('.'))) : 0);

export function envelope(operation: string, gen: string, extra: Record<string, unknown> = {}) {
  return { schema_version: 1, operation, profile_id: 'pr_0001', profile_generation: gen, scope_generation: 'sc1',
    snapshot_id: 's_0001', generated_at: AT, timezone: 'UTC', privacy: false, ...extra };
}

export const HANDOFF = 'APPROVED PLAN p_aaaa\n1. Fix rounding\n2. Add tests';
/** One page of an approved handoff as companionviews returns it: `at` characters per page, signed by its cursor. */
export function handoffPage(args: any, gen: string, text = HANDOFF, at = 1000, over: Record<string, unknown> = {}) {
  const all = [...text];
  const off = offsetOf(args.cursor);
  const end = Math.min(all.length, off + at);
  const more = end < all.length;
  return envelope('handoff', gen, { workflow: args.workflow, ticket: 'ABC-1001', revision: 4, stage: 'approved',
    state: 'prepared_not_submitted', label: 'Prepared; not submitted', plan: P1, plan_digest: 'd'.repeat(64), baseline: 'b_1',
    context_digest: 'c'.repeat(64), attempt: 'x_1', dispatch: 'prepared', approved_at: AT, expires_at: '2026-11-09T10:47:00Z',
    packet_digest: sha256(text), length: codePoints(text), length_unit: 'code_points', offset: off, text: all.slice(off, end).join(''),
    next: more ? end : null, cursor: more ? cursorAt(end) : null, reason: null, code: null, ...over });
}

const TITLE = 'Correct discount calculation';
const masked = (args: any, title: string) => (args.privacy ? 'Title hidden (privacy mode)' : title);

function dbContext(args: any) {
  if (!args.flow && !args.investigation) return { available: false, reason: 'No database flow or investigation selected' };
  return { available: true, schema_version: 1, flow_id: args.flow || null, investigation_id: args.investigation || null,
    operation_label: 'Cancel order', environment: 'QA', last_evidenced_step: 'Cancellation recorded in Orders DB',
    largest_gap: 'Refund not observed in this query scope', next_action: 'Inspect consumer evidence',
    coverage: 'partial', freshness: 'stale', updated_at: AT,
    observations: [{ step: 'Order cancelled', status: 'observed', status_label: 'Observed at 10:42', observed_at: AT },
      { step: 'Refund issued', status: 'not_checked', status_label: 'Not checked', observed_at: null }] };
}

export const CARDS = [
  { id: 'card:ABC-1001', ticket: 'ABC-1001', title: TITLE, group: 'review_incomplete', group_label: 'Review incomplete',
    stage: 'review_incomplete', workflow: W1, attempts: [{ workflow: W1, stage: 'review_incomplete', repository: 'shop-api' }],
    action: 'Resume Task', why: 'Resumable: review incomplete · Priority High' },
  { id: 'card:ABC-1002', ticket: 'ABC-1002', title: 'Add refund webhook', group: 'new', group_label: 'New', stage: 'new',
    workflow: null, attempts: [], action: 'Generate Plan', why: 'Assigned or included in your profile' },
  { id: 'card:ABC-1003', ticket: 'ABC-1003', title: 'Split invoice export', group: 'paused', group_label: 'Paused',
    stage: 'paused', workflow: null, attempts: [{ workflow: W2, stage: 'paused', repository: 'shop-api' },
      { workflow: W3, stage: 'in_development', repository: 'shop-web' }], action: 'Choose attempt', why: 'Resumable: paused' },
  ...Array.from({ length: 9 }, (_, i) => ({ id: 'card:ABC-20' + String(i).padStart(2, '0'), ticket: 'ABC-20' + String(i).padStart(2, '0'),
    title: 'Backlog item ' + i, group: 'new', group_label: 'New', stage: 'new', workflow: null, attempts: [], action: 'Generate Plan',
    why: 'Assigned or included in your profile' })),
];

const WCTX = { workflow: W1, revision: 3, stage: 'review_incomplete', situation: 'A', situation_label: 'Plan saved; review interrupted',
  stage_label: 'Plan review unfinished', repository: 'shop-api', summary: 'Discount fix saved; tests remain.',
  saved_at: '2026-11-17T21:50:00+05:30', has_plan: true, unread: 2, blocking: false,
  recovery: [{ state: 'stale', label: 'Review changed requirements', blocking: false }] };

/** Alerts: 46 branch alerts across tickets plus 4 required release reminders on ABC-1001. */
export function alerts(n = 50) {
  return Array.from({ length: n }, (_, i) => {
    const release = i < 4;
    const ticket = release ? 'ABC-1001' : 'ABC-' + (3000 + i);
    return { id: (release ? 'release:' : 'alert:') + ticket + ':k' + i, generation: 'a'.repeat(15) + (i % 10), kind: release ? 'release' : 'branch',
      ticket, label: release ? 'Resolve release mapping' : 'Review branch alert', text: 'Synthetic alert ' + i, source: release ? 'release tracking' : 'branch tracking',
      required: release, presentation: { state: 'active', until: null, changed: false, label: '' } };
  });
}

/** The default synthetic projections, by operation, shaped as companionviews returns them. */
export function backend(): Record<string, (args: any, gen: string) => any> {
  const all = alerts(50);
  return {
    snapshot: (args, gen) => {
      const w1 = args.workflow === W1 || args.ticket === 'ABC-1001';
      const known = ['ABC-1002', 'ABC-1003', ...CARDS.map(c => c.ticket)];
      let context: any = { state: 'absent', reason: 'No task selected', candidates: [] };
      let next: any = { label: 'Resume Task ABC-1001', text: 'Resumable: review incomplete', kind: 'planner', evidence: ['card:ABC-1001'],
        ticket: 'ABC-1001', workflow: W1, id: 'use_suggestion', destination: null, section: null };
      let suggestion: any = { ticket: 'ABC-1001', workflow: W1, basis: 'Resumable: review incomplete', source: 'planner', legacy: false,
        attempts: 1, stage: 'review_incomplete', stage_label: 'Plan review unfinished', repository: 'shop-api', saved_at: '2026-11-17T16:20:00Z' };
      let focus: any = null;
      let wctx: any = null;
      if (w1) {
        context = { state: 'explicit', ticket: 'ABC-1001', workflow: W1, candidates: [] };
        next = { label: 'Review saved plan', text: 'The plan is saved; its review was interrupted', kind: 'workflow', evidence: ['checkpoint:r3'],
          ticket: 'ABC-1001', workflow: W1, id: 'review_plan', destination: 'review', section: null };
        focus = { ticket: 'ABC-1001', title: masked(args, TITLE), repository: 'shop-api', jira_status: 'In Progress' };
        wctx = WCTX;
        suggestion = null;
      } else if (args.workflow === W2 || args.workflow === W3) {
        const id = args.workflow;
        context = { state: 'explicit', ticket: 'ABC-1003', workflow: id, candidates: [] };
        next = { label: 'Review continuation', text: 'Continue', kind: 'workflow', ticket: 'ABC-1003', workflow: id, id: 'review_next_step' };
        focus = { ticket: 'ABC-1003', title: masked(args, 'Split invoice export'), repository: id === W2 ? 'shop-api' : 'shop-web' };
        wctx = { ...WCTX, workflow: id, stage: 'paused', stage_label: 'Paused', repository: id === W2 ? 'shop-api' : 'shop-web', unread: 0, recovery: [] };
        suggestion = null;
      } else if (args.ticket === 'ABC-1003') {
        context = { state: 'ambiguous', ticket: 'ABC-1003', workflow: null, reason: 'Several attempts; choose one',
          candidates: [{ workflow: W2, ticket: 'ABC-1003', stage: 'paused', stage_label: 'Paused', repository: 'shop-api', saved_at: AT },
            { workflow: W3, ticket: 'ABC-1003', stage: 'in_development', stage_label: 'In development', repository: 'shop-web', saved_at: AT }] };
        next = { label: 'Choose a task', kind: 'selection', id: 'choose_attempt', ticket: 'ABC-1003', workflow: null };
        suggestion = null;
      } else if (args.ticket && known.includes(args.ticket)) {
        context = { state: 'explicit', ticket: args.ticket, workflow: null, candidates: [] };
        next = { label: 'Set up task', text: 'No Companion plan saved', kind: 'setup_task', ticket: args.ticket, workflow: null,
          id: 'setup_task', destination: 'setup_ticket' };
        focus = { ticket: args.ticket, title: masked(args, (CARDS.find(c => c.ticket === args.ticket) || {}).title || 'Recorded ticket'), repository: null };
        suggestion = null;
      } else if (args.ticket) {
        context = { state: 'absent', reason: 'The selected ticket is unavailable in this profile', candidates: [] };
        next = null;
        suggestion = null;
      }
      return envelope('snapshot', gen, {
        state: 'ready', empty: null, privacy: Boolean(args.privacy), context, focus, next_action: next, workflow_context: wctx, suggestion,
        attention_summary: { total: all.length, more: true, items: all.slice(0, 10), coverage: 'partial' },
        sources: [
          { id: 'git', label: 'Git commits', state: 'Connected', observed_at: AT, freshness: 'current', recovery: '' },
          { id: 'jira', label: 'Jira', state: 'Stale', observed_at: AT, freshness: 'stale', recovery: 'Open Health to see why the background run is behind' },
          { id: 'jev', label: 'Jev evaluation', state: 'Unavailable', observed_at: null, freshness: 'unknown', recovery: 'Jev evaluation is unavailable' }],
        capabilities: { mutations: { available: false, reason: 'Read-only projection' } },
        database_context: dbContext(args), items: CARDS.slice(0, 3).map(c => ({ ...c, title: masked(args, c.title) })), more: false, cursor: null,
      });
    },
    planner: (args, gen) => {
      const g = args.group || 'all';
      const pool = (g === 'all' ? CARDS : CARDS.filter(c => c.group === g || (g === 'plan_review' && ['planned', 'review_incomplete'].includes(c.group))))
        .map(c => ({ ...c, title: masked(args, c.title) }));
      const off = offsetOf(args.cursor);
      const page = pool.slice(off, off + 10);
      const more = off + 10 < pool.length;
      return envelope('planner', gen, { state: 'ready', empty: null, privacy: Boolean(args.privacy), group: g,
        groups: [], completed: { collapsed: true, count: 1 }, total: pool.length, offset: off,
        items: page, more, cursor: more ? cursorAt(off + 10) : null });
    },
    attention: (args, gen) => {
      const status = args.status || 'active';
      const pool = all.filter(a => (status === 'active') && (!args.ticket || a.ticket === args.ticket));
      const off = offsetOf(args.cursor);
      const page = pool.slice(off, off + 10);
      const more = off + 10 < pool.length;
      return envelope('attention', gen, { status, ticket: args.ticket || null, active_total: all.length, quiet_total: 0, total: pool.length,
        offset: off, more, cursor: more ? cursorAt(off + 10) : null, items: page, required_quiet: 0, left_out: 1, coverage: 'partial' });
    },
    detail: (args, gen) => envelope('detail', gen, { privacy: Boolean(args.privacy), workflow: args.workflow, ticket: 'ABC-1001',
      title: masked(args, TITLE), repository: 'shop-api', stage: 'review_incomplete', situation: 'A',
      measures: { plan_coverage: { state: 'unavailable', label: 'Evaluation unavailable', percent: null, numerator: 0, denominator: 2 },
        implementation_progress: { numerator: 2, denominator: 3, percent: 67 },
        functional_verification: { numerator: 1, denominator: 4, percent: 25, gaps: [] } },
      changes: { total: 2, first_use: false, label: null, items: [] },
      verification: { rows: [{ criterion: 'ac1', status: 'Verified', applicability: 'Verified by current applicable test evidence' }], more: false },
      delivery: { release: 'November update', reminders: [{ kind: 'mapping', label: 'Resolve release mapping', text: 'Map shop-api' }] },
      prs: [{ id: 'pr:shop-api:41', outcome: 'open', review: 'changes_requested', head: 'abc1234def567', label: 'Fix discount rounding' }],
      ci: [], decisions: [{ text: 'Round half up, per the finance rule' }],
      continuation: { carry_forward: [{ step: 'one' }], remaining: ['two'], revalidate: [], verification: ['check'], criteria: ['ac2'],
        requested_changes: ['pr:shop-api:41'], head_gaps: [], scope: 'Resume Execution only for explicitly selected requested work' } }),
    verification: (args, gen) => {
      const rows = Array.from({ length: 12 }, (_, i) => ({ criterion: 'ac' + (i + 1), status: i % 3 ? 'Unverified' : 'Verified',
        text: 'Criterion wording ' + (i + 1), applicability: 'Unverified: no current applicable evidence' }));
      return envelope('verification', gen, { workflow: args.workflow, rows, total: rows.length, offset: 0, more: false, cursor: null,
        measures: { plan_coverage: { state: 'unavailable', label: 'Evaluation unavailable', numerator: 0, denominator: 2 },
          implementation_progress: { numerator: 2, denominator: 3, percent: 67 },
          functional_verification: { numerator: 1, denominator: 4, percent: 25 } } });
    },
    changes: (args, gen) => {
      const items = Array.from({ length: 7 }, (_, i) => ({ id: 'commit:' + i, label: 'Commit ' + i + ' in shop-api', observed_at: AT }));
      return envelope('changes', gen, { workflow: args.workflow, total: items.length, items, offset: 0, more: false, cursor: null, unprocessed_total: 1 });
    },
    review: (args, gen) => envelope('review', gen, { workflow: args.workflow, ticket: 'ABC-1001', stage: 'review_incomplete',
      selected_plan: P1, approved_plan: null, versions: [{ id: P1, source: 'claude', selected: true, number: 1 }],
      evaluation: { state: 'unavailable', label: 'Evaluation unavailable', percent: null, reason: 'Jev evaluation is unavailable under the current safety policy' },
      assessment: null }),
    jobs: (args, gen) => envelope('jobs', gen, { workflow: args.workflow, active: [], jobs: [] }),
    handoff: (args, gen) => handoffPage(args, gen),
    database: (args, gen) => envelope('database', gen, { database_context: dbContext(args) }),
    graph_summary: (args, gen) => graphSummary(args, gen),
  };
}

const VERIFIED = 'Verified within recorded scope';
const st = (state: string, basis = 'observed', reason = '') => ({ state, basis, reason });

/** One requirement row of `graph_summary` (graphviews._row): three statuses and the compact trace. */
export function graphRow(n: number, verification = 'Unverified', extra: Record<string, unknown> = {}) {
  return { id: 'gr_' + String(n).padStart(24, '0'), alias: 'ac' + n, ordinal: n, status: 'current', source: 'jira',
    text: 'Orders over limit ' + n + ' are rejected with a clear message', excluded: false,
    statuses: { combined: { plan_coverage: st('Covered', 'declared'), implementation: st('Linked', 'declared'),
      verification: st(verification, 'observed', 'no applicable passing evidence') }, scopes: [{}, {}] },
    compact: { plan: 'Plan v3', commit: 'a12bc3d', commits: 1, pr: { number: 214, state: 'open', ci: 'running' },
      run: 'passed; observed at 9f2e1c0', gap: verification === VERIFIED ? null : 'Current-revision verification has not been established' },
    ...extra };
}

/** `graph_summary` for a ticket: four requirements, ac2 critical (Failed). `over` replaces fields. */
export function graphSummary(args: any, gen: string, over: Record<string, unknown> = {}) {
  const rows = [graphRow(1, VERIFIED), graphRow(2, 'Failed'), graphRow(3), graphRow(4, VERIFIED)]
    .map(r => (args.privacy ? { ...r, text: 'hidden (privacy mode)' } : r));
  return envelope('graph_summary', gen, { privacy: Boolean(args.privacy), ticket: args.ticket,
    graph: { generation: 3, snapshot: 5, built_at: AT, state: 'ok', stale: false },
    critical: { total: 1, ids: [rows[1].id] }, rows, total: rows.length, offset: 0, next_cursor: null, ...over });
}

type Options = { env?: Record<string, string>; copy?: boolean; placed?: boolean };

/** Hooks beneath the plugin: the host's answers plus counters and tripwires. Call before the first `$` call. */
export function host(on: any, opts: Options = {}) {
  const calls = { connect: 0, reads: [] as any[], navs: [] as any[], opens: [] as any[], closes: [] as any[], copies: [] as string[],
    focuses: [] as any[], panes: 0, registered: [] as string[], beneath: [] as string[], prompts: 0, models: 0, processes: 0, fetches: 0 };
  const open = new Set<string>();
  const state = { gen: 'g1', data: backend(), late: {} as Record<string, number[]>, errors: {} as Record<string, string[]>,
    nav: (args: any) => ({ schema_version: 1, operation: 'open_workspace', destination: args.destination, label: 'Page',
      ticket: args.ticket || (args.workflow === W1 ? 'ABC-1001' : null), state: 'requested', address: 'http://127.0.0.1:7419/#/' + args.destination, reason: null }) as any };
  const clock = mock.clock(on, { now: 1_000_000 });
  mock.env(on, opts.env ?? {});
  on('session.start', ($: any, e: any) => ({ cwd: e.cwd }));
  on('session.end', ($: any, e: any) => ({ sessionId: e.sessionId }));
  on('command.register', ($: any, e: any) => {
    calls.registered.push(e.name);
    return { value: { command: e.name } };
  });
  on('mcp.connect', () => {
    calls.connect += 1;
    return { value: { isConnected: true, server: SERVER } };
  });
  on('mcp.call', async ($: any, e: any) => {
    if (e.tool === 'companion_open_workspace') {
      calls.navs.push({ server: e.server, tool: e.tool, args: e.args });
      const out = state.nav(e.args);
      if (typeof out === 'string') return { value: { content: [{ type: 'text', text: out }], isError: true } };
      return { value: { content: [{ type: 'text', text: JSON.stringify(out) }], isError: false } };
    }
    calls.reads.push({ server: e.server, tool: e.tool, args: e.args });
    const op = e.args && e.args.operation;
    const failure = (state.errors[op] || []).shift();
    const out = failure ? null : (state.data[op] ? state.data[op](e.args, state.gen) : envelope(op, state.gen));
    const delay = (state.late[op] || []).shift();
    if (delay) await clock.sleep(delay);
    if (failure) return { value: { content: [{ type: 'text', text: failure }], isError: true } };
    return { value: { content: [{ type: 'text', text: typeof out === 'string' ? out : JSON.stringify(out) }], isError: false } };
  });
  on('ui.open', ($: any, e: any) => {
    calls.opens.push({ ...e });
    open.add(e.id);
    return { value: opts.placed === false ? { isPlaced: false, reason: 'no-surface' } : { isPlaced: true } };
  });
  on('ui.close', ($: any, e: any) => {
    calls.closes.push({ ...e });
    open.delete(e.id);
    return { value: undefined };
  });
  on('ui.focus', { plugin: '*' }, ($: any, e: any) => {
    calls.focuses.push({ requestId: e.requestId, element: e.element || e.key, origin: e.origin && e.origin.kind });
    return { value: {} };
  });
  on('ui.panes', () => {
    calls.panes += 1;
    return { value: [...open].map(id => ({ id, title: id, isShown: true, isFocused: false, isPlaced: opts.placed !== false })) };
  });
  on('ui.copy', ($: any, e: any) => {
    calls.copies.push(e.text);
    return { value: opts.copy === false ? { isCopied: false, reason: 'no-clipboard' } : { isCopied: true } };
  });
  on('ui.render', { component: 'AbovePrompt' }, ($: any, e: any) => {
    const { Box } = $.ui.resolve(e);
    return Box({ key: 'engine-band', children: [] });
  });
  // Tripwires: none of these may ever be reached from the mod.
  on('command.run', ($: any, e: any) => {
    calls.beneath.push(e.command);
    return { text: 'reached beneath the mod' };
  });
  on('prompt.submit', () => {
    calls.prompts += 1;
    return { drop: 'tripwire' };
  });
  on('model.complete', () => {
    calls.models += 1;
    return { value: { isAnswered: false, reason: 'aborted' } };
  });
  on('process.run', () => {
    calls.processes += 1;
    return { deny: 'tripwire' };
  });
  on('http.fetch', () => {
    calls.fetches += 1;
    return { deny: 'tripwire' };
  });
  return { calls, clock, open, state, ops: () => calls.reads.map(r => r.args.operation) };
}

export const START = { cwd: 'C:/work/shop', surface: 'terminal' as const, isInteractive: true };

export function paneProps(cols = 44, rows = 24, title = 'Chitragupta') {
  return { title, isFocused: true, bodyColumns: Math.max(16, cols - 4), placement: 'inline' as const,
    scroll: { offset: 0, bodyRows: Math.max(4, Math.floor(rows / 3)) }, view: {} };
}

export function mountPane($: any, id: string, surface: any = 'terminal', cols = 44, rows = 24) {
  return $.ui.mount({ plugin: PLUGIN, component: 'Pane', requestId: id, surface, viewport: { columns: cols, rows },
    props: paneProps(cols, rows) });
}

export async function drawn(ui: any) {
  return JSON.stringify(await ui.drawn());
}

/** Every Button and Input drawn, in document order, with key, label and autoFocus. */
export async function controls(ui: any) {
  const found = [...await ui.findAll({ type: 'Button' }), ...await ui.findAll({ type: 'Input' })];
  const order = JSON.stringify(await ui.drawn());
  return found.map((n: any) => ({ type: n.type, key: n.key, label: n.props.label, autoFocus: n.props.autoFocus === true,
    at: order.indexOf('"key":"' + n.key + '"') }))
    .sort((a: any, b: any) => a.at - b.at);
}
/** The invariants every test ends on: only allowlisted reads and navigation of the plugin's own server, nothing else. */
export function clean(h: ReturnType<typeof host>) {
  for (const r of h.calls.reads) {
    expect(r.server).toBe(SERVER);
    expect(r.tool).toBe('companion_read');
    expect(OPS).toContain(r.args.operation);
  }
  for (const n of h.calls.navs) {
    expect(n.server).toBe(SERVER);
    expect(n.tool).toBe('companion_open_workspace');
    expect(DESTS).toContain(n.args.destination);
    expect(JSON.stringify(n.args)).not.toMatch(/https?:|\/cg:|[\\]/);
  }
  expect(h.calls.prompts).toBe(0);
  expect(h.calls.models).toBe(0);
  expect(h.calls.processes).toBe(0);
  expect(h.calls.fetches).toBe(0);
  expect(h.calls.beneath).toEqual([]);
}