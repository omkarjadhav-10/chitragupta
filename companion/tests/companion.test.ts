// The main pane's lifecycle and selection: Task / Tasks / Updates / More, transactional selection, the reported
// screenshot, conversation and close/reopen, polling, revocation and coexistence. Synthetic data only.
import { expect, test } from 'claude-code/testing';
import { HANDOFF, START, W1, W2, W3, clean, controls, drawn, envelope, handoffPage, host, mountPane } from './host.ts';

const LEGACY = (args: any, gen: string, base: any) => {
  const out = base(args, gen);
  if (!args.workflow && !args.ticket) {
    return { ...out, suggestion: { ticket: 'ABC-1001', workflow: null, legacy: true, attempts: 0, stage: 'legacy', basis: 'Unfinished earlier development' },
      next_action: { label: 'Resume Task ABC-1001', kind: 'planner', ticket: 'ABC-1001', workflow: null, id: 'use_suggestion' } };
  }
  if (args.ticket === 'ABC-1001') {
    return { ...out, context: { state: 'explicit', ticket: 'ABC-1001', workflow: null, candidates: [] }, workflow_context: null,
      focus: { ticket: 'ABC-1001', title: 'Recorded ticket' },
      next_action: { label: 'Set up task', kind: 'setup_task', ticket: 'ABC-1001', workflow: null, id: 'setup_task', destination: 'setup_ticket' } };
  }
  return out;
};

test('A53: no pane opens at startup; only the three plain commands are registered', async ($, on) => {
  const h = host(on);
  await $.session.start(START);
  expect(h.calls.registered).toEqual(['cg-panel', 'cg-plan', 'cg-resume']);
  expect(h.calls.opens).toEqual([]);
  expect(h.calls.reads).toEqual([]);
  clean(h);
});

test('/cg-panel opens Chitragupta at 40 x 24 with focus, reads once and offers the labelled suggestion, not a selection', async ($, on) => {
  const h = host(on);
  await $.command.run({ command: 'cg-panel' });
  expect(h.calls.opens[0]).toMatchObject({ id: 'cg-companion', title: 'Chitragupta', focus: true, columns: 40, rows: 24 });
  expect(h.ops()).toEqual(['snapshot']);
  const ui = await mountPane($, 'cg-companion');
  expect((await ui.find({ key: 'title' }))?.text).toBe('Chitragupta · Task');
  expect((await ui.find({ key: 'suggest-head' }))?.text).toBe('Pick up saved work?');
  expect((await ui.find({ key: 'suggest-where' }))?.text).toBe('shop-api · Plan review unfinished');
  expect((await ui.find({ key: 'suggest-saved' }))?.text).toBe('Last saved: 17 Nov, 16:20 UTC');
  const keys = (await controls(ui)).map(c => c.key);
  expect(keys).toEqual(['primary', 'nav-task', 'nav-tasks', 'nav-updates', 'more', 'refresh', 'close']); // primary before navigation
  expect((await ui.find({ key: 'primary' }))?.props).toMatchObject({ label: 'Use ABC-1001', variant: 'primary', autoFocus: true });
  expect((await ui.find({ key: 'nav-updates' }))?.props.label).toBe('Updates (50)');
  const tree = await drawn(ui);
  for (const gone of ['No task selected', 'Resume Task', 'Open plan editor', 'Database Investigation', 'Daily Planner', 'Read cached updates']) {
    expect(tree).not.toContain(gone);
  }
  const labels = (await controls(ui)).map(c => c.label);
  for (const tab of ['Focus', 'Evidence', 'Attention', 'Settings']) expect(labels).not.toContain(tab);
  await ui.unmount();
  clean(h);
});

