// Real local writes to the disposable home. Lose the first response, then edit from two tabs.
module.exports = async function workInbox(browser, base, check) {
  const ctx = await browser.newContext({ viewport: { width: 390, height: 800 } });
  try {
    const page = await ctx.newPage(), other = await ctx.newPage();
    const errors = [], writes = [];
    for (const tab of [page, other]) {
      tab.on('pageerror', e => errors.push(e.message));
      tab.on('request', r => {
        if (!r.url().startsWith(base) || /refund|support/i.test(r.url())) errors.push(r.url());
        if (r.method() === 'POST') writes.push(new URL(r.url()).pathname);
      });
    }
    const box = page.locator('.task-inbox'), rows = box.locator('.inbox-list li');
    const button = name => box.getByRole('button', { name });
    const title = box.getByLabel('Task title');
    const day = '2024-02-01';
    await page.goto(base + '?theme=light#/worklog?date=' + day);
    await title.waitFor();
    check(await button('Add task').isDisabled() && await page.locator('.tracked-total').innerText() === '0m',
      'a day without activity offers task capture and refuses an empty title');
    await title.fill('Review the refund');
    await button('Details').click();
    await box.getByLabel('Requested by').fill('Support');
    await box.getByLabel('Minutes spent').fill('45');
    await box.getByLabel('Notes').fill('Check <b>one</b> order');
    await page.route('**/api/actions/inbox-task', async r => {
      await r.fetch();
      await r.abort();
    }, { times: 1 });
    await button('Add task').click();
    await box.getByRole('alert').waitFor();
    check(await title.inputValue() === 'Review the refund', 'a lost response leaves the form ready to retry');
    await button('Add task').click();
    await box.getByRole('alert').waitFor({ state: 'detached' });
    await rows.first().waitFor();
    await page.reload();
    await rows.first().waitFor();
    check(await rows.count() === 1 && (await rows.innerText()).includes('45m noted') && !await rows.locator('b').count()
      && (await rows.innerText()).includes('Check <b>one</b> order'), 'retry and reload keep one call task with plain text and its own minutes');
    await page.getByText('No Jira entries yet.', { exact: true }).waitFor();
    check(await page.locator('.tracked-total').innerText() === '0m' && !await page.locator('.wl-row').count(),
      'no captured activity or Jira draft is invented');
    await other.goto(base + '?theme=dark#/today');
    await other.locator('.today-focus').waitFor();
    check(!await other.locator('#quick-inbox, .task-inbox').count(), 'Today keeps the inbox out of the focus view');
    await other.locator('.more-pages').click();
    await other.locator('#more-pages a[href="#/inbox"]').click();
    const second = other.locator('.task-inbox');
    await second.getByRole('button', { name: /^Edit / }).click();
    await second.getByLabel('Task title').fill('Keep this draft');
    await button(/^Edit /).click();
    await title.fill('Review two refunds');
    await button('Save task').click();
    await rows.locator('strong').filter({ hasText: 'Review two refunds' }).waitFor();
    await second.getByRole('button', { name: 'Save task' }).click();
    await second.getByRole('alert').waitFor();
    check(await second.getByLabel('Task title').inputValue() === 'Keep this draft'
      && (await second.getByRole('alert').innerText()).includes('changed elsewhere'), 'stale edit preserves both the saved task and the typed draft');
    await second.getByRole('button', { name: 'Cancel' }).click();
    await second.locator('.inbox-task strong').filter({ hasText: 'Review two refunds' }).waitFor();
    await button(/^Mark done/).click();
    await button('Done (1)').click();
    await button(/^Reopen/).click();
    await button('Open (1)').click();
    await rows.locator('strong').filter({ hasText: 'Review two refunds' }).waitFor();
    await page.goto(base + '?theme=dark#/inbox');
    await button('Message').click();
    await title.fill('Send the checklist');
    await title.press('Enter');
    await rows.nth(1).waitFor();
    check((await rows.first().innerText()).includes('Message') && (await rows.last().innerText()).includes('Support'),
      'Task inbox keeps earlier open work and accepts a message task with only a title');
    for (const width of [320, 390, 768, 1440]) {
      await page.setViewportSize({ width, height: 820 });
      check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'task inbox fits ' + width + ' px');
    }
    // Leave the shared fixture clean for the remaining checks.
    for (const name of ['Send the checklist', 'Review two refunds']) {
      await button('Edit ' + name).click();
      await button('Delete task').click();
      await button('Delete permanently').click();
      await rows.locator('strong').filter({ hasText: name }).waitFor({ state: 'detached' });
    }
    check(!errors.length && writes.length && writes.every(p => p === '/api/actions/inbox-task'),
      'task text stays out of URLs and only task saves are requested ' + errors.join(' | '));
  } finally { await ctx.close(); }
};
