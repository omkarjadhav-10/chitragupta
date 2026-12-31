// First use and repair in a real browser (check.js runs this; CG_UI_FOCUS=firstUse runs only this).
// Every state is a real dashboard server on its own synthetic home, built and served by
//   python tests/test_a13_first_run.py --serve <state>
// whose processes and MCP jobs are stubs that count. Nothing is read from a real home and no provider is called.
const path = require('path');
const { spawn } = require('child_process');
const readline = require('readline');

const ROOT = path.join(__dirname, '..', '..');
const PYTHON = process.env.CG_UI_PYTHON || (process.platform === 'win32' ? 'python' : 'python3');
const WIDTHS = [390, 1280];
const NEXT = '.setup-next';

// One state's server. ask() sends a word and resolves with its answer.
async function serve(state, args = [path.join(ROOT, 'tests', 'test_a13_first_run.py'), '--serve', state]) {
  const child = spawn(PYTHON, args, { cwd: ROOT, stdio: ['pipe', 'pipe', 'inherit'] });
  const waiting = [];
  readline.createInterface({ input: child.stdout }).on('line', (l) => { const w = waiting.shift(); if (w) w.resolve(JSON.parse(l)); });
  const ended = new Promise((resolve) => child.on('exit', (code) => { waiting.forEach((w) => w.reject(new Error('the ' + state + ' server ended: ' + code))); resolve(); }));
  const answer = () => new Promise((resolve, reject) => waiting.push({ resolve, reject }));
  const first = await answer();
  return { ...first, ask: (word) => { const a = answer(); child.stdin.write(word + '\n'); return a; },
    stop: async () => { child.stdin.write('stop\n'); child.stdin.end(); await ended; } };
}

exports.serve = serve;

async function open(browser, site, hash, width, theme) {
  const ctx = await browser.newContext({ viewport: { width, height: 900 }, colorScheme: theme || 'light', bypassCSP: true });
  await ctx.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: site.base.replace(/\/$/, '') });
  const page = await ctx.newPage();
  const seen = { api: [], writes: [], errors: [] };
  page.on('pageerror', (e) => seen.errors.push(e.message));
  page.on('console', (m) => { if (m.type() === 'error') seen.errors.push(m.text()); });
  page.on('request', (r) => {
    const u = new URL(r.url());
    if (!r.url().startsWith(site.base) && !/^(data|blob):/.test(r.url())) seen.errors.push('request left the machine: ' + r.url());
    if (u.pathname.startsWith('/api/')) seen.api.push(u.pathname + u.search);
    if (r.method() !== 'GET') seen.writes.push(u.pathname);
  });
  await page.goto(site.base + '?theme=' + (theme || 'light') + hash);
  await page.locator('#page-title').waitFor();
  await page.waitForFunction(() => !document.querySelector('.skeleton'), null, { timeout: 15000 });
  return { ctx, page, seen };
}

const clip = async (page) => (await page.evaluate(() => navigator.clipboard.readText())).replace(/\r/g, '');  // Windows adds \r

// Tab from the top of the page to `selector`. -> the number of stops, or 0 when it can't be reached or its focus isn't shown.
async function tabTo(page, selector, most = 40) {
  await page.evaluate(() => { document.activeElement && document.activeElement.blur(); scrollTo(0, 0); });
  for (let i = 1; i <= most; i++) {
    await page.keyboard.press('Tab');
    const hit = await page.evaluate((s) => {
      const e = document.activeElement;
      if (!e || !e.matches(s)) return null;
      const r = e.getBoundingClientRect();
      return getComputedStyle(e).outlineStyle !== 'none' && r.height >= 24 && r.top >= 0 && r.bottom <= innerHeight;
    }, selector);
    if (hit !== null) return hit ? i : 0;
  }
  return 0;
}