test('reported screenshot: legacy suggestion A; Use selects only A; setup opens only on a second, deliberate press; B never inferred', async ($, on) => {
  const h = host(on);
  const base = h.state.data.snapshot;
  h.state.data.snapshot = (args: any, gen: string) => LEGACY(args, gen, base);
  await $.command.run({ command: 'cg-panel' });
  const ui = await mountPane($, 'cg-companion');
  expect((await ui.find({ key: 'suggest-head' }))?.text).toBe('Choose work to view');
  expect((await ui.find({ key: 'suggest-basis' }))?.text).toBe('Suggested from saved activity:');
  expect((await ui.find({ key: 'suggest-ticket' }))?.text).toBe('ABC-1001');
  expect((await ui.find({ key: 'suggest-plan' }))?.text).toBe('No Companion plan saved.');
  expect(await drawn(ui)).not.toContain('ABC-1002');
  await ui.press({ key: 'primary' }); // first Enter: selection only
  expect(h.calls.reads.at(-1)?.args ?? {}).toBeDefined();
  expect(h.calls.reads.find(r => r.args.operation === 'snapshot' && r.args.ticket === 'ABC-1001')).toBeDefined();
  expect(h.calls.navs).toEqual([]);
  expect((await ui.find({ key: 'notice-text' }))?.text).toContain('Viewing ABC-1001. Saved work is unchanged.');
  expect((await ui.find({ key: 'where' }))?.text).toBe('No Companion plan saved');
  expect((await ui.find({ key: 'primary' }))?.props.label).toBe('Set up task (browser)');
  expect((await ui.find({ key: 'primary' }))?.props.autoFocus).toBe(true);
  await ui.press({ key: 'primary' }); // a second, deliberate activation opens the baseline form
  expect(h.calls.navs.map(n => n.args)).toEqual([{ destination: 'setup_ticket', ticket: 'ABC-1001', profile_generation: 'g1' }]);
  expect((await ui.find({ key: 'notice-text' }))?.text).toBe('Browser requested for ABC-1001 · Task setup.');
  // Tasks → ABC-1002: its own setup, never A's next step
  await ui.press({ key: 'nav-tasks' });
  expect((await ui.find({ key: 'ticket-key' }))?.props.autoFocus).toBe(true);
  await ui.input({ key: 'ticket-key', text: 'abc-1002' });
  expect((await ui.find({ key: 'ticket' }))?.text).toContain('ABC-1002');
  expect((await ui.find({ key: 'next-text' }))?.text).not.toContain('ABC-1001');
  expect((await ui.find({ key: 'primary' }))?.props.label).toBe('Set up task (browser)');
  await ui.press({ key: 'primary' });
  expect(h.calls.navs.at(-1).args).toMatchObject({ destination: 'setup_ticket', ticket: 'ABC-1002' });
  await ui.unmount();
  clean(h);
});

test('selection is transactional: a failed switch keeps the previous task and the typed key, then Retry', async ($, on) => {
  const h = host(on);
  await $.command.run({ command: 'cg-panel', args: 'ABC-1001' });
  const ui = await mountPane($, 'cg-companion');
  expect((await ui.find({ key: 'ticket' }))?.text).toContain('ABC-1001');
  await ui.press({ key: 'nav-tasks' });
  h.state.errors.snapshot = ['Companion read failed'];
  await ui.input({ key: 'ticket-key', text: 'ABC-1002' });
  expect((await ui.find({ key: 'notice-text' }))?.text).toBe('Could not open ABC-1002. Still viewing ABC-1001.');
  expect((await ui.find({ key: 'ticket-key' }))?.props.value).toBe('ABC-1002');
  await ui.press({ key: 'nav-task' });
  expect((await ui.find({ key: 'ticket' }))?.text).toContain('ABC-1001');
  await ui.press({ key: 'retry' });
  expect((await ui.find({ key: 'ticket' }))?.text).toContain('ABC-1002');
  await ui.unmount();
  clean(h);
});

test('Tasks: invalid syntax and an unavailable ticket keep the input and the selection; no lookup for bad syntax', async ($, on) => {
  const h = host(on);
  await $.command.run({ command: 'cg-plan' });
  const ui = await mountPane($, 'cg-companion');
  expect((await ui.find({ key: 'title' }))?.text).toBe('Chitragupta · Tasks');
  expect((await ui.find({ key: 'ticket-key' }))?.props).toMatchObject({ label: 'Ticket key', placeholder: 'ABC-1001', submitLabel: 'Find', autoFocus: true });
  const before = h.calls.reads.length;
  await ui.input({ key: 'ticket-key', text: 'not a key' });
  expect(h.calls.reads.length).toBe(before);
  expect((await ui.find({ key: 'lookup-message' }))?.text).toBe('Enter a ticket key such as ABC-1001.');
  await ui.input({ key: 'ticket-key', text: 'ZZZ-404' });
  expect((await ui.find({ key: 'lookup-message' }))?.text).toBe('This ticket is not available in your saved work.');
  expect((await ui.find({ key: 'ticket-key' }))?.props.value).toBe('ZZZ-404');
  expect((await ui.find({ key: 'connections' }))?.props.label).toBe('Connections (browser)');
  expect(h.calls.navs).toEqual([]);
  await ui.unmount();
  clean(h);
});

