// Screens of the main pane and the navigation boundary, in the installed host's kit: Updates (all 50 alerts, ten a
// page), alert detail, browser destinations and their failures, Evidence correctness, handoff copy, More, Database,
// privacy, band, compatibility pane IDs and coexistence with another mod. Synthetic data only.
import { expect, test } from 'claude-code/testing';
import { FLOW, PLUGIN, START, W1, W2, backend, clean, controls, drawn, envelope, graphRow, graphSummary, host, mountPane, paneProps } from './host.ts';

const BAND = { hasSurvey: false, isWorking: false, maxRows: 6, scroll: { offset: 0, bodyRows: 5 }, view: {} };
const band = ($: any, cols = 120, plugin = PLUGIN) => $.ui.mount({ plugin, component: 'AbovePrompt', surface: 'terminal',
  viewport: { columns: cols, rows: 40 }, props: { ...BAND, bodyColumns: cols - 5 } });

test('Updates: 50 active recorded alerts, every ten-row page reachable and unique, filters labelled apart from the badge', async ($, on) => {
  const h = host(on);
  await $.command.run({ command: 'cg-panel', args: 'ABC-1001' });
  const ui = await mountPane($, 'cg-companion');
  await ui.press({ key: 'nav-updates' });
  expect((await ui.find({ key: 'title' }))?.text).toBe('Chitragupta · Updates');
  expect((await ui.find({ key: 'updates-head' }))?.text).toBe('Alerts across your tasks');
  expect((await ui.find({ key: 'updates-count' }))?.text).toBe('50 active alerts');
  expect((await ui.find({ key: 'updates-scope' }))?.text).toBe('Recorded alerts only; some sources may be missing.');
  const seen: string[] = [];
  for (let page = 0; page < 5; page += 1) {
    expect((await ui.find({ key: 'updates-page-count' }))?.text).toBe('Showing ' + (page * 10 + 1) + '–' + (page * 10 + 10) + ' of 50');
    for (let i = 0; i < 10; i += 1) seen.push((await ui.find({ key: 'alert-' + i }))?.text || '');
    if (page < 4) await ui.press({ key: 'updates-page-next' });
  }
  expect(new Set(seen).size).toBe(50);
  expect(await ui.find({ key: 'updates-page-next' })).toBeUndefined();
  await ui.press({ key: 'updates-page-prev' });
  expect((await ui.find({ key: 'updates-page-count' }))?.text).toBe('Showing 31–40 of 50');
  await ui.press({ key: 'filter-task' });
  expect(h.calls.reads.at(-1).args).toEqual({ operation: 'attention', ticket: 'ABC-1001' });
  expect((await ui.find({ key: 'updates-filtered' }))?.text).toBe('ABC-1001: 4 active alerts in this view');
  expect((await ui.find({ key: 'updates-count' }))?.text).toBe('50 active alerts');
  expect((await ui.find({ key: 'nav-updates' }))?.props.label).toBe('› Updates (50)');
  expect((await ui.find({ key: 'updates-sources-summary' }))?.text).toBe('1 connected · 1 stale · 1 unavailable');
  await ui.press({ key: 'status-quiet' });
  expect(h.calls.reads.at(-1).args).toEqual({ operation: 'attention', status: 'quiet', ticket: 'ABC-1001' });
  expect((await ui.find({ key: 'updates-none' }))?.text).toBe('No acknowledged or snoozed alerts');
  expect(h.calls.navs).toEqual([]);
  await ui.unmount();
  clean(h);
});

test('View issue shows source, state and time without changing the selection; Manage alert opens its browser view', async ($, on) => {
  const h = host(on);
  await $.command.run({ command: 'cg-panel', args: 'ABC-1001' });
  const ui = await mountPane($, 'cg-companion');
  await ui.press({ key: 'nav-updates' });
  const snapshots = h.calls.reads.filter(r => r.args.operation === 'snapshot').length;
  await ui.press({ key: 'view-5' });
  expect((await ui.find({ key: 'title' }))?.text).toBe('Chitragupta · Alert');
  expect((await ui.find({ key: 'alert-source' }))?.text).toBe('Source: branch tracking');
  expect((await ui.find({ key: 'alert-state' }))?.text).toBe('State: Active');
  expect((await ui.find({ key: 'alert-time' }))?.text).toBe('Time: not recorded for this alert');
  await ui.press({ key: 'manage' });
  expect(h.calls.navs.at(-1).args).toEqual({ destination: 'updates', alert: 'alert:ABC-3005:k5', profile_generation: 'g1' });
  await ui.press({ key: 'back' });
  expect((await ui.find({ key: 'title' }))?.text).toBe('Chitragupta · Updates');
  await ui.press({ key: 'nav-task' });
  expect((await ui.find({ key: 'ticket' }))?.text).toContain('ABC-1001');
  expect(h.calls.reads.filter(r => r.args.operation === 'snapshot').length).toBe(snapshots);
  await ui.unmount();
  clean(h);
});

