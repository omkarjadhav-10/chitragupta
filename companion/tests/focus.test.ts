// The coordinator driven directly (its own module instance) with a stand-in host: where explicit actions move the
// focus ring, that polling and reads never move it, that a person's own move is respected, and that late replies
// from superseded lookups are dropped. The kit does not route a plugin's `$.ui.focus` to test hooks, so these
// focus moves are asserted here, against the calls the coordinator makes.
import { expect, test } from 'claude-code/testing';
import { MODULES } from '../hooks/panes.js';
import { S, back, go, noteFocus, open, refresh, reset, select, taskState, trace } from '../hooks/session.js';
import { SERVER, W1, backend } from './host.ts';

function fake() {
  const calls = { focus: [] as string[], opens: [] as any[], reads: [] as any[], navs: [] as any[] };
  const data = backend();
  const gates: Record<string, Array<() => void>> = {};
  const hold: Record<string, number> = {};
  const $: any = {
    ui: {
      invalidate: () => {},
      open: async (p: any) => { calls.opens.push(p); return { isPlaced: true }; },
      close: async () => {},
      panes: async () => [...S.views.values()].filter((v: any) => v.open).map((v: any) => ({ id: v.id, isPlaced: true })),
      focus: async (a: any) => { calls.focus.push(a.key); return {}; },
      copy: async () => ({ isCopied: true }),
    },
    clock: { now: async () => 1_000_000, every: () => ({ cancel() {} }), after: () => {} },
    mcp: {
      connect: async () => ({ isConnected: true, server: SERVER }),
      call: async (server: string, tool: string, args: any) => {
        if (tool !== 'companion_read') { calls.navs.push(args); throw new Error('no navigation expected'); }
        calls.reads.push(args);
        const key = args.operation + ':' + (args.ticket || args.workflow || '');
        if (hold[key]) {
          hold[key] -= 1;
          await new Promise<void>(res => { (gates[key] = gates[key] || []).push(res); });
        }
        return { content: [{ type: 'text', text: JSON.stringify(data[args.operation](args, 'g1')) }], isError: false };
      },
    },
  };
  return { $, calls, hold, release: (key: string) => (gates[key] || []).splice(0).forEach(f => f()) };
}

const main = () => S.views.get(MODULES.companion.id);

test('an explicit open focuses the primary after the initial read; a person who moved the ring keeps it', async () => {
  reset();
  let f = fake();
  await open(f.$, 'companion', {});
  expect(f.calls.opens[0]).toMatchObject({ id: 'cg-companion', focus: true, columns: 40, rows: 24 });
  expect(f.calls.focus).toEqual(['primary']);
  reset();
  f = fake();
  f.hold['snapshot:'] = 1;
  const opening = open(f.$, 'companion', {});
  await Promise.resolve();
  await new Promise(r => setTimeout(r, 0));
  noteFocus({ requestId: 'cg-companion', origin: { kind: 'person' } }); // Tab while "Loading saved work…"
  f.release('snapshot:');
  await opening;
  expect(f.calls.focus).toEqual([]);
});

test('Tasks focuses Ticket key; a detail screen focuses Back, and Back returns to the control it came from', async () => {
  reset();
  const f = fake();
  await open(f.$, 'companion', {});
  await select(f.$, { ticket: 'ABC-1001' }, {});
  expect(f.calls.focus.at(-1)).toBe('primary');
  await go(f.$, main(), 'tasks');
  expect(f.calls.focus.at(-1)).toBe('ticket-key');
  await go(f.$, main(), 'task');
  await go(f.$, main(), 'evidence', 'evidence');
  expect(f.calls.focus.at(-1)).toBe('back');
  await back(f.$, main());
  expect(f.calls.focus.at(-1)).toBe('evidence');
  expect(f.calls.navs).toEqual([]);
});

test('polling and screen reads never move the focus', async () => {
  reset();
  const f = fake();
  await open(f.$, 'companion', {});
  const n = f.calls.focus.length;
  await refresh(f.$, 'generation');
  await refresh(f.$, 'periodic');
  await refresh(f.$, 'fill');
  expect(f.calls.focus.length).toBe(n);
});

test('late replies: a slower earlier lookup never replaces a later choice', async () => {
  reset();
  const f = fake();
  await open(f.$, 'companion', {});
  f.hold['snapshot:ABC-1002'] = 1;
  const slow = select(f.$, { ticket: 'ABC-1002' }, {});
  await new Promise(r => setTimeout(r, 0));
  expect(S.pending).toMatchObject({ ticket: 'ABC-1002' });
  await select(f.$, { ticket: 'ABC-1001' }, {});
  expect(S.select).toEqual({ ticket: 'ABC-1001', workflow: W1 });
  f.release('snapshot:ABC-1002');
  await slow;
  expect(S.select).toEqual({ ticket: 'ABC-1001', workflow: W1 });
  expect(S.dropped).toBeGreaterThan(0);
  expect(S.snapshot.context.ticket).toBe('ABC-1001');
});

test('A → B → A keeps A\'s requirement by stable ID; B starts on its own default', async () => {
  reset();
  const f = fake();
  await open(f.$, 'companion', {});
  await select(f.$, { ticket: 'ABC-1001' }, {});
  trace(f.$, 'gr_' + '3'.padStart(24, '0'));
  await select(f.$, { ticket: 'ABC-1002' }, {});
  expect(taskState().traceId).toBe(null);
  await select(f.$, { ticket: 'ABC-1001' }, {});
  expect(taskState().traceId).toBe('gr_' + '3'.padStart(24, '0'));
  expect(f.calls.navs).toEqual([]);
});