test('Tasks: five cards a page with Showing X–Y of N, Previous/Next across backend pages, and stage filters', async ($, on) => {
  const h = host(on);
  await $.command.run({ command: 'cg-plan' });
  const ui = await mountPane($, 'cg-companion');
  expect((await ui.find({ key: 'tasks-page-count' }))?.text).toBe('Showing 1–5 of 12');
  expect((await ui.find({ key: 'card-stage-0' }))?.text).toBe('shop-api · Review incomplete');
  expect((await ui.find({ key: 'card-stage-1' }))?.text).toBe('No Companion plan saved');
  expect((await ui.find({ key: 'card-stage-2' }))?.text).toBe('2 repository attempts');
  await ui.press({ key: 'tasks-page-next' });
  expect((await ui.find({ key: 'tasks-page-count' }))?.text).toBe('Showing 6–10 of 12');
  await ui.press({ key: 'tasks-page-next' });
  expect((await ui.find({ key: 'tasks-page-count' }))?.text).toBe('Showing 11–12 of 12');
  expect(h.calls.reads.at(-1).args).toMatchObject({ operation: 'planner', cursor: 'o10.' + '0'.repeat(32) });
  await ui.press({ key: 'tasks-page-prev' });
  expect((await ui.find({ key: 'tasks-page-count' }))?.text).toBe('Showing 6–10 of 12');
  await ui.press({ key: 'filter-toggle' });
  await ui.press({ key: 'filter-plan_review' });
  expect(h.calls.reads.at(-1).args).toEqual({ operation: 'planner', group: 'plan_review' });
  expect((await ui.find({ key: 'tasks-page-count' }))?.text).toBe('Showing 1–1 of 1');
  await ui.unmount();
  clean(h);
});

test('several attempts: Choose a repository attempt; nothing is chosen silently; Use this attempt selects that workflow', async ($, on) => {
  const h = host(on);
  await $.command.run({ command: 'cg-plan' });
  const ui = await mountPane($, 'cg-companion');
  await ui.press({ key: 'use-2' }); // ABC-1003 has two attempts
  expect((await ui.find({ key: 'attempts-head' }))?.text).toBe('Choose a repository attempt');
  expect((await ui.find({ key: 'attempt-text-1' }))?.text).toBe('shop-web · In development');
  expect((await ui.find({ key: 'another' }))?.props.label).toBe('Set up another repository (browser)');
  expect((await ui.find({ key: 'attempt-0' }))?.props.autoFocus).toBe(true);
  await ui.press({ key: 'attempt-1' });
  expect(h.calls.reads.filter(r => r.args.operation === 'snapshot').at(-1).args).toEqual({ operation: 'snapshot', workflow: W3 });
  expect((await ui.find({ key: 'where' }))?.text).toBe('shop-web · Paused');
  await ui.press({ key: 'nav-tasks' });
  await ui.press({ key: 'use-2' });
  await ui.press({ key: 'another' });
  expect(h.calls.navs.at(-1).args).toMatchObject({ destination: 'new_attempt', ticket: 'ABC-1003' });
  await ui.unmount();
  clean(h);
});

test('new conversation keeps a valid selection and says so; exit clears everything', async ($, on) => {
  const h = host(on);
  await $.session.start(START);
  await $.command.run({ command: 'cg-panel', args: 'ABC-1001' });
  const ui = await mountPane($, 'cg-companion');
  await $.session.end({ reason: 'clear', sessionId: 's1', resume: {} as any });
  await h.clock.advance(1);
  expect((await ui.find({ key: 'notice-text' }))?.text).toBe('New conversation. Still viewing ABC-1001.');
  expect(h.calls.reads.filter(r => r.args.operation === 'snapshot').at(-1).args).toEqual({ operation: 'snapshot', workflow: W1 });
  expect((await ui.find({ key: 'ticket' }))?.text).toContain('ABC-1001');
  expect(h.calls.navs).toEqual([]);
  await $.session.end({ reason: 'resume', sessionId: 's1', resume: {} as any });
  await h.clock.advance(1);
  expect((await ui.find({ key: 'ticket' }))?.text).toContain('ABC-1001');
  await $.session.end({ reason: 'prompt_input_exit', sessionId: 's1', resume: {} as any });
  await ui.redraw();
  expect((await ui.find({ key: 'loading' }))?.text).toBe('Loading saved work…');
  await ui.unmount();
  clean(h);
});