test('browser destinations: exact IDs only, coalesced while opening, honest launch failure with Copy address and Retry', async ($, on) => {
  const h = host(on);
  await $.command.run({ command: 'cg-panel', args: 'ABC-1001' });
  const ui = await mountPane($, 'cg-companion');
  expect((await ui.find({ key: 'primary' }))?.props.label).toBe('Review plan (browser)');
  await ui.press({ key: 'primary' });
  expect(h.calls.navs.at(-1).args).toEqual({ destination: 'review', workflow: W1, profile_generation: 'g1' });
  expect((await ui.find({ key: 'notice-text' }))?.text).toBe('Browser requested for ABC-1001 · Review.');
  h.state.nav = (args: any) => ({ schema_version: 1, operation: 'open_workspace', destination: args.destination, label: 'Review',
    ticket: 'ABC-1001', state: 'launch_failed', address: 'http://127.0.0.1:7419/#/companion?w=' + W1 + '&view=review', reason: 'Could not open your browser' });
  await ui.press({ key: 'primary' });
  expect((await ui.find({ key: 'notice-text' }))?.text).toBe('Could not open your browser.');
  expect((await ui.find({ key: 'notice-address' }))?.text).toBe('http://127.0.0.1:7419/#/companion?w=' + W1 + '&view=review');
  await ui.press({ key: 'copy-address' });
  expect(h.calls.copies.at(-1)).toBe('http://127.0.0.1:7419/#/companion?w=' + W1 + '&view=review');
  h.state.nav = (args: any) => ({ schema_version: 1, operation: 'open_workspace', destination: args.destination, label: 'Review', ticket: null,
    state: 'unavailable', address: null, reason: 'An older Chitragupta dashboard is running; it was left alone' });
  await ui.press({ key: 'primary' });
  expect((await ui.find({ key: 'notice-text' }))?.text).toBe('The local dashboard is not available: An older Chitragupta dashboard is running; it was left alone.');
  expect(await ui.find({ key: 'notice-address' })).toBeUndefined();
  const before = h.calls.navs.length;
  await ui.press({ key: 'retry' });
  expect(h.calls.navs.length).toBe(before + 1);
  h.state.nav = () => 'this task is unavailable in your profile';
  await ui.press({ key: 'primary' });
  expect((await ui.find({ key: 'notice-text' }))?.text).toContain('Could not open Review');
  // reads, redraws and polls never open the browser
  const n = h.calls.navs.length;
  await ui.redraw();
  await h.clock.advance(60_000);
  await ui.press({ key: 'refresh' });
  expect(h.calls.navs.length).toBe(n);
  await ui.unmount();
  clean(h);
});

test('Evidence: unavailable is never 0 of N, measures stay apart, a behind graph is qualified, and criteria page by five', async ($, on) => {
  const h = host(on);
  h.state.data.graph_summary = (args: any, gen: string) => graphSummary(args, gen, {
    graph: { generation: 3, snapshot: 5, built_at: '2026-11-17T10:00:00+05:30', state: 'behind', stale: true },
    rows: [graphRow(1, 'Verified within recorded scope'), graphRow(2, 'Verified within recorded scope')], total: 2, critical: { ids: [] } });
  await $.command.run({ command: 'cg-panel', args: 'ABC-1001' });
  const ui = await mountPane($, 'cg-companion');
  await ui.press({ key: 'evidence' });
  expect((await ui.find({ key: 'm-plan' }))?.text).toBe('Plan coverage (advisory): Evaluation unavailable');
  expect((await ui.find({ key: 'm-impl' }))?.text).toBe('Implementation steps: 2 of 3 (67%)');
  expect((await ui.find({ key: 'm-verify' }))?.text).toBe('Functional verification (weighted): 1 of 4 (25%)');
  expect(await drawn(ui)).not.toContain('0 of 2');
  expect((await ui.find({ key: 'trace-stale' }))?.text).toBe('Evidence may be out of date');
  expect((await ui.find({ key: 'trace-built' }))?.text).toContain('Built: 17 Nov, 04:30 UTC');
  expect(await ui.find({ key: 'trace-all' })).toBeUndefined();
  expect((await ui.find({ key: 'trace-head' }))?.text).toBe('Ticket-wide trace · All repository attempts');
  expect((await ui.find({ key: 'trace-impl' }))?.text).toContain('Linked (a recorded relationship, not tested)');
  expect((await ui.find({ key: 'trace-plan' }))?.text).toContain('Covered (declared, not evaluated)');
  expect((await ui.find({ key: 'trace-scopes' }))?.text).toContain('Combined across 2 repository attempts');
  expect((await ui.find({ key: 'criteria-page-count' }))?.text).toBe('Showing 1–5 of 12');
  await ui.press({ key: 'criteria-page-next' });
  await ui.press({ key: 'criteria-page-next' });
  expect((await ui.find({ key: 'criteria-page-count' }))?.text).toBe('Showing 11–12 of 12');
  expect((await ui.find({ key: 'recheck' }))?.props.label).toBe('Recheck saved evidence (browser)');
  await ui.press({ key: 'trace-full' });
  expect(h.calls.navs.at(-1).args).toMatchObject({ destination: 'trace', ticket: 'ABC-1001', requirement: 'gr_' + '1'.padStart(24, '0') });
  await ui.unmount();
  clean(h);
});

