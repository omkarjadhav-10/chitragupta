// Profile on the synthetic dashboard home. Discovery is never invoked. Restore the personal details after the save.
const fs = require('fs');
const path = require('path');

module.exports = async (browser, base, check, shots) => {
  const ctx = await browser.newContext({ bypassCSP: true, permissions: ['clipboard-read', 'clipboard-write'] });
  const page = await ctx.newPage();
  const errors = [], writes = [];
  page.setDefaultTimeout(8000);
  page.on('pageerror', e => errors.push(e.message));
  page.on('request', r => {
    if (!r.url().startsWith(base) && !/^(data|blob):/.test(r.url())) errors.push('nonlocal request');
    if (r.method() !== 'GET') writes.push(new URL(r.url()).pathname);
  });
  const section = id => page.locator('.view-links a[href$="section=' + id + '"]').click();
  const fits = async label => check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), label + ' fits');
  const shot = async name => {
    if (!shots) return;
    fs.mkdirSync(shots, { recursive: true });
    await page.evaluate(() => document.fonts.ready);
    await page.screenshot({ path: path.join(shots, 'profile-' + name + '.png'), fullPage: true });
  };
  try {
    await page.goto(base + '?theme=dark#/profile');
    await page.locator('#pf-name').waitFor();
    await shot('original');
    check(!(await page.locator('main').innerText()).includes('@acme.test'), 'profile opens masked');
    await page.locator('#pf-role').fill('Backend developer');
    await page.getByRole('button', { name: 'Test first' }).click();
    await page.getByRole('button', { name: 'Small changes' }).click();
    check(await page.locator('#pf-style').inputValue() === 'Start with a failing test. Keep changes small and focused.',
      'working style examples append editable preferences');
    const tech = page.locator('#pf-tech');
    await tech.fill('Python, SQL, python');
    await tech.press('Enter');
    await page.getByRole('button', { name: 'Remove SQL', exact: true }).click();
    await tech.fill('PostgreSQL, TypeScript');
    await page.getByRole('button', { name: 'Show emails and ids' }).click();
    await page.locator('#pfs-primary summary', { hasText: '@acme.test' }).waitFor();
    await section('prefs');
    await page.locator('#pf-minutes').fill('45');
    await page.getByRole('button', { name: 'Every day' }).click();
    check(await page.locator('.daypick input:checked').count() === 7, 'workweek shortcuts select the requested days');
    await section('identity');
    check(!await page.locator('#pfs-primary summary', { hasText: '@acme.test' }).count(), 'switching sections restores masking');
    await page.locator('.pf-about button.primary').click();
    const dialog = page.getByRole('dialog');
    const preview = await dialog.locator('.pf-line').innerText();
    check(!writes.length && /Backend developer/.test(preview) && /Prefers: Python, PostgreSQL, TypeScript\./.test(preview)
      && /Keep changes small/.test(preview) && !preview.includes('@acme.test'), 'review includes the pending tag and working style before a write');
    await dialog.getByRole('button', { name: 'Save these changes' }).click();
    await page.locator('.pf-stack').waitFor();
    check(writes.join() === '/api/settings' && await page.locator('.pf-side .pf-line').innerText() === preview, 'one reviewed save and matching context');
    await page.locator('.pf-side .copy').click();
    check(await page.evaluate(() => navigator.clipboard.readText()) === preview, 'copy uses the saved session context');
    await page.getByLabel('Include my profile when Claude Code starts a session').uncheck();
    await page.locator('.pf-about button.primary').click();
    await dialog.getByText(/Automatic sharing with Claude Code is off/).waitFor();
    await page.keyboard.press('Escape');
    await dialog.waitFor({ state: 'hidden' });
    await tech.fill('x'.repeat(41));
    await page.locator('.pf-about button.primary').click();
    await dialog.getByRole('alert').waitFor();
    check(await dialog.getByRole('button', { name: 'Save these changes' }).isDisabled(), 'invalid technology blocks saving');
    await dialog.getByText('Back to editing').click();
    check((await tech.inputValue()).length === 41 && writes.length === 1, 'the refused value stays editable without a write');
    await page.locator('.pfdirty button').click();
    await section('prefs');
    check(await page.locator('#pf-minutes').inputValue() === '45', 'a profile save preserves the preferences draft');
    await page.locator('.pfdirty button').click();
    await section('scope');
    await page.getByLabel('Only the ones I pick').check();
    const filter = page.getByRole('searchbox', { name: 'Filter repositories' });
    // The database walkthrough supplies a different watched repository.
    await filter.fill(await page.locator('.pfrepos .mono').first().innerText());
    await page.getByText('Select shown', { exact: true }).click();
    await filter.fill('absent');
    check(/0 shown · 1 selected/.test(await page.locator('.pf-filter').innerText()), 'filter preserves selections');
    await filter.clear();
    await page.getByRole('button', { name: 'Edit reason for ABC-1002' }).click();
    check(!!await page.locator('#pf-reason').inputValue(), 'can edit a collaborative ticket reason');
    await page.locator('.pfdirty button').click();

    if (shots) await page.locator('.toast').first().waitFor({ state: 'hidden' });
    for (const [theme, width] of [['dark', 1440], ['light', 390], ['light', 900], ['dark', 320]]) {
      await page.setViewportSize({ width, height: 950 });
      await page.goto(base + '?theme=' + theme + '#/profile');
      await page.locator('#pf-name').waitFor();
      await page.addScriptTag({ path: path.join(__dirname, 'vendor', 'axe.min.js') });
      for (const id of ['identity', 'scope', 'prefs', 'tracking']) {
        if (id !== 'identity') await section(id);
        await page.locator('#pfs-' + id).waitFor();
        const label = [id, theme, width].join('-');
        await fits(label);
        await shot(label);
        if (id === 'identity') {
          for (const part of ['emails', 'accounts', 'suggestions']) await page.locator('#pfs-' + part + ' > summary').click();
          await page.getByText('Add an account by hand').click();
          await fits(label + ' expanded');
        }
        if (width === 390 || width === 1440) {
          const violations = await page.evaluate(async () => (await window.axe.run(document, {
            runOnly: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'],
          })).violations.filter(v => ['serious', 'critical'].includes(v.impact)).map(v => v.id + ' ' + v.nodes[0].target));
          check(!violations.length, label + ' axe ' + (violations.join(', ') || 'clean'));
        }
      }
    }
    await page.evaluate(async () => (await import('/app/lib/core.js')).write('POST', '/api/settings/undo', {}));
    const saved = await (await page.request.get(base + 'api/profile')).json();
    check(!saved.values['profile.working_style'] && saved.values['profile.session_context'], 'undo restores the earlier session preferences');
    check(!errors.length, 'profile script and network errors ' + (errors.join(', ') || 'none'));
  } finally { await ctx.close(); }
};