test('close and reopen in the same session keep the selection and screen, revalidate once, and change nothing', async ($, on) => {
  const h = host(on);
  await $.command.run({ command: 'cg-panel', args: 'ABC-1001' });
  let ui = await mountPane($, 'cg-companion');
  await ui.press({ key: 'evidence' });
  await ui.press({ key: 'close' });
  expect(h.calls.closes.map(c => c.id)).toEqual(['cg-companion']);
  await ui.unmount();
  await h.clock.advance(60_000);
  const reads = h.calls.reads.length;
  expect(reads).toBeGreaterThan(0);
  await $.command.run({ command: 'cg-panel' });
  ui = await mountPane($, 'cg-companion');
  expect(h.calls.reads.slice(reads).filter(r => r.args.operation === 'snapshot')).toHaveLength(1);
  expect((await ui.find({ key: 'title' }))?.text).toBe('Chitragupta · Evidence');
  expect(h.calls.reads.slice(reads)[0].args).toEqual({ operation: 'snapshot', workflow: W1 });
  expect(h.calls.navs).toEqual([]);
  await ui.unmount();
  clean(h);
});

test('NFR-01: periodic reads wait 15 s, never move focus, and closing the last pane stops polling', async ($, on) => {
  const h = host(on);
  await $.command.run({ command: 'cg-panel', args: 'ABC-1001' });
  const ui = await mountPane($, 'cg-companion');
  const focusAfterOpen = h.calls.focuses.length;
  const first = h.calls.reads.length;
  await h.clock.advance(14_000);
  expect(h.calls.reads.length).toBe(first);
  await h.clock.advance(1_000);
  expect(h.calls.reads.length).toBeGreaterThan(first);
  await h.clock.advance(45_000);
  expect(h.calls.focuses.length).toBe(focusAfterOpen);
  expect(h.calls.navs).toEqual([]);
  await ui.press({ key: 'close' });
  const after = h.calls.reads.length;
  await h.clock.advance(60_000);
  expect(h.calls.reads.length).toBe(after);
  await ui.unmount();
  clean(h);
});

test('Refresh saved data: cached read only, says what it did, and keeps an earlier view labelled on failure', async ($, on) => {
  const h = host(on);
  await $.command.run({ command: 'cg-panel', args: 'ABC-1001' });
  const ui = await mountPane($, 'cg-companion');
  expect((await ui.find({ key: 'refresh' }))?.props.label).toBe('Refresh saved data');
  await ui.press({ key: 'refresh' });
  expect((await ui.find({ key: 'notice-text' }))?.text).toBe('Saved data reloaded. External sources were not checked.');
  h.state.errors.snapshot = ['Companion read failed'];
  await ui.press({ key: 'refresh' });
  expect((await ui.find({ key: 'notice-text' }))?.text).toContain('Showing an earlier saved view. Could not reload.');
  expect((await ui.find({ key: 'ticket' }))?.text).toContain('ABC-1001');
  await ui.press({ key: 'hide-message' });
  expect(await ui.find({ key: 'notice-text' })).toBeUndefined();
  expect(h.calls.navs).toEqual([]);
  await ui.unmount();
  clean(h);
});

test('a revoked selection disappears and asks for a new choice; a profile change revokes old details first', async ($, on) => {
  const h = host(on);
  await $.command.run({ command: 'cg-panel', args: 'ABC-1001' });
  const ui = await mountPane($, 'cg-companion');
  const base = h.state.data.snapshot;
  h.state.data.snapshot = (args: any, gen: string) => ({ ...base({}, gen), context: { state: 'absent', reason: 'The selected task is unavailable in this profile', candidates: [] } });
  await ui.press({ key: 'refresh' });
  expect((await ui.find({ key: 'notice-text' }))?.text).toContain('This task is no longer available in your profile');
  expect(await drawn(ui)).not.toContain('Discount fix saved');
  expect(await ui.find({ key: 'selected-label' })).toBeUndefined();
  h.state.data.snapshot = base;
  h.state.gen = 'g2';
  await ui.press({ key: 'refresh' });
  expect(await drawn(ui)).not.toContain('Discount fix saved');
  await ui.unmount();
  clean(h);
});