test('Evidence: requirement selection is by stable ID and survives reordering; Next and Previous read nothing', async ($, on) => {
  const h = host(on);
  await $.command.run({ command: 'cg-panel', args: 'ABC-1001' });
  const ui = await mountPane($, 'cg-companion');
  await ui.press({ key: 'evidence' });
  expect((await ui.find({ key: 'trace-which' }))?.text).toBe('Requirement 2 of 4 · ac2'); // the critical one first
  const reads = h.calls.reads.length;
  await ui.press({ key: 'trace-next' });
  expect((await ui.find({ key: 'trace-which' }))?.text).toBe('Requirement 3 of 4 · ac3');
  expect(h.calls.reads.length).toBe(reads);
  h.state.data.graph_summary = (args: any, gen: string) => graphSummary(args, gen, { rows: [graphRow(3), graphRow(1, 'Verified within recorded scope'), graphRow(2, 'Failed'), graphRow(4)] });
  await ui.press({ key: 'refresh' });
  expect((await ui.find({ key: 'trace-which' }))?.text).toBe('Requirement 1 of 4 · ac3');
  await ui.unmount();
  clean(h);
});

test('Next step, PR status and Changes are native details with exact browser follow-ups; reading acknowledges nothing', async ($, on) => {
  const h = host(on);
  await $.command.run({ command: 'cg-panel', args: 'ABC-1001' });
  const ui = await mountPane($, 'cg-companion');
  await ui.press({ key: 'changes' });
  expect((await ui.find({ key: 'changes-count' }))?.text).toBe('7 saved changes to review');
  expect((await ui.find({ key: 'changes-page-count' }))?.text).toBe('Showing 1–5 of 7');
  expect((await ui.find({ key: 'changes-unprocessed' }))?.text).toBe('1 newer record not processed yet; they are not counted above.');
  await ui.press({ key: 'changes-ack' });
  expect(h.calls.navs.at(-1).args).toMatchObject({ destination: 'task', workflow: W1, section: 'changes' });
  await ui.press({ key: 'back' });
  expect((await ui.find({ key: 'title' }))?.text).toBe('Chitragupta · Task');
  const base = h.state.data.snapshot;
  h.state.data.snapshot = (args: any, gen: string) => ({ ...base(args, gen), next_action: { id: 'review_pr', label: 'Open PR Review', ticket: 'ABC-1001', workflow: W1 } });
  await ui.press({ key: 'refresh' });
  expect((await ui.find({ key: 'primary' }))?.props.label).toBe('Review PR status');
  await ui.press({ key: 'primary' });
  expect((await ui.find({ key: 'pr-0' }))?.text).toBe('shop-api #41 · open · review: changes requested · head abc1234def56 · Fix discount rounding');
  expect((await ui.find({ key: 'pr-asked' }))?.text).toBe('Changes requested on: pr:shop-api:41');
  await ui.press({ key: 'pr-delivery' });
  expect(h.calls.navs.at(-1).args).toMatchObject({ destination: 'delivery', ticket: 'ABC-1001' });
  h.state.data.snapshot = (args: any, gen: string) => ({ ...base(args, gen), next_action: { id: 'review_next_step', ticket: 'ABC-1001', workflow: W1 } });
  await ui.press({ key: 'nav-task' });
  await ui.press({ key: 'refresh' });
  await ui.press({ key: 'primary' });
  expect((await ui.find({ key: 'step-remaining' }))?.text).toBe('Remaining: two');
  expect((await ui.find({ key: 'step-prepare' }))?.props.label).toBe('Prepare continuation (browser)');
  await ui.unmount();
  clean(h);
});

