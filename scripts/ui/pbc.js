// Real local data, live writes and export, with the synthetic Progress profile.
const fs = require('fs');
const path = require('path');

module.exports = async (browser, base, check, shots) => {
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 }, bypassCSP: true, reducedMotion: 'reduce' });
  const errors = [], requests = [];
  page.on('pageerror', e => errors.push(e.message));
  page.on('request', r => {
    if (!r.url().startsWith(base) && !r.url().startsWith('blob:')) errors.push(r.url());
    if (r.url().includes('/pbc')) requests.push(r.url());
  });
  try {
    page.setDefaultTimeout(8000);
    await page.addInitScript(() => Object.defineProperty(navigator, 'clipboard', { value: {
      writeText: async text => { window.reviewCopy = text; },
    } }));
    await page.goto(base + '?theme=light#/progress');
    const link = page.getByRole('link', { name: 'PBC review' });
    await link.waitFor();
    check(!requests.length, 'review data and assets load on demand');
    await link.press('Enter');
    const preview = page.locator('.pbc-paper');
    await preview.waitFor();
    await page.locator('.pbc-range select').selectOption('90');
    await page.waitForURL('**/*period=90');
    if (process.env.CG_UI_DB) {
      // The database scenario switches to a different repository and author.
      // The old service-api ledger must disappear even though its files still exist.
      await preview.filter({ hasText: 'Authored commits: unknown' }).waitFor();
      check(!(await preview.innerText()).includes('service-api') && !await page.getByText(/service-api #12/).count(),
        'review excludes activity outside the new profile scope');
      check(!errors.length, 'no external requests or page errors ' + errors.join(', '));
      return;
    }
    await page.locator('.pbc-group').first().waitFor();
    const summary = await preview.innerText();
    check(summary.includes('service-api #12') && !summary.includes('Paired with QA') && !summary.includes('010101010'),
      'summary includes a merged PR and excludes private reflections and raw commits');
    await page.getByRole('searchbox', { name: 'Find evidence' }).fill('#12');
    const group = page.locator('.pbc-group');
    await group.locator('summary').press('Enter');
    await group.locator('.pbc-list').waitFor();
    check(await group.getByRole('link', { name: /service-api #12/ }).count() === 1 && (await group.innerText()).includes('010101010'),
      'search and keyboard disclosure open one ticket with its PR and commits');
    await group.getByText('Record impact').click();
    const dialog = page.getByRole('dialog');
    check((await dialog.getByLabel('Goal or evidence').inputValue()) === 'ABC-1001', 'note carries the ticket reference');
    await dialog.getByLabel('What did you do').fill('Added a rounding check');
    await dialog.getByLabel('What changed').fill('Caught a duplicate discount before release');
    await dialog.getByText('Save impact note').click();
    await preview.filter({ hasText: 'Caught a duplicate discount' }).waitFor();
    await page.reload();
    await page.locator('.pbc-impact li button').first().click();
    await dialog.getByLabel('What changed').fill('Caught two duplicate discounts before release');
    await dialog.getByText('Save impact note').click();
    await preview.filter({ hasText: 'Caught two duplicate discounts' }).waitFor();
    check((await preview.innerText()).includes('self-reported'), 'edited impact survives reload and is labelled self-reported');
    await page.getByText('Review summary', { exact: true }).click();
    check(await page.locator('#pbc-preview').evaluate(el => document.activeElement === el), 'summary shortcut moves focus');
    await page.getByLabel('Include PR and commit details').check();
    const full = await preview.textContent();
    await page.getByRole('button', { name: 'Copy review' }).click();
    check(full.includes('010101010') && !full.includes('@acme.test') && await page.evaluate(() => window.reviewCopy) === full,
      'copy matches the redacted preview with evidence');
    const [download] = await Promise.all([page.waitForEvent('download'), page.getByText('Download text').click()]);
    check(fs.readFileSync(await download.path(), 'utf8') === full, 'download is exactly the selected preview');
    await page.emulateMedia({ media: 'print' });
    check(!await page.locator('.pbc-impact').isVisible() && await preview.isVisible() &&
      await preview.evaluate(el => el.clientHeight >= el.scrollHeight), 'print shows the entire preview without editing controls');
    await page.emulateMedia({ media: 'screen' });
    await page.getByLabel('Include PR and commit details').uncheck();
    if (shots) {
      await page.locator('.toast').first().waitFor({ state: 'hidden' });
      await page.getByRole('button', { name: 'Copy review' }).waitFor();
    }
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.addScriptTag({ content: fs.readFileSync(path.join(__dirname, 'vendor', 'axe.min.js'), 'utf8') });
    for (const [width, theme] of [[1280, 'light'], [390, 'dark'], [320, 'light']]) {
      await page.evaluate(theme => document.documentElement.dataset.theme = theme, theme);
      await page.setViewportSize({ width, height: 860 });
      const issues = await page.evaluate(async () => (await axe.run(document, {
        runOnly: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'],
      })).violations
        .filter(v => ['serious', 'critical'].includes(v.impact)).map(v => v.id + ' ' + v.nodes[0].target.join(',')));
      check(!issues.length, 'review accessibility at ' + width + ' ' + issues.join(', '));
      check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'review fits ' + width);
      if (shots) {
        fs.mkdirSync(shots, { recursive: true });
        await page.screenshot({ path: path.join(shots, 'pbc-' + width + '.png'), fullPage: true });
      }
    }
    await page.locator('.pbc-impact li button').first().click();
    await dialog.getByText('Remove', { exact: true }).click();
    await dialog.getByText('Confirm removal').click();
    await page.locator('.pbc-impact li').first().waitFor({ state: 'detached' });
    check(!((await preview.innerText()).includes('duplicate discounts')), 'removed note leaves the report');
    await page.locator('.pbc-range select').selectOption('custom');
    const today = await page.locator('.pbc-range input').last().inputValue();
    await page.locator('.pbc-range input').first().fill(today);
    await page.getByText('Apply dates').click();
    await preview.filter({ hasText: today + ' to ' + today }).waitFor();
    check((await preview.innerText()).includes('Authored commits: 3'), 'one-day review agrees with daily activity');
    check(!errors.length, 'no external requests or page errors ' + errors.join(', '));
  } finally { await page.close(); }
};