test('a committed switch closes owned compatibility panes and clears an independent database view', async ($, on) => {
  const h = host(on);
  await $.command.run({ command: 'cg-panel', args: 'ABC-1001' });
  h.open.add('cg-review'); // a compatibility pane that survived a reload
  const ui = await mountPane($, 'cg-companion');
  await ui.press({ key: 'more' });
  await ui.press({ key: 'more-database' });
  await ui.input({ key: 'db-id', text: 'f_abcdef12' });
  expect((await ui.find({ key: 'db-binding' }))?.text).toBe('Independent database context');
  await $.command.run({ command: 'cg-resume', args: 'ABC-1002' });
  await ui.press({ key: 'more' });
  await ui.press({ key: 'more-database' });
  expect((await ui.find({ key: 'db-binding' }))?.text).toContain('No database view chosen');
  await ui.unmount();
  clean(h);
});

test('A02: a headless session answers commands with a text fallback and never opens, polls or draws', async ($, on) => {
  const h = host(on);
  await $.session.start({ ...START, isInteractive: false });
  const r = await $.command.run({ command: 'cg-panel' });
  expect(r.text).toContain('needs a terminal or Desktop surface');
  expect(h.calls.opens).toEqual([]);
  expect(h.calls.reads).toEqual([]);
  clean(h);
});

test('MOD-01: an internal Chitragupta session registers nothing and stays silent', async ($, on) => {
  const h = host(on, { env: { CHITRAGUPTA_INTERNAL: '1' } });
  await $.session.start(START);
  expect(h.calls.registered).toEqual([]);
  expect(h.calls.reads).toEqual([]);
  clean(h);
});

test('A78: /cg-resume and /cg-plan never reach the global capture commands, a prompt or a model', async ($, on) => {
  const h = host(on);
  await $.command.run({ command: 'cg-resume' });
  await $.command.run({ command: 'cg-plan', args: 'ABC-1001' });
  expect((await $.command.run({ command: 'cg-resume', args: 'resume' })).text).toContain('Use /cg-resume [TICKET]');
  expect(h.calls.beneath).toEqual([]);
  expect(h.calls.navs).toEqual([]);
  clean(h);
});

test('a pane left open across a hot reload is reconciled from $.ui.panes() and read once', async ($, on) => {
  const h = host(on);
  h.open.add('cg-companion');
  await $.session.start(START);
  await h.clock.advance(1);
  expect(h.ops()).toEqual(['snapshot']);
  expect(h.calls.opens).toEqual([]);
  expect(h.calls.focuses).toEqual([]);
  clean(h);
});

test('auto-open applies to the companion only, without focus or size, when the person enabled it', { options: { auto_open: true } }, async ($, on) => {
  const h = host(on);
  await $.session.start(START);
  expect(h.calls.opens).toEqual([{ id: 'cg-companion', title: 'Chitragupta' }]);
  await h.clock.advance(1);
  expect(h.calls.focuses).toEqual([]);
  expect(h.calls.navs).toEqual([]);
  clean(h);
});

test('W1 and W2 are valid synthetic workflow ids', () => {
  expect(/^w_[a-f0-9]{64}$/.test(W1) && /^w_[a-f0-9]{64}$/.test(W2)).toBe(true);
  expect(envelope('snapshot', 'g1').schema_version).toBe(1);
});

// ---------------------------------------------------------------- Copy approved handoff: whole and current, or nothing
const READY = { id: 'copy_handoff', label: 'Copy approved plan', ticket: 'ABC-1001', workflow: W1 };
const LONG = ('नमस्ते \u{1F469}\u200D\u{1F4BB} "quoted" \\ line\n').repeat(40);