test('Copy approved handoff copies the complete packet and says Prepared; not submitted; no copy without one', async ($, on) => {
  const h = host(on);
  const base = h.state.data.snapshot;
  h.state.data.snapshot = (args: any, gen: string) => ({ ...base(args, gen), next_action: { id: 'copy_handoff', label: 'Copy approved plan', ticket: 'ABC-1001', workflow: W1 } });
  await $.command.run({ command: 'cg-panel', args: 'ABC-1001' });
  const ui = await mountPane($, 'cg-companion');
  expect((await ui.find({ key: 'primary' }))?.props.label).toBe('Copy approved handoff');
  await ui.press({ key: 'primary' });
  expect(h.calls.copies).toEqual(['APPROVED PLAN p_aaaa\n1. Fix rounding\n2. Add tests']);
  expect((await ui.find({ key: 'notice-text' }))?.text).toContain('Prepared; not submitted');
  h.state.data.handoff = (args: any, gen: string) => envelope('handoff', gen, { state: 'unavailable', reason: 'The approval expired; review it again', text: null });
  await ui.press({ key: 'primary' });
  expect((await ui.find({ key: 'notice-text' }))?.text).toContain('No approved handoff is ready to copy: The approval expired');
  expect((await ui.find({ key: 'notice-text' }))?.text).toContain('Nothing was copied');
  expect((await ui.find({ key: 'retry' }))?.props.label).toBe('Review handoff (browser)');
  expect(h.calls.copies).toHaveLength(1);
  await ui.unmount();
  clean(h);
});

test('identity unconfirmed: Set up your work profile with one browser action; nothing else is offered', async ($, on) => {
  const h = host(on);
  h.state.data.snapshot = (args: any, gen: string) => envelope('snapshot', gen, { state: 'identity_unconfirmed', context: { state: 'absent' },
    next_action: { id: 'setup_profile', label: 'Open profile setup' }, sources: [], attention_summary: { total: 0 } });
  await $.command.run({ command: 'cg-panel' });
  const ui = await mountPane($, 'cg-companion');
  expect((await ui.find({ key: 'setup-head' }))?.text).toBe('Set up your work profile');
  expect((await ui.find({ key: 'primary' }))?.props.label).toBe('Set up profile (browser)');
  expect((await ui.find({ key: 'nav-updates' }))?.props.label).toBe('Updates');
  await ui.press({ key: 'primary' });
  expect(h.calls.navs.at(-1).args).toEqual({ destination: 'profile', profile_generation: 'g1' });
  await ui.unmount();
  clean(h);
});

test('More: a short menu; Database reads saved context only, shows its independence and clears on request', async ($, on) => {
  const h = host(on);
  await $.command.run({ command: 'cg-panel', args: 'ABC-1001' });
  const ui = await mountPane($, 'cg-companion');
  await ui.press({ key: 'more' });
  const labels = (await controls(ui)).map(c => c.label);
  expect(labels.slice(0, 7)).toEqual(['Plan details', 'Drafts (browser)', 'Task actions (browser)', 'Database', 'Source status', 'Appearance', 'Advanced help']);
  await ui.press({ key: 'more-plan' });
  expect((await ui.find({ key: 'plan-eval' }))?.text).toContain('Automated evaluation: Evaluation unavailable');
  await ui.press({ key: 'back' });
  await ui.press({ key: 'more-database' });
  expect((await ui.find({ key: 'db-browse' }))?.props.label).toBe('Browse flows (browser)');
  await ui.input({ key: 'db-id', text: "f_zz'; drop table orders" });
  expect((await ui.find({ key: 'db-notice' }))?.text).toContain('saved flow ID (f_…)');
  await ui.input({ key: 'db-id', text: FLOW });
  expect(h.calls.reads.find(r => r.args.operation === 'database')?.args).toEqual({ operation: 'database', flow: FLOW });
  expect((await ui.find({ key: 'db-binding' }))?.text).toBe('Independent database context');
  expect((await ui.find({ key: 'db-op' }))?.text).toBe('Cancel order · QA');
  await ui.press({ key: 'db-journey' });
  expect(h.calls.navs.at(-1).args).toMatchObject({ destination: 'database', flow: FLOW, section: 'journey' });
  await ui.press({ key: 'db-clear' });
  expect((await ui.find({ key: 'db-binding' }))?.text).toContain('No database view chosen');
  await ui.press({ key: 'back' });
  await ui.press({ key: 'more-sources' });
  expect((await ui.find({ key: 'sources-read' }))?.text).toBe('Last read: 9 Nov, 10:42 UTC');
  expect((await ui.find({ key: 'source-line-2' }))?.text).toBe('Jev evaluation: Unavailable · observed never');
  await ui.unmount();
  clean(h);
});

