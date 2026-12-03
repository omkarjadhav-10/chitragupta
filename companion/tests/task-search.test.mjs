import assert from 'node:assert/strict';
import { test } from 'node:test';
import { pane } from '../hooks/render.js';
import { MODULES, freshLocal } from '../hooks/panes.js';
import { S, readKey } from '../hooks/session.js';

const elements = Object.fromEntries(['Box', 'Text', 'Button', 'Input', 'Select', 'Link', 'Code', 'Markdown']
  .map(type => [type, props => ({ type, props, children: props.children })]));
function flatten(node) {
  if (Array.isArray(node)) return node.flatMap(flatten);
  return node && typeof node === 'object' ? [node, ...flatten(node.children)] : [node];
}

test('terminal task search, clear and details work at narrow and wide sizes', () => {
  for (const columns of [20, 28, 40]) {
    const local = freshLocal(MODULES.companion);
    Object.assign(local, { screen: 'tasks', filterText: 'billing' });
    S.local.set('cg-companion', local);
    S.views.set('cg-companion', { id: 'cg-companion', kind: 'companion', open: true, placed: true });
    S.reads.set(readKey({ operation: 'planner' }), { items: [
      { ticket: 'ABC-1001', title: 'Refund order', why: 'Assigned to you', stage: 'planned',
        attempts: [{ repository: 'billing-api' }], criteria: { label: 'Two criteria' }, blockers: [] },
      { ticket: 'ABC-1002', title: 'Update stock', stage: 'planned', attempts: [] }
    ], total: 2, completed: { count: 0 } });
    const actions = new Proxy({}, { get: (_, name) => {
      if (name === 'filterText') return () => value => { local.filterText = value; };
      if (name === 'setLocal') return (_, patch) => () => Object.assign(local, patch);
      return () => () => {};
    } });
    const draw = () => flatten(pane(elements, { surface: 'terminal', component: 'Pane', requestId: 'cg-companion',
      viewport: { columns: columns + 4, rows: 24 }, props: { bodyColumns: columns } }, MODULES.companion, actions));
    const text = nodes => nodes.filter(n => typeof n === 'string').join(' ');
    const button = (nodes, key) => nodes.find(n => n?.type === 'Button' && n.props.key === key).props.onPress;
    let nodes = draw();
    assert.match(text(nodes), /ABC-1001/);
    assert.doesNotMatch(text(nodes), /ABC-1002|Assigned to you/);
    button(nodes, 'details-0')();
    assert.match(text(draw()), /Assigned to you/);
    button(draw(), 'details-0')();
    assert.doesNotMatch(text(draw()), /Assigned to you/);
    local.filterText = 'no-such-task';
    assert.match(text(draw()), /No loaded task matches/);
    button(draw(), 'clear-search')();
    assert.match(text(draw()), /ABC-1002/);
    assert.equal(local.filterText, '');
  }
});