async function copyPane($: any, on: any, opts: any = {}) {
  const h = host(on, opts);
  const base = h.state.data.snapshot;
  h.state.data.snapshot = (args: any, gen: string) => (args.workflow === W2 || args.ticket === 'ABC-1003' ? base(args, gen)
    : { ...base(args, gen), next_action: READY });
  await $.command.run({ command: 'cg-panel', args: 'ABC-1001' });
  const ui = await mountPane($, 'cg-companion');
  return { h, ui, notice: async () => (await ui.find({ key: 'notice-text' }))?.text || '' };
}

test('Copy: several pages arrive exactly, characters outside the BMP included, with one clipboard call', async ($, on) => {
  const { h, ui, notice } = await copyPane($, on);
  h.state.data.handoff = (args: any, gen: string) => handoffPage(args, gen, LONG, 301);
  const before = h.ops().length;
  await ui.press({ key: 'primary' });
  expect(h.calls.copies).toEqual([LONG]);
  expect(h.ops().slice(before)).toEqual(['handoff', 'handoff', 'handoff', 'handoff', 'handoff']); // four pages, one last check
  expect(await notice()).toContain('ABC-1001: Copied. Prepared; not submitted');
  await ui.unmount();
  clean(h);
});

test('Copy: a mixed, short, repeated or foreign page, and a longer handoff than the pane holds, copy nothing', async ($, on) => {
  const { h, ui, notice } = await copyPane($, on);
  const cases: Record<string, (args: any, gen: string) => any> = {
    'other attempt': (a, g) => handoffPage(a, g, LONG, 400, a.cursor ? { attempt: 'x_2' } : {}),
    'other revision': (a, g) => handoffPage(a, g, LONG, 400, a.cursor ? { revision: 5 } : {}),
    'other text': (a, g) => handoffPage(a, g, LONG, 400, a.cursor ? { text: 'y'.repeat(400) } : {}),
    'first page again': (a, g) => ({ ...handoffPage({ workflow: a.workflow }, g, LONG, 400) }),
    'cut off': (a, g) => handoffPage(a, g, LONG, 400, a.cursor ? { cursor: null, next: null } : {}),
    'wrong digest': (a, g) => handoffPage(a, g, LONG, 400, { packet_digest: '0'.repeat(64) }),
    'too many pages': (a, g) => handoffPage(a, g, LONG, 200),
  };
  for (const [name, page] of Object.entries(cases)) {
    h.state.data.handoff = page;
    await ui.press({ key: 'primary' });
    expect([name, h.calls.copies]).toEqual([name, []]);
    expect((await notice()).toLowerCase()).toContain('nothing was copied');
  }
  await ui.unmount();
  clean(h);
});

test('Copy: an approval that ends before the last check copies nothing and offers its review', async ($, on) => {
  const { h, ui, notice } = await copyPane($, on);
  let reads = 0;
  h.state.data.handoff = (args: any, gen: string) => (++reads < 2 ? handoffPage(args, gen)
    : envelope('handoff', gen, { workflow: args.workflow, state: 'unavailable', code: 'expired', reason: 'approval expired; review current context and approve again', text: null }));
  await ui.press({ key: 'primary' });
  expect(h.calls.copies).toEqual([]);
  expect(await notice()).toContain('approval expired');
  expect((await ui.find({ key: 'retry' }))?.props.label).toBe('Review handoff (browser)');
  await ui.unmount();
  clean(h);
});

test('Copy: a refused clipboard shows no excerpt to copy by hand; a repeated press joins the copy under way', async ($, on) => {
  const { h, ui, notice } = await copyPane($, on, { copy: false });
  await ui.press({ key: 'primary' });
  expect(h.calls.copies).toEqual([HANDOFF]);
  expect(await notice()).toContain('Nothing was copied');
  expect(await drawn(ui)).not.toContain('1. Fix rounding');
  expect((await ui.find({ key: 'retry' }))?.props.label).toBe('Open Handoff (browser)');
  await ui.unmount();
  clean(h);
});

test('Copy: closing the pane or a changed profile while pages are read leaves the clipboard alone', async ($, on) => {
  const { h, ui, notice } = await copyPane($, on);
  h.state.late.handoff = [50];
  const pressed = ui.press({ key: 'primary' });
  const again = ui.press({ key: 'primary' });
  h.state.gen = 'g2';
  await h.clock.advance(60);
  await pressed;
  await again;
  expect(h.calls.copies).toEqual([]);
  expect(await notice()).not.toContain('Prepared; not submitted');
  await ui.unmount();
  clean(h);
});