test('Appearance: hide titles at once with no read; spacing reset leaves privacy; the mark is validated', { options: { mark: '\u001b[2JX' } }, async ($, on) => {
  const h = host(on);
  await $.command.run({ command: 'cg-panel', args: 'ABC-1001' });
  const ui = await mountPane($, 'cg-companion');
  await ui.press({ key: 'more' });
  await ui.press({ key: 'more-appearance' });
  const reads = h.calls.reads.length;
  await ui.press({ key: 'privacy' });
  expect(h.calls.reads.length).toBe(reads);
  await ui.press({ key: 'density-comfortable' });
  await ui.press({ key: 'reset-spacing' });
  expect((await ui.find({ key: 'privacy' }))?.props.label).toBe('Show titles');
  expect((await ui.find({ key: 'mark' }))?.text).toContain('the custom mark was rejected');
  await ui.press({ key: 'nav-task' });
  expect(await drawn(ui)).toContain('Title hidden (privacy mode)');
  expect(await drawn(ui)).not.toContain('Correct discount calculation');
  await ui.unmount();
  clean(h);
});

test('MOD-06: a short custom mark leads the header only', { options: { mark: 'ACME', density: 'comfortable', accent: 'none' } }, async ($, on) => {
  const h = host(on);
  await $.command.run({ command: 'cg-panel' });
  const ui = await mountPane($, 'cg-companion');
  expect((await ui.find({ key: 'title' }))?.text).toBe('ACME · Chitragupta · Task');
  await ui.unmount();
  clean(h);
});

test('MOD-05: the band is off by default; opted in, it names the selected task and its true next action', { options: { prompt_band: true } }, async ($, on) => {
  const h = host(on);
  await $.session.start(START);
  let b = await band($, 160);
  expect((await b.find({ key: 'cg-band' }))?.text).toContain('/cg-panel opens the companion');
  await b.unmount();
  await $.command.run({ command: 'cg-panel', args: 'ABC-1001' });
  b = await band($, 160);
  expect((await b.find({ key: 'cg-band' }))?.text).toContain('Selected ABC-1001 · next: Review plan');
  expect(await b.find({ key: 'engine-band' })).toBeDefined();
  await b.unmount();
  b = await band($, 50);
  expect((await b.find({ key: 'cg-band' }))?.text).toBe('CG · ABC-1001 · 50 alerts');
  await b.unmount();
  clean(h);
});

test('compatibility pane IDs draw the new body for the main selection and go Back to Task', async ($, on) => {
  const h = host(on);
  await $.command.run({ command: 'cg-panel', args: 'ABC-1001' });
  h.open.add('cg-pr');
  await $.session.start(START);
  const ui = await mountPane($, 'cg-pr');
  await h.clock.advance(1);
  expect((await ui.find({ key: 'title' }))?.text).toBe('Chitragupta · PR status');
  await ui.press({ key: 'to-task' });
  expect(h.calls.closes.map(c => c.id)).toContain('cg-pr');
  expect(h.calls.opens.at(-1).id).toBe('cg-companion');
  await ui.unmount();
  clean(h);
});

const OTHER = {
  name: 'other-mod',
  register(on: any) {
    on('session.start', async ($: any, e: any, next: any) => {
      await $.command.register({ name: 'other-pane', description: 'Another mod' });
      return next(e);
    });
    on('command.run', { command: 'other-open' }, async ($: any) => { await $.ui.open({ id: 'other-pane', title: 'Other' }); return { text: 'opened' }; });
    on('ui.render', { component: 'Pane' }, ($: any, e: any, next: any) => {
      if (e.requestId !== 'other-pane') return next(e);
      const { Box, Text } = $.ui.resolve(e);
      return Box({ key: 'other-root', children: [Text({ children: ['Other mod pane'] })] });
    });
  },
};

