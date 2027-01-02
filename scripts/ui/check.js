// Browser checks for the dashboard (run through scripts/ui/run.py, which serves a synthetic home).
// node check.js <base url> <today YYYY-MM-DD> [screenshot dir]
// Fails (exit 1) on: a serious or critical axe violation, a console or page error, any request that leaves
// 127.0.0.1, a first view slower than 1 s, horizontal scrolling at every tested width, or a keyboard check that doesn't hold.
// With CG_UI_DB (set by run.py) dbcheck.js first runs the database walkthroughs; CG_UI_DB_ONLY stops after them.
// With CG_UI_GRAPH (set by run.py after scripts/ui/graphhome.py built the graph) the Evidence graph page is checked too.
const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright-core');

const AXE = fs.readFileSync(path.join(__dirname, 'vendor', 'axe.min.js'), 'utf8');
const [base, today, shots] = process.argv.slice(2);
const lastMonth = (() => { const d = new Date(+today.slice(0, 4), +today.slice(5, 7) - 2, 1); return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0'); })();
const yesterday = (() => { const d = new Date(+today.slice(0, 4), +today.slice(5, 7) - 1, +today.slice(8, 10) - 1); return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0'); })();
const PAGES = [['today', '#/today'], ['inbox', '#/inbox'], ['worklog', '#/worklog'], ['worklog-day', '#/worklog?date=' + today], ['worklog-week', '#/worklog?view=week&date=' + today],
  ['worklog-month', '#/worklog?view=month&day=' + today], ['worklog-month-activity', '#/worklog?view=month&measure=activity'],
  ['worklog-compare', '#/worklog?date=' + yesterday + '&compare=1'], ['day', '#/day/' + today], ['tickets', '#/tickets'], ['ticket', '#/tickets/ABC-1001'],
  ['releases', '#/releases'], ['releases-month', '#/releases?month=' + lastMonth],
  ['ticket-branches', '#/tickets/ABC-1001?tab=branches'], ['ticket-dbflow', '#/tickets/ABC-1001?tab=dbflow'],
  ['ticket-requests', '#/tickets/ABC-1001?tab=requests'], ['ticket-plan', '#/tickets/ABC-1001?tab=plan'], ['ticket-evidence', '#/tickets/ABC-1001?tab=evidence'], ['timesheet', '#/timesheet?day=' + today], ['knowledge', '#/knowledge'],
  ['knowledge-answer', '#/knowledge?q=order'], ['knowledge-map', '#/knowledge?tab=db'],
  ['ticket-map', '#/ticket-map'], ['connections', '#/knowledge?tab=connections'], ['knowledge-apis', '#/knowledge?tab=apis'], ['search', '#/search?q=order'], ['health', '#/health'], ['setup', '#/setup'],
  ['settings', '#/settings'], ['context-budget', '#/context-budget'], ['insights', '#/insights'], ['db', '#/db'], ['db-table', '#/db/shop.orders'], ['team', '#/team'],
  ['progress', '#/progress'], ['progress-day', '#/progress?date=' + today], ['pbc', '#/progress?view=pbc'],
  ['profile', '#/profile'], ['history', '#/history']]
  .concat(process.env.CG_UI_GRAPH ? [['graph-home', '#/graph'], ['graph', '#/graph?ticket=ABC-1001'], ['graph-empty', '#/graph?ticket=ABC-1002']] : []);
let failed = 0;
function check(cond, msg) { console.log((cond ? '  ok   ' : '  FAIL ') + msg); if (!cond) failed++; }

async function launch() {
  if (process.env.CG_UI_BROWSER) return chromium.launch({ executablePath: process.env.CG_UI_BROWSER });
  for (const channel of ['chrome', 'msedge']) {
    try { return await chromium.launch({ channel }); } catch (e) { /* try the next browser */ }
  }
  throw new Error('No Chrome or Edge found for playwright-core');
}

(async () => {
  const browser = await launch();
  // the database workspace walkthroughs (dbcheck.js) when run.py merged the database scenario into the home
  if (process.env.CG_UI_DB && !process.env.CG_UI_FOCUS) {
    await require('./dbcheck.js').run(browser, base, check, shots, process.env.CG_UI_DB);
    if (process.env.CG_UI_DB_ONLY) { await browser.close(); console.log(failed ? failed + ' check(s) failed' : 'all checks passed'); process.exit(failed ? 1 : 0); }
  }
  // first use and repair, each state on its own home and server (first-use.js); CG_UI_FOCUS=firstUse runs only these
  if (!process.env.CG_UI_FOCUS || process.env.CG_UI_FOCUS === 'firstUse') await require('./first-use.js').run(browser, check, AXE, shots);
  if (process.env.CG_UI_FOCUS === 'firstUse') { await browser.close(); console.log(failed ? failed + ' check(s) failed' : 'all checks passed'); process.exit(failed ? 1 : 0); }
  await require('./regressions.js').run(browser, base, check, process.env.CG_UI_FOCUS, shots);
  if (process.env.CG_UI_FOCUS) { await browser.close(); process.exit(failed ? 1 : 0); }
  for (const theme of ['light', 'dark']) {
    for (const width of [1440, 1280, 900]) {
      console.log(theme + ' · ' + width + ' px');
      // bypassCSP only so the test can inject axe; the page itself runs under the real CSP in every other check
      const ctx = await browser.newContext({ viewport: { width, height: 900 }, colorScheme: theme, bypassCSP: true });
      const page = await ctx.newPage();
      const errors = [];
      page.on('pageerror', (e) => errors.push(e.message));
      page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
      page.on('request', (r) => { if (!r.url().startsWith(base) && !/^(data|blob):/.test(r.url())) errors.push('request left the machine: ' + r.url()); });
      for (const [name, hash] of PAGES) {
        errors.length = 0;
        const t0 = Date.now();
        await page.goto(base + '?theme=' + theme + hash, { waitUntil: 'domcontentloaded' });
        await page.waitForSelector('#page-title', { timeout: 10000 }).catch(() => errors.push('no page heading'));
        await page.waitForFunction(() => !document.querySelector('.skeleton'), null, { timeout: 10000 }).catch(() => errors.push('still loading after 10 s'));
        const ms = Date.now() - t0;
        if (/dbflow|branches|knowledge$/.test(name)) await page.waitForTimeout(1500);
        if (shots) await page.screenshot({ path: path.join(shots, name + '-' + width + '-' + theme + '.png') });
        let msg = name;
        if (width === 1440) {
          await page.addScriptTag({ content: AXE });
          const v = await page.evaluate(async () => (await window.axe.run(document, { runOnly: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'] }))
            .violations.filter((x) => x.impact === 'serious' || x.impact === 'critical').map((x) => x.id + ' ×' + x.nodes.length + ' (' + x.nodes[0].target.join(' ') + ')'));
          check(!v.length, msg + ': axe serious/critical ' + (v.join(', ') || 'none'));
          check(ms < 1000, msg + ': first view ' + ms + ' ms');
        }
        check(!(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1)), msg + ': no horizontal scroll');
        check(!errors.length, msg + ': no errors' + (errors.length ? ' — ' + errors.join(' | ') : ''));
      }
      await ctx.close();
    }
  }

  console.log('appearance');
  const appearance = await browser.newContext({ colorScheme: 'light' });
  const ap = await appearance.newPage();
  await ap.goto(base);
  const mode = () => ap.evaluate(() => document.documentElement.getAttribute('data-theme'));
  const canvas = () => ap.evaluate(() => getComputedStyle(document.body).backgroundColor);
  check(await mode() === 'dark' && await canvas() === 'rgb(23, 22, 27)', 'fresh browser defaults to Dusk on a light system');
  await ap.evaluate(() => localStorage.setItem('cg-theme', 'light'));
  await ap.reload();
  check(await mode() === 'light' && await canvas() === 'rgb(248, 246, 242)', 'saved Light is preserved');
  await ap.goto(base + '?theme=dark#/today');
  check(await mode() === 'dark' && await ap.evaluate(() => localStorage.getItem('cg-theme')) === 'light', 'URL override is temporary');
  await ap.evaluate(() => localStorage.setItem('cg-theme', 'system'));
  await ap.goto(base);
  check(await mode() === 'system' && await canvas() === 'rgb(248, 246, 242)', 'saved System follows a light system');
  await ap.emulateMedia({ colorScheme: 'dark' });
  check(await canvas() === 'rgb(23, 22, 27)', 'System follows a live system theme change');
  await ap.waitForSelector('#page-title');
  await ap.getByRole('button', { name: 'Theme: system. Switch to light', exact: true }).click();
  await ap.reload();
  check(await mode() === 'light', 'theme switch persists across reloads');
  await appearance.close();
  const noStorage = await browser.newContext({ colorScheme: 'light' });
  await noStorage.addInitScript(() => Object.defineProperty(window, 'localStorage', { get() { throw new Error('Storage unavailable'); } }));
  const ns = await noStorage.newPage();
  await ns.goto(base);
  check(await ns.evaluate(() => document.documentElement.getAttribute('data-theme')) === 'dark', 'unavailable local storage still defaults to dark');
  await noStorage.close();

  console.log('keyboard');
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await ctx.newPage();
  await page.goto(base + '#/today');
  await page.waitForSelector('#page-title');
  await page.waitForTimeout(300);
  const stops = [];
  for (let i = 0; i < 30; i++) {
    await page.keyboard.press('Tab');
    stops.push(await page.evaluate(() => {
      const e = document.activeElement;
      if (!e || e === document.body) return null;
      const cs = getComputedStyle(e), r = e.getBoundingClientRect();
      return { label: (e.getAttribute('aria-label') || e.textContent || '').trim().slice(0, 30) || '<' + e.tagName.toLowerCase() + (e.type ? ' ' + e.type : '') + (e.id ? '#' + e.id : '') + '>', ring: cs.outlineStyle !== 'none' || (/^(date|month)$/.test(e.type) && !e.matches(':focus')),  // the browser's own picker button inside the input has focus (styled in app.css)
        w: r.width, h: r.height };
    }));
  }
  const real = stops.filter(Boolean);
  check(real.length && /Skip to content/.test(real[0].label), 'first Tab stop is the skip link');
  const noRing = real.filter((s) => !s.ring);
  check(!noRing.length, 'focus is visible on every stop' + (noRing.length ? ' — not on: ' + noRing.map((s) => s.label).join(', ') : ''));
  const small = real.filter((s) => s.w < 24 || s.h < 24);
  check(!small.length, 'every stop is at least 24 × 24 px' + (small.length ? ' — ' + small.map((s) => s.label + ' ' + Math.round(s.w) + '×' + Math.round(s.h)).join(', ') : ''));
  await page.keyboard.press('Control+k');
  await page.waitForSelector('dialog[open] input[role="combobox"]');
  await page.waitForTimeout(150);
  check(await page.evaluate(() => document.activeElement.getAttribute('role') === 'combobox'), 'Ctrl+K puts focus in the palette');
  await page.keyboard.type('ABC-1003');
  await page.waitForTimeout(400);
  await page.keyboard.press('Enter');
  await page.waitForTimeout(400);
  check(/#\/tickets\/ABC-1003/.test(page.url()), 'Enter in the palette opens the ticket');
  await page.focus('[role="tab"][aria-selected="true"]');
  await page.keyboard.press('ArrowRight');
  await page.waitForTimeout(200);
  check(/tab=plan/.test(page.url()), 'arrow keys move between ticket tabs');
  await page.keyboard.press('Shift+Slash');
  await page.waitForTimeout(200);
  check(await page.locator('dialog[open] h2:has-text("Keyboard shortcuts")').count() === 1, '? lists the shortcuts');
  await page.keyboard.press('Escape');
  await page.keyboard.press('g');
  await page.keyboard.press('h');
  await page.waitForTimeout(300);
  check(/#\/health/.test(page.url()), 'g then h opens Health');
  await page.keyboard.press('g');
  await page.keyboard.press('w');
  await page.waitForTimeout(300);
  check(/#\/worklog/.test(page.url()), 'g then w opens Worklog');
  await page.keyboard.press('g');
  await page.keyboard.press('s');
  await page.waitForTimeout(300);
  check(/#\/worklog\?view=month/.test(page.url()), 'g then s (Timesheet) opens the Worklog month');
  const sse = await page.evaluate(() => new Promise((res) => {
    const es = new EventSource('/api/events');
    const t = setTimeout(() => { es.close(); res(false); }, 4000);
    es.addEventListener('cursor', () => { clearTimeout(t); es.close(); res(true); });
  }));
  check(sse, 'live updates: /api/events sends a cursor');

  // Before the checks below that save Settings: a settings write changes the profile signature, after which the
  // graph correctly answers "rebuilding" until the next background run.
  // ------------------------------------------------------------------ evidence graph (scripts/ui/graphhome.py)
  if (process.env.CG_UI_GRAPH) {
    console.log('evidence graph');
    const noScroll = (p) => p.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1);
    for (const theme of ['light', 'dark']) {
      for (const width of [390, 768, 900, 1280, 1440]) {
        const gx = await browser.newContext({ viewport: { width, height: 900 }, colorScheme: theme });
        const gp = await gx.newPage();
        const errs = [];
        gp.on('pageerror', (e) => errs.push(e.message));
        gp.on('console', (m) => { if (m.type() === 'error') errs.push(m.text()); });
        gp.on('request', (r) => { if (!r.url().startsWith(base) && !/^(data|blob):/.test(r.url())) errs.push('request left the machine: ' + r.url()); });
        const tag = 'graph ' + theme + ' · ' + width + ' px';
        await gp.goto(base + '?theme=' + theme + '#/graph?ticket=ABC-1001');
        await gp.locator('.egx-req').first().waitFor();
        check(await gp.locator('.egx-req').count() === 3, tag + ': the three requirements are listed');
        await gp.locator('.egx-req').first().focus();
        await gp.keyboard.press('ArrowDown');
        check(await gp.evaluate(() => document.activeElement === document.querySelectorAll('.egx-list .egx-req')[1]), tag + ': ArrowDown moves to the next requirement');
        await gp.keyboard.press('Enter');
        await gp.locator('.egx-columns').waitFor();
        check(/req=gr_/.test(gp.url()), tag + ': Enter selects it and opens its trace');
        check(await gp.locator('.egx-columns .egx-col').count() === 7, tag + ': the requirement and one column per layer');
        await gp.evaluate(() => { window.egxStay = 1; });
        await gp.getByRole('button', { name: 'Observed', exact: true }).click();
        await gp.waitForFunction(() => /basis=observed/.test(location.hash));
        await gp.locator('.egx-columns').waitFor();
        check(/req=gr_/.test(gp.url()) && await gp.evaluate(() => window.egxStay === 1), tag + ': a filter keeps the selection without a page load');
        await gp.getByRole('button', { name: 'Show as text', exact: true }).click();
        check(await gp.locator('#egx-text-trace .egx-textlist').isVisible(), tag + ': the trace reads as a nested list');
        await gp.locator('.egx-other > summary').click();
        check(await gp.locator('.egx-other .egx-card').count() >= 2, tag + ': the ticket\'s other evidence is listed');
        check(await noScroll(gp), tag + ': no horizontal scroll with the trace open');
        await gp.goto(base + '?theme=' + theme + '#/graph?ticket=ABC-1003');
        const more = gp.getByRole('button', { name: 'Load more', exact: true });
        await more.waitFor();
        await more.click();
        const all60 = await gp.waitForFunction(() => document.querySelectorAll('.egx-list .egx-req').length === 60, null, { timeout: 10000 }).then(() => true, () => false);
        check(all60, tag + ': more than 50 requirements: Load more reaches all 60');
        check(await noScroll(gp), tag + ': no horizontal scroll with 60 requirements');
        await gp.goto(base + '?theme=' + theme + '#/graph?ticket=ABC-1002');
        const empty = await gp.getByText('No requirements yet', { exact: true }).waitFor({ timeout: 10000 }).then(() => true, () => false);
        check(empty, tag + ': a ticket without requirements says so');
        check(!errs.length, tag + ': no errors' + (errs.length ? ' — ' + errs.join(' | ') : ''));
        await gx.close();
      }
    }
    // states this home has no data for, served as envelopes of the real shape: every link basis, all verified, revoked
    const sx = await browser.newContext({ viewport: { width: 1280, height: 900 }, bypassCSP: true });
    const sp = await sx.newPage();
    const real = await (await sp.request.get(base + 'api/graph?view=summary&ticket=ABC-1001')).json();
    const rid = real.rows[0].id;
    const traceReal = await (await sp.request.get(base + 'api/graph?view=trace&ticket=ABC-1001&requirement=' + rid)).json();
    const ok = { state: 'Verified within recorded scope', basis: 'observed', reason: 'applicable passing evidence with complete coverage' };
    const allVerified = { ...real, requirements: { ...real.requirements, current: real.rows.length, unconfirmed: 0 },
      counts: { ...real.counts, verification: { 'Verified within recorded scope': real.rows.length } },
      rows: real.rows.map((r) => ({ ...r, status: 'current', statuses: { ...r.statuses, combined: { ...r.statuses.combined, verification: ok } } })) };
    const item = (layer, type, label, basis, confidence) => ({ layer, node: { id: 'g_' + type + '_' + basis, type, label, lifecycle: 'current', attrs: {}, source_ref: 'synthetic' },
      edge: { id: 'ge_' + basis, type: 'IMPLEMENTED_BY', basis, confidence, scope: '', lifecycle: 'current', evidence_ref: 'synthetic',
        declarations: basis === 'declared' ? [{ by: 'developer', at: '2026-01-05T10:00:00Z', ref: 'synthetic' }] : [] } });
    const linked = [item('code changes', 'code_change', 'src/OrderService.java', 'inferred', 0.5), item('commits', 'commit', 'Fix order total', 'declared', null),
      item('tests and runs', 'test_run', 'passed: unit tests', 'observed', null)];
    const traceServed = { ...traceReal, items: linked.concat(traceReal.items), total: traceReal.total + linked.length,
      totals: { ...traceReal.totals, 'code changes': 1, commits: 1, 'tests and runs': 1 } };
    const view = (name) => (u) => u.pathname === '/api/graph' && u.searchParams.get('view') === name;
    await sp.route(view('summary'), (r) => r.fulfill({ json: allVerified }));
    await sp.route(view('trace'), (r) => r.fulfill({ json: traceServed }));
    // Activate as soon as the card mounts, before a delayed trace reset could close it.
    await sp.addInitScript(() => {
      if (!location.hash.startsWith('#/graph?ticket=ABC-1001&req=')) return;
      const observer = new MutationObserver(() => {
        const button = document.querySelector('.egx-col .egx-card-btn');
        if (!button) return;
        observer.disconnect();
        button.click();
      });
      observer.observe(document, { childList: true, subtree: true });
    });
    await sp.goto(base + '#/graph?ticket=ABC-1001&req=' + rid);
    const verifiedText = await sp.getByText('Every requirement is verified within its recorded scope').waitFor({ timeout: 10000 }).then(() => true, () => false);
    check(verifiedText, 'graph: the all-verified state has its own text');
    await sp.locator('.egx-col .egx-card-btn').first().waitFor();
    const cols = await sp.locator('.egx-columns').innerText();
    check(/inferred · 0\.5/.test(cols) && /declared · implements it/.test(cols) && /observed · implements it/.test(cols), 'graph: every link shows its basis');
    check(await sp.getByText('Inferred: a suggestion, not counted').count() >= 1, 'graph: inferred links are visibly labelled');
    const cardBtn = sp.locator('.egx-col .egx-card-btn').first();
    await sp.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
    check(await cardBtn.getAttribute('aria-expanded') === 'true', 'graph: an immediate activation stays open after the trace renders');
    await cardBtn.focus();
    await sp.keyboard.press('Escape');
    await sp.keyboard.press('Enter');
    check(await cardBtn.getAttribute('aria-expanded') === 'true' && await sp.locator('.egx-col .egx-detail:not([hidden])').count() === 1, 'graph: Enter opens a card\'s details in place');
    await sp.keyboard.press('Escape');
    check(await cardBtn.getAttribute('aria-expanded') === 'false' && await sp.evaluate(() => document.activeElement && document.activeElement.classList.contains('egx-card-btn')),
      'graph: Escape closes the details and keeps focus on the card');
    await sp.addScriptTag({ content: AXE });
    const v = await sp.evaluate(async () => (await window.axe.run(document, { runOnly: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'] }))
      .violations.filter((x) => x.impact === 'serious' || x.impact === 'critical').map((x) => x.id + ' ×' + x.nodes.length + ' (' + x.nodes[0].target.join(' ') + ')'));
    check(!v.length, 'graph trace: axe serious/critical ' + (v.join(', ') || 'none'));
    // no requirements, card read without criteria, index behind, ticket-level evidence recorded
    const noReq = await (await sp.request.get(base + 'api/graph?view=summary&ticket=ABC-1002')).json();
    const evItem = (id, type, label, attrs, extra) => ({ id, type, label, lifecycle: 'current', attrs, source_ref: '', ...extra });
    const emptyEnv = { ...noReq, graph: { ...noReq.graph, state: 'behind', stale: true },
      snapshot: { ...noReq.snapshot, state: 'current', reason: 'empty', completeness: 'unavailable', gaps: [] },
      source_diagnostic: { ...(noReq.source_diagnostic || {}), state: 'current', reason: 'empty', as_of_build: false,
        reason_text: 'Jira card read; it has no recognizable acceptance criteria', gaps: [] },
      next_action: 'the Jira card (read 2026-01-05T16:03:53+05:30) has no recognizable acceptance criteria: then refresh the card: `run.py agent jira-card ABC-1002`' };
    const evReal = await (await sp.request.get(base + 'api/graph?view=investigate&ticket=ABC-1002')).json();
    const day = (d, h) => '2026-01-0' + d + 'T' + h + ':00:00+00:00';
    const evItems = [
      evItem('gq_1', 'pull_request', '#12 ABC-1002 Retry the checkout call', { number: 12, state: 'merged', target: 'main', source: 'feature/ABC-1002' }, { at: day(7, '09') }),
      evItem('gx_1', 'test_run', 'passed: python -m unittest tests.test_checkout', { status: 'passed' }, { at: day(6, '10'), counts: '12 run, 12 passed' }),
      evItem('gx_2', 'test_run', 'unknown: mvn -o test -pl services/checkout', { status: 'unknown' }, { at: day(6, '09'), counts: '778 run, 0 failed, 0 errors' }),
      evItem('gm_1', 'commit', 'ABC-1002 Retry the checkout call', { short: '0000002aa' }, { at: day(6, '08'), repository: 'shop-api' }),
      evItem('gm_2', 'commit', 'ABC-1002 Log the timeout', { short: '0000002bb' }, { at: day(5, '09') }),
      evItem('gc_1', 'code_change', 'services/checkout/src/client.py', { state: 'committed' }, { at: '2026-01-05' }),
      evItem('gl_1', 'release_evidence', 'UAT deployment: unknown', { fact: 'deployment', environment: 'uat', state: 'unknown' }, { at: '' }),
      ...[90, 91].map((n) => evItem('gq_' + n, 'pull_request', '#' + n + ' January release', { number: n, state: 'merged', target: 'main', source: 'release/2026.01', shared: true, carries: 2, of: 3 }, { at: day(8, '09') }))];
    const evTotals = { commit: 2, pull_request: 1, code_change: 1, test_run: 2, release_evidence: 1, observation: 0, shared: 2 };
    await sp.route(view('investigate'), (r) => {
      const q = new URL(r.request().url()).searchParams, text = (q.get('query') || '').toLowerCase();
      const items = evItems.filter((i) => (q.get('kind') === 'all' || i.type === q.get('kind')) && (q.get('scope') === 'shared') === !!i.attrs.shared && i.label.toLowerCase().includes(text));
      return r.fulfill({ json: { ...evReal, items, total: items.length, totals: evTotals, not_tests: 1, next_cursor: null } });
    });
    const finding = (id, kind, title, extra) => ({ id, kind, title, detail: 'Why it happens.', date: '2026-01-05', time: '10:00', confidence: 'confirmed', status: 'current', ...extra });
    await sp.route((u) => u.pathname === '/api/tickets/ABC-1002' && u.searchParams.get('section') === 'findings', (r) => r.fulfill({ json: { key: 'ABC-1002', section: 'findings', findings: [
      finding('d1', 'decision', 'One retry only'), finding('c0', 'root_cause', 'An earlier theory', { status: 'superseded' }), finding('c2', 'root_cause', 'Another ticket', { review: { why: 'maybe not this ticket' } }),
      finding('n1', 'finding', 'A plain note'), finding('c1', 'root_cause', 'The gateway answers too late')] } }));
    await sp.unroute(view('summary'));
    await sp.route(view('summary'), (r) => r.fulfill({ json: emptyEnv }));
    await sp.goto(base + '?r=empty#/graph?ticket=ABC-1002');
    const evShown = await sp.locator('.egx-row').first().waitFor({ timeout: 10000 }).then(() => true, () => false);
    const src = evShown ? await sp.locator('.egx-source').innerText() : '';
    check(/Jira card read · no acceptance criteria/.test(src) && await sp.locator('.egx-source .status.ok').count() === 0,
      'graph: a card read without criteria is not shown as a success');
    check(await sp.locator('.egx-behind').count() === 1 && await sp.locator('.egx-source .status.warn').count() === 0,
      'graph: with no requirements and an unchanged card, behind is said quietly');
    check(await sp.getByRole('heading', { name: 'Recorded evidence', exact: true }).count() === 1
      && (await sp.locator('.egx-explorer [role=tab]').allInnerTexts()).map((t) => t.replace(/\s+/g, ' ').trim()).join('|') === 'All 7|Commits 2|Pull requests 1|Files 1|Tests 2|Release 1',
      'graph: no requirements: the ticket-level evidence is listed by kind, empty kinds are left out');
    const evText = evShown ? await sp.locator('.egx-explorer').innerText() : '';
    check(/ABC-1002 Retry the checkout call/.test(evText) && /12 run, 12 passed/.test(evText)
      && /not counted as test runs/.test(evText) && /not implementation or verification coverage/.test(evText),
      'graph: the evidence says what was recorded and that it is not coverage');
    const unknownRun = evShown ? await sp.locator('.egx-row', { hasText: 'services/checkout' }).filter({ hasText: 'mvn' }).innerText() : '';
    check(/778 run, 0 failed, 0 errors/.test(unknownRun) && /Status not captured/.test(unknownRun) && !/passed|unknown/i.test(unknownRun),
      'graph: a run without a captured status shows its counts and never claims it passed');
    check((await sp.locator('.egx-day h3').allInnerTexts()).map((t) => t.replace(/^(Mon|Tue|Wed|Thu|Fri|Sat|Sun) /, '')).join('|') === '7 Jan 2026|6 Jan 2026|5 Jan 2026|No recorded date',
      'graph: the evidence is grouped by day, undated last');
    check((await sp.locator('.egx-findings li > a').allInnerTexts()).join('|') === 'The gateway answers too late|One retry only',
      'graph: key findings start with the root cause and leave out superseded, uncertain and plain ones');
    const notice = sp.locator('.egx-notice');
    check(!/jira-card|T16:03/.test(await sp.locator('.egx-stands').innerText()), 'graph: the command to add criteria stays folded');
    await notice.locator('summary').click();
    check(/jira-card ABC-1002/.test(await notice.innerText()) && !/T16:03/.test(await notice.innerText()), 'graph: How to add them shows the command, with a readable time');
    const carriers = sp.locator('.egx-carriers');
    check(/2 release PRs that carry this ticket/.test(await carriers.innerText()) && !await carriers.locator('.egx-row').count(), 'graph: release PRs that only carry the ticket are counted apart');
    await carriers.locator('summary').click();
    await carriers.locator('.egx-row').first().waitFor();
    check(await carriers.locator('.egx-row').count() === 2, 'graph: and are listed on request');
    const rowBtn = sp.locator('.egx-row-btn').first();
    await rowBtn.focus();
    await sp.keyboard.press('Enter');
    check(await rowBtn.getAttribute('aria-expanded') === 'true' && /feature\/ABC-1002 → main/.test(await sp.locator('.egx-row-more:not([hidden])').innerText())
      && await sp.getByRole('button', { name: 'What could this affect?' }).count() === 1, 'graph: Enter opens a record in place, with its impact');
    await sp.keyboard.press('Escape');
    check(await rowBtn.getAttribute('aria-expanded') === 'false' && await rowBtn.evaluate((el) => el === document.activeElement), 'graph: Escape closes it and keeps focus');
    await sp.getByRole('tab', { name: /^Tests/ }).click();
    await sp.waitForFunction(() => /ev=test_run/.test(location.hash) && document.querySelectorAll('.egx-explorer .egx-row').length === 2);
    await sp.reload();
    await sp.locator('.egx-row').first().waitFor();
    check(await sp.getByRole('tab', { name: /^Tests/ }).getAttribute('aria-selected') === 'true' && await sp.locator('.egx-row').count() === 2, 'graph: the chosen kind survives a reload');
    await sp.getByLabel('Search recorded evidence').fill('mvn');
    await sp.getByText('1 match', { exact: true }).waitFor();
    check(await sp.locator('.egx-row').count() === 1, 'graph: the search narrows the chosen kind');
    await sp.getByLabel('Search recorded evidence').fill('');
    await sp.getByRole('tab', { name: /^All/ }).click();
    await sp.waitForFunction(() => !/ev=/.test(location.hash) && document.querySelectorAll('.egx-explorer .egx-row').length === 7);
    check(await sp.getByText('Select a requirement to see what supports it, layer by layer.').count() === 0,
      'graph: no requirements: no prompt to select one');
    check(await noScroll(sp), 'graph: no horizontal scroll with the ticket evidence');
    await sp.addScriptTag({ content: AXE });
    const ve = await sp.evaluate(async () => (await window.axe.run(document, { runOnly: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'] }))
      .violations.filter((x) => x.impact === 'serious' || x.impact === 'critical').map((x) => x.id + ' ×' + x.nodes.length + ' (' + x.nodes[0].target.join(' ') + ')'));
    check(!ve.length, 'graph ticket evidence: axe serious/critical ' + (ve.join(', ') || 'none'));
    // a card cached after the build: behind is a warning again, and the badge says it describes the last build
    const newer = { ...emptyEnv, snapshot: { ...emptyEnv.snapshot, state: 'inaccessible', reason: 'not_cached' },
      source_diagnostic: { ...emptyEnv.source_diagnostic, state: 'inaccessible', reason: 'not_cached', as_of_build: true } };
    await sp.unroute(view('summary'));
    await sp.route(view('summary'), (r) => r.fulfill({ json: newer }));
    await sp.goto(base + '?r=newer#/graph?ticket=ABC-1002');
    await sp.locator('.egx-source').waitFor();
    const src2 = await sp.locator('.egx-source').innerText();
    check(/No Jira card cached yet \(at the last build\)/.test(src2) && await sp.locator('.egx-source .status.warn').count() === 1,
      'graph: a card cached after the build: behind is a warning and the badge names the last build');
    await sp.unroute(view('summary'));
    await sp.route(view('summary'), (r) => r.fulfill({ status: 403, json: { error: 'ticket is unavailable in the current profile', revoke: true } }));
    // a full load: a hash-only change keeps the same summary address, so nothing would be asked again
    await sp.goto(base + '?r=revoked#/graph?ticket=ABC-1001');
    const revoked = await sp.getByText('Not available', { exact: true }).waitFor({ timeout: 10000 }).then(() => true, () => false);
    check(revoked && await sp.locator('.egx-req').count() === 0, 'graph: a revoked ticket clears the page');
    // A page of the old ticket may finish after the new ticket has been denied.
    // The late reply must not restore the old requirement list.
    await sp.unroute(view('summary'));
    let started, release;
    const oldPageStarted = new Promise((resolve) => { started = resolve; });
    const heldPage = new Promise((resolve) => { release = resolve; });
    await sp.route(view('summary'), async (r) => {
      const u = new URL(r.request().url());
      if (u.searchParams.has('cursor') && u.searchParams.get('ticket') === 'ABC-1003') {
        started();
        await heldPage;
        await r.fulfill({ json: { ...real, rows: [real.rows[0]], next_cursor: null } });
      } else if (u.searchParams.get('ticket') === 'ABC-1001') {
        await r.fulfill({ status: 403, json: { error: 'ticket is unavailable in the current profile', revoke: true } });
      } else {
        await r.continue();
      }
    });
    await sp.goto(base + '?r=late#/graph?ticket=ABC-1003');
    const lateMore = sp.getByRole('button', { name: 'Load more', exact: true });
    await lateMore.waitFor();
    await lateMore.click();
    await oldPageStarted;
    await sp.evaluate(() => { location.hash = '#/graph?ticket=ABC-1001'; });
    await sp.getByText('Not available', { exact: true }).waitFor();
    release();
    await sp.waitForTimeout(100);
    check(await sp.locator('.egx-req').count() === 0 && await sp.getByText('Not available', { exact: true }).count() === 1,
      'graph: late page reply cannot restore a revoked ticket');
    await sx.close();
  }

  console.log('redesign interactions');
  const recorded = await (await page.request.get(base + 'api/today')).json();
  // four primary destinations; Search and Settings on the right of the bar; everything else under More
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto(base + '#/today');
  await page.locator('#page-title').waitFor();
  check((await page.locator('.primary-nav a').allInnerTexts()).join('|') === 'Today|Tickets|Worklog|History', 'primary navigation is Today, Tickets, Worklog and History');
  check(/^Search\|Settings/.test((await page.locator('.side-nav a').allInnerTexts()).join('|')), 'Search and Settings sit on the right of the bar');
  await page.setViewportSize({ width: 390, height: 900 });
  await page.getByRole('button', { name: 'Pages', exact: true }).click();
  // every page in shell.js's NAV and NAV_END lists (read from the source, so the page itself is left untouched)
  const shellSrc = fs.readFileSync(path.join(__dirname, '..', '..', 'chitragupta', 'dashboard', 'app', 'lib', 'shell.js'), 'utf8');
  const navPages = (shellSrc.match(/^\s*\{ id: '[a-z-]+', label: /gm) || []).length;
  check(await page.locator('#more-pages a').count() === navPages, 'compact navigation exposes every page');
  await page.keyboard.press('Escape');
  const closedFromTrigger = await page.locator('#more-pages').waitFor({ state: 'detached', timeout: 2000 }).then(() => true, () => false);
  check(closedFromTrigger && await page.evaluate(() => document.activeElement && document.activeElement.classList.contains('more-pages')),
    'Escape closes navigation from its trigger');
  await page.getByRole('button', { name: 'Pages', exact: true }).click();
  await page.locator('#more-pages a').first().focus();
  await page.keyboard.press('Escape');
  const closedFromMenu = await page.locator('#more-pages').waitFor({ state: 'detached', timeout: 2000 }).then(() => true, () => false);
  check(closedFromMenu && await page.evaluate(() => document.activeElement && document.activeElement.classList.contains('more-pages')),
    'Escape inside the menu closes it and returns focus to its trigger');
  await page.setViewportSize({ width: 900, height: 900 });
  // earlier addresses open their new home in place, and Back still leaves the page
  await page.goto(base + '#/today');
  await page.locator('#page-title').waitFor();
  await page.evaluate((d) => { location.hash = '#/day/' + d; }, today);
  await page.waitForFunction(() => /^#\/worklog\?/.test(location.hash));
  check(page.url().includes('#/worklog?view=day&date=' + today), '#/day/<date> opens the Worklog day');
  await page.evaluate(() => { location.hash = '#/timesheet?month=2026-01&period=month'; });
  await page.waitForFunction(() => /view=month/.test(location.hash));
  check(page.url().includes('#/worklog?view=month&month=2026-01&period=month'), '#/timesheet keeps its parameters in the Worklog month');
  await page.goBack();
  await page.waitForFunction(() => location.hash.indexOf('#/worklog?view=day') === 0);
  await page.goBack();
  await page.waitForFunction(() => location.hash === '#/today');
  check(true, 'Back walks the replaced addresses without returning to the legacy ones');
  await page.goto(base + '#/worklog');
  await page.locator('.day-records > summary').click();
  await page.locator('.dayline-span').first().click();
  check(await page.locator('.dayline-detail').isVisible(), 'Day Line stretches expose their recorded details');
  for (const [v, label] of [['week', 'Week'], ['month', 'Month'], ['day', 'Day']]) {
    await page.locator('.wl-views').getByRole('link', { name: label, exact: true }).click();
    await page.waitForFunction((x) => x === 'day' ? !/view=(week|month)/.test(location.hash) : location.hash.includes('view=' + x), v);
    const current = await page.waitForFunction((l) => { const a = document.querySelector('.wl-views a[aria-current="page"]'); return a && a.textContent === l; }, label, { timeout: 5000 })
      .then(() => true, () => false);
    check(current, 'Worklog ' + label + ' tab is current');
  }

  await page.goto(base + '#/tickets');
  await page.getByRole('searchbox', { name: 'Filter tickets', exact: true }).fill('ABC-1001');
  await page.waitForFunction(() => document.querySelectorAll('tbody tr').length === 1);
  check((await page.locator('tbody').innerText()).includes('ABC-1001'), 'ticket filtering preserves the matching row');
  await page.getByRole('button', { name: 'Clear filters', exact: true }).click();
  await page.getByRole('button', { name: 'Title', exact: true }).click();
  check(await page.locator('th[aria-sort="ascending"]').innerText() === 'Title', 'ticket columns remain sortable');

  await page.goto(base + '#/timesheet?day=' + today);
  await page.locator('.markday').waitFor();
  check(page.url().includes('#/worklog?view=month&day=' + today), 'a Timesheet bookmark opens the Worklog month with its day');
  check(await page.locator('.dcell[aria-current="date"]').count() === 1, 'calendar retains the selected day');
  await page.locator('.markday select').selectOption('holiday');
  await page.getByRole('textbox', { name: 'Holiday name (optional)' }).fill('Synthetic holiday');
  await page.locator('.markday').getByRole('button', { name: 'Save', exact: true }).click();
  await page.waitForFunction(() => document.querySelector('.markday [aria-live]').textContent.includes('Added'));
  check((await page.locator('.markday [aria-live]').innerText()).includes('Synthetic holiday'), 'calendar marking uses the protected action on the synthetic home');
  const csv = await page.request.get(base + 'api/timesheet.csv?period=month');
  check(csv.ok() && (await csv.text()).includes('ABC-1001'), 'timesheet CSV still exports recorded tickets');

  await page.goto(base + '#/settings?group=capture');  // Day starts at, in Connections and capture
  const sendAt = page.locator('input[type="time"]').first();
  const originalTime = await sendAt.inputValue();
  const changedTime = originalTime === '20:15' ? '20:30' : '20:15';
  await sendAt.fill(changedTime);
  await page.getByRole('button', { name: 'Review 1 change', exact: true }).click();
  check(await page.getByRole('dialog', { name: 'Review changes' }).isVisible(), 'settings open the existing review before save');
  await page.getByRole('button', { name: 'Save changes', exact: true }).click();
  await page.waitForFunction(() => !document.querySelector('.settings-save'));
  await page.reload();
  check(await page.locator('input[type="time"]').first().inputValue() === changedTime, 'reviewed settings persist through the protected write path');

  const exportResponse = await page.request.get(base + 'api/tickets/ABC-1002/export?mode=full');
  const exported = await exportResponse.text();
  const exportPage = await ctx.newPage();
  const exportErrors = [];
  exportPage.on('pageerror', (e) => exportErrors.push(e.message));
  exportPage.on('console', (m) => { if (m.type() === 'error') exportErrors.push(m.text()); });
  exportPage.on('request', (r) => { if (!/^(data|blob):/.test(r.url())) exportErrors.push(r.url()); });
  await exportPage.goto('about:blank');
  await exportPage.setContent(exported, { waitUntil: 'domcontentloaded' });
  await exportPage.waitForSelector('#page-title');
  await exportPage.evaluate(() => document.fonts.ready);
  check(!exportErrors.length && await exportPage.locator('.font-licenses a').count() === 2, 'standalone export renders with embedded fonts and licenses and no network requests');
  await exportPage.close();

  await page.setViewportSize({ width: 390, height: 1000 });
  await page.goto(base + '#/tickets/ABC-1002');
  await page.locator('#page-title').waitFor();
  const headingWidth = await page.locator('#page-title').evaluate((e) => e.getBoundingClientRect().width);
  check(headingWidth >= 390 * .7, 'ticket heading keeps reading width on a phone');
  await page.setViewportSize({ width: 900, height: 1000 });

  const briefTicket = await (await page.request.get(base + 'api/tickets/ABC-1002')).json();
  briefTicket.tldr = 'Legacy summary awaiting an earlier fix.';
  briefTicket.brief = { ...briefTicket.brief, has_brief: true, sections: [{ id: 'root_cause', heading: 'Root cause', confidence: 'confirmed',
    claims: [{ text: 'The reservation was never released.', cites: briefTicket.findings.slice(0, 1).map(i => i.id) }] }] };
  Object.assign(briefTicket.brief.summary.sections.find(s => s.id === 'root_cause'), { confidence: 'confirmed', claims: briefTicket.brief.sections[0].claims, empty: false, text: null });
  await page.route('**/api/tickets/ABC-1002', r => r.fulfill({ json: briefTicket }));
  await page.goto(base + '#/tickets/ABC-1002');
  await page.reload();
  if (!await page.locator('.ticket-brief[open]').count()) await page.locator('.ticket-brief > summary').click();
  await page.locator('article.brief').waitFor();
  check(await page.locator('.ticket-summary').count() === 0 && (await page.locator('article.brief').innerText()).includes('The reservation was never released.'),
    'generated brief leads without the legacy model summary');
  briefTicket.brief.sections.push({ id: 'proposed', heading: 'Proposed fix', claims: [{
    text: 'ShopOrderService.releaseStockAfterCommit'.repeat(6),
    cites: briefTicket.findings.slice(0, 1).map(i => i.id) }] });
  await page.setViewportSize({ width: 390, height: 1000 });
  await page.reload();
  if (!await page.locator('.ticket-brief[open]').count()) await page.locator('.ticket-brief > summary').click();
  await page.locator('.full-brief > summary').click();
  await page.locator('#b-proposed').waitFor();
  check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1),
    'long method names in an owner correction wrap on phones');
  await page.setViewportSize({ width: 900, height: 1000 });
  await page.unroute('**/api/tickets/ABC-1002');

  // Today: one Continue action, a quiet day, first use
  const progress = await (await page.request.get(base + 'api/home')).json();
  let progVariant;
  await page.route('**/api/home*', (r) => r.fulfill({ json: progVariant }));
  await page.route('**/api/companion?operation=attention*', r => r.fulfill({ json: { items: [] } }));
  const act = (n) => ({ kind: 'delivery', text: 'ABC-100' + n + ': synthetic change ' + n + ' has not reached QA.', url: '', ticket: 'ABC-100' + n, why: 'assigned to you in Jira' });
  progVariant = { ...progress, status: { state: 'ok', text: 'All sources current.', href: '' },
    next_actions: { day_off: false, kind: 'workday', actions: [1, 2, 3, 4, 5].map(act), more: 2, verified: true, note: '' } };
  await page.goto(base + '#/today');
  await page.locator('.cont .btn.primary').waitFor();
  check(await page.locator('.cont').count() === 1 && await page.locator('.cont .btn.primary').count() === 1
    && await page.locator('.cont a.btn.primary[href="#/tickets/ABC-1001?tab=branches"]').count() === 1, 'Today shows one Continue card with one primary action, the first ranked next action');
  check(!await page.locator('.also-list, .today-wl, .daily-tickets').count() && await page.locator('#focus-reason').isHidden(),
    'Today leaves context and secondary actions closed until asked');
  await page.locator('.cont .explain').click();
  check((await page.locator('#focus-reason').innerText()).includes('assigned to you'), 'Details explains the suggestion');
  await page.locator('.cont .explain').click();
  await page.locator('#quick-actions').click();
  await page.locator('.also-list li').first().waitFor();
  check(await page.locator('.also-list li').count() === 3 && (await page.locator('button.also-more').innerText()).includes('Show 1 more')
    && await page.locator('.also-more a[href="#/tickets?alerts=1"]').count() === 1, 'Needs attention shows three rows, then the rest on Tickets');
  await page.locator('button.also-more').click();
  check(await page.locator('.also-list li').count() === 4, 'additional actions open in place');
  await page.locator('#quick-worklog').click();
  await page.locator('.today-wl .duration-label').first().waitFor();
  check((await page.locator('.today-wl').innerText()).includes('tracked') && await page.locator('.today-wl .wl-open[href="#/worklog"]').count() === 1, 'Today compares durations and links to the Worklog');
  check(await page.locator('.worklog-ledger').count() === 0 && await page.locator('.day-records').count() === 0, 'the entries and the Day Line are on the Worklog, not Today');
  progVariant = { ...progress, status: { state: 'ok', text: 'All sources current.', href: '' },
    next_actions: { day_off: false, kind: 'workday', actions: [], more: 0, verified: true, note: 'Nothing from your PRs or tickets needs a next step right now.' } };
  await page.reload();
  await page.getByText('All caught up', { exact: true }).waitFor();
  await page.locator('#quick-tickets').click();
  check(await page.locator('.today-browse a[href="#/tickets"]').count() === 1 && await page.locator('.today-also').count() === 0
    && await page.locator('.cont .btn.primary').count() === 0, 'a quiet day says All caught up, keeps Browse tickets and omits empty sections');
  progVariant = { ...progVariant, status: { state: 'collecting', href: '', items: ['service-api commits'], text: 'Collecting: service-api commits (the background run reads them within about 5 minutes).' } };
  await page.reload();
  await page.getByText('Collecting activity', { exact: true }).waitFor();
  check(await page.getByText('All caught up', { exact: true }).count() === 0 && await page.locator('#quick-tickets').count() === 1,
    'incomplete first collection says Collecting activity, never All caught up');
  progVariant = { ...progress, status: { state: 'setup', text: 'Tracking is not set up yet: confirm your identities and pick your repositories.', href: '#/profile' },
    next_actions: { day_off: false, kind: 'workday', more: 0, verified: false, note: '', actions: [{ kind: 'setup', text: 'Set up tracking: confirm the email you commit with, so your commits count.', url: '#/profile?section=identity', ticket: null, why: 'no commit email is confirmed' }] } };
  await page.reload();
  await page.locator('.cont.setup').waitFor();
  check((await page.locator('.cont').innerText()).includes('Set up tracking') && await page.locator('.cont a.btn.primary[href="#/profile?section=identity"]').count() === 1, 'first use offers Set up tracking with the setup route');
  await page.unroute('**/api/home*');
  await page.unroute('**/api/companion?operation=attention*');

  let dayVariant;
  await page.route('**/api/today', (r) => r.fulfill({ json: dayVariant }));
  const emptyDay = { ...recorded, total_minutes: 0, tickets: [], other: [], unassigned: [], unassigned_minutes: 0, lanes: [], worklog_saved: null };
  dayVariant = { ...emptyDay, day_kind: 'workday', target_minutes: 480, worklog_preview: { kind: 'nudge', entries: [] } };
  await page.goto(base + '#/worklog');
  await page.locator('.day-total').waitFor();
  check((await page.locator('.worklog-ledger').innerText()).includes('Nothing tracked yet today'), 'morning state has an honest empty worklog');
  dayVariant = { ...emptyDay, day_kind: 'weekend', target_minutes: null, worklog_preview: { kind: 'none', reason: 'weekend', entries: [] } };
  await page.reload();
  await page.locator('.day-total').waitFor();
  check((await page.locator('.day-total').innerText()).includes('A weekend. No daily target.'), 'weekend state does not invent an eight-hour target');
  for (const [status, label] of [['sent', 'Sent to Slack'], ['failed', 'Send failed']]) {
    dayVariant = { ...recorded, worklog_saved: { entries: recorded.worklog_preview.entries, text: recorded.worklog_preview.text, status, sent_at: recorded.day + 'T20:00:00', history: [] } };
    await page.reload();
    await page.locator('.worklog-ledger').waitFor();
    check((await page.locator('.worklog-ledger').innerText()).includes(label), 'saved worklog state: ' + status);
  }
  await page.unroute('**/api/today');
  await page.route('**/api/today', (r) => r.fulfill({ status: 500, json: { error: 'Synthetic load failure' } }));
  await page.reload();
  await page.getByText('Synthetic load failure', { exact: true }).waitFor();
  check(await page.getByText('Synthetic load failure', { exact: true }).isVisible(), 'failed reads retain the dashboard error state');
  await browser.close();
  console.log(failed ? failed + ' check(s) failed' : 'all checks passed');
  process.exit(failed ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(2); });
