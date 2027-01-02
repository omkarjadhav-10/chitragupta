// Real, synthetic ticket evidence through the read-only dashboard.
module.exports = async (browser, base, check, shots) => {
  const page = await browser.newPage({ viewport: { width: 1280, height: 920 } });
  const errors = [], requests = [];
  page.on('pageerror', e => errors.push(e.message));
  page.on('request', r => {
    if (!r.url().startsWith(base) || r.method() !== 'GET') errors.push(r.url());
    if (r.url().includes('insights')) requests.push(r.url());
  });
  try {
    page.setDefaultTimeout(6000);
    await page.goto(base + '?theme=dark#/today');
    await page.locator('#page-title').waitFor();
    check(!requests.length, 'insights assets and data load only on demand');
    await page.locator('.more-pages').click();
    await page.getByRole('link', { name: 'Engineering insights' }).click();
    const bugs = page.locator('.ins-bugs');
    await bugs.locator('summary').first().waitFor();
    check((await bugs.innerText()).includes('TimeoutError') && await bugs.locator('strong').first().innerText() === '3 tickets',
      'insights groups recurring bugs by distinct tickets');
    const choose = name => page.getByRole('button', { name, exact: true }).click();
    const period = days => page.getByLabel('Date range').selectOption(days);
    await choose('Changed modules');
    const modules = page.locator('.ins-modules');
    check((await modules.innerText()).includes('shop-api/src/PaymentClient.java'), 'insights names the repository and path');
    await choose('Investigations');
    const investigations = page.locator('.ins-investigations');
    check((await investigations.innerText()).includes('Check payment state') && (await investigations.innerText()).includes('refund balance'),
      'a sent query and a repeated question both appear');
    await choose('Recurring bugs');
    check(!await modules.count() && await bugs.locator('details[open]').count() === 1,
      'Insights focuses on one section with the first recurring bug expanded');
    if (shots) {
      require('fs').mkdirSync(shots, { recursive: true });
      await page.screenshot({ path: require('path').join(shots, 'insights.png'), fullPage: true });
    }
    const timeout = bugs.locator('summary').filter({ hasText: 'TimeoutError' });
    await timeout.press('Enter');
    check(!await bugs.getByRole('link').count(), 'keyboard closes supporting tickets');
    await timeout.press('Enter');
    check(await bugs.getByRole('link').count() === 3, 'keyboard opens supporting tickets');
    await choose('Changed modules');
    await page.getByRole('button', { name: 'Folders' }).click();
    await modules.getByText('shop-api/src/', { exact: true }).waitFor();
    check(await modules.locator('strong').innerText() === '4 tickets' && page.url().includes('by=folders'),
      'folders combine sibling files once per ticket');
    for (const width of [390, 320]) {
      await page.setViewportSize({ width, height: 860 });
      check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'expanded insights fit ' + width);
      if (shots && width === 390) await page.screenshot({ path: require('path').join(shots, 'phone.png'), fullPage: true });
    }
    await period('7');
    await bugs.getByText('2 tickets').first().waitFor();
    await choose('Investigations');
    check(!((await investigations.innerText()).includes('refund balance')) && page.url().includes('days=7'),
      'shorter period removes investigations with only one remaining ticket');
    await choose('Changed modules');
    await modules.locator('summary').first().click();
    await modules.getByRole('link', { name: 'ABC-1002' }).click();
    await page.locator('#code-files[open]').waitFor();
    check((await page.locator('#code-files').innerText()).includes('PaymentClient.java'), 'file evidence opens on the ticket');
    await page.goBack();
    await choose('Investigations');
    await investigations.locator('summary').first().click();
    await investigations.getByRole('link', { name: 'ABC-1002' }).click();
    await page.locator('.step[id^=q-]').waitFor();
    check(page.url().includes('open=queries&item=q-'), 'query evidence opens on the ticket');
    await page.goBack();
    await timeout.waitFor();
    await bugs.getByRole('link', { name: 'ABC-1002' }).click();
    await page.locator('#all-findings[open]').waitFor();
    check(page.url().includes('item=i-') && (await page.locator('#all-findings').innerText()).includes('TimeoutError'), 'bug evidence opens on the ticket');
    await page.goBack();
    await bugs.locator('summary').first().waitFor();
    const empty = { rows: [], more: false };
    await page.route('**/api/insights?days=90', route => route.fulfill({ json: {
      days: '90', from: '2026-08-01', to: '2026-10-29', partial: true,
      bugs: empty, files: empty, folders: empty, investigations: empty,
    } }));
    await period('90');
    await page.getByText('No repeated patterns in this period').waitFor();
    check(await page.locator('.ins-warning').isVisible() && !await page.locator('.ins-pattern').count(),
      'a partial empty report clears the previous results and explains the gap');
    await page.getByRole('button', { name: 'Check all time' }).click();
    await timeout.waitFor();
    check(page.url().includes('days=all'), 'all-time view is one click away');
    await page.route('**/api/insights?days=all', route => route.fulfill({ status: 403, json: { error: 'Access changed' } }));
    await page.evaluate(async () => (await import('/app/lib/core.js')).cursor.set('access-changed'));
    await page.getByText('Access changed').waitFor();
    check(!await page.locator('.ins-pattern').count(), 'an access change clears previous rows on live refresh');
    await page.unroute('**/api/insights?days=all');
    await page.route('**/api/insights?days=all', async route => {
      await page.locator('.skeleton').first().waitFor();
      check(!await page.locator('.ins-pattern').count(), 'retry keeps previous rows hidden while checking access');
      await route.continue();
    }, { times: 1 });
    await page.getByRole('button', { name: 'Retry' }).click();
    await timeout.waitFor();
    const folders = Array.from({ length: 10 }, (_, i) => ({
      label: 'shop-api/module-' + i + '/', count: 2, first: '2026-10-28', last: '2026-10-29',
      evidence: ['ABC-1002', 'ABC-1003'].map(key => ({ key, day: '2026-10-29', source: 'folder' })),
    }));
    await page.route('**/api/insights?days=30', route => route.fulfill({ json: {
      days: '30', from: '2026-09-30', to: '2026-10-29', bugs: empty, files: empty, investigations: empty,
      folders: { rows: folders, more: true },
    } }));
    await page.goto(base + '#/insights');
    const expand = modules.getByRole('button', { name: 'Show top 10' });
    await expand.waitFor();
    check(await modules.getByRole('button', { name: 'Folders', pressed: true }).count() === 1
      && await modules.locator('summary').count() === 3, 'folder-only matches are visible by default');
    await expand.click();
    check(await modules.locator('summary').count() === 10, 'show top ten expands the ranked list');
    await modules.getByRole('button', { name: 'Show fewer' }).click();
    await modules.getByRole('button', { name: 'Files' }).click();
    check(await modules.locator('.ins-empty').isVisible(), 'an explicit file selection overrides the folder default');
    check(!errors.length, 'insights stays local and read-only ' + errors.join(' '));
  } finally { await page.close(); }
};