test('coexistence: another mod\'s pane is drawn by its own hooks; ours draws only its own IDs', { plugins: [OTHER] }, async ($, on) => {
  const h = host(on);
  await $.session.start(START);
  await $.command.run({ command: 'cg-panel', args: 'ABC-1001' });
  expect((await $.command.run({ command: 'other-open' })).text).toBe('opened');
  const other = await $.ui.mount({ plugin: 'other-mod', component: 'Pane', requestId: 'other-pane', surface: 'terminal',
    viewport: { columns: 100, rows: 40 }, props: paneProps(100, 40, 'Other') });
  expect(await drawn(other)).toContain('Other mod pane');
  expect(await drawn(other)).not.toContain('Chitragupta');
  const ours = await mountPane($, 'cg-companion');
  expect((await ours.find({ key: 'ticket' }))?.text).toContain('ABC-1001');
  await other.unmount();
  await ours.unmount();
  clean(h);
});

test('narrow and wide: 40, 28 and 20 body columns keep every action, never shorten a key or a verb with an ellipsis', { timeoutMs: 20_000 }, async ($, on) => {
  const h = host(on);
  const base = h.state.data.snapshot;
  h.state.data.snapshot = (args: any, gen: string) => {
    const s = base(args, gen);
    return s.context.state === 'absent' ? { ...s, suggestion: { ...s.suggestion, ticket: 'LONGPROJECTKEY-123456' },
      next_action: { ...s.next_action, ticket: 'LONGPROJECTKEY-123456' } } : s;
  };
  await $.command.run({ command: 'cg-panel' });
  for (const [cols, refresh] of [[160, 'Refresh saved data'], [44, 'Refresh saved data'], [32, 'Refresh saved data'], [24, 'Refresh']] as const) {
    const ui = await mountPane($, 'cg-companion', 'terminal', cols, 24);
    const cs = await controls(ui);
    expect(cs.map(c => c.key)).toEqual(['primary', 'nav-task', 'nav-tasks', 'nav-updates', 'more', 'refresh', 'close']);
    expect(cs.filter(c => c.autoFocus).map(c => c.key)).toEqual(['primary']);
    for (const c of cs) expect(String(c.label)).not.toContain('…');
    expect((await ui.find({ key: 'refresh' }))?.props.label).toBe(refresh);
    expect((await ui.find({ key: 'primary' }))?.props.label).toBe(cols - 4 >= 'Use LONGPROJECTKEY-123456'.length + 4 ? 'Use LONGPROJECTKEY-123456' : 'Use task');
    expect(await drawn(ui)).toContain('LONGPROJECTKEY-123456');
    expect((await ui.find({ key: 'nav' }))?.props.flexWrap).toBe('wrap');
    await ui.unmount();
  }
  const desktop = await mountPane($, 'cg-companion', 'desktop', 80, 30);
  expect((await desktop.find({ key: 'title' }))?.text).toBe('Chitragupta · Task');
  await desktop.unmount();
  clean(h);
});

// ---------------------------------------------------------------- the one next step, as the projection decides it

/** A step as chitragupta/nextaction.py sends it. tests/test_a18_next_action.py draws the pane with the real ones. */
function step(over: Record<string, unknown> = {}, place: Record<string, unknown> = {}) {
  return { v: 1, id: 'review_handoff', label: 'Review handoff', short: 'Review handoff', opens: 'Review handoff', group: 'changed', kind: 'recovery',
    text: 'Approval expired.', then: 'Read it again, tick the acknowledgement and prepare it once more.', enabled: true, disabled: '', gesture: 'open',
    place: { screen: null, destination: 'review', view: 'review', section: 'approval', workflow: W1, ticket: 'ABC-1001', href: '#/companion', ...place },
    waits: null, first: '', also: [], ways: [], fresh: { state: 'current', until: null }, ticket: 'ABC-1001', workflow: W1, ...over };
}
const answering = (h: any, next: any, more: Record<string, unknown> = {}) => {
  const base = backend().snapshot;
  h.state.data.snapshot = (args: any, gen: string) => ({ ...base(args, gen), next_action: next, ...more });
};

