// Focused browser regressions; also included in the full browser check.
const HOUR = 3600000;
const ticket = (n, more) => ({ key: 'ABC-100' + n, title: 'Check totals ' + n, status: 'In Review', linked: n === 1,
  older: false, seen_at: new Date().toISOString(), add: n === 1 ? '' : 'offer', add_reason: '', ...more });

// One answer of /api/home?view=tickets, as chitragupta/assignment_sync.py builds it.
function savedList(state = 'fresh', more) {
  const now = Date.now(), checked = new Date(now - (state === 'fresh' || state === 'partial' ? HOUR : 4 * HOUR));
  const reason = { stale: 'failed', waiting: 'due', budget: 'budget', first_use: 'due', setup: 'setup' }[state] || 'fresh';
  const next = { fresh: new Date(+checked + 3 * HOUR), failed: new Date(now + HOUR / 4), budget: new Date(now + 12 * HOUR) }[reason];
  const none = state === 'first_use' || state === 'setup';
  return { state, reason, message: '', current: none ? [] : [ticket(1), ticket(2)], count: none ? 0 : 2, hidden: 0,
    partial: state === 'partial', checked_at: none ? null : checked.toISOString(), complete_at: null, adding: null,
    budget: state === 'budget' ? { limit: 10, remaining: 5, reserved: 5 } : undefined,
    generation: none ? '' : 'a'.repeat(16), next_due_at: next ? next.toISOString() : null,
    refresh_in: next ? Math.ceil((next - now) / 1000) : null, ...more };
}

// Answers the list from answer() and records every request that is not a read.
async function serveList(page, answer) {
  const seen = { reads: 0, writes: [] };
  page.on('request', r => { if (r.method() !== 'GET') seen.writes.push(new URL(r.url()).pathname); });
  await page.route('**/api/home?view=tickets', r => { seen.reads++; return r.fulfill({ json: answer() }); });
  return seen;
}

async function stubAssignments(page) { await serveList(page, () => savedList()); }

const moveCursor = (page, value) => page.evaluate(async v => (await import('/app/lib/core.js')).cursor.set(v), value);

