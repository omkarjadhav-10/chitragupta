// Focused browser regressions; also included in the full browser check.
const cases = {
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
      await page.screenshot({ path: require('path').join(require('os').tmpdir(), 'chitragupta-ledger.png') });
      await page.emulateMedia({ reducedMotion: 'reduce' });
      check(await page.locator('.ledger-turn').evaluate(el => getComputedStyle(el).animationName) === 'none', 'reduced motion uses a still ledger');
      await page.screenshot({ path: require('path').join(require('os').tmpdir(), 'chitragupta-ledger-loading.png') });
      release();
      await page.locator('.today-wl').waitFor();
      check(!loaded.some(url => /pages\/(db|companion|graph)\.js/.test(url)), 'Today skips the three large feature modules');
      await page.goto(base + '#/graph?ticket=ABC-1001');
      await page.locator('.egx-columns .egx-col').first().waitFor();
      check(loaded.some(url => url.endsWith('/pages/graph.js')), 'graph module loads when its route opens');
      await page.goto(base + '#/today');
      await page.locator('.today-wl').waitFor();
      check(await page.locator('.startup-book').count() === 0, 'loading animation clears after navigation');
    } finally { release(); await page.close(); }
  },
  async dashboardFocus(browser, base, check) {
    const page = await browser.newPage();
    try {
      for (const width of [320, 390, 768, 1280, 1440]) {
        await page.setViewportSize({ width, height: 900 });
        await page.goto(base + '#/today');
        await page.locator('.cont, .today-focus .nact').first().waitFor();
        check(await page.locator('.cont .btn.primary').count() <= 1, 'Today offers at most one primary action');
        check(await page.locator('.today-wl a[href="#/worklog"]').isVisible() && await page.locator('.today-browse a[href="#/tickets"]').isVisible(),
          'Today links to the worklog and to Browse tickets at ' + width + ' px');
        check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), 'Today fits viewport at ' + width + ' px');
        await page.goto(base + '#/worklog');
        await page.locator('.day-records').waitFor();
        check(await page.locator('.dayline-section').isHidden(), 'recorded timeline starts collapsed');
        check(await page.locator('.worklog-ledger').isVisible(), 'worklog remains accessible');
        await page.locator('.day-records > summary').click();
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
  async graphVisibility(browser, base, check) {
    const page = await browser.newPage();
    try {
      await page.goto(base + '#/graph?ticket=ABC-1001');
      await page.locator('.egx-columns .egx-col').first().waitFor();
      check(await page.locator('.egx-req[aria-pressed=true]').count() === 1,
        'opening a ticket draws its first requirement trace');
      await page.route('**/api/tickets', route => route.fulfill({ json: { tickets:
        Array.from({ length: 220 }, (_, i) => ({ key: 'ABC-' + (1000 + i) })) } }));
      await page.goto(base + '?picker#/graph');
      await page.locator('.egx-picker option[value="ABC-1219"]').waitFor({ state: 'attached' });
      check(true, 'the picker includes tickets beyond the first 200');
      const table = name => ({ name, db: 'shop', columns: [], tickets: [] });
      const rel = (from, to) => ({ from, to, kind: 'join', tickets: ['ABC-1002'] });
      const catalog = { tables: ['shop.orders', 'archive.orders', 'shop.items'].map(table), apis: [], writers: [],
        integrations: [], relations: [rel('shop.orders.id', 'items.order_id'), rel('archive.orders.id', 'orders.id')] };
      await page.route('**/api/knowledge', route => route.fulfill({ json: catalog }));
      await page.goto(base + '#/graph?ticket=ABC-1002');
      await page.locator('.kn-map').waitFor();
      check(await page.locator('.kn-origin h3').innerText() === 'ABC-1002', 'a ticket without criteria shows its recorded connections');
      await page.goto(base + '#/knowledge?tab=db&table=shop.orders');
      await page.locator('.diagram-view svg').waitFor();
      const diagram = await page.locator('.diagram-view svg').textContent();
      check(diagram.includes('shop.orders') && diagram.includes('shop.items') && !diagram.includes('archive.orders'),
        'column-qualified relations render the owning tables without joining an ambiguous short name');
      await page.route('**/api/graph?view=summary*', route => route.fulfill({ json: { graph: { state: 'not_built' } } }));
      await page.goto(base + '#/graph?ticket=ABC-1002');
      await page.locator('.egx-not_built .kn-map').waitFor();
      check(true, 'a visible ticket can show its catalog map before indexing');
      await page.unroute('**/api/knowledge');
      await page.route('**/api/knowledge', route => route.fulfill({ json: { ...catalog, tables: [], relations: [],
        apis: [{ method: 'GET', host: 'shop.acme.test', path: '/orders', tickets: ['ABC-1002'] }] } }));
      await page.goto(base + '#/knowledge');
      await page.locator('.kn-map').waitFor();
      check(await page.locator('.kn-map').getByText('GET /orders', { exact: true }).isVisible(),
        'Knowledge opens an available graph when its table catalog is empty');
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
      check(await map.getByText('Written by', { exact: true }).waitFor({ timeout: 5000 }).then(() => true, () => false), 'table shows the reverse write relationship');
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
      check(await map.getByText('No connections recorded for this item.').waitFor({ timeout: 5000 }).then(() => true, () => false), 'isolated integration stays discoverable');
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
      // ABC-1001 is yours with an alert; ABC-1002 carries an alert but Jira assigns it to someone else
      await page.route('**/api/tickets', async route => {
        const response = await route.fetch();
        const data = await response.json();
        data.tickets = data.tickets.map((t) => t.key === 'ABC-1001'
          ? { ...t, alerts: [{ kind: 'missing', text: 'Synthetic change has not reached QA.' }], ownership: { state: 'assigned', current: true, reason: 'assigned to you in Jira' } }
          : t.key === 'ABC-1002'
            ? { ...t, alerts: [{ kind: 'missing', text: 'Someone else\'s change has not reached QA.' }], ownership: { state: 'other', current: false, reason: 'assigned to someone else in Jira' } }
            : t);
        await route.fulfill({ json: data });
      });
      // no ranked next actions, so the delivery alerts are what Today shows
      await page.route('**/api/progress', async route => {
        const data = await (await route.fetch()).json();
        await route.fulfill({ json: { ...data, next_actions: { ...data.next_actions, actions: [], more: 0 } } });
      });
      await page.goto(base + '#/today');
      const focus = page.locator('.today-focus');
      await focus.getByText('Synthetic change has not reached QA.').waitFor();
      const text = await focus.innerText();
      check(!text.includes('Someone else\'s change') && /assigned to someone else in Jira left out \(ABC-1002\)/.test(text),
        'Needs you leaves out an alert of a ticket assigned to someone else, and says so');
      await page.unroute('**/api/progress');
      await page.goto(base + '#/tickets?mine=1');
      await page.locator('#page-title').waitFor();
      await page.getByText('Yours: assigned to you in Jira').first().waitFor();
      const rows = await page.locator('table tbody tr').allInnerTexts();
      check(rows.length > 0 && rows.every((r) => !r.includes('ABC-1002')), 'Only mine now hides a ticket assigned to someone else');
    } finally { await ctx.close(); }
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
      check(/Goal/.test(resume) && /Checkpoint/.test(resume) && /Changes since review/.test(resume) && /Next action/.test(resume), 'Overview opens with goal, checkpoint, changes since review and next action');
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
    try {
      const page = await ctx.newPage();
      const link = '#/tickets/ABC-1001?tab=plan&w=w_0123456789abcdef&view=handoff&section=outcome';
      await page.route('**/api/progress', async (route) => {
        const data = await (await route.fetch()).json();
        await route.fulfill({ json: { ...data, status: { ...data.status, state: 'ok' }, next_actions: { ...data.next_actions, day_off: false, actions: [], more: 0 } } });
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
    } finally { await ctx.close(); }
  },
  async releases(browser, base, check) {
    const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
    try {
      const page = await ctx.newPage();
      await page.goto(base + '#/releases');
      await page.locator('.relrow').first().waitFor();
      const ov = await (await page.request.get(base + 'api/releases')).json();
      const heads = await page.locator('.relgroup h2').allInnerTexts();
      check(heads.includes(ov.groups[0].release) && heads.includes('Overdue') && heads.includes('Release date unresolved'),
        'Releases lists the month\'s release, then Overdue and Release date unresolved');
      const row = page.locator('article.relrow', { has: page.locator('h3 a', { hasText: 'ABC-1001' }) });
      check(await row.locator('.status.ok').count() === 0 && (await row.innerText()).includes('In progress'), 'a ticket that isn\'t ready never shows Ready');
      check(/Pending: service-ui Release missing/.test(await row.innerText()), 'the compact row names the pending repository and stage');
      await row.locator('summary').first().click();
      const cells = await row.locator('.relrepo-b').allInnerTexts();
      check(cells.length === 2 && /✓ present/.test(cells[0]) && /✗ missing/.test(cells[1]), 'one finished repo keeps the other repo\'s own state, in symbols and words');
      check(heads[0] === 'Overdue', 'what needs attention (overdue) comes before the month\'s releases');
      check((await page.locator('article.relrow', { has: page.locator('h3 a', { hasText: 'ABC-1005' }) }).innerText()).includes('Not started'), 'a scope-only ticket shows as not started');
      const month = ov.month;
      await page.getByRole('button', { name: /^Previous month/ }).click();
      await page.waitForFunction((m) => /month=\d{4}-\d{2}/.test(location.hash) && !location.hash.includes(m), month);
      await page.locator('#page-title').waitFor();
      await page.getByRole('button', { name: 'This month', exact: true }).click();
      await page.waitForFunction((m) => location.hash.includes('month=' + m), month);
      check(true, 'previous month and This month move the month in the address');
      await page.goto(base + '#/releases?month=2026-13');
      await page.locator('.relscope').waitFor();
      check(await page.locator('.errorbox').count() === 0, 'a malformed month in the address falls back to the current month');
      await page.goto(base + '#/tickets/ABC-1001');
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
  }
};
exports.run = async (browser, base, check, focus) => {
  for (const [name, run] of Object.entries(cases)) if (!focus || focus === name) await run(browser, base, check);
};
