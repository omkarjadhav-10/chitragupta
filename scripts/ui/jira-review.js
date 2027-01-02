// Drive the actual HTTP routes. Only the model and Jira service are test doubles.
const path = require('path');
const { serve } = require('./first-use.js');

module.exports = async function jiraReview(browser, base, check, shots) {
  const site = await serve('jira-review', ['-m', 'tests.test_dashboard_jira', '--serve']);
  const page = await browser.newPage({ viewport: { width: 1440, height: 960 } });
  const errors = [], writes = [];
  const open = page.getByRole('button', { name: 'Review for Jira' });
  const dialog = page.getByRole('dialog', { name: 'Jira worklog' });
  const button = name => dialog.getByRole('button', { name, exact: true });
  const description = dialog.getByLabel('Work description');
  const duration = dialog.getByLabel('Time spent');
  const start = dialog.getByLabel('Start time');
  const url = site.base + '?theme=dark#/worklog?date=' + site.day;
  const shot = async name => {
    if (shots) await page.screenshot({ path: path.join(shots, 'jira-' + name + '.png') });
  };
  async function layout(label) {
    check(await dialog.evaluate(d => d.scrollWidth <= d.clientWidth + 1 && document.documentElement.scrollWidth <= innerWidth + 1),
      label + ' fits the viewport');
    const issues = await page.evaluate(async () => (await window.axe.run(document, {
      runOnly: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'],
    })).violations.filter(v => ['critical', 'serious'].includes(v.impact)).map(v => v.id + ' ' + v.nodes[0].target.join(' ')));
    check(!issues.length, label + ' has no serious accessibility issues ' + issues.join(', '));
  }
  page.on('pageerror', e => errors.push(e.message));
  page.on('request', r => {
    if (!r.url().startsWith(site.base) && !/^(data|blob):/.test(r.url())) errors.push(r.url());
    if (r.method() === 'POST') writes.push(new URL(r.url()).pathname);
  });
  page.setDefaultTimeout(8000);
  try {
    await page.addInitScript({ path: path.join(__dirname, 'vendor', 'axe.min.js') });
    await page.goto(url);
    await open.waitFor();
    await page.evaluate(() => document.fonts.ready);
    check(!writes.length, 'visiting the day never creates a posting draft');
    await shot('day');
    await open.press('Enter');
    await description.waitFor();
    await layout('desktop editor');
    await shot('edit');
    const original = await description.inputValue();
    check((await dialog.innerText()).includes('Order total is wrong for discounted items'), 'ticket title is visible during review');
    await duration.fill('0m');
    await button('Save and review').click();
    await dialog.getByRole('alert').waitFor();
    check(!(await button('Post to Jira').count()) && await description.inputValue() === original,
      'invalid duration keeps the editable text and offers no post');
    await duration.fill('1h 15m');
    await start.fill('11:15');
    await dialog.getByRole('button', { name: /ABC-1002/ }).click();
    await dialog.getByRole('button', { name: /ABC-1001/ }).click();
    check(await duration.inputValue() === '1h 15m', 'switching tickets preserves an unsaved duration');
    await button('Rephrase with Claude').click();
    await button('Use suggestion').waitFor();
    check(await description.inputValue() === original, 'a suggested rewrite does not replace the original');
    await shot('suggestion');
    await button('Use suggestion').click();
    check(await description.inputValue() === site.suggestion, 'accepted suggestion remains editable');
    const final = site.suggestion + ' Documented the findings.';
    await description.fill(final);
    await button('Save and review').click();
    await button('Post to Jira').waitFor();
    const text = await dialog.locator('.jr-summary').innerText();
    check(text.includes('11:15') && text.includes('1h 15m') && text.includes(final), 'confirmation shows exactly what will be added');
    await layout('final review');
    await shot('confirm');
    await button('Back to edit').click();
    await page.keyboard.press('Escape');
    await dialog.waitFor({ state: 'hidden' });
    const before = await site.ask('state');
    check(!before.jobs.length && before.model === 1, 'closing a saved review never contacts Jira');
    await page.setViewportSize({ width: 390, height: 844 });
    await open.click();
    await description.waitFor();
    check(await description.inputValue() === final && await duration.inputValue() === '1h 15m', 'saved edits survive reopening');
    await layout('phone editor');
    await shot('phone');
    await button('Save and review').click();
    await button('Post to Jira').click();
    await dialog.getByText('Jira worklog 70001').waitFor();
    const after = await site.ask('state');
    check(after.posts.length === 1 && after.posts[0].comment === final && after.posts[0].issue_key === 'ABC-1001'
      && after.posts[0].time_spent === '1h 15m' && after.posts[0].started.includes('T11:15:'),
      'one pinned add on the selected ticket');
    await shot('result');
    await button('Next entry').click();
    await description.waitFor();
    check(await description.inputValue() === 'Reviewed checkout timeouts.' && await duration.inputValue() === '2h',
      'Next entry opens the untouched ticket without submitting it');
    await page.keyboard.press('Escape');
    await dialog.waitFor({ state: 'hidden' });
    check((await page.locator('.worklog-ledger').innerText()).includes(original),
      'the original worklog remains available for copying after posting');
    await site.ask('off');
    await page.goto(url.replace('dark', 'light'));
    await page.setViewportSize({ width: 1280, height: 900 });
    await open.click();
    await button('Save draft').waitFor();
    check(!(await button('Post to Jira').count()) && (await dialog.innerText()).includes('Posting is off'),
      'command-only mode still allows local drafts and explains setup');
    await layout('light editor with posting off');
    check((await dialog.innerText()).includes('/cg:setup jira-worklog-post dashboard'), 'setup command is shown verbatim');
    await description.fill('Investigated a checkout timeout.');
    await button('Save draft').click();
    await button('Edit draft').waitFor();
    check((await site.ask('state')).posts.length === 1 && !(await button('Post to Jira').count()),
      'saving while disabled is local only');
    await dialog.getByRole('button', { name: /ABC-1001/ }).click();
    await dialog.getByText('Jira worklog 70001').waitFor();
    check(!await description.count(), 'posted worklog stays read-only after reload');
    check(!errors.length, 'no page errors or external requests ' + errors.join(', '));
  } catch (err) {
    console.error(errors, await page.locator('body').innerText().catch(() => ''));
    await shot('failure');
    throw err;
  } finally {
    await page.close();
    await site.stop();
  }
};
