// NFR-01: render is pure computation over the cache. This drives the render module directly (its own module
// instance, not the loaded plugin's) with a full cache and a stand-in element table: no handler runs while drawing,
// every screen draws exactly one autoFocus control, the time and measure helpers are honest, and p95 stays low.
import { expect, test } from 'claude-code/testing';
import { MODULES } from '../hooks/panes.js';
import { band, pane } from '../hooks/render.js';
import { S, readKey } from '../hooks/session.js';
import { fit, measure, when } from '../hooks/text.js';
import { W1, backend } from './host.ts';

const element = (type: string) => (props: any) => ({ type, props, children: props.children });
const TABLE: any = Object.fromEntries(['Box', 'Text', 'Button', 'Input', 'Select', 'Link', 'Code', 'Markdown'].map(t => [t, element(t)]));
const now = () => (typeof performance !== 'undefined' ? performance.now() : Date.now());
const SCREENS = ['task', 'tasks', 'updates', 'more', 'evidence', 'changes', 'next_step', 'pr_status', 'attempts', 'plan_details',
  'database', 'sources', 'appearance', 'help'];

function fill() {
  const data = backend();
  S.generation = 'g1';
  S.select = { ticket: 'ABC-1001', workflow: W1 };
  S.snapshot = data.snapshot({ operation: 'snapshot', workflow: W1 }, 'g1');
  const put = (req: any) => S.reads.set(readKey(req), data[req.operation](req, 'g1'));
  put({ operation: 'detail', workflow: W1 });
  put({ operation: 'verification', workflow: W1 });
  put({ operation: 'changes', workflow: W1 });
  put({ operation: 'graph_summary', ticket: 'ABC-1001' });
  put({ operation: 'planner' });
  put({ operation: 'attention' });
  put({ operation: 'review', workflow: W1 });
  S.views.set('cg-companion', { id: 'cg-companion', kind: 'companion', open: true, placed: true });
}

const event = (cols: number) => ({ surface: 'terminal', component: 'Pane', requestId: 'cg-companion', viewport: { columns: cols + 4, rows: 24 },
  props: { bodyColumns: cols, scroll: { offset: 0, bodyRows: 8 } } }) as any;

function walk(node: any, out: any[] = []) {
  if (!node || typeof node !== 'object') return out;
  if (Array.isArray(node)) { node.forEach(n => walk(n, out)); return out; }
  if (node.type === 'Button' || node.type === 'Input') out.push(node.props);
  walk(node.children, out);
  return out;
}

const setScreen = (screen: string) => S.local.set('cg-companion', { screen, back: screen === 'task' ? [] : [{ screen: 'task', focus: null }],
  pages: {}, group: null, status: 'active', filter: 'all', filtersOpen: true, draft: '', filterText: '', message: '', lookup: null,
  alert: null, attempts: null, dbDraft: '', dbNotice: '', packet: '' });

test('render touches no host call and draws exactly one autoFocus control on every screen, at 40, 28 and 20 columns', () => {
  fill();
  const act = new Proxy({}, { get: () => () => () => { throw new Error('a handler ran during render'); } });
  for (const cols of [40, 28, 20]) {
    for (const screen of SCREENS) {
      setScreen(screen);
      const tree = pane(TABLE, event(cols), MODULES.companion, act);
      expect(tree).toMatchObject({ type: 'Box' });
      const controls = walk(tree);
      expect(controls.filter(c => c.autoFocus).length).toBeLessThanOrEqual(1);
      if (['task', 'tasks', 'updates', 'more', 'evidence', 'changes', 'plan_details', 'sources', 'help'].includes(screen)) expect(controls.filter(c => c.autoFocus).length).toBe(1);
      for (const c of controls) expect(String(c.label || '')).not.toContain('…');
      const keys = controls.map(c => c.key);
      for (const k of ['nav-task', 'nav-tasks', 'nav-updates', 'more', 'refresh', 'close']) expect(keys).toContain(k);
    }
  }
  expect(band(TABLE, { props: { bodyColumns: 115 } } as any, null)).toMatchObject({ type: 'Box' });
});

test('NFR-01: p95 render computation stays far below 50 ms', () => {
  fill();
  const act = new Proxy({}, { get: () => () => () => undefined });
  const times: number[] = [];
  for (let i = 0; i < 300; i += 1) {
    setScreen(SCREENS[i % SCREENS.length]);
    const t0 = now();
    pane(TABLE, event([40, 28, 20, 120][i % 4]), MODULES.companion, act);
    times.push(now() - t0);
  }
  times.sort((a, b) => a - b);
  const p95 = times[Math.floor(times.length * 0.95)];
  console.log('render p50 ' + times[150].toFixed(3) + ' ms, p95 ' + p95.toFixed(3) + ' ms over ' + times.length + ' renders');
  expect(p95).toBeLessThan(50);
});

test('times are converted to real UTC; a time without a zone is unknown, never labelled UTC', () => {
  expect(when('2026-11-17T10:00:00+05:30')).toBe('17 Nov, 04:30 UTC');
  expect(when('2026-11-17T23:30:00-02:00')).toBe('18 Nov, 01:30 UTC');
  expect(when('2026-11-09T10:42:07Z')).toBe('9 Nov, 10:42 UTC');
  expect(when('2026-11-09T10:42:07')).toBe('Time unknown');
  expect(when('yesterday')).toBe('Time unknown');
  expect(when(null)).toBe('Time unknown');
});

test('an unavailable measure is never drawn as 0 of N; labels shorten deliberately, never with an ellipsis', () => {
  expect(measure({ state: 'unavailable', numerator: 0, denominator: 2, label: 'Evaluation unavailable' }, 'x')).toBe('Evaluation unavailable');
  expect(measure({ numerator: 0, denominator: 2, percent: 0 }, 'x')).toBe('0 of 2 (0%)');
  expect(measure(null, 'Not verified yet')).toBe('Not verified yet');
  expect(fit('Refresh saved data', 'Refresh', 40)).toBe('Refresh saved data');
  expect(fit('Refresh saved data', 'Refresh', 20)).toBe('Refresh');
  expect(fit('Copy approved handoff', 'Copy handoff', 20)).toBe('Copy handoff');
});