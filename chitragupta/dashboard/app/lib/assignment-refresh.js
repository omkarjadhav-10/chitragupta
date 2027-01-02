import { useState } from '/vendor/hooks.module.js';
import { html } from './html.js';
import { fmtTs, runAction } from './core.js';

export function AssignmentRefresh({ tickets, reload }) {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  // Older dashboard servers have no assignment queue.
  if (!tickets?.sync) return null;
  const { sync, checked_at, attempted_at, failure_message } = tickets;
  const label = { queued: 'Queued for the next background sync.', running: 'Refreshing Jira…',
    failed: 'Refresh failed.', success: tickets.partial ? 'Partial check.' : 'Up to date.',
    due: 'Refresh due.', paused: 'Paused.', budget: 'Waiting for budget.', offline: 'Offline.' }[sync];
  async function refresh() {
    if (busy || !tickets.refresh_available) return;
    setBusy(true);
    setMessage('');
    try {
      const result = await runAction('assignment-refresh', {});
      if (result.state === 'fresh') setMessage('Checked less than five minutes ago. Try again after five minutes.');
    } catch (e) { setMessage(e.message); }
    finally { reload({ fresh: true }); setBusy(false); }
  }
  return html`<div class="assignment-refresh">
    <button type="button" class="btn" disabled=${busy || !tickets.refresh_available} onClick=${refresh}>
      <span>Refresh Jira</span></button>
    <span class="small" role="status">${busy ? 'Requesting refresh…' : label} ${failure_message || ''}
      ${message && !['queued', 'running'].includes(sync) ? message : ''}</span>
    ${attempted_at && html`<div class="small muted">Last attempt ${fmtTs(attempted_at)}
      ${checked_at ? ' · Last success ' + fmtTs(checked_at) : ''}</div>`}
  </div>`;
}