test('The step, its reason, why it comes first and its exact place come from the projection', async ($, on) => {
  const h = host(on);
  answering(h, step({ first: 'An approval that ran out can\'t be copied.', waits: { id: 'review_plan', label: 'Review plan' },
    also: [{ id: 'resolve_release', label: 'Resolve release mapping' }, { id: 'review_changes', label: 'Review changes' }] }));
  await $.command.run({ command: 'cg-panel', args: 'ABC-1001' });
  const ui = await mountPane($, 'cg-companion');
  expect((await ui.find({ key: 'next-text' }))?.text).toBe('Approval expired.');
  expect((await ui.find({ key: 'next-first' }))?.text).toBe('Why first: An approval that ran out can\'t be copied. Then: Review plan.');
  expect((await ui.find({ key: 'next-also' }))?.text).toBe('Also to settle: Resolve release mapping, Review changes');
  expect((await ui.find({ key: 'primary' }))?.props.label).toBe('Review handoff (browser)');
  await ui.press({ key: 'primary' });
  expect(h.calls.navs.at(-1).args).toEqual({ destination: 'review', workflow: W1, section: 'approval', profile_generation: 'g1' });
  // the step of a tree that another task holds opens that task, never this one
  answering(h, step({ id: 'review_owner', label: 'Review other task', short: 'Review owner' }, { destination: 'task', section: 'actions', workflow: W2, ticket: 'ABC-1003' }));
  await ui.press({ key: 'refresh' });
  await ui.press({ key: 'primary' });
  expect(h.calls.navs.at(-1).args).toEqual({ destination: 'task', workflow: W2, section: 'actions', profile_generation: 'g1' });
  await ui.unmount();
  clean(h);
});

test('A step with an unknown place is never guessed: the task is offered instead', async ($, on) => {
  const h = host(on);
  answering(h, step({ id: 'something_new', label: 'Delete everything' }, { destination: 'https://acme.test', section: 'x' }));
  await $.command.run({ command: 'cg-panel', args: 'ABC-1001' });
  const ui = await mountPane($, 'cg-companion');
  expect((await ui.find({ key: 'primary' }))?.props.label).toBe('View task (browser)');
  await ui.press({ key: 'primary' });
  expect(h.calls.navs.at(-1).args).toMatchObject({ destination: 'task', workflow: W1 });
  await ui.unmount();
  clean(h);
});

test('Narrow panes keep the verb: the short label, and the browser named above it', async ($, on) => {
  const h = host(on);
  answering(h, step({ id: 'review_requirements', label: 'Review changed requirements', short: 'Review criteria' }, { destination: 'plan', section: 'requirements' }));
  await $.command.run({ command: 'cg-panel', args: 'ABC-1001' });
  for (const [cols, label, hint] of [[84, 'Review changed requirements (browser)', false], [44, 'Review changed requirements', true], [32, 'Review criteria', true],
    [24, 'Review criteria', true]] as const) {
    const ui = await mountPane($, 'cg-companion', 'terminal', cols);
    expect((await ui.find({ key: 'primary' }))?.props.label).toBe(label);
    expect(Boolean(await ui.find({ key: 'primary-hint' }))).toBe(hint);
    await ui.unmount();
  }
  clean(h);
});

test('Stop copying ends before the clipboard, with nothing copied', async ($, on) => {
  const h = host(on);
  answering(h, step({ id: 'copy_handoff', label: 'Copy approved handoff', short: 'Copy handoff', gesture: 'copy', text: 'Ready.' },
    { destination: 'handoff', section: 'copy' }));
  await $.command.run({ command: 'cg-panel', args: 'ABC-1001' });
  const ui = await mountPane($, 'cg-companion');
  expect(await ui.find({ key: 'stop-copy' })).toBeUndefined();
  h.state.late.handoff = [50];
  const pressed = ui.press({ key: 'primary' });
  await h.clock.advance(10);
  expect((await ui.find({ key: 'stop-copy' }))?.props.label).toBe('Stop copying');
  await ui.press({ key: 'stop-copy' });
  await h.clock.advance(60);
  await pressed;
  expect(h.calls.copies).toEqual([]);
  expect((await ui.find({ key: 'notice-text' }))?.text).toBe('Copying stopped. Nothing was copied.');
  expect(await ui.find({ key: 'stop-copy' })).toBeUndefined();
  await ui.press({ key: 'primary' }); // it can be copied again at once
  expect(h.calls.copies).toHaveLength(1);
  await ui.unmount();
  clean(h);
});

test('A refused copy reads the task again at once: the step is no longer a copy', async ($, on) => {
  const h = host(on);
  answering(h, step({ id: 'copy_handoff', label: 'Copy approved handoff', short: 'Copy handoff', gesture: 'copy', text: 'Ready.' }, { destination: 'handoff', section: 'copy' }));
  await $.command.run({ command: 'cg-panel', args: 'ABC-1001' });
  const ui = await mountPane($, 'cg-companion');
  h.state.data.handoff = (args: any, gen: string) => envelope('handoff', gen, { state: 'unavailable', code: 'expired', reason: 'approval expired', text: null });
  answering(h, step());
  await ui.press({ key: 'primary' });
  expect(h.calls.copies).toEqual([]);
  expect((await ui.find({ key: 'notice-text' }))?.text).toContain('approval expired. Nothing was copied.');
  expect((await ui.find({ key: 'primary' }))?.props.label).toBe('Review handoff (browser)');
  expect(await drawn(ui)).not.toContain('Copy approved handoff');
  await ui.unmount();
  clean(h);
});

