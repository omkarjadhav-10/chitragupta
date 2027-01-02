// All dates live here. Worklog passes a day to the same editor for its local view.
import { useEffect, useState } from '/vendor/hooks.module.js';
import { html } from '../lib/html.js';
import { Desk } from '../lib/shell.js';
import { PageHead } from '../lib/ui.js';
import { TaskInbox } from '../lib/work-inbox.js';

export function InboxPage() {
  const [editing, setEditing] = useState('');
  useEffect(() => { document.title = 'Task inbox · Chitragupta'; }, []);
  return html`<${Desk} className="inbox-desk">
    <${PageHead} scene=${editing ? 'capture' : 'inbox'} title=${editing || 'Task inbox'}
      sub=${editing ? '' : 'Keep work from calls and messages here until it has a ticket.'} />
    <${TaskInbox} onDetails=${setEditing} />
  </${Desk}>`;
}
