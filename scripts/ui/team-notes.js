// A shared folder in the disposable UI user's directory. Never contact a model or a remote repository.
const fs = require('fs');
const path = require('path');

module.exports = async (browser, base, check, shots) => {
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 }, reducedMotion: 'reduce' });
  const errors = [];
  const button = name => page.getByRole('button', { name, exact: true });
  const folder = fs.mkdtempSync(path.join(process.env.CHITRAGUPTA_USER_DIR, 'notes-'));
  page.setDefaultTimeout(8000);
  page.on('pageerror', e => errors.push(e.message));
  page.on('request', r => {
    if (!r.url().startsWith(base) || r.url().includes('team-answer') || r.url().includes('idempotency')) errors.push(r.url());
  });
  try {
    await page.goto(base + '?theme=light#/team');
    await page.getByLabel('Your name on shared notes').fill('dev1');
    await page.getByLabel('Existing folder path').fill(folder);
    if (shots) {
      fs.mkdirSync(shots, { recursive: true });
      await page.screenshot({ path: path.join(shots, 'team-connect.png') });
    }
    await button('Connect folder').click();
    await page.getByText('Share your first investigation').waitFor();
    await page.goto(base + '?theme=light#/tickets/ABC-1001');
    await page.locator('#tk-actions').click();
    await page.getByTitle('Share picked sections with your team, redacted').click();
    await button('Bug fix and PR').click();
    check(await button('Share').isDisabled(), 'cannot publish before preview');
    await button('Preview').click();
    await page.getByText('The scan passed').waitFor();
    await button('Share').click();
    await page.getByRole('dialog').waitFor({ state: 'hidden' });
    // A teammate has published an investigation in the same destination.
    const dir = path.join(folder, 'shares', 'ABC-1042', '20260402-1530-team');
    fs.mkdirSync(dir, { recursive: true });
    fs.writeFileSync(path.join(dir, 'README.md'), '<!-- cg-share {"by":"dev2","title":"Protect order processing"} -->\n' +
      '## Findings\n### Root cause\nRedelivery of the callback triggered two notifications.\n### Fix\nStore an idempotency key per event.\n');
    await page.goto(base + '?theme=light#/team');
    await page.locator('.tn-list a').filter({ hasText: 'ABC-1001' }).waitFor();
    await page.getByLabel('Shared by me').check();
    check(await page.locator('.tn-list li').count() === 1, 'only own notes appear');
    await button('Clear filters').click();
    await page.getByRole('searchbox').fill('duplicate webhooks');
    await page.getByRole('searchbox').press('Enter');
    await page.locator('.tn-heading').filter({ hasText: 'match' }).waitFor();
    const match = page.locator('.tn-list a').first();
    check((await match.innerText()).includes('ABC-1042'), 'concepts find a related fix in the note body');
    await page.getByRole('searchbox').fill('idempotency');
    await page.getByRole('searchbox').press('Enter');
    await page.locator('.tn-list p').filter({ hasText: 'idempotency' }).waitFor();
    await page.getByRole('searchbox').blur();
    if (shots) await page.getByText('Shared to team', { exact: true }).waitFor({ state: 'hidden' });
    for (const width of [1280, 768, 390, 320]) {
      await page.setViewportSize({ width, height: 900 });
      check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'team notes fit ' + width);
      if (shots) await page.screenshot({ path: path.join(shots, 'team-notes-' + width + '.png') });
    }
    await match.click();
    await page.locator('.tn-detail .md').filter({ hasText: 'idempotency' }).waitFor();
    await page.getByText('All team notes', { exact: false }).click();
    await button('Refresh').click();
    await page.getByText(/Last checked/).waitFor();
    if (!process.env.CG_UI_DB) {
      await page.goto(base + '#/progress?view=pbc');
      await button('Add outcome').click();
      check((await page.getByLabel('What did you do?').inputValue()).includes('ABC-1001'), 'share opens a collaboration draft');
    }
    check(!errors.length, 'no errors, leaked search terms, AI calls or external requests ' + errors.join(', '));
  } finally {
    await page.close();
  }
};