test('After a changed profile nothing of the old task is drawn, also when the next read fails', async ($, on) => {
  const h = host(on);
  await $.command.run({ command: 'cg-panel', args: 'ABC-1001' });
  const ui = await mountPane($, 'cg-companion');
  expect(await drawn(ui)).toContain('Correct discount calculation');
  h.state.errors.detail = ['profile changed during read; reload'];
  const good = h.state.data.snapshot;
  let reads = 0;
  // Every summary also suggests a task: without a selection the pane would draw that one, with its title.
  h.state.data.snapshot = (args: any, gen: string) => { reads += 1; if (reads > 1) throw new Error('no engine');
    return { ...good(args, gen), suggestion: { ticket: 'ABC-1001', workflow: W1, basis: 'Resumable: Discount fix saved', attempts: 1, stage_label: 'Plan saved' } }; };
  await ui.press({ key: 'refresh' });
  expect(reads).toBeGreaterThan(1);
  const seen = await drawn(ui);
  for (const gone of ['Correct discount calculation', 'ABC-1001', 'Discount fix saved', 'Review plan']) expect(seen).not.toContain(gone);
  expect((await ui.find({ key: 'notice-text' }))?.text).toContain('Profile or scope changed');
  await ui.unmount();
  clean(h);
});

test('Evidence says what a closure claims, what speaks against it and what stays unconfirmed', async ($, on) => {
  const h = host(on);
  const base = h.state.data.detail;
  h.state.data.detail = (args: any, gen: string) => ({ ...base(args, gen), closure: { state: 'known', label: '1 known criterion verified', allowed: {}, limits: [],
    closed: { as: 'known_work', label: 'Known work closed · 1 known criterion verified · full scope unconfirmed',
      contradicted: [{ code: 'pr_open', text: 'Pull request #8 is open since the closure.', contradicts: false }],
      limits: [{ code: 'scope_partial', text: 'What else the ticket asks is not confirmed.' }, { code: 'later_results', text: 'Later results are seen here only when they were recorded on this ticket.' }] } } });
  await $.command.run({ command: 'cg-panel', args: 'ABC-1001' });
  const ui = await mountPane($, 'cg-companion');
  await ui.press({ key: 'evidence' });
  expect((await ui.find({ key: 'closing-label' }))?.text).toBe('Known work closed · 1 known criterion verified · full scope unconfirmed');
  expect((await ui.find({ key: 'closing-against-0' }))?.text).toBe('Came in since: Pull request #8 is open since the closure.');
  expect((await ui.find({ key: 'closing-limit-0' }))?.text).toBe('Unconfirmed: What else the ticket asks is not confirmed.');
  expect(await drawn(ui)).not.toContain('Completed');
  await ui.press({ key: 'closing' });
  expect(h.calls.navs.at(-1).args).toEqual({ destination: 'evidence', workflow: W1, section: 'closure', profile_generation: 'g1' });
  await ui.unmount();
  clean(h);
});

test('Without any work the one button opens Setup with its reason', async ($, on) => {
  const h = host(on);
  h.state.data.snapshot = (args: any, gen: string) => envelope('snapshot', gen, { state: 'empty', empty: 'No recorded work yet.', context: { state: 'absent' }, sources: [],
    attention_summary: { total: 0 }, items: [], suggestion: null, next_action: step({ id: 'open_setup', label: 'Open setup', short: 'Open setup',
      text: 'Record your first session. Nothing is recorded yet.', ticket: null, workflow: null }, { destination: 'setup', section: null, workflow: null, ticket: null }) });
  await $.command.run({ command: 'cg-panel' });
  const ui = await mountPane($, 'cg-companion');
  expect((await ui.find({ key: 'next-text' }))?.text).toBe('Record your first session. Nothing is recorded yet.');
  expect((await ui.find({ key: 'primary' }))?.props.label).toBe('Open setup (browser)');
  await ui.press({ key: 'primary' });
  expect(h.calls.navs.at(-1).args).toEqual({ destination: 'setup', profile_generation: 'g1' });
  await ui.unmount();
  clean(h);
});