exports.run = async function run(browser, check, axe, shots) {
  console.log('first use and repair');
  const shot = (page, name) => (shots ? page.screenshot({ path: path.join(shots, 'first-' + name + '.png'), fullPage: true }) : null);
  const text = (page, sel) => page.locator(sel).innerText();
  const quiet = async (site, seen, tag) => {
    const h = await site.ask('home');
    check(!seen.api.some((a) => a.startsWith('/api/setup')) && !seen.writes.length && h.started === 0 && !h.changed.length,
      tag + ': opening it starts no check, job or write' + (h.started || h.changed.length || seen.writes.length ? ' — ' + JSON.stringify([h, seen.writes]) : ''));
    check(!seen.errors.length, tag + ': no errors' + (seen.errors.length ? ' — ' + seen.errors.join(' | ') : ''));
  };
  const looks = async (page, tag) => {
    check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), tag + ': no horizontal scroll');
    await page.addScriptTag({ content: axe });
    const v = await page.evaluate(async () => (await window.axe.run(document, { runOnly: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'] }))
      .violations.filter((x) => x.impact === 'serious' || x.impact === 'critical').map((x) => x.id + ' (' + x.nodes[0].target.join(' ') + ')'));
    check(!v.length, tag + ': axe serious/critical ' + (v.join(', ') || 'none'));
  };
  const each = async (state, fn) => {
    const site = await serve(state);
    try { await fn(site); } finally { await site.stop(); }
  };

  await each('empty', async (site) => {
    for (const width of WIDTHS) {
      const { ctx, page, seen } = await open(browser, site, '#/setup', width);
      const tag = 'empty profile, ' + width + ' px';
      check(/Record your first session/.test(await text(page, NEXT)) && await page.locator(NEXT + ' ol li').count() === 3, tag + ': the first session is the next step, as a guide');
      check(!/\b[A-Z][A-Z0-9]+-\d+\b/.test(await text(page, 'main')), tag + ': no ticket is made up');
      check(await page.locator('.btn.primary').count() === 1, tag + ': one primary action');
      const stops = await tabTo(page, NEXT + ' .btn.primary');
      check(stops > 0, tag + ': Tab reaches the primary action (' + stops + ' stops) with a visible focus');
      await page.keyboard.press('Enter');
      await page.locator(NEXT + ' .btn.done').waitFor();
      check(await clip(page) === 'claude', tag + ': Enter copies the command');
      await quiet(site, seen, tag);
      await shot(page, 'empty-' + width);
      await looks(page, tag);
      await ctx.close();
    }
  });

  await each('offline', async (site) => {
    for (const width of WIDTHS) {
      const { ctx, page, seen } = await open(browser, site, '#/setup', width, width === 390 ? 'dark' : 'light');
      const tag = 'saved task with Jira offline, ' + width + ' px';
      const panel = await text(page, NEXT);
      check(panel.includes(site.key) && /as read 26 hours ago/.test(panel) && /can't be reached now/.test(panel), tag + ': the task, its real age and that Jira is offline');
      check(/^You can work now\./.test(await text(page, '.pagehead .sub')), tag + ': local work is not reported as broken');
      const optional = page.locator('details.reveal', { hasText: 'Optional connections' }).first();
      check(await optional.getAttribute('open') === null && await page.locator('[data-cap="jira"]').count() === 0, tag + ': optional connections are collapsed');
      await quiet(site, seen, tag);
      await shot(page, 'offline-' + width);
      await looks(page, tag);
      await page.getByRole('button', { name: 'Copy diagnostics', exact: true }).click();
      const copied = await clip(page);
      check(/^chitragupta-diagnostic 1\n/.test(copied) && /\njira blocked jira_failing \d{4}-/.test(copied) && !copied.includes(site.key) && !/acme|[\\/]|@/.test(copied),
        tag + ': the diagnostics hold codes, versions and times only');
      await optional.locator('summary').first().click();
      const jira = page.locator('[data-cap="jira"]'), pane = page.locator('[data-cap="pane"]');
      check(await jira.getAttribute('data-state') === 'blocked' && await pane.getAttribute('data-state') === 'unknown' && await page.locator('[data-cap="planning"]').getAttribute('data-state') === 'disabled',
        tag + ': blocked, unknown and disabled are told apart');
      check(await pane.locator('a[href="#/companion"]').count() === 1, tag + ': the Companion page is the way round a pane that does not load');
      // the way to the task by keyboard only, counted from Today: open the pages menu, choose Setup, choose Continue
      await page.goto(site.base + '#/today');
      await page.locator('#page-title').waitFor();
      let picks = 0;
      const menu = page.getByRole('button', { name: width === 390 ? 'Pages' : 'More', exact: true });
      await menu.focus();
      await page.keyboard.press('Enter');
      picks++;
      await page.locator('#more-pages a[href="#/setup"]').focus();
      await page.keyboard.press('Enter');
      picks++;
      await page.locator(NEXT + ' .btn.primary').waitFor();
      const stops = await tabTo(page, NEXT + ' .btn.primary');
      check(stops > 0, tag + ': Tab reaches the task (' + stops + ' stops) with a visible focus');
      await page.keyboard.press('Enter');
      picks++;
      await page.waitForFunction((k) => location.hash === '#/tickets/' + k + '?tab=plan', site.key);
      // The setup heading can still be visible after the hash changes. Wait for the actual ticket.
      await page.locator('#page-title .tk-key').filter({ hasText: site.key }).waitFor();
      check(picks <= 3 && (await text(page, 'main')).includes(site.key), tag + ': the task opens after ' + picks + ' selections from Today');
      await ctx.close();
    }
    // another Jira account: an open page drops the task, and no later page shows it
    const { ctx, page } = await open(browser, site, '#/setup', 1280);
    check((await text(page, NEXT)).includes(site.key), 'account change: the task is there before');
    await site.ask('account');
    const gone = await page.waitForFunction((k) => !document.querySelector('main').innerText.includes(k), site.key, { timeout: 15000 }).then(() => true, () => false);
    check(gone, 'account change: an open page drops the old task by itself');
    await page.addInitScript((k) => {
      window.sawOld = false;
      new MutationObserver(() => { if (document.body && document.body.innerText.includes(k)) window.sawOld = true; }).observe(document, { childList: true, subtree: true, characterData: true });
    }, site.key);
    await page.reload();
    await page.locator(NEXT).waitFor();
    check(!(await page.evaluate(() => window.sawOld)) && !(await text(page, 'main')).includes(site.key), 'account change: a new page never shows it, not even while loading');
    await ctx.close();
  });

  const repairs = {};
  for (const [state, want] of [['stopped', '/plugin'], ['mismatch', '/cg:setup']]) {
    await each(state, async (site) => {
      const { ctx, page, seen } = await open(browser, site, '#/setup', 390);
      const tag = state === 'stopped' ? 'stopped hook' : 'mismatched installed copy';
      const where = page.locator(state === 'stopped' ? NEXT : '[data-cap="runtime"]').first();
      repairs[state] = await where.locator('code').innerText();
      check(repairs[state] === want, tag + ': its repair is ' + repairs[state]);
      check(await page.locator('a[href="#/tickets/' + site.key + '?tab=plan"]').count() >= 1, tag + ': the saved task can still be opened');
      check(await page.locator('[data-cap="read"]').getAttribute('data-state') === 'available'
        && await page.locator('[data-cap="capture"]').getAttribute('data-state') === (state === 'stopped' ? 'blocked' : 'available'), tag + ': reading and recording have their own status');
      await quiet(site, seen, tag);
      await shot(page, state + '-390');
      await looks(page, tag);
      if (state === 'mismatch') {
        await page.locator('details.reveal > summary', { hasText: 'All checks on this machine' }).click();
        await page.locator('#step-runtime').waitFor({ state: 'attached', timeout: 30000 });
        check(seen.api.includes('/api/setup'), 'the full checks run only once they are opened');
      }
      await ctx.close();
    });
  }
  check(repairs.stopped !== repairs.mismatch, 'the two repairs are different');

  await each('local', async (site) => {
    const { ctx, page, seen } = await open(browser, site, '#/setup', 1280);
    check((await text(page, NEXT)).includes(site.key) && await page.locator('main .status.bad, main .status.warn').count() === 0,
      'without Jira, planning and a pane: the last ticket worked on here, and nothing is called broken');
    await quiet(site, seen, 'without any optional part');
    await shot(page, 'local-1280');
    await page.goto(site.base + '#/health');
    await page.locator('.health-summary').waitFor();
    await page.getByRole('button', { name: 'Copy diagnostics', exact: true }).click();
    check(/^chitragupta-diagnostic 1\n/.test(await clip(page)), 'Health copies the same safe diagnostics');
    await quiet(site, seen, 'Health');
    await ctx.close();
  });
};