const cases = {
  async timeDetails(browser, base, check, shots) {
    for (const theme of ['light', 'dark']) {
      const page = await browser.newPage();
      try {
        let reads = 0;
        page.on('request', r => { if (r.url().includes('/api/time-breakdown')) reads++; });
        await page.goto(base + '?theme=' + theme + '#/worklog');
        const open = page.locator('.time-details summary').first();
        await open.waitFor();
        check(!reads, 'time details load only when expanded');
        await open.press('Enter');
        await page.locator('.time-info').waitFor({ timeout: 8000 });
        check(reads === 1 && (await page.locator('.time-info').innerText()).includes('Rounding remainder'), 'single detailed read');
        for (const width of [320, 390, 768, 900, 1280, 1440]) {
          await page.setViewportSize({ width, height: 840 });
          check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'time details fit ' + theme + width);
        }
        const item = page.locator('.time-block summary').first();
        if (await item.count()) {
          await item.press('Enter');
          check(await page.locator('.time-block[open]').count() === 1, 'inspect a timed window');
        }
        if (shots && theme === 'light') {
          require('fs').mkdirSync(shots, { recursive: true });
          // Keep the sticky header above the panel when capturing the full timeline.
          await page.setViewportSize({ width: 1440, height: 2000 });
          await page.evaluate(() => { document.activeElement.blur(); window.scrollTo(0, 0); });
          await page.locator('.time-details').screenshot({ path: require('path').join(shots, 'time-details.png'), animations: 'disabled' });
        }
      } finally { await page.close(); }
    }
  },

  jiraReview: require('./jira-review.js'),
  pbc: require('./pbc.js'),
  teamNotes: require('./team-notes.js'),
  insights: require('./insights.js'),
  async databaseLibrary(browser, base, check) {
    const page = await browser.newPage({ viewport: { width: 1280, height: 860 } });
    const errors = [], writes = [], calls = [];
    page.on('pageerror', e => errors.push(e.message));
    page.on('request', r => {
      if (r.method() !== 'GET') writes.push(r.method());
      if (r.url().includes('/api/db/')) calls.push(new URL(r.url()).pathname);
    });
    try {
      const sql = 'SELECT ' + Array.from({ length: 90 }, (_, i) => `field_${i}`).join(', ') + ' FROM shop.orders';
      await page.addInitScript(() => Object.defineProperty(navigator, 'clipboard', { value: {
        writeText: async text => { window.copiedSQL = text; },
      } }));
      await page.route('**/api/db/table?key=shop.orders*', async route => {
        const data = await (await route.fetch()).json();
        data.queries[0].text = sql;
        await route.fulfill({ json: data });
      });
      await page.goto(base + '#/knowledge');
      await page.locator('.more-pages').click();
      const menu = page.locator('#more-pages');
      check(await menu.locator('a[href="#/knowledge"]').count() === 1 && !await menu.locator('a[href="#/db"]').count(),
        'More contains Knowledge without a standalone Database page');
      await page.locator('.more-pages').click();
      // Type as soon as the lazy tab mounts, before its first paint or any saved data arrives.
      await page.evaluate(() => {
        const observer = new MutationObserver(() => {
          const field = document.getElementById('dbx-q');
          if (!field) return;
          observer.disconnect();
          field.value = 'shop.orders';
          field.dispatchEvent(new Event('input', { bubbles: true }));
        });
        observer.observe(document.body, { childList: true, subtree: true });
      });
      await page.getByRole('tab', { name: 'Database', exact: true }).click();
      const orders = page.locator('.db-list a', { hasText: 'shop.orders' });
      await orders.waitFor();
      check(await page.inputValue('#dbx-q') === 'shop.orders', 'database search keeps input entered while the tab opens');
      await orders.click();
      await page.locator('.db-query .copy').first().click();
      check(await page.evaluate(() => window.copiedSQL) === sql, 'Copy uses the complete saved SQL past 400 characters');
      await page.getByRole('link', { name: 'Open query in ABC-1001' }).click();
      await page.locator('#f-queries[open] #q-q1').waitFor();
      check(page.url().includes('item=q-q1'), 'a saved query opens its exact ticket evidence');
      await page.goto(base + '#/tickets/ABC-1001?tab=dbflow');
      await page.getByRole('link', { name: 'Explore this flow in Knowledge' }).click();
      await page.locator('#dbx-tab-explain').waitFor();
      check(page.url().includes('tab=db&start=ticket%3AABC-1001'), 'ticket DB flow opens in Knowledge');
      await page.goto(base + '#/settings?group=connections');
      await page.getByText('Database coverage', { exact: true }).click();
      await page.getByRole('link', { name: 'Browse saved database evidence' }).click();
      await page.getByRole('link', { name: 'View relationship map' }).click();
      await page.locator('.diagram-view svg').waitFor();
      check(calls.includes('/api/db/graph'), 'Settings links to the database library and its cached relationship map');
      await page.route('**/api/db/flows?*', route => {
        const p = new URL(route.request().url()).searchParams;
        const second = !!p.get('cursor'), q = p.get('q');
        const offset = second ? 50 : 0, count = second || q ? 1 : 50;
        const items = Array.from({ length: count }, (_, i) => ({ id: 'f_' + (offset + i), title: 'Flow ' + (q || offset + i + 1) }));
        return route.fulfill({ json: { items, cursor: second || q ? null : 'more',
          page: { offset, count, total: q ? 1 : 51 } } });
      });
      await page.goto(base + '#/knowledge?tab=db&kind=flows');
      await page.getByRole('button', { name: 'Next', exact: true }).click();
      await page.getByText('Flow 51', { exact: true }).waitFor();
      await page.getByRole('button', { name: 'Previous', exact: true }).click();
      await page.getByText('Flow 1', { exact: true }).waitFor();
      await page.fill('#dbx-q', '51');
      await page.press('#dbx-q', 'Enter');
      await page.getByText('Flow 51', { exact: true }).waitFor();
      check(await page.locator('.db-list li').count() === 1, 'search covers saved flows beyond the first page');
      check(!writes.length && !errors.length, 'browsing and copying issue no writes or page errors ' + errors.join(' '));
    } finally { await page.close(); }
  },
  async contextBudget(browser, base, check, shots) {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    const errors = [], requests = [];
    page.on('pageerror', e => errors.push(e.message));
    page.on('request', r => {
      if (r.method() !== 'GET' || !r.url().startsWith(base)) errors.push(r.url());
      if (r.url().includes('context-budget')) requests.push(r.url());
    });
    try {
      page.setDefaultTimeout(6000);
      await page.goto(base + '?theme=dark#/today');
      await page.locator('#page-title').waitFor();
      check(!requests.length, 'budget page is loaded on demand');
      await page.locator('.more-pages').click();
      await page.getByRole('link', { name: 'Context budget' }).click();
      await page.locator('.cb-overview').waitFor();
      const totals = () => page.locator('.cb-amount').allInnerTexts();
      const [model, saved] = await totals();
      check(model.includes('45,012') && saved.includes('25,830'), 'model totals and estimated savings are separate');
      check((await page.locator('.cb-table').first().innerText()).includes('Jira ticket'), 'reconciled jobs show their operation');
      check((await page.locator('.cb-table').last().innerText()).includes('get_graph'), 'a call without a comparison is visible');
      check((await page.locator('.cb-table').last().innerText()).includes('Ticket recall'), 'automatic ticket recall is labelled');
      if (shots) {
        require('fs').mkdirSync(shots, { recursive: true });
        await page.screenshot({ path: require('path').join(shots, 'context-budget.png'), fullPage: true });
      }
      await page.getByText('Recent operations', { exact: true }).click();
      await page.locator('.cb-recent').waitFor();
      check(await page.locator('.cb-recent li').count() === 10, 'inspect individual model and retrieval calls');
      await page.getByRole('button', { name: 'Today', exact: true }).click();
      await page.getByText('Latest 6', { exact: true }).waitFor();
      check((await totals())[0].includes('23,150') && page.url().endsWith('days=1'), 'today uses only this workday');
      for (const width of [390, 320]) {
        await page.setViewportSize({ width, height: 800 });
        check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'budget fits ' + width);
        if (shots && width === 390) await page.screenshot({ path: require('path').join(shots, 'budget-phone.png'), fullPage: true });
      }
      await page.getByRole('button', { name: '30 days' }).click();
      await page.getByText('Latest 10', { exact: true }).waitFor();
      const sample = await (await page.request.get(base + 'api/context-budget?days=30')).json();
      const retrieval = { calls: 1, tokens: 31, full: 20, compared: 1, matched: 31, saved: -11 };
      await page.route('**/api/context-budget?days=30', route => route.fulfill({ json: {
        ...sample, retrieval: { ...retrieval, operations: [{ ...retrieval, operation: 'get_ticket' }] }, recent: [],
      } }));
      await moveCursor(page, 'longer');
      await page.getByText('Estimated extra tokens').waitFor();
      check((await totals())[1].includes('55% more'), 'longer replies are visible as overhead');
      await page.route('**/api/context-budget?days=7', route => route.fulfill({ json: {
        ...sample, days: 7, retrieval: { calls: 0, compared: 0, tokens: 0, saved: null, operations: [] }, recent: [],
      } }));
      await page.getByRole('button', { name: '7 days' }).click();
      await page.getByText(/No retrievals recorded/).waitFor();
      check((await totals())[1].trim() === '—', 'missing comparisons never claim savings');
      check(!errors.length, 'no errors, writes or external requests on the budget page');
    } finally { await page.close(); }
  },
  async askKnowledge(browser, base, check, shots) {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    try {
      page.setDefaultTimeout(6000);
      await page.goto(base + '#/knowledge');
      const box = page.getByRole('searchbox', { name: 'Ask about your work' });
      await page.locator('.kn-scope').waitFor();
      check(await page.getByRole('tab', { name: 'Ask' }).getAttribute('aria-selected') === 'true',
        'Knowledge opens on personal questions');
      if (shots) {
        require('fs').mkdirSync(shots, { recursive: true });
        await page.screenshot({ path: require('path').join(shots, 'ask.png') });
      }
      await box.fill('How does order service work and what DB tables are involved?');
      await box.press('Enter');
      await page.locator('.kn-facts').first().waitFor();
      const answer = await page.locator('.kn-ask').innerText();
      check(['ABC-1001', 'shop.orders', 'OrderService.create', 'INSERT'].every(part => answer.includes(part)),
        'the answer cites the order ticket, component, operation and table');
      check(answer.includes('Service paths') && answer.includes('POST /orders') && answer.includes('Tables and collections'),
        'the service guide separates paths and tables');
      const map = page.locator('.kn-joins');
      await map.locator('summary').first().click();
      check((await map.innerText()).includes('OrderService.java:92'), 'a recorded column relationship keeps its evidence');
      await map.getByRole('button', { name: /shop.order_items/ }).click();
      check(await map.locator('select').inputValue() === 'shop.order_items', 'the column map follows a table');
      await map.getByLabel('SQL evidence only').check();
      check(!await map.locator('.kn-pair').count(), 'a ticket note cannot pass the SQL filter');
      await map.getByLabel('SQL evidence only').uncheck();
      await map.locator('summary').first().click();
      await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }));
      if (shots) await page.screenshot({ path: require('path').join(shots, 'answer.png'), fullPage: true });
      for (const width of [390, 320]) {
        await page.setViewportSize({ width, height: 740 });
        check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'answer fits ' + width);
      }
      await page.locator('.kn-facts a.tkey').first().click();
      await page.waitForURL(/tickets\/ABC-1001/);
      await page.goBack();
      await page.locator('.kn-facts').first().waitFor();
      check((await box.inputValue()).startsWith('How does order'), 'Back restores the submitted question');
      await box.fill('unrecorded-service');
      await box.press('Enter');
      await page.getByText(/No matching ticket evidence/).waitFor();
      check(!await page.locator('.kn-facts').count(), 'an unanswered question clears previous evidence');
      await page.getByRole('tab', { name: 'Database' }).click();
      await page.locator('#dbx-q').waitFor({ state: 'attached' });
      check(true, 'Database opens in Knowledge');
    } finally { await page.close(); }
  },
  async debugging(browser, base, check) {
    const page = await browser.newPage({ viewport: { width: 390, height: 800 } });
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    page.on('request', r => {
      if (r.method() !== 'GET' || !r.url().startsWith(base) || r.url().includes('IntegrityError')) errors.push(r.url());
    });
    try {
      await page.clock.install();
      let debugging, reads = 0;
      await page.route('**/api/home', async r => {
        reads++;
        const home = await (await r.fetch()).json();
        await r.fulfill({ json: { ...home, delivery_expires_in: 3600, debugging } });
      });
      await page.goto(base + '#/today');
      await page.locator('.today-focus').waitFor();
      const panel = page.getByRole('region', { name: 'Similar bugs' });
      check(await panel.count() === 0, 'no debugging panel until there is a match');
      const bug = { key: 'ABC-1001', date: '2026-10-01', symptom: 'IntegrityError ' + 'a'.repeat(160),
        cause: 'Retry inserted <b>two</b> orders.', confidence: 'confirmed', reason: 'Same error signature',
        fix: 'Reuse the first order.', qa: true };
      debugging = { at: new Date().toISOString(), expires_in: 300, matches: [bug, { ...bug, key: 'ABC-1002',
        cause: '', fix: '', qa: false }] };
      await moveCursor(page, 'debug-match');
      await panel.waitFor({ timeout: 4000 });
      check((await panel.innerText()).includes('Ticket passed QA') && (await panel.innerText()).includes('<b>two</b>')
        && !await panel.locator('b').count(), 'Today shows historical evidence as plain text');
      // The debugging panel mounts before its route stylesheet finishes loading.
      await page.waitForFunction(() => document.querySelector('link[href="/app/debugging.css"]')?.sheet != null);
      check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'long exceptions fit on mobile');
      await panel.getByRole('button', { name: 'Next similar bug' }).press('Enter');
      check((await panel.innerText()).includes('No applied fix recorded.') && !await panel.locator('.status.ok').count(),
        'the next match keeps missing evidence separate');
      await panel.getByRole('button', { name: 'Hide similar bugs' }).click();
      check(await panel.locator('dl').isHidden(), 'hide the diagnostic details');
      await panel.getByRole('button', { name: 'Show similar bugs' }).click();
      check(await panel.getByRole('link').getAttribute('href') === '#/tickets/ABC-1002', 'the link opens the selected ticket');
      await page.clock.runFor(100);  // flush after-paint effects before skipping time
      const before = reads;
      await page.clock.fastForward(240000);
      check(reads === before && await panel.isVisible(), 'the match stays visible without polling');
      debugging = null;
      await page.clock.fastForward(70000);
      await panel.waitFor({ state: 'hidden', timeout: 4000 });
      check(reads === before + 1, 'the match expires once, before the later delivery warning, even without live events');
      check(!errors.length, 'debugging stays local and read-only ' + errors.join(' '));
    } finally { await page.close(); }
  },
  async assignmentRequest(browser, base, check, shots) {
    for (const theme of ['light', 'dark']) {
      const page = await browser.newPage({ viewport: { width: 320, height: 800 } });
      try {
        let sync = 'success', calls = 0;
        await serveList(page, () => savedList(sync === 'failed' ? 'stale' : 'fresh',
          { sync, attempted_at: new Date(Date.now() - (sync === 'success' ? HOUR : 0)).toISOString(), refresh_available: sync === 'success',
            failure_message: sync === 'failed' ? 'Check the connection in Settings.' : '' }));
        await page.route('**/api/actions/assignment-refresh', r => {
          calls++;
          sync = 'queued';
          return r.fulfill({ json: { ok: true, state: sync } });
        });
        await page.goto(base + '?theme=' + theme + '#/today');
        await page.locator('#quick-tickets').click();
        const refresh = page.getByRole('button', { name: 'Refresh Jira' });
        await refresh.press('Enter');
        await page.getByText(/Queued for the next background/).waitFor({ timeout: 3500 });
        check(await refresh.isDisabled() && calls === 1, 'queue locks a repeated click');
        for (const [state, label] of [['running', 'Refreshing Jira'], ['failed', 'Refresh failed'], ['success', 'Up to date']]) {
          sync = state;
          await moveCursor(page, 'assignment-' + state);
          await page.locator('.assignment-refresh').getByText(new RegExp(label)).waitFor({ timeout: 3500 });
          check(await page.locator('.daily-tickets li').count() === 2, 'cached list stays visible ' + state);
        }
        for (const width of [320, 390, 768, 900, 1280, 1440]) {
          await page.setViewportSize({ width, height: 800 });
          check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'assignment controls fit ' + theme + width);
        }
        check(await refresh.isEnabled() && calls === 1, 'recovery re-enables manual refresh');
        if (shots && theme === 'light') {
          require('fs').mkdirSync(shots, { recursive: true });
          await page.locator('.daily-tickets').screenshot({ path: require('path').join(shots, 'assignment-refresh.png'), animations: 'disabled' });
        }
      } finally { await page.close(); }
    }
  },

  async activeTickets(browser, base, check) {
    // The saved list shows at once. Opening, closing, reloading, focus, a due check and changes elsewhere only read.
    const page = await browser.newPage({ viewport: { width: 390, height: 800 } });
    try {
      let list = savedList();
      const seen = await serveList(page, () => list);
      await page.goto(base + '#/today');
      await page.locator('.today-focus').waitFor();
      check(seen.reads === 0, 'Today loads without the assigned tickets');
      const toggle = page.locator('#quick-tickets'), rows = page.locator('.daily-tickets li');
      for (let i = 0; i < 10; i++) {
        await toggle.click();
        await rows.first().waitFor({ timeout: 2000 });
        await toggle.click();
      }
      await toggle.click();
      await rows.first().waitFor();
      check(await rows.count() === 2 && !await page.getByRole('button', { name: /Refresh/ }).count(), 'the saved tickets show, without a refresh button');
      check(/Checked .*Next check after/.test(await page.locator('.daily-tickets').innerText()), 'the panel says when Jira was checked and when it is checked next');
      await page.evaluate(() => { window.dispatchEvent(new Event('focus')); document.dispatchEvent(new Event('visibilitychange')); });
      await page.reload();
      await toggle.click();
      await rows.first().waitFor();
      list = savedList('waiting');
      await moveCursor(page, 'due');
      await page.getByText(/next check is due/).waitFor({ timeout: 3000 });
      check(await rows.count() === 2, 'a due check leaves the saved tickets on the page');
      list = savedList('fresh', { current: [], count: 0 });
      await moveCursor(page, 'checked');
      await page.getByText('No active Jira tickets assigned to you.').waitFor({ timeout: 3000 });
      check(!await rows.count(), 'a verified empty answer empties the list');
      check(!seen.writes.length, 'none of it sent a request that starts or changes anything ' + seen.writes.join(' '));
    } finally { await page.close(); }
  },
  async ticketStates(browser, base, check) {
    const page = await browser.newPage();
    try {
      const says = { fresh: /Next check after/, partial: /Partial results/, stale: /The last check failed\. This is the list from .*Next try after/s,
        waiting: /due and runs with the next background sync/, budget: /Showing your Jira assignments from .*5 of 10 daily MCP jobs left, all reserved for your worklog\. Next check after/,
        first_use: /has not been checked yet.*next background sync/s, setup: /Confirm your Jira account/ };
      let list;
      await serveList(page, () => list);
      for (const [state, words] of Object.entries(says)) {
        list = savedList(state, state === 'setup' ? { message: 'Confirm your Jira account in Profile.' } : {});
        await page.goto('about:blank');
        await page.goto(base + '#/today');
        await page.locator('#quick-tickets').click();
        await page.locator('.daily-tickets [data-state="' + state + '"]').waitFor({ timeout: 3000 });
        check(words.test(await page.locator('.daily-tickets').innerText()), state + ' says what was checked and what comes next');
        check(await page.locator('.daily-tickets li').count() === (/first_use|setup/.test(state) ? 0 : 2), state + ' shows the right rows');
        check(await page.locator('.daily-tickets [role="status"]').first().isVisible(), state + ' is announced');
      }
      list = savedList('partial', { hidden: 1, current: [ticket(1), ticket(2, { older: true, add: '' })] });
      await moveCursor(page, 'older');
      await page.getByText(/Not in the last check\. Seen/).waitFor({ timeout: 3000 });
      check(await page.getByText(/1 ticket is hidden/).isVisible() && !await page.getByRole('button', { name: /Add to planner/ }).count(),
        'a ticket the last check left out is labelled and cannot be added');
      list = savedList('budget', { budget: { limit: 10, remaining: 0, reserved: 3 } });
      await moveCursor(page, 'exhausted');
      await page.getByText(/daily limit of 10 MCP jobs has been reached/).waitFor({ timeout: 3000 });
      const budget = page.getByRole('link', { name: 'Review daily MCP job budget' });
      list = savedList('fresh', { current: [ticket(3)], count: 1 });
      await moveCursor(page, 'recovered');
      await page.locator('.daily-tickets .daily-key').filter({ hasText: 'ABC-1003' }).waitFor({ timeout: 3000 });
      check(!await budget.count() && await page.locator('.daily-tickets li').count() === 1,
        'a successful background check replaces the old list and clears the budget warning');
      list = savedList('budget', { budget: { limit: 3, remaining: 3, reserved: 3 } });
      await moveCursor(page, 'small-limit');
      await page.getByText(/cannot cover a ticket check/).waitFor({ timeout: 3000 });
      await budget.click();
      await page.locator('#g-models').waitFor({ timeout: 3000 });
      check(await page.locator('#g-models').getByText('Daily MCP job budget', { exact: true }).isVisible(),
        'the budget link opens the section containing the daily limit');
    } finally { await page.close(); }
  },
  async busyTickets(browser, base, check) {
    // While a background run works, and after a check that failed, the rows stay. Two tabs share the saved list.
    const ctx = await browser.newContext();
    const tabs = [await ctx.newPage(), await ctx.newPage()];
    try {
      let list = savedList('waiting', { reason: 'running' });
      const seen = [];
      for (const page of tabs) {
        seen.push(await serveList(page, () => list));
        await page.goto(base + '#/today');
        await page.locator('#quick-tickets').click();
        await page.getByText(/A check is running now/).waitFor({ timeout: 3000 });
        check(await page.locator('.daily-tickets li').count() === 2, 'a busy agent never hides the saved tickets');
      }
      list = savedList('stale');
      for (const page of tabs) {
        await moveCursor(page, 'failed');
        await page.getByText(/The last check failed/).waitFor({ timeout: 3000 });
        check(await page.locator('.daily-tickets li').count() === 2, 'a failed check keeps the tickets, marked as an older list');
      }
      list = savedList('fresh', { current: [ticket(1, { status: 'Ready for QA' })], count: 1 });
      for (const page of tabs) {
        await moveCursor(page, 'done');
        await page.getByText('Ready for QA', { exact: true }).waitFor({ timeout: 3000 });
      }
      check(!seen.some(s => s.writes.length), 'neither tab asked for a check');
    } finally { await ctx.close(); }
  },
  async lapsedTickets(browser, base, check) {
    const page = await browser.newPage();
    try {
      await page.clock.install();
      let list = savedList('fresh', { refresh_in: 7200 });
      const seen = await serveList(page, () => list);
      await page.goto(base + '#/today');
      await page.locator('#quick-tickets').click();
      await page.locator('.daily-tickets li').first().waitFor();
      // Rows can paint before MyTickets registers its two-hour timer. Let Preact
      // run the effect now so fastForward cannot register it an hour late.
      await page.clock.runFor(100);
      const before = seen.reads;
      await page.clock.fastForward(3600000);
      check(seen.reads === before, 'nothing polls while the list is fresh');
      list = savedList('waiting');
      await page.clock.fastForward(3700000);
      await page.getByText(/next check is due/).waitFor({ timeout: 3000 });
      await page.clock.fastForward(6 * 3600000);
      check(seen.reads === before + 1 && !seen.writes.length && await page.locator('.daily-tickets li').count() === 2,
        'a lapsed list is read once more, stays visible and starts nothing');
    } finally { await page.close(); }
  },
  async plannerAdd(browser, base, check) {
    const page = await browser.newPage({ viewport: { width: 390, height: 800 } });
    try {
      let list = savedList(), refuse = false;
      const bodies = [];
      await serveList(page, () => list);
      await page.route('**/api/actions/planner-add', async r => {
        bodies.push(r.request().postDataJSON());
        await new Promise(done => setTimeout(done, 150));
        if (refuse) return r.fulfill({ status: 409, json: { error: 'The list changed meanwhile. Check the ticket and try again.' } });
        list = savedList('fresh', { current: [ticket(1), ticket(2, { add: 'queued' })], adding: { reason: '', next_at: null } });
        return r.fulfill({ json: { ok: true, state: 'queued', duplicate: false } });
      });
      await page.goto(base + '#/today');
      await page.locator('#quick-tickets').click();
      const button = page.getByRole('button', { name: 'Add to planner ABC-1002' });
      await button.waitFor();
      check(!bodies.length && await page.locator('.daily-row button').count() === 1, 'only a ticket that is not here yet offers Add to planner');
      refuse = true;
      await button.click();
      await page.getByText(/The list changed meanwhile/).waitFor({ timeout: 3000 });
      await button.waitFor({ timeout: 3000 });
      check(await button.isEnabled(), 'a refusal is explained and can be tried again');
      refuse = false;
      bodies.length = 0;
      await button.focus();
      await page.keyboard.press('Enter');
      await page.keyboard.press('Enter');
      const added = page.getByRole('button', { name: 'Being added ABC-1002' });
      await added.waitFor({ timeout: 3000 });
      await page.getByText(/will be added with the next background sync/).waitFor({ timeout: 3000 });
      await added.press('Enter');
      check(JSON.stringify(bodies) === JSON.stringify([{ key: 'ABC-1002', generation: 'a'.repeat(16) }]), 'pressing again sends no second request; the first names the ticket and its list');
      check(await added.evaluate(el => el === document.activeElement), 'the keyboard focus stays on the button');
      list = savedList('fresh', { current: [ticket(1), ticket(2, { linked: true, add: 'added' })] });
      await moveCursor(page, 'added');
      const link = page.locator('.daily-tickets a[href="#/tickets/ABC-1002?tab=plan"]');
      await link.waitFor({ timeout: 3000 });
      check(/Open Plan & verify/.test(await link.innerText()), 'an added ticket links to Plan & verify');
      list = savedList('fresh', { current: [ticket(1), ticket(2, { add: 'refused', add_reason: 'owner' })] });
      await moveCursor(page, 'refused');
      await page.getByText(/Not added\. Jira no longer assigns it to you/).waitFor({ timeout: 3000 });
      check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), 'the rows fit a phone');
    } finally { await page.close(); }
  },
  async offlineTickets(browser, base, check) {
    const page = await browser.newPage();
    try {
      let down = false;
      await page.route('**/api/home?view=tickets', r => down ? r.abort() : r.fulfill({ json: savedList() }));
      await page.goto(base + '#/today');
      await page.locator('#quick-tickets').click();
      const rows = page.locator('.daily-tickets li'), warning = page.getByText(/what was shown last/);
      await rows.first().waitFor();
      down = true;
      await moveCursor(page, 'offline');
      await warning.waitFor({ timeout: 3000 });
      check(await rows.count() === 2, 'a dashboard that does not answer leaves the last list, and says so');
      const again = page.waitForEvent('requestfailed');
      await page.getByRole('button', { name: 'Retry' }).click();
      await again;
      await warning.waitFor({ timeout: 3000 });
      check(await rows.count() === 2, 'a failed retry keeps it as well');
      down = false;
      await page.getByRole('button', { name: 'Retry' }).click();
      await warning.waitFor({ state: 'detached', timeout: 3000 });
    } finally { await page.close(); }
  },
  async ticketReadRace(browser, base, check) {
    const page = await browser.newPage();
    let release;
    const gate = new Promise(resolve => { release = resolve; });
    try {
      let slow = false, status = 'In Review';
      await page.route('**/api/home?view=tickets', async route => {
        const json = savedList('fresh', { current: [ticket(2, { status })] });
        if (slow) { slow = false; await gate; }
        await route.fulfill({ json });
      });
      await page.route('**/api/actions/planner-add', r => {
        status = 'Ready for QA';
        return r.fulfill({ json: { ok: true, state: 'queued', duplicate: false } });
      });
      await page.goto(base + '#/today');
      await page.locator('#quick-tickets').click();
      await page.getByText('In Review', { exact: true }).waitFor();
      slow = true;
      const started = page.waitForRequest('**/api/home?view=tickets', { timeout: 3000 });
      await moveCursor(page, 'changed');
      await started;
      await page.getByRole('button', { name: /Add to planner/ }).click();
      await page.getByText('Ready for QA', { exact: true }).waitFor({ timeout: 3000 });
      const finished = page.waitForResponse('**/api/home?view=tickets');
      release();
      await finished;
      await page.waitForTimeout(100);
      check(await page.locator('.daily-stage').innerText() === 'Ready for QA', 'a reply that arrives late never replaces a newer list');
    } finally { release(); await page.close(); }
  },
  async focusedViews(browser, base, check) {
    const ctx = await browser.newContext({ viewport: { width: 390, height: 810 } });
    const page = await ctx.newPage();
    const requests = [], errors = [];
    page.on('pageerror', err => errors.push(err.message));
    page.on('request', req => { const u = new URL(req.url()); requests.push(u.pathname + u.search); });
    try {
      await page.goto(base + '#/tickets');
      await page.locator('.tk-row-t').first().waitFor();
      check(!requests.includes('/app/pages/tickets.js') && !requests.includes('/api/status'),
        'a cold list skips ticket detail code and background diagnostics');
      check(await page.locator('.tk-row-h').evaluateAll(rows => rows.every(r => r.clientWidth > 200)),
        'phone rows reserve a full line for the title, even with an alert');
      requests.length = 0;
      await page.goto(base + '#/tickets/ABC-1001');
      await page.locator('.tk-resume').waitFor();
      check(await page.locator('.tk-nav a[href="#/ticket-map?ticket=ABC-1001"]').count() === 1
        && await page.locator('.tk-day[href^="#/worklog?date="]').count() > 0, 'ticket links to its star and recorded workdays');
      check(!requests.includes('/api/tickets') && !await page.locator('.ticket-context[open], .ticket-brief[open]').count(),
        'a ticket starts with its checkpoint and skips the ticket list');
      await page.locator('.ticket-switcher > summary').click();
      await page.locator('.ticket-switcher .rlist a').first().waitFor();
      check(requests.includes('/api/tickets'), 'the switcher reads the list when opened');

      await page.goto(base + '#/graph?ticket=ABC-1001');
      await page.locator('.egx-req').first().waitFor();
      check(!requests.some(r => /graph\?view=(trace|changes|history|review|investigate|impact|catalog|suggestions|subgraph)/.test(r)), 'graph defers both trace and journal requests');
      check(await page.locator('.egx-text').first().evaluate(el => el.clientWidth >= 180), 'phone requirements have room for their wording');
      await page.locator('.egx-history > summary').click();
      await page.getByLabel('History window').selectOption('sequence');
      await page.locator('#egx-since').fill('20');
      await page.locator('.egx-history > summary').click();
      await page.locator('.egx-history > summary').click();
      check(await page.locator('#egx-since').inputValue() === '20'
        && requests.filter(r => r.startsWith('/api/graph?view=changes')).length === 1, 'the journal retains its draft and loads once');
      await page.locator('.egx-req').first().click();
      await page.locator('.egx-columns').waitFor();
      await page.getByRole('button', { name: 'Back to requirements' }).click();
      check(!await page.locator('.egx-trace').count() && await page.locator('.egx-req:focus').count() === 1,
        'leaving a trace returns focus to its requirement');

      await page.goto(base + '#/history');
      await page.locator('.pwins').waitFor();
      check(!requests.includes('/api/progress/records'), 'weekly wins skip personal records');
      await page.locator('.history-records > summary').click();
      await page.locator('.precords').waitFor();
      check(requests.includes('/api/progress/records'), 'records load on request');
      await page.goto(base + '#/search?q=order');
      await page.locator('.results-more').waitFor();
      check(await page.locator('.results a').count() === 8, 'the first search page is limited to eight matches');
      await page.locator('.results-more button').first().click();
      await page.locator('.results a').nth(8).waitFor();
      await page.waitForFunction(() => document.activeElement?.dataset.hit === '8');
      check(requests.some(path => path.startsWith('/api/search?') && path.includes('offset=8')),
        'show more fetches the next page and focuses the first additional match, even inside a group');
      await page.getByRole('button', { name: 'Show fewer', exact: true }).click();
      await page.waitForFunction(() => document.querySelectorAll('.results a').length === 8);
      check(await page.locator('#search-q:focus').count() === 1,
        'show fewer returns to the search field');

      await page.goto(base + '#/settings?group=connections');
      await page.locator('#g-connections').waitFor();
      await page.locator('.topic-select select').selectOption('capture');
      await page.locator('#g-capture').waitFor();
      check(!await page.locator('#g-connections, #g-jira').count() && page.url().includes('group=capture'),
        'the selected topic has its own bookmark and no sibling forms');
      await page.goto(base + '#/profile');
      await page.locator('#pf-name').fill('Developer draft');
      await page.locator('.view-links a[href$="section=scope"]').click();
      await page.locator('#pf-scope').waitFor();
      check(!await page.locator('#pf-name, #pf-prefs').count() && /Unsaved/.test(await page.locator('.view-links').innerText()),
        'Scope leaves the unsaved Identity draft labelled and hides other forms');
      await page.locator('.view-links a[href$="section=identity"]').click();
      check(await page.locator('#pf-name').inputValue() === 'Developer draft', 'an unsaved profile edit survives changing sections');
      await page.locator('.pfdirty button').click();
      check(!errors.length, 'focused views have no script errors ' + errors.join(' | '));
    } finally { await ctx.close(); }
  },
  async horizon(browser, base, check) {
    const ctx = await browser.newContext({ permissions: ['clipboard-read', 'clipboard-write'] });
    const page = await ctx.newPage();
    try {
      await stubAssignments(page);
      const day = await (await page.request.get(base + 'api/today?view=summary')).json();
      const requests = [];
      page.on('request', r => { const u = new URL(r.url()); requests.push(u.pathname + u.search); });
      await page.goto(base + '#/today');
      await page.locator('.today-focus').waitFor();
      check(!await page.locator('.today-wl, .daily-tickets, .today-also, .recent-days, .mrow').count()
        && !await page.locator('.quick-controls > [aria-expanded="true"]').count(), 'Today starts with only the focus panel');
      check(requests.includes('/api/home') && !requests.some(u => /^\/api\/(today|tickets|progress|status|home\?)/.test(u)),
        'the cold view skips worklog, tickets, diagnostics and progress history');
      check(!requests.some(u => (u.includes('/pages/') && !u.endsWith('/today.js')) || /lib\/(focus|release)\.js/.test(u)),
        'only the Today route and its lightweight action helpers load');
      check(!requests.some(u => /\/(companion|graph|db|knowledge|ticket-map|worklog)\.css$/.test(u) || u.endsWith('/work-inbox.js') || u.startsWith('/api/work-inbox')),
        'Today skips feature styles and loads the inbox only on demand');
      await page.locator('#quick-tickets').click();
      await page.locator('.daily-tickets li').first().waitFor();
      check(requests.includes('/api/home?view=tickets') && !requests.some(u => u.startsWith('/api/today')),
        'opening tickets requests the preview without generating a worklog');
      await page.locator('#quick-worklog').click();
      await page.locator('.today-wl .copy').waitFor();
      check(!await page.locator('.daily-tickets').count() && await page.locator('#quick-tickets').getAttribute('aria-expanded') === 'false',
        'opening a preview closes the previous one');
      await page.locator('.today-wl .copy').focus();
      await page.keyboard.press('Escape');
      check(await page.locator('#quick-worklog').evaluate(el => el === document.activeElement)
        && !await page.locator('.today-wl').count(), 'Escape closes the preview and restores focus');
      await page.keyboard.press('c');
      await page.waitForFunction(async text => (await navigator.clipboard.readText()) === text, day.worklog_preview.text);
      check(!await page.locator('.today-wl').count(), 'the copy shortcut works without opening the worklog');
      await page.evaluate(() => navigator.clipboard.writeText(''));
      await page.locator('#quick-worklog').click();
      await page.locator('.today-wl .copy').waitFor();
      const days = page.locator('.recent-days a');
      check(await days.count() === 7 && await days.last().getAttribute('aria-current') === 'date'
        && await days.last().getAttribute('href') === '#/worklog', 'the seven-day strip ends at the live worklog');
      const entries = day.worklog_preview.entries.reduce((sum, e) => sum + e.minutes, 0);
      const bars = await page.locator('.duration-bar span').evaluateAll(nodes => nodes.map(el => parseFloat(el.style.width)));
      const scale = Math.max(1, day.total_minutes, entries);
      check(bars.length === 2 && bars.every((width, i) => Math.abs(width - 100 * [day.total_minutes, entries][i] / scale) < .01),
        'tracked and draft durations use the same scale');
      await page.locator('.today-wl .copy').click();
      await page.locator('.today-wl .copy.done').waitFor();
      const copied = await page.evaluate(() => navigator.clipboard.readText());  // Windows adds a carriage return to each line
      check(copied.replace(/\r/g, '') === day.worklog_preview.text, 'Today copies the exact draft');
      await days.nth(5).click();
      const yesterday = new Date(day.day + 'T00:00:00Z');
      yesterday.setUTCDate(yesterday.getUTCDate() - 1);
      await page.locator('.day-total').waitFor();
      check(page.url().endsWith('#/worklog?date=' + yesterday.toISOString().slice(0, 10)), 'a date opens its own worklog');
      await page.goto(base + '#/tickets');
      await page.locator('.tk-row-t').first().waitFor();
      await page.getByRole('button', { name: 'Extra columns' }).click();
      check(await page.getByRole('button', { name: 'Findings', exact: true }).isVisible(), 'extra columns are still sortable');
      await page.setViewportSize({ width: 320, height: 780 });
      await page.getByRole('button', { name: 'Filters', exact: true }).click();
      await page.getByLabel('Ownership').selectOption('1');
      await page.waitForURL(/mine=1/);
      await page.locator('button[aria-controls="ticket-options"]').click();
      check(await page.locator('#ticket-options').isHidden() && page.url().includes('mine=1'), 'closing the filters retains ownership');
      check(await page.locator('.tickets-desk .tablewrap').evaluate(el => el.scrollWidth <= el.clientWidth + 1),
        'the ticket and its action fit together at 320 px');
    } finally { await ctx.close(); }
  },
  async horizonLayouts(browser, base, check) {
    const page = await browser.newPage({ viewport: { width: 1440, height: 960 } });
    const box = async (selector, ...expected) => {
      const { x, y, width, height } = await page.locator(selector).boundingBox();
      const actual = [x, y, width, height];
      check(actual.every((n, i) => Math.abs(n - expected[i]) <= 1),
        selector + ' matches the Horizon desktop frame (' + actual.join(', ') + ')');
    };
    try {
      // Fixed December fixture keeps weekday alignment and the number of calendar rows stable.
      await page.clock.setFixedTime(new Date('2026-12-17T12:00:00'));
      // The browser clock does not freeze the API server's calendar. Keep the day
      // layout on a workday even when CI runs on a weekend or holiday.
      await page.route(/\/api\/(?:today|day\/[^/?]+)(?:\?.*)?$/, async route => {
        const data = await (await route.fetch()).json();
        await route.fulfill({ json: { ...data, day_kind: 'workday', target_minutes: 480 } });
      });
      await page.route('**/api/calendar?*', async route => {
        const data = await (await route.fetch()).json();
        for (const d of data.days) {
          Object.assign(d, { minutes: 0, tickets: {}, note: '', kind: 'workday', target: 480 });
          if (d.date === '2026-12-17') Object.assign(d, { minutes: 380, tickets: { 'ABC-1002': 220, 'ABC-1008': 125 } });
          if (d.date === '2026-12-16') Object.assign(d, { minutes: 400, tickets: { 'ABC-1001': 400 } });
        }
        await route.fulfill({ json: data });
      });
      await page.goto(base + '?theme=dark#/worklog?view=month&month=2026-12');
      await page.locator('.selected-date').waitFor();
      await page.evaluate(() => document.fonts.ready);
      await box('.wl-nav.period-month', 208, 112, 1024, 128);
      await box('.h-tabs', 208, 248, 1024, 56);
      await box('.h-month .heat', 208, 328, 664, 480);
      await box('.selected-date', 912, 328, 320, 448);
      const split = await page.locator('.day-split').innerText();
      check(split.includes('ABC-1002') && split.includes('Unassigned') && split.includes('35m'),
        'month shows the balance after assigned time');
      const previous = page.locator('.heat a[href*="2026-12-16"]');
      await previous.focus();
      await page.locator('.selected-date .btn[href*="2026-12-16"]').waitFor();
      check((await page.locator('.day-split').innerText()).includes('ABC-1001'), 'focusing a day updates its breakdown');
      await page.locator('.selected-date .h-link').click();
      await page.locator('.hour-bars').waitFor();
      await box('.wl-nav.period-week', 208, 112, 1024, 128);
      check(await page.locator('.hour-bars .week-day').count() === 4, 'the current week shows Monday through Thursday');
      await page.locator('.wl-views a').first().click();
      await page.locator('.daily-metrics').waitFor();
      await box('.daily-metrics', 208, 256, 1024, 144);
    } finally { await page.close(); }
  },
  async horizonStates(browser, base, check) {
    const page = await browser.newPage({ viewport: { width: 1440, height: 960 } });
    let phase = 'home', hold = false, release;
    const pending = new Promise(resolve => { release = resolve; });
    try {
      await page.addInitScript(() => { window.EventSource = class extends EventTarget { close() {} }; });
      await page.route('**/api/home', async route => {
        if (hold) await pending;
        await route.fulfill({ json: { status: { state: 'ok' }, title: 'Check cart totals',
          next_actions: { actions: [{ ticket: 'ABC-1001', kind: 'pr', text: 'Review pull request' }] },
          overview: { phase, minutes: 95, yesterday: phase === 'home' ? 45 : 0,
            worked: [{ key: 'ABC-1001', title: 'Check cart totals', minutes: 90 }] } } });
      });
      await page.goto(base + '#/today');
      await page.locator('.yesterday').waitFor();
      check(await page.locator('.cont .scene').getAttribute('src') === '/app/horizon.svg'
        && await page.locator('.quick-controls > button').count() === 3, 'the morning view has the sunrise and three shortcuts');
      phase = 'focus';
      await moveCursor(page, 'start');
      await page.locator('.cont [src$="/focus.svg"]').waitFor();
      check(!await page.locator('.yesterday').count(), 'active work replaces the morning recap');
      hold = true;
      await moveCursor(page, 'delayed');
      await page.locator('[data-wait="reading"]').waitFor();
      const animation = () => page.locator('.cont').evaluate(el => getComputedStyle(el, '::before').animationName);
      check(await animation() === 'firefly' && await page.locator('#cont-h').innerText() === 'Check cart totals',
        'fireflies appear only while waiting and the last suggestion stays usable');
      await page.emulateMedia({ reducedMotion: 'reduce' });
      check(await animation() === 'none', 'reduced motion keeps the waiting state still');
      await page.getByRole('button', { name: 'Stop', exact: true }).click({ timeout: 12000 });
      hold = false;
      phase = 'evening';
      await page.getByRole('button', { name: 'Retry' }).click();
      await page.locator('.cont [src$="/evening.svg"]').waitFor();
      release();
      check(await page.locator('.cont .primary').getAttribute('href') === '#/worklog'
        && (await page.locator('.day-context').innerText()).includes('Worked on today'), 'evening links to the worklog without claiming completion');
      await page.goto(base + '#/history');
      await page.locator('.totals-row').waitFor();
      check(await page.locator('.month-bars a').count() === 6, 'six months link to their worklogs');
      await page.goto(base + '#/settings?group=appearance');
      await page.locator('#g-appearance').getByText('Off', { exact: true }).click();
      await page.reload();
      await page.locator('.appearance-preview').waitFor();
      check(await page.locator('.appearance-preview img').isHidden(), 'disabling landscapes persists after reload');
    } finally { release(); await page.close(); }
  },
  async homeDelivery(browser, base, check) {
    const page = await browser.newPage();
    let release;
    const gate = new Promise(resolve => { release = resolve; });
    try {
      await page.addInitScript(() => {
        window.EventSource = class extends EventTarget {
          constructor() { super(); window.stream = this; }
          close() {}
        };
        window.change = cursor => window.stream.dispatchEvent(
          new MessageEvent('cursor', { data: JSON.stringify({ cursor }) }));
      });
      let reads = 0;
      await page.route('**/api/home', async route => {
        const n = ++reads;
        if (n === 2) await gate;
        if (n === 4) return route.fulfill({ status: 503, json: { error: 'Unavailable' } });
        const text = n < 3 ? '1 commit in release/1.0 but not in qa.' : n === 3 ? 'Review another ticket' : 'Review the next change';
        await route.fulfill({ json: { status: { state: 'ok' }, next_actions: {
          actions: [{ ticket: 'ABC-1001', kind: 'delivery', text }] } } });
      });
      await page.goto(base + '#/today');
      await page.getByText(/not in qa/).waitFor();
      await page.locator('.cont .btn.primary').focus();
      await page.evaluate(() => window.change('initial'));
      const pending = page.waitForRequest('**/api/home');
      await page.evaluate(() => window.change('before-merge'));
      await pending;
      await page.evaluate(() => window.change('merged'));
      release();
      await page.getByText('Review another ticket').waitFor({ timeout: 3000 });
      check(reads === 3 && !await page.getByText(/not in qa/).count(),
        'a saved merge supersedes an older Home request without reloading the tab');
      await page.evaluate(() => window.change('unavailable'));
      await page.getByText(/Couldn’t refresh Today/).waitFor();
      await page.getByRole('button', { name: 'Retry' }).click();
      await page.getByText('Review the next change').waitFor();
      check(reads === 5 && !await page.locator('.home-warning').count(),
        'a failed live update is marked and the saved view can be refreshed');
    } finally { release(); await page.close(); }
  },
  async deliveryExpiry(browser, base, check) {
    const page = await browser.newPage();
    try {
      let reads = 0;
      await page.route('**/api/home', r => {
        const fresh = ++reads === 1;
        const text = fresh ? '1 commit in release/1.0 but not in qa.' : 'Delivery needs verification. Run /cg:check ABC-1001.';
        return r.fulfill({ json: { status: { state: 'ok' }, delivery_expires_in: fresh ? 0.4 : null,
          next_actions: { actions: [{ ticket: 'ABC-1001', kind: 'delivery', text }] } } });
      });
      await page.goto(base + '#/today');
      await page.getByText(/not in qa/).waitFor({ timeout: 3000 });
      await page.getByText('Check delivery status', { exact: true }).waitFor({ timeout: 3000 });
      check(!await page.getByText(/not in qa/).count() && reads === 2,
        'an idle dashboard expires an unverified delivery claim without another Git fetch');
    } finally { await page.close(); }
  },
  async homeRecovery(browser, base, check) {
    const page = await browser.newPage({ viewport: { width: 320, height: 740 } });
    try {
      await stubAssignments(page);
      const title = 'Long synthetic title ' + 'x'.repeat(140);
      const step = 'Check the last recorded review ' + 'y'.repeat(120);
      let reads = 0;
      await page.route('**/api/home', route => ++reads === 1
        ? route.fulfill({ status: 503, json: { error: 'Unavailable' } })
        : route.fulfill({ json: { status: { state: 'attention' }, title, next_actions: { day_off: false,
          actions: [{ ticket: 'ABC-1001', kind: 'check', stale: true, text: step, url: '' }] } } }));
      await page.goto(base + '#/today');
      await page.getByText('Next step unavailable').waitFor();
      check(await page.locator('#quick-tickets').isEnabled(), 'a failed suggestion leaves the previews available');
      await page.getByRole('button', { name: 'Retry' }).click();
      await page.locator('.today-focus').waitFor();
      check(await page.locator('#cont-h').innerText() === 'Check the latest review'
        && await page.getByText('Recorded state may be out of date').isVisible()
        && await page.locator('#focus-reason').isHidden(), 'retry keeps stale warnings visible and verbose details folded');
      await page.locator('.explain').click();
      const detail = await page.locator('#focus-reason').innerText();
      check(detail.includes(title) && detail.includes(step)
        && await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1),
        'Details keeps the complete title and action on narrow screens');
      await page.route('**/api/home?view=tickets', r => r.fulfill({ status: 503, json: { error: 'Unavailable' } }), { times: 1 });
      await page.locator('#quick-tickets').click();
      await page.locator('#preview-tickets').getByRole('button', { name: 'Retry' }).click();
      await page.locator('.daily-tickets li').first().waitFor();
      check(reads === 2 && await page.locator('#focus-reason').isVisible(), 'retrying a preview preserves the current action and focus details');
    } finally { await page.close(); }
  },
  async startup(browser, base, check) {
    const page = await browser.newPage();
    const loaded = [];
    page.on('request', request => loaded.push(request.url()));
    let release;
    const gate = new Promise(resolve => { release = resolve; });
    try {
      await page.route('**/app/main.js', async route => { await gate; await route.continue(); });
      await page.goto(base + '#/today', { waitUntil: 'commit' });
      await page.getByText('Opening Chitragupta…', { exact: true }).waitFor();
      check(await page.locator('.startup-book').isVisible(), 'opening ledger appears before the app module loads');
      check(await page.locator('.ledger-turn').evaluate(el => getComputedStyle(el).animationName) === 'ledger-open', 'ledger pages animate');
      // The paused entry module prevents the document from finishing its load. After a media change,
      // waiting for document.fonts.ready here can deadlock. Capture just the current Chromium frame.
      const snapshot = async name => {
        if (!process.argv[4]) return;
        require('fs').mkdirSync(process.argv[4], { recursive: true });
        const session = await page.context().newCDPSession(page);
        try {
          const { data } = await session.send('Page.captureScreenshot');
          require('fs').writeFileSync(require('path').join(process.argv[4], name), Buffer.from(data, 'base64'));
        } finally { await session.detach(); }
      };
      await snapshot('chitragupta-ledger.png');
      await page.emulateMedia({ reducedMotion: 'reduce' });
      check(await page.locator('.ledger-turn').evaluate(el => getComputedStyle(el).animationName) === 'none', 'reduced motion uses a still ledger');
      await snapshot('chitragupta-ledger-loading.png');
      release();
      await page.locator('.today-focus').waitFor();
      check(!loaded.some(url => /pages\/(db|companion|graph)\.js/.test(url)), 'Today skips the three large feature modules');
      await page.goto(base + '#/graph?ticket=ABC-1001');
      await page.locator('.egx-req').first().waitFor();
      check(loaded.some(url => url.endsWith('/pages/graph.js')), 'graph module loads when its route opens');
      check(await page.locator('link[href="/app/graph.css"]').count() === 1, 'graph styles load on the graph route');
      await page.goto(base + '#/today');
      await page.locator('.today-focus').waitFor();
      check(await page.locator('.startup-book').count() === 0, 'loading animation clears after navigation');
    } finally { release(); await page.close(); }
  },
  async dashboardFocus(browser, base, check) {
    const page = await browser.newPage();
    try {
      await stubAssignments(page);
      for (const width of [320, 390, 768, 1280, 1440]) {
        await page.setViewportSize({ width, height: 900 });
        await page.goto(base + '#/today');
        await page.locator('.today-focus').waitFor();
        check(await page.locator('.cont .btn.primary').count() <= 1, 'Today offers at most one primary action');
        check(await page.locator('.quick-content:visible').count() === 0, 'previews start closed at ' + width + ' px');
        await page.locator('#quick-worklog').click();
        await page.locator('.duration-label').first().waitFor();
        check(await page.locator('.today-wl .wl-open[href="#/worklog"]').isVisible()
          && await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), 'worklog preview fits at ' + width + ' px');
        await page.locator('#quick-tickets').click();
        await page.locator('.daily-tickets li').first().waitFor();
        check(await page.locator('.today-browse a[href="#/tickets"]').isVisible() && await page.locator('.quick-content:visible').count() === 1,
          'only the ticket preview is open at ' + width + ' px');
        if (width < 600) check(await page.locator('#preview-tickets').evaluate(el =>
          el.getBoundingClientRect().bottom <= document.querySelector('#quick-worklog').getBoundingClientRect().top + 1),
          'on phones the preview opens directly below its button');
        check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), 'Today fits viewport at ' + width + ' px');
        await page.goto(base + '#/worklog');
        await page.locator('.day-records').waitFor();
        check(await page.locator('.dayline-section').isHidden(), 'recorded timeline starts collapsed');
        check(await page.locator('.worklog-ledger').isVisible(), 'worklog remains accessible');
        await page.locator('.day-records > summary').click();
        await page.locator('.dayline-section').waitFor();
        check(await page.locator('.dayline-section').isVisible(), 'recorded timeline opens on request');
        await page.locator('.day-records > summary').click();
        check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), 'focused dashboard fits viewport');
        const copyAll = page.getByRole('button', { name: /^Copy Jira entries/ });
        await copyAll.scrollIntoViewIfNeeded();
        const box = await copyAll.boundingBox();
        check(!!box && box.x >= 0 && box.x + box.width <= width, 'Copy Jira entries is reachable at ' + width + ' px');
        await page.screenshot({ path: require('path').join(require('os').tmpdir(), 'dashboard-focus-' + width + '.png'), fullPage: true });
      }
    } finally { await page.close(); }
  },
  async copyFallback(browser, base, check) {
    const ctx = await browser.newContext();
    try {
      // a clipboard that refuses: no success is claimed, focus stays on the button and the text becomes selectable
      await ctx.addInitScript(() => {
        Object.defineProperty(navigator, 'clipboard', { value: { writeText: () => Promise.reject(new Error('denied')) } });
        document.execCommand = () => false;
      });
      const page = await ctx.newPage();
      await page.goto(base + '#/worklog');
      const copy = page.getByRole('button', { name: /^Copy Jira entries/ });
      await copy.click();
      const fallback = page.locator('.entry-foot textarea.copy-fallback');
      await fallback.waitFor();
      check(!(await copy.innerText()).includes('Copied') && await copy.evaluate((e) => e === document.activeElement),
        'a refused copy claims no success and keeps focus on the button');
      check((await fallback.inputValue()).length > 0 && await fallback.getAttribute('readonly') !== null, 'a refused copy shows the text to select');
    } finally { await ctx.close(); }
  },
  async ticketMap(browser, base, check, shots) {
    const ctx = await browser.newContext({ viewport: { width: 390, height: 800 }, permissions: ['clipboard-read', 'clipboard-write'] });
    const page = await ctx.newPage();
    const stages = [['done', 'Done', 'completed'], ['in_release', 'Ready for UAT', 'reached status'], ['unknown', '', 'last worked']];
    const nodes = ['Cart retry', 'Cart refresh', 'Normalize address'].map((title, i) => ({
      key: 'ABC-' + (1001 + i), title, summary: '', notes: { fix: title }, day: '2026-03-10',
      stage: stages[i][0], status: stages[i][1], day_kind: stages[i][2], source: 'worklog', basis: 'in your worklog', evidence: [],
    }));
    const edges = [{ a: nodes[0].key, b: nodes[1].key, reasons: [{ kind: 'Shared table', text: 'warehouse / shop.cart' }] }];
    const groups = [];
    try {
      await page.route('**/api/ticket-map', r => r.fulfill({ json: { account: true, nodes, edges, groups } }));
      await page.goto(base + '#/knowledge');
      await page.getByRole('link', { name: 'My ticket map', exact: true }).click();
      await page.locator('.map-header').waitFor();
      check(await page.getByRole('heading', { name: 'Chitragupta · My ticket map', exact: true }).count() === 1
        && await page.title() === 'My ticket map · Chitragupta'
        && !await page.getByRole('button', { name: /Spread stars|Gravity well/ }).count(), 'the Chitragupta map has a single layout');
      await page.locator('.map-hit').click();
      await page.getByRole('heading', { name: 'Why these tickets connect' }).waitFor();
      await page.getByRole('button', { name: 'Copy investigation brief' }).click();
      const brief = await page.evaluate(() => navigator.clipboard.readText());
      check([nodes[0].key, nodes[1].key, 'shop.cart', 'Recorded fix: Cart retry', 'Ready for UAT · Release/UAT',
        'completed 2026-03-10', 'in your worklog'].every(s => brief.includes(s)),
        'copy includes both tickets, their status, stage, day and basis, recorded findings and the evidence connecting them');
      await page.getByRole('searchbox').fill('address');
      await page.getByRole('combobox').selectOption(nodes[2].key);
      await page.getByText('No recorded connection to another ticket on the map.').waitFor();
      await page.reload();
      await page.getByRole('heading', { name: 'Normalize address' }).waitFor();
      await page.locator('.map-dot').nth(2).waitFor();  // the first layout follows the viewport measurement
      check(await page.locator('.map-dot').count() === 3, 'standalone ticket survives navigation, search and reload');
      check(await page.locator('.map-stages button[aria-pressed=true]').innerText() === 'All 3', 'the stage filter starts at All');
      await page.locator('.map-stages button', { hasText: 'Release/UAT' }).click();
      check(await page.locator('.map-dot').count() === 1 && await page.locator('.map-dot.stage-in_release').count() === 1,
        'a stage chip shows only that stage, kept in the address');
      check(page.url().includes('stage=in_release'), 'the stage filter is in the address');
      await page.locator('.map-stages button', { hasText: 'All' }).click();
      check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), 'ticket map fits mobile width');

      // A full worklog includes isolated tickets, small stars and several dense neighbourhoods.
      nodes.length = edges.length = 0;
      const names = ['done', 'in_release', 'in_progress', 'not_started', 'unknown'];
      for (let i = 0; i < 94; i++) {
        const key = 'ABC-' + (1100 + i);
        nodes.push({ key, title: 'Checkout case ' + (i + 1), stage: names[i % 5], minutes: i === 0 ? 1800 : (i * 47 % 41) ** 2 });
        if (i % 15 && i < 90) {
          for (const j of new Set([i - 1, i - i % 15])) {
            edges.push({ a: nodes[j].key, b: key, reasons: [{ kind: j === i - 1 ? 'Jira link' : 'Shared table', text: 'shop.cart' }] });
          }
        }
      }
      groups.push({ key: 'cart-api', kind: 'Shared endpoint', text: 'shop GET /cart', tickets: nodes.slice(0, 9).map(n => n.key) },
        { key: 'orders-db', kind: 'Shared table', text: 'warehouse / shop.orders', tickets: nodes.slice(-31).map(n => n.key) });
      await page.goto(base + '#/ticket-map');
      await page.reload();
      await page.locator('.map-dot').last().waitFor();
      const star = page.locator('.map-dot').first();
      async function settled() {
        await page.waitForFunction(() => {
          const svg = document.querySelector('.ticket-wires'), map = document.querySelector('.ticket-viewport');
          return svg?.clientWidth === map.clientWidth && svg.clientHeight === map.clientHeight;
        });
        await page.evaluate(() => Promise.all(document.getAnimations().filter(a => a instanceof CSSTransition).map(a => a.finished.catch(() => {}))));
      }
      for (const [width, height] of [[320, 640], [390, 800], [1440, 900]]) {
        await page.setViewportSize({ width, height });
        await settled();
        const fit = await page.evaluate(() => {
          const stars = Array.from(document.querySelectorAll('.map-dot'));
          return stars.length === 94 && document.documentElement.scrollHeight <= innerHeight && document.documentElement.scrollWidth <= innerWidth &&
            stars.every(s => {
              const r = s.getBoundingClientRect();
              return r.left >= 0 && r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight &&
                document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)?.closest('.map-dot') === s;
            });
        });
        check(fit, 'all 94 stars fit and are selectable without scrolling at ' + width);
        check(await page.locator('.map-group[aria-expanded=false]').count() === 2 && !await page.locator('.map-spokes').count()
          && await page.locator('.map-wire').count() === edges.length, 'large groups start collapsed without new pairs at ' + width);
        if (shots) await page.screenshot({ path: require('path').join(shots, 'ticket-map-' + width + '.png') });
        const api = page.getByRole('button', { name: /API .*shop GET \/cart .*9 tickets/ });
        await api.click();
        await page.locator('.map-spokes').waitFor();
        check(await api.getAttribute('aria-expanded') === 'true' && await page.locator('.map-members a').count() === 9
          && await page.locator('.map-dot:not(.subdued)').count() === 9 && await page.locator('.map-dot').count() === 94,
          'expanded API shows its nine tickets at ' + width);
        await settled();
        if (shots) await page.screenshot({ path: require('path').join(shots, 'ticket-map-api-' + width + '.png') });
        await api.click();
        await page.locator('.map-spokes').waitFor({ state: 'detached' });
      }
      const sizes = await page.locator('.map-dot i').evaluateAll(list => list.map(el => el.getBoundingClientRect().width));
      check(sizes[0] > sizes[1] && sizes[1] > sizes[41] && sizes[41] > 0, 'time controls star size and zero-minute tickets remain visible');
      await star.hover();
      check(!await page.locator('.ticket-inspector,.map-dot[title]').count(), 'hover shows no ticket details');
      await star.click();
      await page.getByText('30h 00m tracked', { exact: false }).waitFor();
      // Let the orbit transition finish before issuing the keyboard command for this selection.
      await settled();
      check(await page.locator('.map-wire.active').count() === 14, 'selection brings its neighbours into orbit');
      await page.keyboard.press('Escape');
      await page.locator('.ticket-inspector').waitFor({ state: 'detached' });
      await page.mouse.move(530, 420);
      await page.mouse.wheel(0, -150);
      await page.waitForFunction(() => document.querySelector('.map-zoom span').textContent !== '100%');
      const before = await page.locator('.ticket-world').evaluate(el => el.style.transform);
      await page.mouse.down();
      await page.mouse.move(615, 460, { steps: 5 });
      await page.mouse.up();
      check(before !== await page.locator('.ticket-world').evaluate(el => el.style.transform) &&
        !await page.locator('.ticket-inspector').count(), 'drag pans the zoomed map without opening a ticket');
      await page.getByRole('button', { name: 'Fit all tickets' }).click();
      check(await page.locator('.map-zoom span').innerText() === '100%', 'fit restores the overview');
      const table = page.getByRole('button', { name: /Table .*shop.orders .*31 tickets/ });
      await table.press('Enter');
      await page.locator('#group-members').waitFor();
      await page.reload();
      await page.getByRole('heading', { name: 'warehouse / shop.orders' }).waitFor();
      check(await page.locator('.map-count').innerText() === '94 tickets' && await page.locator('.map-members a').count() === 25,
        'an expanded group survives reload and only renders its first page of links, with ticket counts unchanged');
      await page.getByRole('button', { name: 'Show more tickets' }).click();
      await page.locator('.map-members a').last().click();
      await page.getByRole('heading', { name: 'Checkout case 94' }).waitFor();
      check(!await page.getByText(/No recorded connection/).count(), 'a group-only ticket has a connection');
      await page.locator('.ticket-neighbours a', { hasText: 'shop.orders' }).click();
      await page.locator('.map-spokes').waitFor();
      await page.keyboard.press('Escape');
      await page.locator('#group-members').waitFor({ state: 'detached' });
      await page.getByRole('searchbox').fill('/cart');
      await page.getByRole('searchbox').press('Enter');
      await page.getByRole('heading', { name: 'shop GET /cart' }).waitFor();
      await page.locator('.map-stages button', { hasText: 'Unknown' }).click();
      check(!await page.locator('.map-spokes, .map-api').count() && await page.locator('.map-group').count() === 1,
        'changing stage closes the group and hides a resource with only one visible member');
      await page.locator('.map-group').click();
      await page.locator('#group-members').waitFor();
      check(await page.locator('.map-members a').count() === 6 && await page.locator('.map-dot:not(.subdued)').count() === 6,
        'only members of this stage appear in the list and the expanded map');
      await page.getByRole('button', { name: 'Collapse group' }).click();
      await page.locator('.map-stages button', { hasText: 'All' }).click();
      await page.getByRole('button', { name: 'Zoom in' }).click();
      await star.click();
      await page.locator('.ticket-inspector').waitFor();
      await page.getByRole('button', { name: 'Fit all tickets' }).click();
      check(!await page.locator('.ticket-inspector').count() && await page.locator('.map-zoom span').innerText() === '100%',
        'fit from orbit discards the previous zoom');
      if (await page.evaluate(() => document.fullscreenEnabled)) {
        await page.getByRole('button', { name: 'Full screen', exact: true }).click();
        await page.getByRole('button', { name: 'Exit full screen' }).click();
        await page.waitForFunction(() => !document.fullscreenElement);
        check(true, 'native full screen can be entered and left');
      }
      // More named resources than a phone can fit at once. The last one is reachable by keyboard.
      for (let i = 1; i <= 12; i++) {
        groups.push({ ...groups[0], key: 'api-' + i, text: 'shop GET /checkout/' + i });
      }
      await page.setViewportSize({ width: 320, height: 640 });
      await page.reload();
      const row = page.locator('.map-group-row');
      await row.waitFor();
      await settled();
      check(await row.locator('button').count() === 14 && await row.evaluate(el => el.scrollWidth > el.clientWidth
        && document.documentElement.scrollWidth <= innerWidth), 'many groups scroll separately from the map on a phone');
      await row.locator('button').last().press('Enter');
      await page.getByRole('heading', { name: 'shop GET /checkout/12' }).waitFor();
      await page.getByRole('button', { name: 'Fit all tickets' }).click();
      await row.waitFor();
      check(!await page.locator('#group-members').count(), 'fit returns to the collapsed groups');
    } finally { await ctx.close(); }
  },
  async graphPhases(browser, base, check, shots) {
    const page = await browser.newPage({ reducedMotion: 'reduce' });
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    page.on('request', r => { if (r.method() !== 'GET' || !r.url().startsWith(base)) errors.push(r.url()); });
    page.setDefaultTimeout(7000);
    try {
      await page.goto(base + '#/graph?ticket=ABC-1001');
      await page.locator('.egx-inspect').click();
      await page.getByLabel('Only gaps').check();
      await page.locator('.egx-issues').waitFor();
      check((await page.locator('.egx-issues').innerText()).includes('no plan'), 'issues include absent evidence without a card');
      await page.getByLabel('Only gaps').uncheck();
      await page.goto(base + '#/graph?ticket=ABC-1003');
      await page.getByLabel('Find requirement').fill('rule 60');
      await page.getByRole('heading', { name: 'Results' }).waitFor();
      await page.locator('.egx-req').first().click();
      await page.locator('.egx-measures').waitFor();
      await page.reload();
      await page.locator('.egx-measures').waitFor();
      check((await page.locator('.egx-col-req h3').innerText()).includes('60'), 'bookmarked result beyond the first page has its verdicts');
      await page.locator('.egx-citations summary').click();
      await page.getByText(/No direct citations/).waitFor();
      await page.getByRole('button', { name: 'Relationships', exact: true }).click();
      await page.getByText(/No recorded relationships/).waitFor();
      const root = { id:'root', type:'requirement_revision', label:'Order totals apply each discount once', lifecycle:'current' };
      const commit = { id:'commit', type:'commit', label:'Apply discount once', lifecycle:'current' };
      const pr = { id:'pr', type:'pull_request', label:'PR #7', lifecycle:'current' };
      const run = { id:'run', type:'test_run', label:'Order list · failed', lifecycle:'current' };
      const links = [[root,commit,'IMPLEMENTED_BY'],[commit,pr,'INCLUDED_IN_PR'],[root,run,'SUPPORTED_BY'],[pr,run,'CHECKED_BY']];
      const items = links.map(([source,target,type],i) => ({source,target,edge:{id:String(i),src:source.id,dst:target.id,
        type,basis:source===root?'declared':'observed'}}));
      await page.route('**/api/graph?view=subgraph*', async route => {
        const original = await route.fetch();
        const json = await original.json();
        await route.fulfill({ json:{ ...json, root, items, total:items.length } });
      });
      await page.goto(base + '?theme=dark#/graph?ticket=ABC-1001&req=R1&mode=paths');
      await page.locator('.egx-point').last().waitFor();
      await page.getByRole('button', { name: 'Fit', exact:true }).click();
      await page.locator('.egx-point').filter({hasText:'Order list'}).click();
      check(await page.locator('.egx-selected .egx-line').count() === 2 && await page.locator('.egx-wire').count() === 4,
        'two parents share one run, every link is drawn');
      await page.evaluate(() => window.scrollTo(0,0));
      if (shots) await page.screenshot({path:require('path').join(shots,'graph-paths.png'),fullPage:true});
      await page.getByRole('button', {name:'Link list'}).click();
      await page.setViewportSize({ width:390,height:844 });
      check(await page.locator('.egx-network .egx-lines').first().locator('li').count() === 4 &&
        await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), 'equivalent relationship list fits on mobile');
      await page.goto(base + '#/graph');
      await page.getByRole('button', {name:'Needs attention'}).click();
      await page.locator('.egx-queue').filter({hasText:'ABC-1001'}).click();
      await page.locator('.egx-measures').waitFor();
      await page.getByText('What changed', {exact:true}).click();
      if (process.env.CG_UI_DB) {
        // The database fixture changes profile after the initial graph publication.
        const history = await (await page.request.get(base + 'api/graph?ticket=ABC-1001&view=history&window=latest')).json();
        check(!!history.reason && /profile|recovery/.test(history.reason) && !history.total,
          'history is withheld across the database fixture profile change (' + history.reason + ')');
        await page.locator('.egx-history').getByText(history.reason, {exact:false}).first().waitFor();
      } else {
        await page.locator('.egx-events li').first().waitFor();
      }
      await page.getByLabel('History window').selectOption('sequence');
      await page.getByLabel('Since journal position').waitFor();
      await page.getByText('Review before PR', {exact:true}).click();
      const preview = page.getByRole('region', { name:'PR review preview' });
      await preview.waitFor();
      await preview.focus();
      check(await preview.evaluate(el => el.tabIndex === 0 && el === document.activeElement),
        'the scrollable PR preview is reachable by keyboard');
      await page.evaluate(() => Object.defineProperty(navigator,'clipboard',{value:{writeText:async value => {window.review = value;}}}));
      await page.getByRole('button', {name:'Copy review'}).click();
      await page.waitForFunction(() => window.review);
      check(await page.locator('.egx-review pre').textContent() === await page.evaluate(() => window.review),
        'queue opens a requirement, history and review work, copy exactly matches preview');
      await page.goto(base + '?new-ticket#/graph?ticket=ABC-1001');
      await page.getByText('Investigate impact',{exact:true}).click();
      await page.getByRole('tab', {name:/^Commits/}).click();
      await page.locator('.egx-row').filter({hasText:'Fix order total'}).getByRole('button').click();
      await page.getByRole('button', {name:'What could this affect?'}).click();
      await page.getByText(/Impact is unknown/).waitFor();
      check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1),
        'unmapped impact remains unknown and fits mobile');
      await page.route('**/api/graph?view=review*', route => route.fulfill({status:403,json:{error:'Scope changed',revoke:true}}));
      await page.getByText('Review before PR',{exact:true}).click();
      await page.locator('.egx-revoked').waitFor();
      check(!await page.locator('.egx-req,.egx-cite,.egx-row,.egx-states').count()
        && await page.locator('#page-title').innerText() === 'Evidence graph', 'a denied detail clears the whole ticket');
      // The evidence list and the findings of a ticket without requirements clear it in the same way.
      for (const [name, match] of [['evidence', '**/api/graph?view=investigate*'], ['findings', '**/api/tickets/ABC-1002?section=findings']]) {
        await page.unrouteAll();
        await page.route('**/api/tickets', async route => {
          const json = await (await route.fetch()).json();
          for (const t of json.tickets) if (t.key === 'ABC-1002') t.counts = { ...t.counts, findings: 1 };
          await route.fulfill({json});
        });
        await page.goto(base + '?denied-' + name + '#/graph?ticket=ABC-1002');
        await page.locator('.egx-explorer').waitFor();
        await page.route(match, route => route.fulfill({status:403,json:{error:'Scope changed',revoke:true}}));
        await page.reload();
        await page.locator('.egx-revoked').waitFor();
        check(!await page.locator('.egx-explorer,.egx-findings,.egx-states').count(), 'denied ' + name + ' clear a ticket without requirements');
      }
      check(!errors.length, 'explorer is local and read-only ' + errors.join(', '));
    } finally { await page.close(); }
  },
  async graphReview(browser, base, check, shots) {
    const page = await browser.newPage({ reducedMotion: 'reduce' });
    const reads = [], errors = [];
    page.on('pageerror', e => errors.push(e.message));
    page.on('request', r => {
      if (r.method() !== 'GET' || !r.url().startsWith(base)) errors.push(r.url());
      if (new URL(r.url()).pathname === '/api/graph') reads.push(r.url());
    });
    const capture = async (name, width, theme) => {
      await page.evaluate(async () => { await document.fonts.ready; window.scrollTo(0, 0); });
      check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1),
        name + ' fits ' + width + ' px in ' + theme);
      if (shots && [390, 1440].includes(width)) {
        await page.screenshot({ path: require('path').join(shots, name + '-' + width + '-' + theme + '.png'), fullPage: true });
      }
    };
    try {
      await page.goto(base + '#/graph');
      const search = page.getByRole('searchbox', { name: 'Search tickets' });
      await search.fill('abc-1001');
      check(await page.locator('.egx-recent').count() === 1 && !reads.length, 'search recent tickets locally, no graph per result');
      await page.locator('.egx-recent').click();
      const req = page.locator('.egx-req').nth(1);
      await req.waitFor();
      const rid = await req.getAttribute('data-id');
      await req.click();
      await page.locator('.egx-measures').waitFor();
      check(await page.locator('.egx-other[open] .egx-card-btn').count() >= 2,
        'an unmapped requirement exposes recorded ticket evidence separately');
      check(await page.locator('.egx-why').count() === 3 && await page.locator('.egx-links a[href="#/ticket-map?ticket=ABC-1001"]').count() === 1,
        'selected requirement explains each verdict and keeps the ticket on the map');
      await page.getByRole('button', { name: 'Back to requirements' }).click();
      await page.locator('.egx-req:focus').waitFor({ timeout: 3000 });
      check(await req.getAttribute('data-id') === rid && await req.evaluate(el => el === document.activeElement), 'focus returns to the same requirement');

      // One requirement, two repositories and a mapped, current failure.
      const answer = async url => (await page.request.get(base + 'api/graph?ticket=ABC-1001&' + url)).json();
      const summary = await answer('view=summary');
      const trace = await answer('view=trace&requirement=' + rid);
      const status = (state, reason) => ({ state, reason, basis: 'declared' });
      const failed = status('Failed', 'An applicable mapped check failed');
      const combined = { plan_coverage: status('Covered', 'Mapped to the approved plan'),
        implementation: status('Linked', 'Every implementation step has a link'), verification: failed };
      const scopes = ['shop-api', 'shop-web'].map((repository, i) => ({
        ...combined, repository, workflow: 'w_' + String(i + 1).repeat(64), alias: 'ac2',
        verification: i ? failed : status('Verified within recorded scope', 'The mapped check passed')
      }));
      const row = summary.rows.find(r => r.id === rid);
      Object.assign(row, { alias: 'ac2', status: 'current', statuses: { combined, scopes } });
      summary.critical = { total: 1, ids: [rid] };
      summary.requirements.current = 1;
      summary.requirements.unconfirmed = 2;
      summary.counts.verification = { Failed: 1, Unverified: 2 };
      summary.next_action = 'Review the failed order list check in shop-web';
      Object.assign(trace.requirement, { alias: 'ac2', status: 'current' });
      const linked = [
        ['plan steps', 'plan_step', 'gs_', 'Show discounted totals', 'ADDRESSED_BY'],
        ['commits', 'commit', 'gm_', 'Render the discounted total', 'IMPLEMENTED_BY'],
        ['tests and runs', 'test_run', 'gx_', 'Order list check failed', 'SUPPORTED_BY']
      ].map(([layer, type, prefix, label, link], i) => ({ layer,
        node: { id: prefix + String(i).repeat(24), label, type, lifecycle: 'current', attrs: i === 2 ? { status: 'failed' } : {} },
        edge: { id: 'ge_' + String(i).repeat(24), basis: 'declared', type: link, applicability: 'current' }
      }));
      trace.items.unshift(...linked);
      trace.total += linked.length;
      for (const i of linked) trace.totals[i.layer]++;
      await page.route('**/api/graph?*', route => route.fulfill({ json:
        new URL(route.request().url()).searchParams.get('view') === 'trace' ? trace : summary }));
      for (const theme of ['light', 'dark']) {
        for (const width of [320, 390, 768, 900, 1280, 1440]) {
          await page.setViewportSize({ width, height: 900 });
          await page.goto(base + '?theme=' + theme + '#/graph');
          await page.locator('.egx-recent').first().waitFor();
          await capture('graph-recent', width, theme);
          await page.goto(base + '?theme=' + theme + '#/graph?ticket=ABC-1001&req=' + rid);
          await page.locator('.egx-scopes summary').first().waitFor();
          check(!await page.locator('.egx-detail:visible').count(), 'collapsed metadata stays hidden at ' + width + ' px');
          await capture('graph-review', width, theme);
          await page.locator('.egx-scopes summary').first().click();
          const ledger = page.locator('.egx-scope a').nth(1);
          const [destination, params] = (await ledger.getAttribute('href')).split('?');
          const target = new URLSearchParams(params);
          check(destination === '#/tickets/ABC-1001' && target.get('w') === scopes[1].workflow && target.get('tab') === 'plan' &&
            target.get('view') === 'verify' && target.get('section') === 'ledger' && await ledger.isVisible(),
            'repository links to its own ledger at ' + width + ' px');
          await page.getByLabel('Only gaps').check();
          check(await page.locator('.egx-col .egx-card-btn').count() === 1 &&
            await page.getByRole('button', { name: /Order list check failed/ }).isVisible(),
            'current failed run survives Only gaps at ' + width + ' px');
        }
      }
      check(!errors.length, 'graph review stays local and read-only ' + errors.join(', '));
    } finally { await page.close(); }
  },
  async graphVisibility(browser, base, check) {
    const page = await browser.newPage();
    try {
      await page.goto(base + '#/graph?ticket=ABC-1001');
      check(!await page.locator('.egx-columns').count(), 'no trace selected by default');
      await page.locator('.egx-req').first().click();
      await page.locator('.egx-columns .egx-col').first().waitFor();
      check(await page.locator('.egx-req[aria-pressed=true]').count() === 1,
        'choosing a requirement draws its trace');
      await page.route('**/api/tickets', route => route.fulfill({ json: { tickets:
        Array.from({ length: 220 }, (_, i) => ({ key: 'ABC-' + (1000 + i) })) } }));
      await page.goto(base + '?picker#/graph');
      await page.getByRole('searchbox', { name: 'Search tickets' }).fill('abc-1219');
      await page.locator('.egx-recent[href="#/graph?ticket=ABC-1219"]').waitFor();
      check(!await page.locator('.egx-picker').count(), 'the start page finds tickets beyond the first 200, without a second list');
      await page.goto(base + '?switch#/graph?ticket=ABC-1001');
      await page.locator('.egx-picker option[value="ABC-1219"]').waitFor({ state: 'attached' });
      check(await page.getByLabel('Choose a ticket').inputValue() === 'ABC-1001', 'an open ticket can switch to any other');
      const table = name => ({ name, db: 'shop', columns: [], tickets: name === 'shop.items' ? ['ABC-1002'] : [] });
      const rel = (from, to) => ({ from, to, kind: 'join', tickets: ['ABC-1002'] });
      const catalog = { tables: ['shop.orders', 'archive.orders', 'shop.items'].map(table), apis: [], writers: [],
        integrations: [], relations: [rel('shop.orders.id', 'items.order_id'), rel('archive.orders.id', 'orders.id')] };
      await page.route('**/api/knowledge', route => route.fulfill({ json: catalog }));
      await page.goto(base + '#/graph?ticket=ABC-1002');
      await page.locator('.kn-map').waitFor();
      check(await page.locator('.kn-origin h3').innerText() === 'ABC-1002', 'a ticket without criteria shows its recorded connections');
      const kinds = page.getByRole('group', { name: 'Show connections to' });
      const every = await page.locator('.kn-neighbor').count();
      await kinds.getByRole('button', { name: /^Tables/ }).click();
      const types = await page.locator('.kn-neighbor .kn-type').allInnerTexts();
      check(types.length > 0 && types.length < every && types.every(t => t.trim() === 'Table')
        && await kinds.getByRole('button', { name: /^Tables/ }).getAttribute('aria-pressed') === 'true', 'the map can show one kind of connection');
      await kinds.getByRole('button', { name: /^All/ }).click();
      check(await page.locator('.kn-neighbor').count() === every, 'and all of them again');
      // Database uses the scoped table endpoint. The customer relation exists with and without
      // the QA hierarchy. Python's test_dbmap covers rejection of ambiguous bare names.
      await page.goto(base + '#/knowledge?tab=db&table=shop.orders');
      await page.getByRole('button', { name: 'Show diagram' }).click();
      await page.locator('.diagram-view svg').waitFor();
      const diagram = await page.locator('.diagram-view svg').textContent();
      check(diagram.includes('shop.orders') && diagram.includes('customers') && !diagram.includes('archive.orders'),
        'the scoped diagram links orders to customers without pulling in the other catalog schema');
      await page.route('**/api/graph?view=summary*', route => route.fulfill({ json: { graph: { state: 'not_built' } } }));
      await page.goto(base + '#/graph?ticket=ABC-1002');
      await page.locator('.egx-not_built .kn-map').waitFor();
      check(true, 'a visible ticket can show its catalog map before indexing');
      await page.unroute('**/api/knowledge');
      await page.route('**/api/knowledge', route => route.fulfill({ json: { ...catalog, tables: [], relations: [],
        apis: [{ method: 'GET', host: 'shop.acme.test', path: '/orders', tickets: ['ABC-1002'] }] } }));
      await page.goto(base + '#/knowledge');
      await page.getByRole('tab', { name: 'Connections' }).click();
      await page.locator('.kn-map').waitFor();
      check(await page.locator('.kn-map').getByText('GET /orders', { exact: true }).isVisible(),
        'Knowledge can still open the graph when its table catalog is empty');
    } finally { await page.close(); }
  },
  async connections(browser, base, check) {
    const ctx = await browser.newContext({ viewport: { width: 390, height: 844 } });
    try {
      const page = await ctx.newPage();
      const catalog = {
        tables: [{ name: 'shop.orders', db: 'shop', tickets: ['ABC-1001'] },
          { name: 'archive.orders', db: 'archive', tickets: [] }],
        apis: [{ method: 'GET', path: '/orders', host: 'a.acme.test', tickets: ['ABC-1001'] },
          { method: 'GET', path: '/orders', host: 'b.acme.test', tickets: [] }],
        integrations: [{ system: 'Payment gateway', tickets: [] }],
        relations: [{ from: 'orders.id', to: 'shop.orders.id', kind: 'join', evidence: 'Recorded join', tickets: [] }],
        writers: [{ table: 'shop.orders', reads: [],
          writes: [{ component: 'OrderService.create', column: 'status', change: 'Set on insert', tickets: ['ABC-1001'] }] }]
      };
      const trace = { method: 'GET', host: 'a.acme.test', path: '/orders', repo: 'shop-api',
        revision: 'a'.repeat(40), handler: 'Orders.show', route_at: { at: 'routes.py:5' },
        handler_at: { at: 'handlers.py:8' }, ticket: 'ABC-1001',
        accesses: [{ table: 'shop.orders', db: 'shop', operation: 'select', at: { at: 'repo.py:22' },
          via: [{ at: 'handlers.py:10' }], mapping_at: { at: 'model.py:3' } }] };
      catalog.endpoint_traces = [trace, { ...trace, host: 'b.acme.test', revision: 'b'.repeat(40), ticket: 'ABC-1002',
        accesses: [{ table: 'archive.orders', db: 'archive', operation: 'delete', at: { at: 'handlers.py:40' }, via: [] }] }];
      await page.route('**/api/knowledge', route => route.fulfill({ json: catalog }));
      await page.goto(base + '#/knowledge?tab=connections');
      const map = page.locator('.kn-map');
      await map.getByRole('heading', { name: 'ABC-1001', exact: true }).waitFor();
      check(await map.getByRole('link', { name: /^API GET .*orders/ }).count() === 1,
        'a ticket links only to the recorded API host');
      await map.getByRole('link', { name: 'Table shop.orders', exact: true }).click();
      await map.getByRole('heading', { name: 'shop.orders', exact: true }).waitFor();
      check(await map.getByText('Written by', { exact: true }).isVisible(), 'table shows the reverse write relationship');
      await map.locator('li').filter({ hasText: 'OrderService.create' }).getByText('Link evidence').click();
      check(await map.getByText('status · Set on insert').isVisible(), 'the write has its recorded column and change');
      await map.getByRole('link', { name: /Component OrderService.create/ }).focus();
      await page.keyboard.press('Enter');
      await map.getByRole('heading', { name: 'OrderService.create' }).waitFor();
      check(await map.getByText('Writes', { exact: true }).isVisible(), 'keyboard traversal shows the forward relationship');
      await page.reload();
      await map.getByRole('heading', { name: 'OrderService.create' }).waitFor();
      await page.goBack();
      await map.getByRole('heading', { name: 'shop.orders' }).waitFor();
      check(await map.getByRole('link', { name: 'DB reference orders.id', exact: true }).count() === 0,
        'an ambiguous short table name is never assigned to either same-named table');
      await map.getByRole('link', { name: /Handler Orders.show/ }).click();
      await map.getByRole('heading', { name: 'Orders.show' }).waitFor();
      const read = map.locator('li').filter({ hasText: 'shop.orders' });
      await read.getByText('Link evidence').click();
      check(await read.getByText(/Call site · handlers.py:10/).isVisible()
        && await read.getByText(/Table access · repo.py:22/).isVisible() && await read.getByText(/Table mapping · model.py:3/).isVisible(),
        'table access shows the delegated call, database operation and mapping');
      check(await map.getByText('archive.orders').count() === 0, 'routes with matching handler names keep their own table evidence');
      await map.getByRole('link', { name: /API GET .*orders/ }).click();
      const binding = map.locator('li').filter({ hasText: 'Handled by' });
      await binding.getByText('Link evidence').click();
      check(await binding.getByText(/Route registration · routes.py:5/).isVisible()
        && await binding.getByText(/Handler definition · handlers.py:8/).isVisible()
        && await binding.getByText(new RegExp(trace.revision)).isVisible(), 'endpoint exposes the route, handler and full commit');
      await binding.getByRole('link').click();
      await map.getByRole('link', { name: 'Table shop.orders', exact: true }).click();
      await map.getByRole('heading', { name: 'shop.orders' }).waitFor();
      check(await map.getByText('Read by', { exact: true }).isVisible(), 'endpoint-to-handler-to-table traversal works in both directions');
      await page.getByLabel('Only unlinked items').check();
      check(await page.locator('.kn-index').getByRole('link', { name: /ABC-1001/ }).count() === 0,
        'the unlinked filter removes items with recorded edges from the index');
      await page.getByLabel('Find an item').fill('Payment');
      await page.locator('.kn-index').getByRole('link', { name: /Payment gateway/ }).click();
      await map.getByRole('heading', { name: 'Payment gateway', exact: true }).waitFor();
      check(await map.getByText('No connections recorded for this item.').isVisible(), 'isolated integration stays discoverable');
      check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), 'connection map fits mobile width');
    } finally { await ctx.close(); }
  },
  async summary(browser, base, check) {
    const ctx = await browser.newContext();
    try {
      const page = await ctx.newPage();
      await page.route('**/api/tickets/ABC-1001', async route => {
        const response = await route.fetch(), ticket = await response.json();
        const verified = ticket.brief.summary.sections.find(s => s.id === 'verified');
        verified.claims = [{ text: 'Synthetic test passed.', cites: ['test:proof'] }];
        verified.empty = false; verified.text = null;
        ticket.brief.evidence['test:proof'] = { kind: 'test', title: 'Synthetic proof passed' };
        await route.fulfill({ json: ticket });
      });
      await page.goto(base + '#/tickets/ABC-1001');
      await page.locator('.ticket-brief:not([open]) > summary').click();
      for (const id of ['problem', 'root_cause', 'changed', 'verified', 'unknowns', 'next_action']) {
        await page.locator('#s-' + id).waitFor();
        check(await page.locator('#s-' + id).isVisible(), 'summary question is visible: ' + id);
      }
      check(await page.locator('.full-brief').getAttribute('open') === null, 'Full brief starts collapsed');
      await page.locator('#s-verified').locator('..').locator('a.cite').click();
      await page.locator('#e-test-proof').waitFor({ state: 'visible' });
      check(await page.getByText('Synthetic proof passed', { exact: true }).isVisible(), 'verification cite opens its actual proof');
      await page.locator('.full-brief > summary').click();
      check(await page.locator('#b-root_cause').isVisible(), 'one click opens the preserved full brief');
    } finally { await ctx.close(); }
  },
  async relevance(browser, base, check) {
    const ctx = await browser.newContext();
    try {
      const page = await ctx.newPage(), loads = [];
      const core = { id: 'core', text: 'select state from shop.orders', purpose: 'Synthetic core query', revealed: 'Reserved', sent: true, relevance: 'core', role: 'cause' };
      const context = { ...core, id: 'context', purpose: 'Synthetic context query', role: 'context' };
      const noise = { id: 'noise', text: 'select * from information_schema.tables', purpose: 'Synthetic catalog query', sent: true, relevance: 'noise', hidden_reason: 'catalog' };
      const review = { id: 'review', text: 'select id from shop.sessions', purpose: 'Synthetic reviewed query', sent: true, relevance: 'supporting', review: { why: 'wrong ticket' } };
      await page.route('**/api/tickets/ABC-1001*', async route => {
        const url = new URL(route.request().url()), section = url.searchParams.get('section');
        if (section) loads.push(section);
        if (section === 'notes') return route.fulfill({ json: { key: 'ABC-1001', section, readme: 'Synthetic lazy owner note' } });
        if (section === 'queries') return route.fulfill({ json: { key: 'ABC-1001', section, queries: [context, noise, core, review] } });
        const response = await route.fetch(), ticket = await response.json();
        if (!section) Object.assign(ticket, { focused: true, lazy: true, queries: [core, context], counts: { ...ticket.counts, requests: 3, artifacts: 2 }, requests: {steps: []}, artifacts: [], core_ranked: { queries: true }, readme: '',
          core: { tables: [{ id: 'shop.orders', name: 'shop.orders' }], apis: [] }, record_counts: { queries: 4, items: ticket.findings.length, tables: 1, apis: 0, files: 0 } });
        await route.fulfill({ json: ticket });
      });
      await page.goto(base + '#/tickets/ABC-1001');
      await page.getByText(/^Queries, tables and APIs/).click();
      await page.getByRole('heading', { name: 'Recorded tables (not yet ranked)', exact: true }).waitFor();
      check(loads.length === 0, 'focused Overview does not fetch heavy evidence or hub text');
      await page.getByRole('tab', { name: 'Evidence', exact: true }).click();
      await page.locator('#f-requests .tabcount').waitFor();
      check(await page.locator('#f-requests .tabcount').innerText() === '3' &&
        await page.locator('#f-artifacts .tabcount').innerText() === '2', 'closed evidence folds show recorded counts without loading them');
      check(loads.length === 0, 'opening the Evidence tab fetches no section until a fold opens');
      await page.locator('#f-queries > summary').click();
      await page.locator('#q-core').waitFor();
      check(await page.getByRole('heading', { name: 'Also used', exact: true }).isVisible(), 'context queries have their own default section');
      check(await page.locator('#q-context').isVisible(), 'context pick stays uncollapsed');
      check(await page.locator('#q-review').count() === 0 && await page.locator('#q-noise').count() === 0, 'noise and unresolved reviews stay out of the default query list');
      await page.getByText('All recorded (4)', { exact: true }).click();
      await page.locator('#q-review').waitFor();
      check((await page.locator('[id^=q-]').evaluateAll(es => es.map(e => e.id))).slice(0, 2).join(',') === 'q-core,q-context', 'loading all evidence preserves key then context order');
      check(loads.includes('queries') && await page.locator('#q-noise').isVisible(), 'All recorded fetches and exposes retained query evidence');
      await page.getByRole('tab', { name: /^Overview/ }).click();
      await page.locator('#f-notes > summary').click();
      await page.getByText('Synthetic lazy owner note', { exact: true }).waitFor();
      check(loads.includes('notes'), 'hub text is fetched when My notes opens');
    } finally { await ctx.close(); }
  },
  async querycite(browser, base, check) {
    const ctx = await browser.newContext();
    try {
      const page = await ctx.newPage();
      const hidden = { id: 'hidden', text: 'select state from shop.orders', purpose: 'Supporting query proof',
        sent: true, relevance: 'supporting', revealed: 'Reserved after cancellation' };
      await page.route('**/api/tickets/ABC-1001*', async route => {
        if (new URL(route.request().url()).searchParams.get('section') === 'queries') {
          await new Promise(resolve => setTimeout(resolve, 700));
          return route.fulfill({ json: { key: 'ABC-1001', section: 'queries', queries: [hidden] } });
        }
        const response = await route.fetch(), ticket = await response.json();
        Object.assign(ticket, { focused: true, lazy: true, queries: [], core: { tables: [], apis: [] }, record_counts: { queries: 1 } });
        const unknowns = ticket.brief.summary.sections.find(s => s.id === 'unknowns');
        Object.assign(unknowns, { claims: [{ text: 'Recheck the reserved order.', cites: ['query:hidden'] }], empty: false, text: null });
        await route.fulfill({ json: ticket });
      });
      await page.goto(base + '#/tickets/ABC-1001');
      await page.locator('.ticket-brief:not([open]) > summary').click();
      await page.locator('#s-unknowns').locator('..').locator('a.cite').click();
      await page.locator('#q-hidden').waitFor({ state: 'visible', timeout: 4000 });
      check(await page.locator('#q-hidden').evaluate(e => e === document.activeElement), 'supporting query citation loads, opens and focuses its proof after lazy response');
    } finally { await ctx.close(); }
  },
  async reviews(browser, base, check) {
    const ctx = await browser.newContext();
    try {
      const page = await ctx.newPage();
      await page.route('**/api/tickets/ABC-1001', async route => {
        const response = await route.fetch(), ticket = await response.json();
        ticket.record_reviews = [{ id: 'GET /sessions', kind: 'api', title: 'Synthetic session lookup', detail: '/sessions',
          review: { why: 'names ABC-1002', suggest: 'ABC-1002' } }];
        await route.fulfill({ json: ticket });
      });
      await page.goto(base + '#/tickets/ABC-1001');
      await page.locator('#all-findings > summary').click();
      const review = page.locator('details').filter({ has: page.locator('summary', { hasText: /^Needs review/ }) }).last();
      await review.locator('summary').first().click();
      const text = await review.innerText();
      check(text.includes('ABC-1001: keep GET /sessions'), 'record review includes the complete copyable keep key');
      check(text.includes('ABC-1001: move GET /sessions ABC-1002'), 'record review includes additive move command');
    } finally { await ctx.close(); }
  },
  // Worklog: the Day list, copy matching the selected date, capture against Jira and its states, Week and Month,
  // History's links, and a stable switcher, at 320/390/768/1440 px.
  async worklogViews(browser, base, check) {
    const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    // a clipboard that records what was copied (and claims success), so copies can be compared with the worklog
    await ctx.addInitScript(() => {
      window.__copied = [];
      Object.defineProperty(navigator, 'clipboard', { value: { writeText: (t) => { window.__copied.push(t); return Promise.resolve(); } } });
    });
    const page = await ctx.newPage();
    const errors = [];
    page.on('pageerror', (e) => errors.push(e.message));
    page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
    const copied = () => page.evaluate(() => window.__copied.slice());
    const reading = (d) => {  // pages/today.js worklogOf(): the saved message when it has measured entries, else the preview
      const s = d.worklog_saved, p = d.worklog_preview || {};
      const useSaved = !!(s && !s.estimated && s.entries && s.entries.length);
      const entries = useSaved ? s.entries : (p.entries || []);
      return { entries, text: entries.length ? (useSaved ? s.text : p.text) || '' : '' };
    };
    try {
      const today = await (await page.request.get(base + 'api/today')).json();
      const yday = (() => { const d = new Date(+today.day.slice(0, 4), +today.day.slice(5, 7) - 1, +today.day.slice(8, 10) - 1); return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0'); })();
      const past = await (await page.request.get(base + 'api/day/' + yday)).json();
      const want = reading(today);

      // the Day list: one row per entry, start and duration right-aligned in tabular numerals, the description widest
      await page.goto(base + '#/worklog');
      await page.locator('.wl-row').first().waitFor();
      check(await page.locator('.wl-row').count() === want.entries.length, 'Day lists one row per Jira entry');
      const cols = await page.evaluate(() => {
        const r = document.querySelector('.wl-row'), q = (s) => r.querySelector(s);
        const w = (s) => q(s).getBoundingClientRect().width;
        return { start: getComputedStyle(q('.wl-start')).justifyContent, dur: getComputedStyle(q('.wl-dur')).justifyContent,
          nums: getComputedStyle(q('.wl-num')).fontVariantNumeric, widest: w('.wl-main') > w('.wl-start') && w('.wl-main') > w('.wl-dur') };
      });
      check(/end$/.test(cols.start) && /end$/.test(cols.dur) && /tabular-nums/.test(cols.nums) && cols.widest,
        'start and duration are right-aligned tabular numerals and the description is the widest column');
      check(await page.locator('.wl-row').first().getByRole('button', { name: /^Copy (start|duration|description) for entry 1/ }).count() === 3,
        'every entry keeps a copy button for its start, duration and description');

      // copied content matches the worklog of the selected date: the button, the c shortcut and the palette action
      await page.getByRole('button', { name: /^Copy Jira entries/ }).click();
      await page.waitForFunction(() => window.__copied.length === 1);
      check((await copied())[0] === want.text && want.text.length > 0, 'Copy Jira entries copies the current worklog for today');
      check(await page.locator('.entry-foot .btn.copy.done').count() === 1, 'the copy is confirmed on the button itself');
      await page.locator('#page-title').focus();
      await page.keyboard.press('c');
      await page.waitForFunction(() => window.__copied.length === 2);
      check((await copied())[1] === want.text, 'c copies the same text as Copy Jira entries');
      await page.keyboard.press('Control+k');
      await page.locator('dialog[open] input[role="combobox"]').fill("Copy tonight's Jira message");
      await page.locator('dialog[open] .pal-foot').getByText(/^Search:/).waitFor();  // the list settles once the search answers
      await page.locator('dialog[open] [role="option"]').filter({ has: page.getByText("Copy tonight's Jira message", { exact: true }) }).click();  // by name: tickets and search results arrive while typing
      await page.waitForFunction(() => window.__copied.length === 3, null, { polling: 100 });  // timed polling: animation frames can stall while the palette closes
      check((await copied())[2] === want.text, "the palette's Copy tonight's Jira message copies what the Day view shows");
      const pastText = reading(past).text;
      await page.goto(base + '#/worklog?date=' + yday);
      await page.locator('.worklog-ledger').waitFor();
      if (pastText) {
        await page.getByRole('button', { name: /^Copy Jira entries/ }).click();
        await page.waitForFunction(() => window.__copied.length === 4);
        check((await copied())[3] === pastText && pastText !== want.text, 'a past date copies that date\'s worklog, not today\'s');
      } else {
        check(await page.getByRole('button', { name: /^Copy Jira entries/ }).count() === 0, 'a past date without entries offers nothing to copy');
      }

      // capture against Jira: both totals labelled, the difference said, the comparison opened from it and kept on reload
      await page.goto(base + '#/worklog');
      await page.locator('.worklog-ledger').waitFor();
      const ledger = await page.locator('.worklog-ledger').innerText();
      check((await page.locator('.day-total').innerText()).includes('TRACKED TIME') || (await page.locator('.total-label').first().innerText()).toLowerCase() === 'tracked time', 'Tracked time is labelled');
      check(/Draft Jira total|Jira total/.test(ledger), 'the draft Jira total is labelled');
      const totals = { tracked: today.total_minutes, draft: want.entries.reduce((a, e) => a + (e.minutes || 0), 0) };
      if (totals.tracked !== totals.draft) {
        check(/(more|less) in the entries than the tracked time/.test(ledger), 'a difference between tracked time and the entries is stated with its size');
        await page.locator('.wl-explain > summary').click();
        check(await page.locator('.wl-explain p').first().isVisible(), 'reasons are available beside the discrepancy');
        await page.locator('.wl-why').getByRole('button', { name: 'Compare' }).click();
        await page.waitForFunction(() => document.getElementById('wl-compare').open && /compare=1/.test(location.hash));
        check(await page.locator('.dayline-section').isVisible() && await page.locator('#sec-adj').isVisible(), 'Compare activity and entries opens the Day Line and the recorded adjustments');
        await page.reload();
        await page.locator('.worklog-ledger').waitFor();
        check(await page.evaluate(() => document.getElementById('wl-compare').open), 'the opened comparison stays open on reload');
      }

      // the states: stale Jira, failed send, activity gone, an unknown reason, zero entries, a leave day without a target
      let variant;
      await page.route('**/api/today', (r) => r.fulfill({ json: variant }));
      const five = new Date(Date.now() - 5 * 3600 * 1000).toISOString();
      variant = { ...today, jira_on: true, worklog_saved: null, worklog_preview: { ...today.worklog_preview, facts_at: five, facts_as_of: 'Jira data as of then' } };
      await page.goto(base + '#/worklog');
      await page.reload();
      await page.locator('.worklog-ledger').waitFor();
      check((await page.locator('.wl-qual').innerText()).includes('may be out of date'), 'stale Jira data is flagged beside the entries');
      variant = { ...today, jira_on: true, worklog_saved: null, worklog_preview: { ...today.worklog_preview, facts_at: null } };
      await page.reload();
      await page.locator('.worklog-ledger').waitFor();
      check((await page.locator('.wl-qual').innerText()).includes("No Jira data yet"), 'a draft without a Jira read says time in Jira is not subtracted');
      variant = { ...today, worklog_saved: { entries: want.entries.map((e) => ({ ...e, manual: false })), text: want.text, status: 'failed', sent_at: null, last_error: 'channel_not_found', target: null,
        history: [{ v: 1, at: today.day + 'T20:00:00', kind: 'first', why: '', sent: false, error: 'channel_not_found', state: '' }] } };
      await page.reload();
      await page.locator('.worklog-ledger').waitFor();
      const failed = await page.locator('.worklog-ledger').innerText();
      check(failed.includes('Send failed') && failed.includes('Slack answered: channel_not_found') && !failed.includes('sends at'), 'a failed send shows the saved state and Slack\'s answer, not a draft');
      check(failed.includes("The reason for this difference isn't recorded") || totals.tracked === totals.draft, 'an unexplained difference says its reason is not recorded');
      variant = { ...today, lanes: (today.lanes || []).map((l) => ({ ...l, spans: [] })) };
      await page.reload();
      await page.locator('.worklog-ledger').waitFor();
      check((await page.locator('.wl-qual').innerText()).includes('recorded activity is gone'), 'a day whose timeline is gone says the entries cannot be checked against it');
      variant = { ...today, total_minutes: 0, tickets: [], other: [], unassigned_minutes: 0, unassigned: [], lanes: [], worklog_saved: null, day_kind: 'workday', target_minutes: 480, worklog_preview: { kind: 'nudge', entries: [], text: 'Nothing was tracked.' } };
      await page.reload();
      await page.locator('.worklog-ledger').waitFor();
      check(await page.locator('.wl-row').count() === 0 && await page.getByRole('button', { name: /^Copy Jira entries/ }).count() === 0
        && (await page.locator('.worklog-ledger').innerText()).includes('Nothing tracked yet today'), 'a day with zero entries says so and offers nothing to copy');
      await page.locator('#page-title').focus();
      const before = (await copied()).length;
      await page.keyboard.press('c');
      await page.waitForTimeout(200);
      check((await copied()).length === before, 'c copies nothing on a day without entries');
      variant = { ...variant, day_kind: 'leave', target_minutes: null, worklog_preview: { kind: 'none', reason: 'leave', entries: [] } };
      await page.reload();
      await page.locator('.day-total').waitFor();
      check((await page.locator('.day-total').innerText()).includes('On leave. No daily target.') && !(await page.locator('.day-total').innerText()).includes('of 8h'),
        'a leave day has no invented target');
      const note = 'Not in the Jira entries (1h): Needs you: 1h on ABC-1001 from 10:00 (ABC-1001 was To Do: move it to In Development the same day, or commit to it, and this time counts).';
      variant = { ...variant, day_kind: 'workday', total_minutes: 80, target_minutes: 480, jira_on: true, preview_buttons: true,
        unassigned: [{ group: 'shop · main', minutes: 20 }], unassigned_minutes: 20,
        worklog_preview: { kind: 'message', entries: [], unassigned: 20, note, attribution: { on: true, held: [{ state: 'pending', code: 'not_moved', ticket: 'ABC-1001', minutes: 60 }] } } };
      await page.reload();
      await page.getByRole('button', { name: 'Refresh from Jira' }).waitFor();
      check((await page.locator('.worklog-ledger').innerText()).includes(note), 'a day without entries names the ticket to move, also beside unassigned work');
      const wait = 'Waiting for a Jira read after the last one at 10:56.';
      variant = { ...variant, worklog_preview: { kind: 'message', entries: [], note: wait,
        attribution: { on: true, held: [{ state: 'pending', code: 'jira_read', ticket: null, minutes: 80 }] } } };
      await page.reload();
      const refresh = page.getByRole('button', { name: 'Refresh from Jira' });
      await refresh.waitFor();
      check((await page.locator('.worklog-ledger').innerText()).includes(wait), 'a pending Jira read is explained even before a ticket is known');
      variant = { ...variant, worklog_preview: { ...variant.worklog_preview,
        local_worklog: { minutes: 80, turn_minutes: 80, point_minutes: 0, entries: [
          { ticket: 'ABC-1001', minutes: 60, candidates: [], windows: [['10:00', '11:00']], sources: ['branch'],
            attribution_state: 'attributed', sync_state: 'pending', sync_reasons: [wait] },
          { ticket: null, minutes: 20, candidates: ['ABC-1002', 'ABC-1003'], windows: [['11:00', '11:20']],
            sources: [], attribution_state: 'review', sync_state: 'not_linked', sync_reasons: [] }] } } };
      await page.reload();
      const local = page.getByRole('region', { name: 'Local worklog' });
      await local.waitFor();
      await local.getByText('branch', { exact: true }).click();
      const times = await local.innerText();
      check(times.includes('ABC-1001') && times.includes('1h') && times.includes('10:00–11:00') &&
        times.includes(wait) && times.includes('Choose a ticket') && !await local.getByRole('button').count(),
        'local time and conflicting evidence remain visible independently of Jira');
      const warning = 'Jira did not verify the history of ABC-1001';
      await page.route('**/api/actions/worklog-refresh', (r) => r.fulfill({ json: { ok: false, skipped: warning } }));
      await refresh.click();
      const toast = page.locator('.toast').filter({ hasText: warning });
      await toast.waitFor();
      check((await toast.innerText()).trim() === warning + '.', 'a partial refresh tells you which history is missing');
      const other = [{ group: 'shop · main', minutes: 90 }];
      variant = { ...variant, day_kind: 'workday', total_minutes: 90, target_minutes: 480, other,
        unassigned: other, unassigned_minutes: 90, worklog_preview: { kind: 'message', entries: [], unassigned: 90 } };
      await page.reload();
      const inbox = page.getByRole('region', { name: 'Unassigned work inbox' });
      await inbox.waitFor();
      check((await inbox.innerText()).includes('1h 30m') && (await inbox.innerText()).includes('shop · main')
        && !/Nothing (was )?tracked/.test(await page.locator('.worklog-ledger').innerText())
        && !await page.getByRole('button', { name: /^Copy Jira entries/ }).count(), 'ticketless work has a visible inbox and no Jira entries');
      await inbox.locator('summary').click();
      await inbox.getByLabel('Ticket').fill('abc-1001');
      await inbox.getByLabel('Start').fill('10:00');
      await inbox.getByLabel('Minutes').fill('90');
      await inbox.getByLabel('Description').fill('Reviewed the release.');
      await inbox.getByText('/cg:log time: ' + today.day + ' 10:00 90m ABC-1001 Reviewed the release.', { exact: true }).waitFor();
      check((await copied()).length === before, 'preparing the log command is local and does not even copy automatically');
      await inbox.getByRole('button', { name: 'Review activity' }).click();
      await page.locator('.dayline-section').waitFor();
      check((await page.locator('.dayline-section').innerText()).includes('1h 30m'), 'the inbox opens the retained activity totals');
      const entry = { ticket: 'ABC-1001', start: '09:00', minutes: 60, duration: '1h', description: 'Reviewed the release.' };
      const remainder = [{ group: 'shop · main', minutes: 420 }];
      variant = { ...variant, total_minutes: 480, tickets: [{ key: entry.ticket, minutes: 60 }], other: remainder,
        unassigned: remainder, unassigned_minutes: 420,
        worklog_saved: { status: 'sent', estimated: true, entries: [{ ...entry, minutes: 480, duration: '8h' }], text: 'Old estimate' },
        worklog_preview: { kind: 'message', attribution: { mode: 'off' }, entries: [entry], unassigned: 420, text: 'Measured entry' } };
      await page.reload();
      await page.locator('.wl-row').waitFor();
      check((await inbox.innerText()).includes('7h') && (await page.locator('.worklog-ledger').innerText()).includes('Draft Jira total 1h')
        && (await page.locator('.tracked-total').innerText()).includes('8h'), 'a padded message cannot move seven unrelated hours back into a draft');
      await page.locator('.worklog-ledger').getByRole('button', { name: /^Copy Jira entries/ }).click();
      await page.waitForFunction(() => window.__copied.length === 1);
      check((await copied())[0] === 'Measured entry', 'copy uses the recorded hour even with a saved estimate');
      await page.unroute('**/api/today');
      // Leave the scrolled, mocked comparison before measuring navigation on the real days.
      await page.goto(base + '#/today');
      await page.locator('.wl-nav').waitFor({ state: 'detached' });

      // the switcher: the same place in every view and on every date
      const navBox = async () => { await page.locator('.wl-nav').waitFor(); const b = await page.locator('.wl-nav').boundingBox(); return Math.round(b.x) + ',' + Math.round(b.y) + ',' + Math.round(b.width); };
      for (const width of [1440, 390]) {
        await page.setViewportSize({ width, height: 900 });
        const boxes = [];
        for (const h of ['#/worklog', '#/worklog?date=' + yday, '#/worklog?view=week', '#/worklog?view=month']) {
          await page.goto(base + h);
          boxes.push(await navBox());
        }
        check(boxes.every((b) => b === boxes[0]), 'the date switcher stays in one place across views and dates at ' + width + ' px' + (boxes.every((b) => b === boxes[0]) ? '' : ' — ' + boxes.join(' | ')));
      }
      await page.setViewportSize({ width: 1440, height: 900 });

      // Week: totals by ticket and by day, the week's own CSV, a day opens its entries
      await page.goto(base + '#/worklog?view=week');
      await page.locator('.week-day').first().waitFor();
      await page.locator('.week-breakdown > summary').click();
      const csvHref = await page.locator('#sec-wt').locator('xpath=..').getByRole('link', { name: /^Download CSV for/ }).getAttribute('href');
      check(/period=week&key=\d{4}-W\d{2}$/.test(csvHref || ''), 'the week places its own CSV with it');
      const wcsv = await page.request.get(base + csvHref.replace(/^\//, ''));
      check(wcsv.ok() && (await wcsv.text()).replace(/^﻿/, '').startsWith('period,ticket,title,minutes,hours'), 'the week CSV downloads');
      check(await page.locator('.wl-week-tickets tbody tr').count() > 0 && await page.locator('.wl-week-tickets thead th a').count() === 7, 'Where the time went lists tickets against the seven days');
      await page.locator('a.week-day').nth(Math.max(0, (new Date(today.day).getDay() + 6) % 7)).click();
      await page.waitForFunction(() => /^#\/worklog(\?date=\d{4}-\d{2}-\d{2})?$/.test(location.hash));
      await page.locator('.worklog-ledger').waitFor();
      check(true, 'selecting a day in the week opens its entries');
      await page.goto(base + '#/worklog?view=week');
      await page.locator('.week-breakdown > summary').click();
      await page.locator('.wl-week-tickets').waitFor();
      check(await page.locator('a[href^="#/history?date="]').count() === 1, 'the week links to its weekly wins and records on History');

      // Month: review marks in words and symbols, the month's own CSV, a date opens its entries, both measures
      const reads = [];
      page.on('request', (r) => { if (/\/api\/(timesheet\?|tickets$)/.test(r.url())) reads.push(r.url()); });
      await page.goto(base + '#/worklog?view=month');
      await page.locator('.heat a.dcell').first().waitFor();
      await page.waitForTimeout(300);
      check(!reads.length, 'the month reads only its own days until Hours per ticket is opened' + (reads.length ? ' — ' + reads.join(' | ') : ''));
      const ptRead = page.waitForRequest((r) => /\/api\/timesheet\?period=week/.test(r.url()), { timeout: 10000 }).then(() => true, () => false);
      await page.locator('summary', { hasText: 'Hours per ticket' }).click();
      await page.locator('#sec-pt').waitFor();
      check(await ptRead, 'opening Hours per ticket reads the per-ticket table');  // the section can render before its read starts
      const marks = await page.evaluate(() => Array.from(document.querySelectorAll('.heat a.dcell.rv-missing, .heat a.dcell.rv-partial')).map((a) => ({
        cls: a.className, label: a.getAttribute('aria-label'), sym: (a.querySelector('.rv-sym') || {}).textContent })));
      check(marks.every((m) => (/rv-missing/.test(m.cls) ? m.sym === '?' && /Needs review: missing/.test(m.label) : m.sym === '+' && /Needs review: partial/.test(m.label))),
        'missing and partial days carry a symbol and words besides colour (' + marks.length + ' marked)');
      if (marks.length > 3) {
        check(await page.locator('.wl-review li').count() === 3, 'Month previews the three most recent review days');
        await page.locator('.wl-review button').click();
      }
      check(await page.locator('.wl-review li').count() === marks.length, 'Needs review lists every marked day');
      const leaveCells = await page.evaluate(() => Array.from(document.querySelectorAll('.heat a.dcell')).filter((a) => /, (Leave|Holiday|Half day)/.test(a.getAttribute('aria-label'))).map((a) => a.textContent));
      check(leaveCells.every((t) => /Leave|Holiday|Half day/.test(t)), 'days off are named in words in the calendar');
      const mcsv = await page.getByRole('link', { name: /^Download CSV for / }).getAttribute('href');
      check(/period=month&key=\d{4}-\d{2}$/.test(mcsv || ''), 'the month places its own CSV with it');
      await page.locator('.heat a.dcell').first().click();
      await page.waitForFunction(() => /^#\/worklog(\?date=\d{4}-\d{2}-\d{2})?$/.test(location.hash));
      await page.locator('.worklog-ledger').waitFor();
      check(true, 'selecting a date in the month opens its entries');
      await page.goto(base + '#/worklog?view=month');
      await page.getByRole('button', { name: 'Commits and PRs', exact: true }).click();
      await page.locator('.pcal a.dcell').first().waitFor();
      check(/measure=activity/.test(page.url()) && /^#\/worklog/.test(await page.locator('.pcal a.dcell').first().getAttribute('href')), 'the month folds in the activity calendar, whose days open their entries');

      // History: wins and records stay; its day links and its calendar lead to the Worklog
      await page.goto(base + '#/history?month=' + today.day.slice(0, 7));
      check(!await page.locator('#sec-rec').count(), 'History starts with weekly wins only');
      await page.locator('.history-records > summary').click();
      await page.locator('#sec-rec').waitFor();
      await page.locator('.precords').waitFor();
      check(await page.locator('.pcal').count() === 0 && await page.locator('a[href="#/worklog?view=month&month=' + today.day.slice(0, 7) + '&measure=activity"]').count() === 1,
        'History links to its month in the Worklog instead of a second calendar');
      const recLinks = await page.locator('.precords a[href*="date="]').evaluateAll((as) => as.map((a) => a.getAttribute('href')));
      check(recLinks.length > 0 && recLinks.every((h) => h.startsWith('#/worklog?date=')), 'History\'s record days open the Worklog day');

      // widths: no horizontal scroll, Copy Jira entries within reach beside the entries, stacked rows on phones
      for (const width of [320, 390, 768, 1440]) {
        await page.setViewportSize({ width, height: 800 });
        for (const h of ['#/worklog', '#/worklog?view=week', '#/worklog?view=month']) {
          await page.goto(base + h);
          await page.locator('.day-total').waitFor();
          await page.waitForFunction(() => !document.querySelector('.skeleton'));
          check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), h + ' fits ' + width + ' px');
        }
        await page.goto(base + '#/worklog');
        await page.locator('.wl-row').first().scrollIntoViewIfNeeded();
        const copyBox = await page.getByRole('button', { name: /^Copy Jira entries/ }).boundingBox();
        check(!!copyBox && copyBox.y >= 0 && copyBox.y + copyBox.height <= 800 && copyBox.x + copyBox.width <= width, 'Copy Jira entries stays in view beside the entries at ' + width + ' px');
        const stacked = await page.evaluate(() => { const r = document.querySelector('.wl-row'); const s = r.querySelector('.wl-start').getBoundingClientRect(), m = r.querySelector('.wl-main').getBoundingClientRect(), d = r.querySelector('.wl-dur').getBoundingClientRect(); return s.bottom <= m.top + 1 && d.bottom <= m.top + 1; });
        check(width < 640 ? stacked : !stacked, width < 640 ? 'start time and duration stack above the description at ' + width + ' px' : 'start, description and duration share one row at ' + width + ' px');
      }
      check(!errors.length, 'Worklog views raise no errors' + (errors.length ? ' — ' + errors.join(' | ') : ''));
    } finally { await ctx.close(); }
  },
  async dayline(browser, base, check) {
    const ctx = await browser.newContext();
    try {
      const page = await ctx.newPage();
      await page.route('**/api/today', async route => {
        const response = await route.fetch(), day = await response.json();
        day.lanes = [{ ticket: 'ABC-1001', minutes: 60, spans: [['09:00', '10:00']] },
                     { ticket: 'ABC-1002', minutes: 60, spans: [['09:00', '10:00']] }];
        day.worklog_saved = null;
        day.worklog_preview = { ...day.worklog_preview, entries: [{ ticket: 'ABC-1001', start: '', minutes: 60, duration: '1h' }] };
        await route.fulfill({ json: day });
      });
      await page.goto(base + '#/worklog');
      await page.locator('.day-records > summary').click();
      await page.locator('.dayline-span').first().waitFor();
      const boxes = await page.locator('.dayline-span').evaluateAll(elements => elements.map(e => { const r = e.getBoundingClientRect(); return { top: r.top, bottom: r.bottom }; }));
      check(boxes.length === 2 && (boxes[0].bottom <= boxes[1].top || boxes[1].bottom <= boxes[0].top), 'parallel ticket stretches occupy separate Day Line tracks');
      check(await page.locator('.jira-span').count() === 0, 'Jira entries without a start are not placed at an invented time');
      check((await page.locator('.dayline').innerText()).includes('no recorded start'), 'unplaced Jira entries have an explanation');
    } finally { await ctx.close(); }
  },
  async media(browser, base, check) {
    const ctx = await browser.newContext();
    try {
      await ctx.addInitScript(() => {
        Object.defineProperty(MediaQueryList.prototype, 'addEventListener', { value: undefined });
        try { localStorage.setItem('cg-density', 'compact'); localStorage.setItem('cg-motion', 'reduce'); } catch (_) {}
      });
      const page = await ctx.newPage(), errors = [];
      page.on('pageerror', e => errors.push(e.message));
      await page.goto(base + '#/today');
      await page.locator('#page-title').waitFor();
      check(!errors.length, 'legacy media queries do not stop appearance setup');
      check(await page.evaluate(() => document.documentElement.dataset.density === 'compact' && document.documentElement.dataset.motion === 'reduce'), 'legacy media queries preserve density and motion choices');
    } finally { await ctx.close(); }
  },
  async accessibility(browser, base, check) {
    const ctx = await browser.newContext();
    try {
      const page = await ctx.newPage();
      await page.goto(base + '#/tickets/ABC-1001');
      await page.locator('#page-title').waitFor();
      const target = await page.locator('.more-pages').getAttribute('aria-controls');
      check(!target || await page.locator('[id="' + target + '"]').count() === 1, 'closed More menu has no dangling controls target');
      await page.locator('#all-findings > summary').click();
      check(await page.getByRole('complementary', { name: 'Recorded evidence' }).count() === 0, 'finding evidence does not create complementary landmarks');
      await page.keyboard.press('j');
      await page.locator('.ticket-switcher .rlist a:focus').waitFor();
      check(await page.evaluate(() => document.activeElement.matches('.rlist a') && document.activeElement.getClientRects().length > 0), 'j focuses a visible ticket link');
      await page.keyboard.press('k');
      check(await page.evaluate(() => document.activeElement.matches('.rlist a') && document.activeElement.getClientRects().length > 0), 'k keeps focus on visible ticket links');
    } finally { await ctx.close(); }
  },
  async print(browser, base, check) {
    const ctx = await browser.newContext({ colorScheme: 'dark' });
    try {
      const page = await ctx.newPage();
      await page.goto(base + '?theme=dark#/tickets/ABC-1001');
      await page.locator('#page-title').waitFor();
      await page.emulateMedia({ media: 'print' });
      check(await page.evaluate(() => getComputedStyle(document.body).color) === 'rgb(21, 25, 46)', 'dark ticket prints with light-theme ink');
      check(await page.evaluate(() => getComputedStyle(document.documentElement).colorScheme) === 'light', 'printing forces light color scheme');
      await page.evaluate(() => document.documentElement.removeAttribute('data-theme'));
      check(await page.evaluate(() => getComputedStyle(document.body).color) === 'rgb(21, 25, 46)', 'printing without an appearance attribute uses light ink');
      const response = await page.request.get(base + 'api/tickets/ABC-1001/export?mode=full');
      const exported = await response.text();
      await page.goto('about:blank');
      await page.setContent(exported, { waitUntil: 'domcontentloaded' });
      await page.locator('#page-title').waitFor();
      check(await page.evaluate(() => getComputedStyle(document.body).color) === 'rgb(21, 25, 46)', 'standalone export prints dark text');
    } finally { await ctx.close(); }
  },
  async alerts(browser, base, check) {
    const ctx = await browser.newContext();
    try {
      const page = await ctx.newPage();
      await page.route('**/api/tickets/ABC-1001', async route => {
        const response = await route.fetch();
        const ticket = await response.json();
        ticket.git = { ...ticket.git, alerts: [{ kind: 'missing', text: 'Synthetic change has not reached QA.' }] };
        await route.fulfill({ json: ticket });
      });
      await page.goto(base + '#/tickets/ABC-1001');
      await page.locator('#git-alerts').first().waitFor();
      check(await page.locator('#git-alerts').count() === 1, 'delivery alerts render exactly once on Overview');
      check(await page.locator('#git-alerts[role="alert"]').count() === 1, 'one delivery alert region is announced');
    } finally { await ctx.close(); }
  },
  async ownership(browser, base, check) {
    const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
    try {
      const page = await ctx.newPage();
      // The home service omits other assignees' alert text and supplies only their keys.
      await page.route('**/api/home?view=actions', route => route.fulfill({ json: {
        next_actions: { actions: [], day_off: true, more: 0 }, status: { state: 'ok' },
        tickets: [{ key: 'ABC-1001', alerts: [{ text: 'Synthetic change has not reached QA.' }] }], away: ['ABC-1002'],
      } }));
      await page.goto(base + '#/today');
      await page.locator('#quick-actions').click();
      const focus = page.locator('#preview-actions');
      await focus.getByText('Synthetic change has not reached QA.').waitFor();
      const text = await focus.innerText();
      check(!text.includes('Someone else\'s change') && /assigned to someone else in Jira left out \(ABC-1002\)/.test(text),
        'Needs you leaves out an alert of a ticket assigned to someone else, and says so');
      await page.unroute('**/api/home?view=actions');
      // Unlike the Today mock, the real fixture includes ABC-1002 by hand and reassigns ABC-1004.
      const all = (await (await page.request.get(base + 'api/tickets')).json()).tickets;
      const mine = all.filter(t => t.ownership.current).map(t => t.key).sort();
      const filtered = page.waitForResponse(r => r.url().startsWith(base + 'api/tickets?') &&
        new URL(r.url()).searchParams.get('mine') === '1');
      await page.goto(base + '#/tickets?mine=1');
      const data = await (await filtered).json();
      check(all.some(t => t.key === 'ABC-1004' && t.ownership.state === 'reassigned') &&
        mine.includes('ABC-1002') && !mine.includes('ABC-1004') &&
        data.tickets.map(t => t.key).sort().join() === mine.join(), 'Only mine filters reassigned work on the server');
      await page.locator('#page-title').waitFor();
      await page.getByText('Yours: assigned to you in Jira').first().waitFor();
      const keys = await page.locator('.tk-row-t').evaluateAll(rows => rows.map(r => r.dataset.key).sort());
      check(keys.length > 0 && keys.join() === mine.join(), 'Only mine shows assigned and explicitly included work');
    } finally { await ctx.close(); }
  },
  async ticketOrder(browser, base, check) {
    const page = await browser.newPage();
    try {
      const requests = [];
      page.on('request', r => { if (r.url().startsWith(base + 'api/tickets')) requests.push(r.url().slice(base.length)); });
      const all = (await (await page.request.get(base + 'api/tickets')).json()).tickets;
      const expected = all.slice().sort((a, b) => (b.first || '').localeCompare(a.first || '')
        || b.key.localeCompare(a.key, 'en', { numeric: true }));
      await page.goto(base + '#/tickets?page_size=1');
      const rows = page.locator('.tk-row-t');
      const waitForKey = k => page.locator('.tk-row-t[data-key="' + k + '"]').waitFor({ timeout: 4000 });
      await waitForKey(expected[0].key);
      check(await rows.count() === 1 && !requests.includes('api/tickets'), 'newest ticket first, with only one page fetched');
      const pages = page.getByRole('navigation', { name: 'Ticket pages', exact: true });
      await pages.getByText('Next').click();
      await waitForKey(expected[1].key);
      check(page.url().includes('page=2'), 'Next loads another ticket and records the page in the address');
      await rows.first().click();
      await page.locator('.tk-resume').waitFor();
      await page.goBack();
      await waitForKey(expected[1].key);
      await pages.getByText('Previous').click();
      await waitForKey(expected[0].key);
      await pages.getByText('Next').click();
      await waitForKey(expected[1].key);
      const latest = expected.slice().sort((a, b) => b.last.localeCompare(a.last))[0];
      await page.getByLabel('Sort tickets', { exact: true }).selectOption('last:desc');
      await page.waitForURL(/sort=last/);
      await waitForKey(latest.key);
      check(!page.url().includes('page=2'), 'last active sorts across pages and returns to page one');
      const phase = expected.find(t => t.status_stage !== latest.status_stage).status_stage;
      if (phase !== 'done') await page.locator('.stage-filter summary').click();
      await page.locator('.tk-phases [data-phase="' + phase + '"]').click();
      await page.locator('.tk-row-h[data-phase="' + phase + '"]').waitFor();
      check(await rows.count() === 1 && page.url().includes('phase=' + phase), 'status groups filter the entire list');
      await page.locator('.tk-phases [data-phase=""]').click();
      await page.getByLabel('Sort tickets', { exact: true }).selectOption('');
      await waitForKey(expected[0].key);
      check(!page.url().includes('sort=') && !page.url().includes('phase='), 'clearing sort and group restores newest first');
      await page.getByLabel('Filter tickets').fill('ABC-1002');
      await waitForKey('ABC-1002');
      await page.keyboard.press('Control+k');
      await page.locator('.palette input').fill('ABC-1001');
      await page.locator('.palette .pal-opt').getByText('ABC-1001', { exact: true }).first().waitFor();
      check(requests.some(path => path.includes('view=palette&q=ABC-1001')) && !requests.includes('api/tickets'),
        'Quick find searches beyond the table page without fetching the full list');
      await page.keyboard.press('Enter');
      await page.waitForURL(/tickets\/ABC-1001/);
      await page.locator('.tk-activity a[href*="timeline"]').click();
      await page.locator('#f-timeline[open]').waitFor({ timeout: 4000 });
      check(page.url().includes('tab=evidence'), 'Recent work opens the complete timeline');
    } finally { await page.close(); }
  },
  async paletteSequence(browser, base, check) {
    const page = await browser.newPage();
    try {
      // Make A → B → A deterministic. Both lookups for the first A finish last, one with an error.
      await page.addInitScript(() => {
        const original = window.fetch;
        const queue = window.replies = [];
        window.fetch = (url, options) => {
          const u = new URL(url, location.href);
          const search = u.pathname === '/api/search';
          if (u.searchParams.get('q') !== 'zztest' || (!search && u.searchParams.get('view') !== 'palette')) {
            return original(url, options);
          }
          return new Promise((resolve, reject) => queue.push({ search, answer: (title, fail) => {
            if (fail) return reject(new Error('late request failed'));
            const data = search ? { groups: [{ label: 'Queries', results: [{ type: 'query', ref: 'q1', title }] }] }
              : { tickets: [{ key: 'ABC-1001', title }] };
            resolve(new Response(JSON.stringify(data)));
          } }));
        };
      });
      await page.goto(base + '#/today');
      await page.getByRole('button', { name: 'Go to a page, ticket, or command' }).click();
      const input = page.locator('.palette input');
      await input.fill('zztest');
      await page.waitForFunction(() => window.replies.length === 2);
      await input.fill('different term');
      await page.locator('.palette .pal-foot').getByText(/^Search:/).waitFor();
      await input.fill('zztest');
      await page.waitForFunction(() => window.replies.length === 4);
      await page.evaluate(() => window.replies.slice(2).forEach(r => r.answer(r.search ? 'New query' : 'New ticket')));
      await page.getByText('New query', { exact: true }).waitFor();
      await page.getByText('New ticket', { exact: true }).waitFor();
      await page.evaluate(() => window.replies.slice(0, 2).forEach(r => r.answer('Old query', !r.search)));
      await page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done))));
      const text = await page.locator('.pal-list').innerText();
      check(/New ticket/.test(text) && /New query/.test(text) && !/Old query/.test(text),
        'an old success or failure cannot replace either list, even when the text repeats');
    } finally { await page.close(); }
  },
  async quickFind(browser, base, check) {
    const page = await browser.newPage();
    try {
      const recent = (await (await page.request.get(base + 'api/tickets?view=palette&q=')).json()).tickets.map(t => t.key);
      const first = recent[0], wanted = recent[recent.length - 1];
      check(first !== wanted, 'the fixture has two recent tickets to tell apart');
      // Each ticket lookup waits in window.__answers until the page is told to deliver it. The one for the empty box is
      // delivered right after the first key reached the box, before the page has drawn it: the worst moment.
      await page.addInitScript(() => {
        const real = window.fetch;
        const answers = window.__answers = {};
        window.fetch = async (url, options) => {
          const u = new URL(url, location.href);
          if (u.pathname === '/api/search') return new Promise(() => {});  // only ticket lookups matter here
          const r = await real(url, options);
          if (u.searchParams.get('view') !== 'palette') return r;
          const text = await r.text();
          return new Promise(done => {
            answers[u.searchParams.get('q')] = () => done({ ok: r.ok, status: r.status, text: () => Promise.resolve(text) });
          });
        };
        document.addEventListener('input', () => { if (answers['']) answers[''](); });
      });
      // timed polling: animation frames can stall while the palette opens
      const asked = text => page.waitForFunction(q => !!window.__answers[q], text, { polling: 50, timeout: 5000 });
      const open = async (text) => {
        await page.goto(base + '#/today');
        await page.reload();
        await page.getByRole('button', { name: 'Go to a page, ticket, or command' }).click({ timeout: 5000 });  // a key could come before the shortcuts are attached
        await asked('');
        await page.locator('.palette input').fill(text);
        await asked(text);
      };
      const deliver = text => page.evaluate(q => window.__answers[q](), text);
      const shown = () => page.locator('.palette .pal-opt .pt').allInnerTexts();

      await open(wanted);
      check(!(await shown()).includes(first), 'Quick find never shows the answer for the empty box as the result for what you typed');
      await page.keyboard.press('Enter');
      check(await page.locator('.palette').isVisible() && page.url().endsWith('#/today'), 'Enter waits for the ticket lookup');
      await deliver(wanted);
      await page.waitForURL(url => /#\/tickets\//.test(url.hash), { timeout: 5000 }).catch(() => null);
      check(page.url().endsWith('#/tickets/' + wanted), 'an early Enter opens the ticket that was typed');

      await open('no such ticket');
      await page.keyboard.press('Enter');
      await deliver('no such ticket');
      await page.waitForURL(/#\/search/, { timeout: 5000 }).catch(() => null);
      check(/#\/search/.test(page.url()), 'an early Enter without a matching ticket opens Search');

      await open(wanted);
      await page.keyboard.press('Enter');
      await page.locator('.palette input').fill('no such ticket');
      await asked('no such ticket');
      await deliver(wanted);
      await deliver('no such ticket');
      await page.waitForTimeout(300);
      check(await page.locator('.palette').isVisible() && page.url().endsWith('#/today'), 'typing on takes back an early Enter');
    } finally { await page.close(); }
  },
  async workspace(browser, base, check) {
    const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
    try {
      const page = await ctx.newPage(), errors = [], posts = [];
      page.on('pageerror', (e) => errors.push(e.message));
      page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
      page.on('request', (r) => { if (r.method() !== 'GET' && r.method() !== 'HEAD') posts.push(r.url()); });
      await page.goto(base + '#/tickets/ABC-1001');
      await page.locator('#page-title').waitFor();
      const tabs = await page.getByRole('tab').allInnerTexts();
      check(tabs.length === 3 && /^Overview/.test(tabs[0]) && /^Plan & verify/.test(tabs[1]) && /^Evidence/.test(tabs[2]), 'a ticket has three tabs: Overview, Plan & verify, Evidence');
      check(/Jira · /.test(await page.locator('.tk-states').innerText()), 'the header labels the Jira status explicitly');
      const resume = await page.locator('.tk-resume').innerText();
      check(/Goal/.test(resume) && /Checkpoint/.test(resume) && !/No task review recorded/.test(resume) && /Next action/.test(resume), 'Overview opens with goal, checkpoint and next action without an empty review');
      // the labelled Actions menu: title, focus on its first action, Escape closes it and returns focus
      await page.getByRole('button', { name: 'Actions', exact: true }).click();
      await page.locator('#tk-actions-panel:not([hidden])').waitFor();
      check(await page.locator('#tk-actions-title').innerText() === 'Actions for ABC-1001'
        && await page.evaluate(() => !!document.activeElement.closest('#tk-actions-panel')), 'the Actions menu has a title and focuses its first action');
      check(await page.locator('#tk-actions-panel a[href*="/export?mode=full"]').count() === 1 && await page.locator('#tk-actions-panel').getByRole('button', { name: /Share/ }).count() === 1,
        'Export and Share sit in the Actions menu');
      await page.keyboard.press('Escape');
      check(await page.locator('#tk-actions-panel').isHidden() && await page.evaluate(() => document.activeElement.matches('#tk-actions > button')), 'Escape closes the menu and returns focus to its button');
      // earlier tab addresses open their new tab with the exact section, and stay open on reload
      await page.goto(base + '#/tickets/ABC-1001?tab=queries');
      await page.locator('#f-queries[open]').waitFor();
      check(/tab=evidence/.test(page.url()) && /open=queries/.test(page.url())
        && await page.getByRole('tab', { name: 'Evidence', exact: true }).getAttribute('aria-selected') === 'true', 'a ?tab=queries link opens Evidence with Queries unfolded');
      await page.reload();
      await page.locator('#page-title').waitFor();
      check(await page.locator('#f-queries[open]').count() === 1, 'a directly linked section stays open on reload');
      await page.goto(base + '#/tickets/ABC-1001?tab=notes');
      await page.locator('#f-notes[open]').waitFor();
      check(await page.getByRole('tab', { name: /^Overview/ }).getAttribute('aria-selected') === 'true', 'a ?tab=notes link opens Overview with your notes unfolded');
      await page.goto(base + '#/tickets/ABC-1001?tab=evidence');
      await page.getByRole('heading', { name: 'Which requirements hold?', exact: true }).waitFor();
      check(await page.locator('.ev a[href="#/graph?ticket=ABC-1001"]').count() >= 1, 'Evidence offers the evidence graph');
      // an evidence link moves with a history entry; Back returns to the Overview it was followed from
      await page.goto(base + '#/tickets/ABC-1001');
      await page.locator('.ticket-brief > summary').click();
      await page.locator('nav.alld').waitFor();
      await page.locator('nav.alld').getByRole('link', { name: 'Queries', exact: true }).click();
      await page.locator('#f-queries[open]').waitFor();
      await page.goBack();
      await page.waitForFunction(() => !/tab=evidence/.test(location.hash));
      check(await page.getByRole('tab', { name: /^Overview/ }).getAttribute('aria-selected') === 'true', 'Back returns from the evidence to the Overview claim');
      // Plan & verify embeds the task view; opening and polling never act
      await page.goto(base + '#/tickets/ABC-1001?tab=plan');
      await page.locator('.cmp-embed').waitFor();
      await page.locator('.cmp-guide, #cmp-new-h, #cmp-choose-h').first().waitFor({ timeout: 8000 });
      check(posts.length === 0, 'opening Plan & verify submits nothing');
      // the list: an empty filtered result offers Clear filters; search survives opening a ticket and going back
      await page.goto(base + '#/tickets?q=zz-no-such-ticket');
      await page.locator('.tk-none').waitFor();
      await page.locator('.tk-none').getByRole('button', { name: 'Clear filters', exact: true }).click();
      await page.waitForFunction(() => !/q=/.test(location.hash));
      check(true, 'an empty filtered list offers Clear filters');
      await page.goto(base + '#/tickets?q=ABC-100&sort=title:asc');
      await page.locator('a.tk-row-t').first().waitFor();
      const opened = await page.locator('a.tk-row-t').first().getAttribute('data-key');
      await page.locator('a.tk-row-t').first().click();
      await page.locator('#page-title').waitFor();
      await page.goBack();
      await page.locator('a.tk-row-t').first().waitFor();
      await page.waitForTimeout(400);
      check(/q=ABC-100/.test(page.url()) && /sort=title%3Aasc|sort=title:asc/.test(page.url()) && await page.locator('th[aria-sort="ascending"]').innerText() === 'Title',
        'search and sort survive opening a ticket and going back');
      check(await page.evaluate((k) => document.activeElement && document.activeElement.getAttribute('data-key') === k, opened), 'focus returns to the ticket that was opened');
      const list = await (await page.request.get(base + 'api/tickets')).json();
      check(!list.releases || await page.locator('.pagehead a[href="#/releases"]').count() === 1, 'Tickets offers the release overview when release tracking is on');
      check(!errors.length, 'the ticket workspace logs no errors' + (errors.length ? ': ' + errors.slice(0, 3).join(' | ') : ''));
    } finally { await ctx.close(); }
  },
  async todayTask(browser, base, check) {
    const ctx = await browser.newContext();
    const page = await ctx.newPage();
    try {
      const link = '#/tickets/ABC-1001?tab=plan&w=w_0123456789abcdef&view=handoff&section=outcome';
      await page.route('**/api/home', async (route) => {
        // a refetch can still be in flight when the case ends; its route.fetch then fails with the page, harmlessly
        const data = await route.fetch().then((r) => r.json()).catch(() => null);
        if (!data) return route.abort().catch(() => null);
        await route.fulfill({ json: { ...data, title: '', status: { ...data.status, state: 'ok' }, next_actions: { ...data.next_actions, day_off: false, actions: [], more: 0 } } }).catch(() => null);
      });
      await page.route('**/api/tickets', (r) => r.fulfill({ json: { tickets: [] } }));
      await page.route('**/api/companion?operation=attention*', (r) => r.fulfill({ json: { items: [
        { id: 'workflow:w_0123456789ab:execution_status_unknown', kind: 'workflow', ticket: 'ABC-1001', label: 'Record handoff outcome', text: 'Synthetic outcome unknown',
          task: { workflow: 'w_0123456789abcdef', repository: 'shop-api', view: 'handoff', section: 'outcome' }, links: { task: link } },
        { id: 'alert:ABC-1001:missing:shop-api', kind: 'branch', ticket: 'ABC-1001', label: 'Review branch alert', text: 'Synthetic branch alert', links: {} }] } }));
      await page.goto(base + '#/today');
      await page.locator('.cont a.btn.primary').waitFor();
      check(await page.locator('.cont a.btn.primary').getAttribute('href') === link, 'a Companion task item opens its ticket\'s Plan & verify tab at the exact attempt and section');
      check(!(await page.locator('.today-focus').innerText()).includes('Synthetic branch alert'), 'branch and release attention items are left to the delivery rows');
    } finally {
      // unroute first: a handler still waiting on route.fetch must not fail the run once the context closes
      await page.unrouteAll({ behavior: 'ignoreErrors' }).catch(() => null);
      await ctx.close();
    }
  },
  async discovery(browser, base, check) {
    // Stage 4: Search offers browse links before you type, Settings is grouped with repairs beside failing connections,
    // bookmarks and shortcuts still land, layouts hold at 320-1440 px and 200 % zoom, reduced motion is respected and a
    // cold first view asks for each address once.
    const noScroll = (p) => p.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1);
    const ready = async (p) => {
      await p.locator('#page-title').waitFor({ timeout: 15000 });
      await p.waitForFunction(() => !document.querySelector('.skeleton'), null, { timeout: 15000 }).catch(() => null);
    };
    const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const page = await ctx.newPage();
    const errors = [];
    page.on('pageerror', (e) => errors.push(e.message));
    try {
      // Search: browse links on an empty query, with no search request
      const searched = [];
      page.on('request', (r) => { if (r.url().includes('/api/search')) searched.push(r.url()); });
      await page.goto(base + '#/search');
      await ready(page);
      const browse = page.locator('section.browse');
      await browse.waitFor();
      const heads = await browse.locator('h3').allInnerTexts();
      check(['Knowledge', 'Evidence', 'Team notes'].every((h) => heads.some((x) => x.trim() === h)), 'empty Search offers Knowledge, Evidence and Team notes');
      const hrefs = await browse.locator('a').evaluateAll((as) => as.map((a) => a.getAttribute('href')));
      check(['#/knowledge', '#/knowledge?tab=apis', '#/knowledge?tab=db', '#/team'].every((h) => hrefs.includes(h)), 'browse links open the catalog, the investigation workspace and the team notes');
      check(!searched.length, 'an empty Search makes no search request');
      await browse.getByRole('link', { name: 'Database', exact: true }).click();
      await page.waitForFunction(() => location.hash.startsWith('#/knowledge?tab=db'));
      check(true, 'a browse link opens the database investigation workspace');
      await page.goBack();
      await page.waitForFunction(() => location.hash.startsWith('#/search'));
      await page.locator('section.browse').waitFor();
      // a result, then Back: the query and that result come back with focus
      await page.goto(base + '#/search?q=order');
      const first = page.locator('.results a').first();
      await first.waitFor();
      const want = await first.getAttribute('href');
      await first.click();
      await page.waitForFunction((h) => location.hash !== '' && !location.hash.startsWith('#/search'), want);
      await page.goBack();
      await page.waitForFunction((h) => document.activeElement && document.activeElement.getAttribute('href') === h, want, { timeout: 5000 }).catch(() => null);
      check(/q=order/.test(page.url()) && await page.evaluate(() => document.activeElement.getAttribute('href')) === want, 'Back from a result keeps the search and focuses that result');

      // Ctrl+K and Cmd+K open the palette
      for (const combo of ['Control+k', 'Meta+k']) {
        await page.locator('#page-title').focus();
        await page.keyboard.press(combo);
        const opened = await page.getByRole('dialog', { name: 'Go to or run' }).waitFor({ timeout: 5000 }).then(() => true, () => false);
        await page.waitForFunction(() => document.activeElement && document.activeElement.getAttribute('role') === 'combobox', null, { timeout: 5000 }).catch(() => null);
        check(opened && await page.evaluate(() => document.activeElement.getAttribute('role') === 'combobox'), combo.replace('Control', 'Ctrl').replace('Meta', 'Cmd') + ' opens the palette');
        await page.keyboard.press('Escape');
        await page.getByRole('dialog', { name: 'Go to or run' }).waitFor({ state: 'hidden', timeout: 5000 }).catch(() => null);
      }

      // Settings: four sections plus Other settings; the old address opens Identity and scope
      await page.goto(base + '#/settings');
      await ready(page);
      await page.locator('#g-profile').waitFor();
      const rail = (await page.locator('.rail .rlist .k').allInnerTexts()).map((t) => t.trim());
      check(['Identity and scope', 'Connections and capture', 'Worklog delivery', 'Appearance', 'Other settings', 'All settings'].every((t) => rail.includes(t)),
        'Settings groups identity and scope, connections and capture, worklog delivery, appearance and the rest');
      check(await page.locator('#g-appearance').count() === 0 && await page.locator('#g-profile a[href="#/profile"]').count() === 1, 'identity sits apart from appearance and links to the Profile page');
      await page.locator('.rail').getByRole('link', { name: /Worklog delivery/ }).click();
      await page.locator('#g-worklog').waitFor();
      check(/group=delivery/.test(page.url()) && await page.locator('#g-capture').count() === 0, 'a section is kept in the address');
      await page.goto(base + '#/settings?group=appearance');
      await ready(page);
      check(await page.getByRole('radiogroup', { name: 'Theme' }).count() === 1, 'a section bookmark opens Appearance');
      await page.goto(base + '#/settings?group=jira');
      await ready(page);
      await page.locator('#g-jira').waitFor();
      check(await page.locator('#g-connections').count() === 0 && await page.locator('.topic-select select').inputValue() === 'jira' && await page.locator('.rail a[aria-current="true"]', { hasText: 'Connections and capture' }).count() === 1,
        'a group address opens its section');

      // failing connections: the repair sits beside each one, wired to the existing allowlisted actions
      const actions = [];
      await page.route('**/api/status', async (route) => {
        const data = await (await route.fetch()).json();
        const mcp = data.mcp || {};
        await route.fulfill({ json: { ...data, paused: true,
          mcp: { ...mcp, configured: [{ role: 'jira', enabled: true, server: 'jira-test' }], live: { servers: [{ name: 'jira-test', server: 'jira-test', role: 'jira', status: 'unreachable' }], checked_at: new Date().toISOString() } } } });
      });
      await page.route('**/api/actions/**', async (route) => {
        actions.push(new URL(route.request().url()).pathname);
        await route.fulfill({ json: { ok: true, paused: false, seconds: 1, changed: false } });
      });
      await page.goto(base + '#/settings');
      await page.reload();  // a hash change alone keeps the page; the routed status needs a fresh load
      await ready(page);
      const alert = page.locator('.settings-alert');
      await alert.waitFor();
      check((await alert.innerText()).includes('Capture is paused'), 'a problem shows on every Settings section with a link to its repair');
      await alert.getByRole('link', { name: /Repair in Connections and capture/ }).click();
      await page.locator('.conn-list').waitFor();
      const capture = page.locator('.conn-row', { has: page.locator('strong', { hasText: /^Capture$/ }) });
      const jira = page.locator('.conn-row', { has: page.locator('strong', { hasText: /^Jira MCP$/ }) });
      check(await capture.getByRole('button', { name: 'Resume capture' }).count() === 1, 'paused capture has Resume capture beside it');
      check(await jira.getByRole('button', { name: 'Check again' }).count() === 1 && (await jira.innerText()).includes('Needs a look'), 'a failing MCP server has Check again beside it');
      check(await page.locator('.conn-row:not(.failing) .conn-fix').count() === 0, 'healthy and switched-off connections have no repair');
      actions.length = 0;
      await capture.getByRole('button', { name: 'Resume capture' }).click();
      await page.waitForTimeout(300);
      check(actions.includes('/api/actions/capture-resume'), 'Resume capture runs the allowlisted capture-resume action');
      await page.unrouteAll({ behavior: 'ignoreErrors' });
      await page.goto(base + '#/health');
      await ready(page);
      check(await page.locator('.health-problem a[href="#/settings?group=connections"]').count() === await page.locator('.health-problem').count(), 'every Health problem links to its repair in Settings');

      // bookmarks and g shortcuts still land
      const day = await page.evaluate(() => { const d = new Date(); return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0'); });
      for (const [from, to] of [['#/day/' + day, '#/worklog?view=day&date=' + day], ['#/timesheet', '#/worklog?view=month'], ['#/tickets/ABC-1001?tab=branches', '#/tickets/ABC-1001'], ['#/search?q=order', '#/search?q=order']]) {
        await page.goto(base + from);
        await ready(page);
        check(decodeURIComponent(new URL(page.url()).hash).startsWith(to), 'bookmark ' + from + ' lands on ' + to);
      }
      const keys = { t: 'today', k: 'tickets', w: 'worklog', r: 'releases', y: 'history', p: 'progress', n: 'knowledge', b: 'knowledge?tab=db', c: 'companion', v: 'graph', d: 'insights', f: 'search', m: 'team', h: 'health', i: 'profile', u: 'setup', e: 'settings' };
      const missed = [];
      for (const [k, name] of Object.entries(keys)) {
        await page.locator('#page-title').focus().catch(() => null);
        await page.keyboard.press('g');
        await page.keyboard.press(k);
        await page.waitForFunction((n) => location.hash.startsWith('#/' + n), name, { timeout: 5000 }).catch(() => missed.push('g ' + k));
        await ready(page).catch(() => null);
      }
      check(!missed.length, 'every g shortcut opens its page' + (missed.length ? ': missed ' + missed.join(', ') : ''));
      check(!errors.length, 'discovery logs no page errors' + (errors.length ? ': ' + errors.slice(0, 3).join(' | ') : ''));
    } finally { await page.unrouteAll({ behavior: 'ignoreErrors' }).catch(() => null); await ctx.close(); }

    // cold first view: each address once, and no more requests than the page needs
    for (const [hash, most] of [['#/today', 3], ['#/search', 3], ['#/settings', 4]]) {
      const cold = await browser.newContext({ viewport: { width: 1440, height: 900 } });
      const p = await cold.newPage();
      const reqs = [];
      p.on('request', (r) => { const u = new URL(r.url()); if (u.pathname.startsWith('/api/')) reqs.push(u.pathname + u.search); });
      await p.goto(base + hash);
      await ready(p);
      await p.waitForTimeout(1500);
      const twice = reqs.filter((u, i) => reqs.indexOf(u) !== i && u !== '/api/events');
      check(!twice.length && reqs.length <= most, 'cold ' + hash + ': ' + reqs.length + ' requests, each once' + (twice.length ? ' (again: ' + twice.join(', ') + ')' : ''));
      await cold.close();
    }

    // layouts at 320, 390, 768 and 1440 px, and 200 % zoom (a 1280 px window is 640 CSS px at 2x)
    const pages = ['#/today', '#/tickets', '#/tickets/ABC-1001', '#/worklog', '#/worklog?view=month', '#/search', '#/search?q=order', '#/settings', '#/settings?group=connections',
      '#/settings?group=all', '#/health', '#/setup', '#/knowledge', '#/db', '#/team', '#/graph?ticket=ABC-1001'];
    for (const [width, scale] of [[320, 1], [390, 1], [768, 1], [1440, 1], [640, 2]]) {
      const c = await browser.newContext({ viewport: { width, height: 800 }, deviceScaleFactor: scale });
      const p = await c.newPage();
      const wide = [];
      for (const hash of pages) {
        await p.goto(base + hash);
        await ready(p).catch(() => null);
        if (!(await noScroll(p))) wide.push(hash);
      }
      check(!wide.length, (scale === 2 ? '200% zoom' : width + ' px') + ': no horizontal scroll' + (wide.length ? ' on ' + wide.join(', ') : ''));
      await c.close();
    }

    // reduced motion: the system preference and the Settings choice both still transitions and animations
    const rm = await browser.newContext({ reducedMotion: 'reduce' });
    const rp = await rm.newPage();
    await rp.goto(base + '#/settings?group=jira');
    await ready(rp);
    await rp.locator('.switch .knob').first().waitFor();
    check(await rp.locator('.switch .knob').first().evaluate((el) => parseFloat(getComputedStyle(el).transitionDuration) === 0), 'reduced motion: switches do not animate');
    await rm.close();
    const mm = await browser.newContext({ reducedMotion: 'no-preference' });
    await mm.addInitScript(() => { try { localStorage.setItem('cg-motion', 'reduce'); } catch (e) { /* ignore */ } });
    const mp = await mm.newPage();
    await mp.goto(base + '#/settings?group=jira');
    await ready(mp);
    await mp.locator('.switch .knob').first().waitFor();
    check(await mp.locator('.switch .knob').first().evaluate((el) => parseFloat(getComputedStyle(el).transitionDuration) === 0)
      && await mp.evaluate(() => { const s = document.createElement('div'); s.className = 'skeleton'; s.innerHTML = '<span></span>'; document.body.appendChild(s); const d = getComputedStyle(s.firstChild).animationDuration; s.remove(); return parseFloat(d) < 0.001; }),
    'Motion: Reduce in Settings stills transitions and the loading shimmer');
    await mm.close();
  },
  async releases(browser, base, check, shots) {
    const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
    try {
      const page = await ctx.newPage();
      await page.goto(base + '#/releases');
      await page.locator('.rw-item').first().waitFor();
      check(await page.locator('.rw-brief').isVisible(), 'release checks lead the overview');
      await page.getByRole('button', { name: 'Review evidence', exact: true }).click();
      await page.locator('.relrow').first().waitFor();
      const ov = await (await page.request.get(base + 'api/releases')).json();
      const heads = await page.locator('.relgroup h2').allInnerTexts();
      check(heads.includes(ov.groups[0].release) && heads.includes('Overdue') && heads.includes('Release date unresolved'),
        'Releases lists the month\'s release, then Overdue and Release date unresolved');
      const row = page.locator('article.relrow', { has: page.locator('h3 a', { hasText: 'ABC-1001' }) });
      check(await row.locator('.status.ok').count() === 0 && (await row.innerText()).includes('In progress'), 'a ticket that isn\'t ready never shows Ready');
      const personal = ov.personal_sync.checked;
      if (personal) {
        check((await row.innerText()).includes('abc000001'), 'my missing SHA is visible before opening a review');
        check(!(await row.innerText()).includes('aaa000003') && (await page.locator('.rw-counts').innerText()).includes('My commits · 3'),
          'delivered commits still count without appearing in the missing list');
        if (shots) {
          await page.setViewportSize({ width: 1280, height: 1240 });
          await page.screenshot({ path: require('path').join(shots, 'release-gaps.png') });
          await page.setViewportSize({ width: 1280, height: 900 });
        }
        const other = page.locator('article.relrow').filter({ hasText: 'ABC-1006' });
        check((await other.innerText()).includes('def000002') && !(await other.locator('details').count()),
          'personal work assigned elsewhere is visible without editing controls');
        await page.getByLabel('Assigned to me').check();
        check(!(await other.count()), 'assigned filter excludes contributions');
        await page.getByLabel('Assigned to me').uncheck();
      } else check(/Pending: service-ui Release missing/.test(await row.innerText()), 'the compact row names the pending repository and stage');
      const gaps = page.getByRole('button', { name: 'Commit gaps ' + (personal ? 2 : 0) });
      await gaps.click({ timeout: 4000 });
      check((await row.isVisible()) === !!personal && await page.locator('article.relrow').filter({ hasText: 'ABC-1005' }).count() === 0,
        'Commit gaps requires the developer’s own missing changes');
      await gaps.click();
      await row.locator('summary').first().click();
      await row.locator('.relrepo-b').first().waitFor();
      const cells = await row.locator('.relrepo-b').allInnerTexts();
      check(cells.length === 2 && /✓ present/.test(cells[0]) && /✗ missing/.test(cells[1]), 'one finished repo keeps the other repo\'s own state, in symbols and words');
      check(heads[0] === ov.groups[0].release, 'the selected release comes before the historical backlog');
      for (const width of [320, 390, 768, 1440]) {
        await page.setViewportSize({ width, height: 970 });
        check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'Release review fits ' + width);
        if (shots && [390, 1440].includes(width)) await page.screenshot({ path: require('path').join(shots, 'release-board-' + width + '.png'), fullPage: true });
      }
      await row.getByRole('button', { name: 'Add script or task' }).click();
      await row.getByLabel('Script or task name').fill('backfill.sql');
      await row.getByLabel('UAT', { exact: true }).check();
      await row.getByLabel('Production', { exact: true }).check();
      await row.getByRole('button', { name: 'Add to checklist' }).click();
      await row.getByText('backfill.sql', { exact: true }).waitFor();
      await row.getByRole('button', { name: 'Record run' }).first().click();
      await row.getByRole('button', { name: 'Confirm UAT run' }).click();
      await row.getByText('1/2 checks', { exact: true }).waitFor();
      await page.reload();
      await row.locator('summary').first().click();
      await row.locator('.rw-run').first().waitFor();
      check(await row.locator('.rw-run').count() === 2 && /Pending/.test(await row.locator('.rw-run').last().innerText()),
        'saved UAT confirmation leaves production pending after reload');
      await page.locator('.rw-runlist summary').click();
      await page.getByLabel('Filter checklist by environment').selectOption('Production');
      check(await page.locator('.rw-runlist .rw-job').count() === 1 &&
        (await page.locator('.rw-runlist').innerText()).includes('1 of 1 pending'), 'production checklist across visible tickets');
      await row.getByRole('button', { name: 'Undo' }).click();
      await row.getByText('0/2 checks', { exact: true }).waitFor();
      await row.getByRole('button', { name: 'Remove', exact: true }).click();
      await row.getByRole('button', { name: 'Remove from checklist' }).click();
      await row.getByText('0/0 checks', { exact: true }).waitFor();
      await page.goto(base + '?theme=light#/releases?ticket=ABC-1001');
      await row.getByRole('button', { name: 'Add script or task' }).waitFor();
      check(await row.locator('details.rw-detail[open]').count() === 1, 'a reminder link opens the correct review');
      for (const width of [390, 1440]) {
        await page.setViewportSize({ width, height: 970 });
        check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'Light release review fits ' + width);
        if (shots) await page.screenshot({ path: require('path').join(shots, 'release-board-light-' + width + '.png'), fullPage: true });
      }
      await page.getByLabel('Find a release ticket').fill('1005');
      check(await row.count() === 0, 'ticket search narrows the release');
      await page.getByLabel('Find a release ticket').fill('');
      const scopeOnly = page.locator('article.relrow', { has: page.locator('h3', { hasText: 'ABC-1005' }) });
      check((await scopeOnly.innerText()).includes('Not started') && !(await scopeOnly.locator('h3 a').count()),
        'a scope-only ticket offers planning without a link to a nonexistent workspace');
      const month = ov.month;
      await page.getByRole('button', { name: /^Previous month/ }).click();
      await page.waitForFunction((m) => /month=\d{4}-\d{2}/.test(location.hash) && !location.hash.includes(m), month);
      await page.locator('#page-title').waitFor();
      await page.getByRole('button', { name: 'This month', exact: true }).click();
      await page.waitForFunction((m) => location.hash.includes('month=' + m), month);
      check(true, 'previous month and This month move the month in the address');
      await page.goto(base + '#/releases?month=2026-13');
      await page.locator('.rw-brief, .relscope').first().waitFor();
      check(await page.locator('.errorbox').count() === 0, 'a malformed month in the address falls back to the current month');
      await page.goto(base + '#/tickets/ABC-1001');
      await page.locator('.ticket-context > summary').click();
      await page.locator('.relline a').click();
      await page.locator('#release-plan').waitFor();
      check(/open=delivery/.test(page.url()) && !/tab=/.test(page.url()), 'the header\'s release line opens the release plan in Overview\'s delivery details');
      const brief = await page.locator('#release-plan').innerText();
      check(/Development base/.test(brief) && /Development PR target/.test(brief) && /Next step/.test(brief),
        'release plan leads with the base, PR target and next step per repository');
      for (const d of await page.locator('#release-plan details').all()) await d.evaluate((e) => { e.open = true; });
      const plan = await page.locator('#release-plan').innerText();
      check(plan.includes('shared integration PR') && plan.includes('Wrong target') && plan.includes('Moved from'),
        'release plan shows shared integration PRs, wrong targets and the release history');
      check(await page.locator('#release-plan .status.ok', { hasText: /^Ready$/ }).count() === 0, 'release plan never claims Ready for an unready ticket');
      await page.goto(base + '#/tickets/ABC-1003?tab=branches');
      await page.locator('#page-title').waitFor();
      await page.locator('#release-plan').waitFor({ timeout: 5000 }).catch(() => null);
      check(await page.locator('#release-plan').count() === 1, 'every tracked ticket has its plan (the earlier Branches & PRs address)');
      await page.route('**/api/tickets/ABC-1001', async (route) => {
        const ticket = await (await route.fetch()).json();
        await route.fulfill({ json: { ...ticket, release_plan: null, release_brief: [] } });
      });
      await page.goto(base + '#/tickets/ABC-1001?tab=branches');
      await page.locator('#page-title').waitFor();
      check(await page.locator('#release-plan').count() === 0 && await page.locator('.relline').count() === 0, 'no record, no release plan');
      await page.unroute('**/api/tickets/ABC-1001');
      await page.goto(base + '#/today');
      await page.locator('#page-title').waitFor();
      await page.keyboard.press('g');
      await page.keyboard.press('r');
      await page.waitForTimeout(300);
      check(/#\/releases/.test(page.url()), 'g then r opens Releases');
    } finally { await ctx.close(); }
  },
  workInbox: require('./work-inbox.js'),
  profile: require('./profile.js'),
};
exports.run = async (browser, base, check, focus, shots) => {
  for (const [name, run] of Object.entries(cases)) if (!focus || focus === name) await run(browser, base, check, shots);
};
