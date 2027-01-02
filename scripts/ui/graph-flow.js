// Run by graph_flow.py only, on its temporary synthetic server.
const { chromium } = require('playwright-core');
const assert = require('node:assert/strict');
const [base, shots] = process.argv.slice(2);
async function launch() {
  if (process.env.CG_UI_BROWSER) return chromium.launch({ executablePath: process.env.CG_UI_BROWSER });
  try { return await chromium.launch({ channel:'chrome' }); }
  catch { return chromium.launch({ channel:'msedge' }); }
}
(async () => {
  const browser = await launch();
  const page = await browser.newPage({ viewport:{ width:1440,height:950 }, reducedMotion:'reduce' });
  const errors = [], writes = [];
  page.setDefaultTimeout(10000);
  page.on('pageerror', e => errors.push(e.message));
  page.on('request', r => {
    if (!r.url().startsWith(base)) errors.push(r.url());
    if (r.method() !== 'GET') writes.push(r.url());
  });
  try {
    await page.goto(base + '?theme=dark#/graph?ticket=ABC-1001');
    await page.locator('.egx-inspect').press('Enter');
    await page.locator('.egx-failed').waitFor();
    await page.locator('.egx-scopes summary').first().click();
    assert.equal(await page.locator('.egx-scope').count(), 2);
    await page.locator('.egx-scopes summary').first().click();
    await page.getByRole('button', {name:'Relationships',exact:true}).click();
    await page.locator('.egx-point').first().waitFor();
    await page.getByRole('button',{name:'Fit',exact:true}).click();
    assert.ok(await page.locator('.egx-wire').count() >= 3);
    await page.evaluate(async () => { await document.fonts.ready; window.scrollTo(0,0); });
    if (shots) await page.screenshot({path:require('path').resolve(shots,'graph-live.png'), fullPage:true});
    // Inspect the rendered accessibility tree, including the non-visual equivalent of the SVG.
    const region = page.getByRole('region', {name:'Recorded relationships'});
    const failed = region.getByRole('button', {name:/test run.*failed/i});
    await failed.press('Enter');
    assert.equal(await failed.getAttribute('aria-pressed'), 'true');
    assert.match(await region.locator('.egx-selected').ariaSnapshot(), /failed/);
    await page.keyboard.press('Escape');
    assert.equal(await failed.getAttribute('aria-pressed'), 'false');
    assert.ok(await failed.evaluate(n => n === document.activeElement));
    await region.getByRole('button',{name:'Link list'}).press('Enter');
    const tree = await region.ariaSnapshot();
    assert.match(tree,/listitem/);
    assert.match(tree,/declared/);
    assert.match(tree,/observed/);
    const steps = await region.getByRole('button', { name:/^Add the order filter/ }).allTextContents();
    assert.equal(new Set(steps).size, 2, 'identical plan steps identify their repositories');
    if (shots) require('fs').writeFileSync(require('path').resolve(shots,'graph-links.txt'),tree);
    await page.emulateMedia({forcedColors:'active'});
    await page.setViewportSize({width:640,height:450});
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
    await page.emulateMedia({forcedColors:'none'});
    await page.setViewportSize({width:1440,height:950});
    await page.getByText('Investigate impact',{exact:true}).click();
    await page.getByRole('tab', {name:/^Commits/}).click();
    await page.locator('.egx-row').filter({hasText:'Add the order filter'}).getByRole('button').click();
    await page.getByRole('button', {name:'What could this affect?'}).click();
    await page.getByText('Recorded checks to review',{exact:true}).waitFor();
    await page.getByText('Review suggested links',{exact:true}).click();
    await page.getByRole('button',{name:'Dismiss',exact:true}).first().click();
    await page.reload();
    await page.getByText('Review suggested links',{exact:true}).click();
    await page.getByRole('link',{name:'Review mapping'}).first().click();
    const confirm = page.getByRole('button',{name:'Confirm mapping'});
    await confirm.waitFor();
    assert.equal(writes.length,0);
    await confirm.click();
    await page.getByText(/Mapping recorded/).waitFor();
    assert.equal(writes.length,1);
    assert.deepEqual(errors,[]);
    console.log('Mapped failure, two scopes, reverse impact, dismissal, review and one confirmed save passed');
  } catch (e) {
    console.error(errors, page.url(), (await page.locator('body').innerText()).slice(-1100));
    throw e;
  } finally { await browser.close(); }
})().catch(e => { console.error(e); process.exitCode=1; });
