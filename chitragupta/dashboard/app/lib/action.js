// Rendering one suggested action doesn't need the full release plan or progress views.
import { html } from './html.js';
import { isHttp } from './core.js';

// Text from the engine marks commands with backticks: they become <code>; unbalanced backticks stay as text.
export function CodeText({ text }) {
  const parts = String(text || '').split('`');
  if (parts.length % 2 === 0) return html`<span>${text}</span>`;
  return html`<span>${parts.map((p, i) => (i % 2 ? html`<code key=${i}>${p}</code>` : p))}</span>`;
}

export const KIND_WORD = { setup: 'Set up', recover: 'Recover a source', check: 'Check', pr: 'Your PR', release: 'Release', delivery: 'Delivery' };
// Where one next action is done, and the verb for its button: a setup or recovery route, the PR on the Git host, or
// the ticket (its Branches & PRs tab for release and delivery steps). external: opens the Git host in a new tab.
const VERB = { setup: 'Set it up', recover: 'Fix it', check: 'Check the PR', pr: 'Open the PR', release: 'Review the release', delivery: 'Review delivery' };
export function actionTarget(a) {
  if (a.url && a.url.indexOf('#/') === 0) return { href: a.url, verb: VERB[a.kind] || 'Open', external: false };
  if (isHttp(a.url)) return { href: a.url, verb: VERB[a.kind] || 'Open', external: true };
  if (a.ticket) {
    if (a.kind === 'release') return { href: '#/releases?ticket=' + encodeURIComponent(a.ticket), verb: VERB.release, external: false };
    const branches = a.kind === 'delivery';
    return { href: '#/tickets/' + encodeURIComponent(a.ticket) + (branches ? '?tab=branches' : ''), verb: branches ? VERB[a.kind] : 'Open ' + a.ticket, external: false };
  }
  return null;
}
