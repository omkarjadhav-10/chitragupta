// Companion walkthrough on a synthetic home (scripts/ui/companion.py). Never submits a prompt or runs implementation:
// Generate / Improve run through the backend with a stub caller; the handoff is only copied ("Prepared; not
// submitted"). First the routes the native mod opens (every task view and section, the new-task and another-repository
// forms, Updates with 50 alerts paged ten at a time, its ticket filter and alert links, Refresh and a failed refresh),
// each with zero write requests. Then every width and theme: planner stages, task views, Updates, no root overflow, axe
// serious/critical, no console errors, no request leaving 127.0.0.1. Light 1280: the full action walkthrough. Plus a
// keyboard pass.
const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright-core');
const [base, shots] = process.argv.slice(2);
let ok = 0, fail = 0;
function check(cond, what) { if (cond) { ok++; console.log('ok   ' + what); } else { fail++; console.log('FAIL ' + what); } }

async function overflow(page) { return page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1); }
async function axe(page) {
  await page.addScriptTag({ content: fs.readFileSync(path.join(__dirname, 'vendor', 'axe.min.js'), 'utf8') });
  return page.evaluate(async () => (await axe.run()).violations.filter((v) => ['serious', 'critical'].includes(v.impact)).map((v) => v.id + ' (' + v.nodes.length + ')'));
}
async function waitStatus(page, re, ms = 15000) { await page.waitForFunction((src) => new RegExp(src).test(document.querySelector('p.cmp-status').textContent), re.source, { timeout: ms }); }
async function waitText(page, sel, re, ms = 15000) {
  await page.waitForFunction(([s, src]) => { const el = document.querySelector(s); return !!el && new RegExp(src).test(el.innerText); }, [sel, re.source], { timeout: ms });
}
async function pickTask(page, key) {
  const pick = page.locator('.cmp-pick', { hasText: key }).first();
  if (!(await pick.isVisible())) await page.getByRole('button', { name: 'Change task', exact: true }).click();
  await page.locator('.cmp-pick').first().waitFor({ timeout: 15000 });
  const more = page.getByRole('button', { name: /^Show more tasks/ });  // the list starts with eight
  if (!(await pick.count()) && await more.count()) await more.click();
  await pick.click();
  await page.locator('#cmp-task-h, #cmp-new-h').first().waitFor({ timeout: 15000 });
}
async function openTab(page, name) { await page.getByRole('tab', { name, exact: true }).click(); }
// Where keyboard focus is: inside which data-section, on which element.
async function focusIn(page, sec) {
  return page.evaluate((s) => { const el = document.activeElement; return !!el && el !== document.body && !!el.closest('[data-section="' + s + '"]'); }, sec);
}
async function waitFocus(page, sec, ms = 15000) {
  try { await page.waitForFunction((s) => { const el = document.activeElement; return !!el && !!el.closest('[data-section="' + s + '"]'); }, sec, { timeout: ms }); return true; } catch (_) { return false; }
}
// A full page load of a route, as when the native mod opens a new browser tab.
async function open(page, hash) { await page.goto('about:blank'); await page.goto(base + hash); }
async function newPage(browser, width, theme) {
  const context = await browser.newContext({ viewport: { width, height: 1000 }, colorScheme: theme, bypassCSP: true });
  await context.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: base.replace(/\/$/, '') });
  const page = await context.newPage();
  const log = { errors: [], writes: [], reads: [] };
  page.on('pageerror', (e) => log.errors.push(e.message));
  page.on('console', (m) => { if (m.type() === 'error') log.errors.push(m.text()); });
  page.on('request', (r) => {
    if (!r.url().startsWith(base) && !/^(data|blob|about):/.test(r.url())) external.push(r.url());
    if (!['GET', 'HEAD'].includes(r.method())) log.writes.push(r.method() + ' ' + r.url());
    else if (r.url().includes('/api/companion')) log.reads.push(r.url());
  });
  return { context, page, log };
}
const external = [];
async function workflowOf(page, key) {
  return page.evaluate(async (k) => (await (await fetch('/api/companion?operation=snapshot&ticket=' + k)).json()).context.workflow, key);
}
async function approve(page) {
  await page.locator('.cmp-choices input[type=checkbox]').check();
  await page.getByRole('button', { name: 'Prepare coding handoff', exact: true }).click();
  await page.getByRole('button', { name: 'Copy approved handoff', exact: true }).waitFor({ timeout: 15000 });
}

// A plan an earlier version saved with a blank and an unlinked step: blocked, repaired by hand, saved, approved. Free.
async function repairPlan(browser) {
  const tag = 'plan repair 390';
  const { context, page, log } = await newPage(browser, 390, 'light');
  await page.goto(base + '#/companion');
  await page.locator('#cmp-planner-h').waitFor();
  const w = await workflowOf(page, 'ABC-1009');
  await open(page, '#/companion?w=' + w + '&view=review&section=approval');
  await page.locator('#cmp-ch-h').waitFor();
  const why = await page.locator('.cmp-choices').innerText();
  check(/Step prepare has no text/.test(why), tag + ': Review names the blank step and its repair');
  await page.locator('.cmp-choices input[type=checkbox]').isDisabled().then((x) => check(x, tag + ': the plan cannot be approved'));
  await openTab(page, 'Plan');
  await page.getByRole('button', { name: 'Edit a new version', exact: true }).click();
  const blank = page.getByLabel('What step prepare does', { exact: true });
  await blank.waitFor({ timeout: 15000 });
  check(await page.locator('[data-section="steps"] fieldset').count() === 4, tag + ': the editor lists every step');
  await page.getByLabel('Plan text', { exact: true }).fill('My own words, kept through a refusal.');
  await page.getByRole('button', { name: 'Save new plan version', exact: true }).click();
  const alert = page.locator('#cmp-steps-refused');
  await alert.waitFor({ timeout: 15000 });
  check(/Step prepare has no text/.test(await alert.innerText()) && await blank.getAttribute('aria-invalid') === 'true'
    && await page.getByLabel('Plan text', { exact: true }).inputValue() === 'My own words, kept through a refusal.', tag + ': a refused save names the step beside the steps and keeps the text');
  await blank.focus();
  await page.keyboard.type('Move the query into one place');
  for (let i = 0; i < 3; i++) await page.keyboard.press('Tab');  // past AC-1 and AC-2 to the reason
  check(await page.evaluate(() => document.activeElement.id) === 'cmp-step-prepare-why', tag + ': Tab goes from the text over the criteria to the supporting reason');
  await page.keyboard.type('The filter reads it from there');
  await page.getByRole('button', { name: 'Remove step tidy', exact: true }).focus();
  await page.keyboard.press('Enter');
  check(await page.locator('[data-section="steps"] fieldset').count() === 3 && await page.waitForFunction(() => document.activeElement.id === 'cmp-step-build').then(() => true, () => false),
    tag + ': a step is removed by keyboard and focus moves to its neighbour');
  await page.locator('fieldset', { hasText: 'Step build' }).getByText('AC-2', { exact: false }).click();
  check(!await overflow(page), tag + ': the step editor has no horizontal scroll');
  const v = await axe(page);
  check(!v.length, tag + ': the step editor passes axe' + (v.length ? ': ' + v.join(', ') : ''));
  if (shots) await page.screenshot({ path: path.join(shots, 'plan-steps-390.png'), fullPage: true });
  await page.getByRole('button', { name: 'Save new plan version', exact: true }).click();
  await waitStatus(page, /Saved/);
  const saved = await page.evaluate(async (id) => (await (await fetch('/api/companion?operation=editor&workflow=' + id)).json()).plan, w);
  check(saved.steps.map((s) => s.id).join() === 'prepare,build,check' && saved.steps[0].supporting === 'The filter reads it from there' && !('supporting' in saved.steps[1])
    && saved.steps[1].criteria.join() === 'ac1,ac2' && saved.steps[1].depends_on.join() === 'prepare' && saved.assumptions.join() === 'One warehouse only', tag + ': the new version holds the repaired steps and everything else of the old one');
  await openTab(page, 'Review');
  await page.locator('#cmp-ch-h').waitFor();
  await approve(page);
  const jobs = await page.evaluate(async (id) => (await (await fetch('/api/companion?operation=jobs&workflow=' + id)).json()).total, w);
  check(jobs === 0, tag + ': the repaired plan is approved without one model call');
  check(!log.errors.filter((e) => !/status of 400/.test(e)).length, tag + ': no console errors' + (log.errors.length ? ': ' + log.errors.slice(0, 2).join(' | ') : ''));
  await context.close();
}

// The copy: what was reviewed, whole and current, in one clipboard write; or nothing, and the page says why.
async function approvedCopy(browser) {
  const tag = 'approved copy';
  const { context, page, log } = await newPage(browser, 1280, 'light');
  await page.addInitScript(() => {
    if (!navigator.clipboard) return;  // about:blank
    const real = navigator.clipboard.writeText.bind(navigator.clipboard), run = document.execCommand.bind(document);
    window.clip = { writes: [], deny: false };
    navigator.clipboard.writeText = (t) => { window.clip.writes.push(t); return window.clip.deny ? Promise.reject(new DOMException('no', 'NotAllowedError')) : real(t); };
    document.execCommand = (c, ...a) => (c === 'copy' && window.clip.deny ? false : run(c, ...a));
  });
  await page.goto(base + '#/companion');
  await page.locator('#cmp-planner-h').waitFor();
  const w = await workflowOf(page, 'ABC-1010');
  await open(page, '#/companion?w=' + w + '&view=review&section=approval');
  await page.locator('#cmp-ch-h').waitFor();
  await page.getByText('Read the exact text this approval covers', { exact: true }).click();
  const pre = page.locator('pre[aria-label="Text this approval covers"]');
  await pre.waitFor({ timeout: 15000 });
  const reviewed = await pre.evaluate((el) => el.textContent);
  await approve(page);
  const status = () => page.locator('p.cmp-status').innerText();
  const writes = () => page.evaluate(() => window.clip.writes.length);
  const button = page.locator('.cmp-handoff [data-section="copy"] .btn.primary');
  const handoffs = () => log.reads.filter((u) => /operation=handoff/.test(u) && /fresh=/.test(u)).length;
  const posts = log.writes.length;
  let t = Date.now(), before = handoffs();
  await button.dblclick();
  await waitStatus(page, /ABC-1010: Approved handoff copied/);
  const ms = Date.now() - t;
  const got = await page.evaluate(() => window.clip.writes[0]), os = await page.evaluate(() => navigator.clipboard.readText());
  check(await writes() === 1, tag + ': a double click makes one clipboard call');
  check(got.endsWith(reviewed) && got.startsWith('CHITRAGUPTA HANDOFF') && got.length > 65536, tag + ': the copy is exactly the reviewed text behind its short head (' + got.length + ' UTF-16 units)');
  check(os.replace(/\r\n/g, '\n') === got.replace(/\r\n/g, '\n'), tag + ': the OS clipboard holds the same text');
  const pages = handoffs() - before;
  check(pages >= 3, tag + ': ' + pages + ' reads for one press (every page and one last check), ' + ms + ' ms');
  // denied, then one more click
  await page.evaluate(() => { window.clip.deny = true; });
  await button.click();
  await waitStatus(page, /The browser refused the clipboard\. Nothing was copied/);
  check(/Copy now/.test(await button.innerText()), tag + ': a refused clipboard offers Copy now and claims nothing');
  await page.evaluate(() => { window.clip.deny = false; });
  before = handoffs();
  await button.click();
  await waitStatus(page, /Approved handoff copied/);
  check(handoffs() - before === 1, tag + ': Copy now checks the approval once more, then copies');
  // stop, and leave, while the pages are on their way
  let n = await writes();
  await page.route('**/api/companion?operation=handoff*fresh=*', async (r) => { await new Promise((f) => setTimeout(f, 700)); await r.continue().catch(() => {}); });
  await button.click();
  await page.getByRole('button', { name: 'Stop copying', exact: true }).click();
  check(/Copying stopped\. Nothing was copied/.test(await status()), tag + ': Stop copying says so');
  await button.click();
  await openTab(page, 'Overview');
  await page.waitForTimeout(4000);
  check(await writes() === n && !/copied\. Prepared/.test(await status()), tag + ': neither a stopped copy nor one left behind reaches the clipboard');
  await page.unroute('**/api/companion?operation=handoff*fresh=*');
  // read at approval, clicked at minute six
  await openTab(page, 'Handoff');
  await button.waitFor();
  fs.writeFileSync(process.env.CG_UI_LATER, '');
  try {
    await button.click();
    await waitStatus(page, /Nothing was copied: approval expired/);
    check(await writes() === n, tag + ': an approval that expired behind an open page is not copied');
    const again = page.getByRole('button', { name: 'Review and approve again', exact: true });
    await again.waitFor({ timeout: 15000 });
    check(await page.locator('pre[aria-label="Approved handoff packet"], pre[aria-label="Handoff ready to copy"]').count() === 0, tag + ': the expired text is gone from the page');
    if (shots) await page.screenshot({ path: path.join(shots, 'handoff-expired.png') });
    t = Date.now();
    await again.click();
    await page.locator('.cmp-choices input[type=checkbox]').waitFor();
    await approve(page);
    await button.click();
    await waitStatus(page, /Approved handoff copied/);
    check(await writes() === n + 1, tag + ': one new review makes it copyable again (' + (Date.now() - t) + ' ms for the script, not a person)');
  } finally { fs.rmSync(process.env.CG_UI_LATER, { force: true }); }
  check(log.writes.length - posts === 1, tag + ': copying sends nothing to the server; the only change was the new approval');
  check(!log.errors.length, tag + ': no console errors' + (log.errors.length ? ': ' + log.errors.slice(0, 2).join(' | ') : ''));
  await context.close();
}

async function main() {
  let browser = process.env.CG_UI_BROWSER && await chromium.launch({ executablePath: process.env.CG_UI_BROWSER });
  for (const channel of ['chrome', 'msedge']) {
    if (browser) break;
    try { browser = await chromium.launch({ channel }); break; } catch (_) { /* try the next installed browser */ }
  }
  if (!browser) throw new Error('No installed Chrome or Edge');
  fs.mkdirSync(shots, { recursive: true });
  try {
    await repairPlan(browser);
    await approvedCopy(browser);
    await routes(browser);
    for (const theme of ['light', 'dark']) for (const width of [390, 768, 900, 1280, 1440]) {
      // bypassCSP only so the vendored axe script can be injected; the general check.js runs under the real CSP
      const { context, page, log } = await newPage(browser, width, theme);
      const tag = theme + ' ' + width;
      await page.goto(base + '#/companion');
      await page.locator('#cmp-planner-h').waitFor();
      await page.evaluate((t) => document.documentElement.setAttribute('data-theme', t), theme);
      const text = await page.locator('.cmp-planner').innerText();
      check(['New', 'Planned', 'In development', 'Paused', 'Testing', 'PR review'].every((g) => text.includes(g)), tag + ': planner shows every open stage group');
      check(/Show closed \(1\)/.test(text), tag + ': closed tasks are collapsed');
      check(await page.locator('.cmp-task-details[open]').count() === 0, tag + ': task details start collapsed');
      await page.locator('.cmp-task-details summary').first().click();
      check(await page.locator('.cmp-task-details[open]').count() === 1, tag + ': task details expand on request');
      await page.locator('#cmp-filter').fill('no-such-task');
      check(await page.getByText('No matching loaded tasks', { exact: true }).isVisible(), tag + ': unmatched search has a recovery message');
      await page.getByRole('button', { name: 'Clear search', exact: true }).click();
      check(await page.locator('#cmp-filter').inputValue() === '' && await page.locator('.cmp-pick').count() > 0, tag + ': clear restores tasks');
      await page.locator('#cmp-filter').fill('ABC-1001');
      check(await page.locator('.cmp-pick').count() === 1, tag + ': ticket search narrows tasks');
      await page.locator('#cmp-filter').press('Escape');
      check(await page.locator('#cmp-filter').inputValue() === '', tag + ': Escape resets search');
      const updates = page.getByRole('link', { name: /^Updates \(\d+\)$/ });
      check(await updates.count() === 1 && await updates.getAttribute('href') === '#/companion?view=updates'
        && !await page.locator('.cmp-att-item').count(), tag + ': one Updates link carries the active alert count');
      await page.locator('.cmp-focus details.more > summary').click();
      const sum = await page.locator('.cmp-focus details.more p').first().innerText();
      const conn = await page.locator('.cmp-focus .cmp-sources li').evaluateAll((els) => els.filter((e) => /: Connected/.test(e.textContent)).length);
      check(/unavailable/.test(sum) && +((/(\d+) current/.exec(sum) || [0, 0])[1]) === conn, tag + ': the sources summary counts Unavailable as such; only Connected is current');
      await pickTask(page, 'ABC-1001');
      check(await page.getByRole('tab', { name: 'Review', exact: true }).count() === 1 && await page.getByRole('tab', { name: 'Jev Review' }).count() === 0, tag + ': task views open; the tab is Review');
      check(!(await page.locator('#cmp-side').isVisible()) && await page.getByRole('button', { name: 'Change task', exact: true }).count() === 1, tag + ': the planner collapses behind Change task while a task is open');
      await openTab(page, 'Review');
      await page.locator('#cmp-ch-h').waitFor();
      const review = await page.locator('.cmp-review').innerText();
      check(review.includes('Gemini Decision 1') && review.includes('gemini.call_usd'), tag + ': Gemini setup appears alongside Jev');
      check(review.includes('Evaluation unavailable'), tag + ': honest Evaluation unavailable state');
      check(await page.getByRole('button', { name: 'Improve Plan', exact: true }).count() === 1 && await page.getByRole('button', { name: 'Prepare coding handoff', exact: true }).count() === 1, tag + ': Improve Plan and Prepare coding handoff both visible');
      check(await page.getByRole('button', { name: 'Request evaluation' }).count() === 0, tag + ': no actionable Request evaluation while the evaluator is unavailable');
      check(await page.locator('.cmp-choice.rec').count() === 1, tag + ': exactly one recommendation');
      check(!(await overflow(page)), tag + ': no root horizontal overflow');
      const v = await axe(page);
      check(v.length === 0, tag + ': no serious/critical axe violations ' + v.join(', '));
      await page.screenshot({ path: path.join(shots, 'companion-' + theme + '-' + width + '.png'), fullPage: true });
      // Updates at this width
      await page.goto(base + '#/companion?view=updates');
      await page.locator('.cmp-range, .cmp-up-none').first().waitFor({ timeout: 15000 });
      check(!(await overflow(page)), tag + ': Updates has no root horizontal overflow');
      const vu = await axe(page);
      check(vu.length === 0, tag + ': Updates has no serious/critical axe violations ' + vu.join(', '));
      await page.screenshot({ path: path.join(shots, 'updates-' + theme + '-' + width + '.png'), fullPage: true });
      check(log.writes.length === 0, tag + ': loading and switching views made no write request ' + log.writes.slice(0, 2).join('; '));
      await page.goto(base + '#/companion');
      await page.locator('#cmp-planner-h').waitFor();
      if (theme === 'light' && width === 1280) await walkthrough(page, tag);
      if (theme === 'dark' && width === 390) await keyboard(page, tag);
      check(log.errors.length === 0, tag + ': no console errors ' + log.errors.slice(0, 3).join('; '));
      await context.close();
    }
  } finally { await browser.close(); }
  check(external.length === 0, 'zero off-machine requests ' + external.slice(0, 3).join(', '));
  console.log('\n' + ok + ' ok, ' + fail + ' failed');
  if (fail) process.exitCode = 1;
}

// ------------------------------------------------------------------ the routes the native mod opens (no writes)
async function routes(browser) {
  const { context, page, log } = await newPage(browser, 1280, 'light');
  const tag = 'routes';
  await page.goto(base + '#/companion');
  await page.locator('#cmp-planner-h').waitFor();
  const W = await page.evaluate(async () => {
    const j = await (await fetch('/api/companion?operation=planner', { headers: { Accept: 'application/json' } })).json();
    const out = {}; j.items.forEach((c) => { if (c.workflow) out[c.ticket] = c.workflow; }); return out;
  });
  check(['ABC-1001', 'ABC-1002', 'ABC-1004', 'ABC-1005', 'ABC-1006'].every((k) => W[k]), tag + ': fixture workflows found');
  await open(page, '#/tickets?q=ABC-1006');
  const review = page.getByRole('link', { name: 'Review checks', exact: true });
  await review.waitFor();
  check(await review.getAttribute('href') === '#/tickets/ABC-1006?tab=plan&w=' + W['ABC-1006'] + '&view=verify&section=ledger',
    tag + ': Tickets points to the saved task and its requirement ledger');
  await page.locator('.tk-next summary').click();
  check((await page.locator('td.tk-next').innerText()).includes('Open the task to see what is proven'),
    tag + ': the list explains where proof is checked');
  await review.click();
  check(await waitFocus(page, 'ledger') && !log.writes.length, tag + ': the ticket action focuses the ledger without a write');
  const selected = async (name) => (await page.getByRole('tab', { name, exact: true }).getAttribute('aria-selected')) === 'true';
  const opened = [];
  page.on('request', req => {
    const url = new URL(req.url());
    if (url.pathname === '/api/companion') opened.push(url.searchParams.get('operation'));
  });
  // an old URL without `view` still opens Overview, focused on the task
  await open(page, '#/companion?w=' + W['ABC-1001']);
  await page.locator('#cmp-task-h').waitFor({ timeout: 15000 });
  await page.waitForFunction(() => document.activeElement && document.activeElement.id === 'cmp-task-h', null, { timeout: 15000 }).catch(() => {});
  check(opened.includes('detail') && opened.includes('changes')
    && !opened.some(op => ['planner', 'review', 'jobs', 'verification', 'handoff', 'drafts'].includes(op)),
    tag + ': opening Overview skips the planner and unrelated tab reads');
  check(await selected('Overview'), tag + ': an old task URL opens the Overview tab');
  check(await page.evaluate(() => document.activeElement && document.activeElement.id === 'cmp-task-h'), tag + ': and focuses the task, not the planner');
  check(await page.locator('#cmp-side').isHidden(), tag + ': the planner is collapsed behind Change task');
  check(await page.locator('#cmp-side .skeleton, #cmp-side .cmp-pick').count() === 0,
    tag + ': a task link leaves no hidden planner loading state or rows');
  check((await page.getByRole('tab').allInnerTexts()).join('|') === 'Overview|Plan|Review|Evidence|Handoff', tag + ': visible tab labels Overview, Plan, Review, Evidence, Handoff');
  check(await page.getByRole('button', { name: 'Refresh saved data', exact: true }).count() === 1 && await page.getByRole('button', { name: 'Reload cached view' }).count() === 0, tag + ': Refresh saved data replaces Reload cached view');
  await page.getByRole('button', { name: 'Change task', exact: true }).click();
  await page.locator('#cmp-planner-h').waitFor();
  check(await page.locator('#cmp-planner-h').isVisible() && (await page.getByRole('button', { name: 'Hide task list' }).getAttribute('aria-expanded')) === 'true', tag + ': Change task reveals the planner');
  await page.getByRole('button', { name: 'Hide task list' }).click();
  check(await page.locator('#cmp-side .skeleton, #cmp-side .cmp-pick').count() === 0,
    tag + ': closing the planner removes its rows and loading indicators');
  // every view and section lands focused, without reselecting the task
  const lands = [
    ['ABC-1001', 'resume', 'changes', 'Overview'], ['ABC-1001', 'resume', 'context', 'Overview'], ['ABC-1004', 'resume', 'actions', 'Overview'],
    ['ABC-1001', 'resume', 'recovery', 'Overview'],
    ['ABC-1001', 'plan', 'requirements', 'Plan'], ['ABC-1001', 'plan', 'versions', 'Plan'], ['ABC-1001', 'plan', 'job', 'Plan'], ['ABC-1001', 'plan', 'manual', 'Plan'],
    ['ABC-1001', 'review', 'manual_assessment', 'Review'], ['ABC-1001', 'review', 'approval', 'Review'],
    ['ABC-1001', 'verify', 'ledger', 'Evidence'], ['ABC-1006', 'verify', 'observation', 'Evidence'],
    ['ABC-1001', 'handoff', 'drafts', 'Handoff'], ['ABC-1001', 'handoff', 'outcome', null]];
  for (const [key, view, sec, label] of lands) {
    const before = log.writes.length;
    await open(page, '#/companion?w=' + W[key] + '&view=' + view + '&section=' + sec);
    await page.locator('#cmp-task-h').waitFor({ timeout: 15000 });
    const landed = await waitFocus(page, sec, 8000);
    if (label) {
      check(await selected(label), tag + ': view=' + view + ' selects the ' + label + ' tab (' + key + ')');
      check(landed, tag + ': section=' + sec + ' is focused (' + key + ')');
    } else {
      // a section this stage does not show: the tab opens and says so; nothing is invented
      await waitStatus(page, /not shown at its current stage/).catch(() => {});
      check(await selected('Handoff') && /not shown at its current stage/.test(await page.locator('p.cmp-status').innerText()), tag + ': a section the stage does not show is reported, not faked (' + sec + ')');
    }
    if (sec === 'requirements') check(await page.locator('details[data-section="requirements"]').evaluate((el) => el.open), tag + ': the Requirements disclosure opens');
    if (sec === 'manual_assessment') check(await page.locator('[data-section="manual_assessment"] details').evaluate((el) => el.open), tag + ': the manual assessment form opens');
    if (sec === 'observation') check(await page.locator('details[data-section="observation"]').evaluate((el) => el.open), tag + ': the acceptance observation form opens');
    check(log.writes.length === before, tag + ': landing on ' + view + '/' + sec + ' made no write request');
  }
  // a new workflow's Plan view focuses the free manual path; Generate with Claude shows its budget
  await open(page, '#/companion?w=' + W['ABC-1002'] + '&view=plan');
  await page.locator('#cmp-gen-h').waitFor({ timeout: 15000 });
  await page.waitForFunction(() => document.activeElement && document.activeElement.textContent === 'Write a plan manually', null, { timeout: 8000 }).catch(() => {});
  check(await page.evaluate(() => document.activeElement && document.activeElement.textContent === 'Write a plan manually'), tag + ': a new task\'s Plan view focuses Write a plan manually');
  const gen = await page.locator('.cmp-plan').innerText();
  check(await page.getByRole('button', { name: 'Generate with Claude', exact: true }).count() === 1 && /Up to \$/.test(gen), tag + ': Generate with Claude is offered with its budget ceiling');
  check(await page.getByRole('button', { name: 'Generate Plan' }).count() === 0, tag + ': no Generate Plan label remains');
  // Review: Prepare coding handoff and the honest evaluator state
  await open(page, '#/companion?w=' + W['ABC-1001'] + '&view=review');
  await page.locator('#cmp-ch-h').waitFor({ timeout: 15000 });
  const rv = await page.locator('.cmp-review').innerText();
  check(/Automated evaluation unavailable/.test(rv) && /Nothing is submitted or run\./.test(rv), tag + ': Review shows the unavailable reason and says nothing is submitted or run');
  check(await page.getByRole('button', { name: 'Execute Plan' }).count() === 0, tag + ': no Execute Plan label remains');
  // the ticket routes: the baseline form, and the another-repository form (never an automatic attempt)
  await open(page, '#/companion?ticket=ABC-1003');
  await page.locator('#cmp-new-h').waitFor({ timeout: 15000 });
  await page.waitForFunction(() => document.activeElement && document.activeElement.id === 'cmp-new-h', null, { timeout: 8000 }).catch(() => {});
  check(/confirm the requirement baseline/.test(await page.locator('#cmp-new-h').innerText()) && await page.evaluate(() => document.activeElement.id === 'cmp-new-h'), tag + ': ?ticket= lands on the focused baseline form');
  await open(page, '#/companion?ticket=ABC-1001&new_attempt=1');
  await page.locator('#cmp-new-h').waitFor({ timeout: 15000 });
  await page.waitForTimeout(800);
  check(/another repository/.test(await page.locator('#cmp-new-h').innerText()), tag + ': new_attempt=1 reveals the another-repository form');
  check(!/[?&]w=/.test(await page.evaluate(() => location.hash)) && await page.locator('#cmp-task-h').count() === 0, tag + ': new_attempt=1 never selects the existing attempt');
  check(/Existing attempts of ABC-1001/.test(await page.locator('.cmp-main').innerText()), tag + ': the existing attempt is listed, unchanged');
  check(log.writes.length === 0, tag + ': ticket routes made no write request');

  // Updates: 50 recorded alerts, ten a page
  await open(page, '#/companion?view=updates');
  await page.locator('.cmp-range').waitFor({ timeout: 15000 });
  const up = await page.locator('.cmp-updates').innerText();
  check(/Alerts across your tasks/.test(up) && /50 active alerts/.test(up) && /Recorded alerts only; some sources may be missing\./.test(up), tag + ': Updates heading, 50 active alerts and the coverage line');
  check(/Showing 1–10 of 50/.test(up), tag + ': Showing 1–10 of 50');
  const seen = new Set(); let pagesOk = true;
  for (let i = 0; i < 5; i++) {
    const ids = await page.locator('[data-alert]').evaluateAll((els) => els.map((e) => e.getAttribute('data-alert')));
    if (ids.length !== 10) pagesOk = false;
    ids.forEach((x) => seen.add(x));
    check(new RegExp('Showing ' + (i * 10 + 1) + '–' + (i * 10 + 10) + ' of 50').test(await page.locator('.cmp-range').innerText()), tag + ': page ' + (i + 1) + ' shows ' + (i * 10 + 1) + '–' + (i * 10 + 10));
    if (i < 4) {
      const want = 'Showing ' + (i * 10 + 11) + '–';
      await page.getByRole('button', { name: 'Next', exact: true }).click();
      await page.waitForFunction((w) => document.querySelector('.cmp-range') && document.querySelector('.cmp-range').innerText.startsWith(w), want, { timeout: 15000 });
    }
  }
  check(pagesOk && seen.size === 50, tag + ': every ten-row page is reachable and the 50 rows are unique (' + seen.size + ')');
  check(await page.getByRole('button', { name: 'Next', exact: true }).isDisabled(), tag + ': Next stops at the last page');
  await page.getByRole('button', { name: 'Previous', exact: true }).click();
  await waitText(page, '.cmp-range', /Showing 31–40 of 50/);
  check(true, tag + ': Previous returns to 31–40');
  check(!/Everything is fine/i.test(await page.locator('.cmp-main').innerText()), tag + ': no reassurance copy');
  // source status: below the list, counted by state, never current
  const src = await page.locator('.cmp-srcs').innerText();
  const connected = await page.locator('.cmp-srcs .cmp-sources li').evaluateAll((els) => els.filter((e) => /: Connected/.test(e.innerText)).length);
  const cur = /(\d+) current/.exec(await page.locator('.cmp-srcs .sub').innerText());
  check(/Source status/.test(src) && /unavailable/.test(await page.locator('.cmp-srcs .sub').innerText()) && (cur ? +cur[1] : 0) === connected, tag + ': Source status counts only Connected as current (' + (cur ? cur[1] : 0) + ' = ' + connected + ')');
  // the ticket filter is a filter, never the selected task
  const snapReads = log.reads.length;
  await open(page, '#/companion?view=updates&filter_ticket=ABC-1002');
  await page.locator('.cmp-range').waitFor({ timeout: 15000 });
  const fu = await page.locator('.cmp-updates').innerText();
  check(/This ticket \(ABC-1002\)/.test(fu) && await page.getByLabel('This ticket (ABC-1002)').isChecked(), tag + ': filter_ticket offers This ticket, selected');
  check(/ABC-1002 only: 23 active/.test(fu) && /50 active alerts/.test(fu), tag + ': the filtered count is labelled separately from the profile total');
  check(/Showing 1–10 of 23/.test(fu), tag + ': the filtered list pages its own 23');
  const reads = log.reads.slice(snapReads).filter((u) => /operation=snapshot/.test(u));
  check(reads.length > 0 && reads.every((u) => !/ticket=ABC-1002/.test(u)) && !/[?&](w|ticket)=/.test(await page.evaluate(() => location.hash)), tag + ': the filter ticket never becomes the selected task');
  check(await page.locator('.cmp-card.on').count() === 0 && await page.locator('#cmp-task-h').count() === 0, tag + ': no task is shown as selected');
  await page.getByLabel('All tasks').check();
  await waitText(page, '.cmp-range', /Showing 1–10 of 50/);
  check(true, tag + ': All tasks returns to the full 50');
  // an alert link pages forward to its row and focuses it; a gone alert says so
  await open(page, '#/companion?view=updates&alert=alert:ABC-1006:behind:svc-23');
  await page.locator('.cmp-att-item.hl').waitFor({ timeout: 15000 });
  await page.waitForTimeout(300);
  check(await page.evaluate(() => document.activeElement && document.activeElement.getAttribute('data-alert')) === 'alert:ABC-1006:behind:svc-23', tag + ': alert= highlights and focuses its row');
  check(/Showing 41–50 of 50/.test(await page.locator('.cmp-range').innerText()), tag + ': it paged forward to Showing 41–50 of 50');
  await open(page, '#/companion?view=updates&alert=alert:ABC-1001:behind:gone');
  await page.locator('.cmp-range').waitFor({ timeout: 15000 });
  await waitText(page, '.cmp-updates', /no longer active/);
  check(/Showing 1–10 of 50/.test(await page.locator('.cmp-range').innerText()), tag + ': a gone alert says it is no longer active and shows page 1');
  check(log.writes.length === 0, tag + ': Updates loads, paging and filters made no write request');
  // refresh: a cached read, focus kept; a failed refresh keeps the earlier view and offers Retry
  await open(page, '#/companion?w=' + W['ABC-1001'] + '&view=plan');
  await page.locator('#cmp-vers-h').waitFor({ timeout: 15000 });
  const refreshBtn = page.getByRole('button', { name: 'Refresh saved data', exact: true });
  await refreshBtn.focus();
  await page.keyboard.press('Enter');
  await waitStatus(page, /Saved data reloaded\. External sources were not checked\./);
  check(await page.evaluate(() => document.activeElement && document.activeElement.textContent === 'Refresh saved data'), tag + ': Refresh keeps keyboard focus');
  const failing = (u) => u.pathname === '/api/companion' && u.searchParams.get('operation') === 'snapshot';
  await page.route(failing, (r) => r.fulfill({ status: 500, contentType: 'application/json', body: '{"error":"synthetic failure"}' }));
  await refreshBtn.click();
  await waitStatus(page, /Showing an earlier saved view\. Could not reload\./);
  check(await page.locator('#cmp-vers-h').isVisible() && await page.getByRole('button', { name: 'Retry', exact: true }).count() === 1, tag + ': a failed refresh keeps the cached sections and offers Retry');
  await page.unroute(failing);
  await page.getByRole('button', { name: 'Retry', exact: true }).click();
  await waitStatus(page, /Saved data reloaded/);
  check(true, tag + ': Retry reloads');
  check(log.writes.length === 0, tag + ': refreshing made no write request ' + log.writes.slice(0, 2).join('; '));
  check(log.errors.filter((e) => !/500/.test(e)).length === 0, tag + ': no console errors ' + log.errors.slice(0, 3).join('; '));
  await context.close();
}

// ------------------------------------------------------------------ actions (light 1280)
async function walkthrough(page, tag) {
  const m = page.locator('.cmp-main');
  const shot = (n) => page.screenshot({ path: path.join(shots, 'walk-' + n + '.png'), fullPage: true });
  const refresh = async () => {  // the snapshot answer arrives after "Reading saved data…" has replaced the last notice
    await Promise.all([page.waitForResponse((r) => r.url().includes('operation=snapshot')), page.getByRole('button', { name: 'Refresh saved data', exact: true }).click()]);
    await waitStatus(page, /Saved data reloaded|Could not reload/);
  };
  // 1. new task: proposed baseline -> confirm -> its Plan view, Write a plan manually focused
  await pickTask(page, 'ABC-1003');
  await page.locator('#cmp-new-h').waitFor();
  const prop = await page.locator('.cmp-main').innerText();
  check(/Proposed criteria/.test(prop) && /A badge shows the active filter/.test(prop), tag + ': new task shows the proposed Jira baseline');
  await shot('1-new-task');
  await m.getByRole('button', { name: 'Confirm baseline', exact: true }).click();
  await page.locator('#cmp-task-h').waitFor({ timeout: 15000 });
  check((await page.locator('#cmp-task-h').innerText()).includes('ABC-1003'), tag + ': confirming creates the task workflow');
  await page.waitForFunction(() => document.activeElement && document.activeElement.textContent === 'Write a plan manually', null, { timeout: 10000 }).catch(() => {});
  check((await page.getByRole('tab', { name: 'Plan', exact: true }).getAttribute('aria-selected')) === 'true' && await page.evaluate(() => document.activeElement.textContent === 'Write a plan manually'),
    tag + ': the saved baseline opens Plan with Write a plan manually focused');
  // 1b. Generate times out once (stub): outcome unknown; a retry needs the acknowledgement and shows the budget
  await m.getByRole('button', { name: 'Generate with Claude', exact: true }).click();
  await waitStatus(page, /Queued|Already running/);
  await page.waitForTimeout(2500);
  await refresh();
  await m.locator('.cmp-retry-job').waitFor({ timeout: 15000 });
  const rj = await m.locator('.cmp-retry-job').innerText();
  check(/Outcome unknown/.test(rj) && /Budget: /.test(rj) && /Nothing is retried automatically/.test(rj), tag + ': an outcome-unknown job offers an explicit retry with the budget');
  const retry = m.getByRole('button', { name: 'Retry: Generate with Claude', exact: true });
  check(await retry.isDisabled(), tag + ': Retry stays disabled until the duplicate-cost acknowledgement is ticked');
  await refresh();
  check(await m.locator('.cmp-retry-job').count() === 1 && /No plan job is running/.test(await m.locator('.cmp-job').innerText()), tag + ': refreshing never retries');
  await m.getByText('I understand a retry may duplicate').click();
  await retry.click();
  await waitStatus(page, /Queued|Already running/);
  check(true, tag + ': the acknowledged retry is queued');
  await page.waitForTimeout(2500);
  await refresh();
  await page.locator('#cmp-vers-h').waitFor({ timeout: 15000 });
  check((await page.locator('.cmp-versions').innerText()).includes('Claude suggestion'), tag + ': the retried job saved a plan version');
  await shot('1b-retry');
  // 1c. revise the requirements: exclude one criterion with its reason; IDs and weights are kept
  await m.locator('details[data-section="requirements"] > summary').click();
  await m.getByRole('button', { name: 'Revise requirements', exact: true }).click();
  await m.locator('.cmp-req-ed').waitFor({ timeout: 15000 });
  const ids = await m.locator('.cmp-req-row .lab').allInnerTexts();
  check(ids.length >= 2 && ids.every((t) => /^ac\d+ · weight /.test(t)), tag + ': the editor lists every criterion with its ID and weight');
  const lastRow = m.locator('.cmp-req-row').last();
  const lastId = (/^(ac\d+)/.exec(await lastRow.locator('.lab').first().innerText()) || [])[1];
  await lastRow.locator('input[type=checkbox]').check();
  check(await m.getByRole('button', { name: 'Save revised requirements', exact: true }).isDisabled(), tag + ': an exclusion without a reason cannot be saved');
  await lastRow.getByLabel('Why ' + lastId + ' is excluded').fill('Tracked in a separate accessibility task');
  await m.getByLabel('Why the requirements change (required)').fill('Narrow this task to the visible badge');
  const assumed = m.locator('#cmp-rq-assumed');
  check(await assumed.isVisible() && await m.locator('label[for="cmp-rq-assumed"]').innerText() === 'Assumptions, one per line', tag + ': the assumptions of the requirements can be edited');
  await assumed.fill('One badge per list');
  await m.getByRole('button', { name: 'Save revised requirements', exact: true }).click();
  await waitStatus(page, /baseline|Saved/);
  await page.waitForTimeout(500);
  const reqText = await m.locator('details[data-section="requirements"]').textContent();
  check(new RegExp(lastId + '[^\\n]*excluded').test(reqText) && ids.every((t) => reqText.includes(t.split(' ')[0])), tag + ': the revised baseline keeps every ID and records ' + lastId + ' as excluded');
  await shot('1c-requirements');
  // 2. generate (stub runner through the real job code) and poll local job state
  await pickTask(page, 'ABC-1002');
  await openTab(page, 'Plan');
  await m.getByRole('button', { name: 'Generate with Claude', exact: true }).click();
  await waitStatus(page, /Queued|Already running/);
  check(true, tag + ': Generate with Claude queued a job');
  await shot('2-generate-queued');
  await page.waitForTimeout(2500);
  await refresh();
  await page.locator('#cmp-vers-h').waitFor({ timeout: 15000 });
  check((await page.locator('.cmp-versions').innerText()).includes('Claude suggestion'), tag + ': generated plan saved as a version');
  // 2b. a requirements change during active development shows its prerequisite and links to Pause
  await pickTask(page, 'ABC-1006');
  await openTab(page, 'Plan');
  await m.locator('details[data-section="requirements"] > summary').click();
  check(/Not editable now/.test(await m.locator('details[data-section="requirements"]').innerText()) && await m.getByRole('button', { name: 'Revise requirements' }).count() === 0,
    tag + ': active development shows the prerequisite instead of an inert editor');
  await m.getByRole('button', { name: 'Go to Pause task', exact: true }).click();
  check(await waitFocus(page, 'actions', 8000) && (await page.getByRole('tab', { name: 'Overview', exact: true }).getAttribute('aria-selected')) === 'true', tag + ': Go to Pause task lands on Task actions (nothing paused)');
  check(/Checks remain/.test(await page.locator('.cmp-task > .sec-head .sub').innerText()), tag + ': the task stage is unchanged');
  // 3. manual edit -> new immutable version, survives reload
  await pickTask(page, 'ABC-1001');
  await openTab(page, 'Plan');
  await m.getByRole('button', { name: 'Edit a new version', exact: true }).click();
  await m.getByLabel('Plan text', { exact: true }).fill('Manually reviewed plan: preserve this exact text.');
  await m.getByRole('button', { name: 'Save new plan version', exact: true }).click();
  await waitStatus(page, /Saved/);
  await page.reload();
  await page.locator('#cmp-task-h').waitFor({ timeout: 15000 });
  check((await page.getByRole('tab', { name: 'Plan', exact: true }).getAttribute('aria-selected')) === 'true', tag + ': a reload keeps the tab (view in the URL)');
  await m.getByRole('button', { name: /View version 2/ }).click();
  check((await page.locator('pre[aria-label="Plan text"]').innerText()).includes('preserve this exact text'), tag + ': manual version kept exactly after reload');
  await shot('3-manual-version');
  // 4. improve once with the stub, then select the candidate explicitly
  await m.getByRole('button', { name: 'Improve with Claude', exact: true }).click();
  await waitStatus(page, /Queued|Already running/);
  await page.waitForTimeout(2500);
  await refresh();
  await m.getByRole('button', { name: 'Select candidate', exact: true }).first().waitFor({ timeout: 15000 });
  check(true, tag + ': improvement is a candidate, not auto-selected');
  await openTab(page, 'Review');
  const compared = page.locator('[data-section="comparison"]').first();
  await compared.waitFor({ timeout: 15000 });
  check(/Tests it adds/.test(await compared.innerText()) && /Filter by a status without orders/.test(await compared.innerText()), tag + ': Review lists what the candidate adds and removes');
  await shot('4-comparison');
  await openTab(page, 'Plan');
  await m.getByRole('button', { name: 'Select candidate', exact: true }).first().click();
  await waitStatus(page, /Saved/);
  // 5. evaluator unavailable + developer assessment, then Prepare coding handoff with acknowledgement -> copy
  await openTab(page, 'Review');
  await page.locator('#cmp-ch-h').waitFor();
  check(await m.getByRole('button', { name: 'Request evaluation' }).count() === 0 && /Automated evaluation unavailable/.test(await page.locator('.cmp-review').innerText()),
    tag + ': the evaluator is unavailable: its reason, no request button, manual assessment stays');
  await m.getByText('Classify the criteria yourself').click();
  await m.getByLabel(/^ac1:/).selectOption('Covered');
  await m.getByRole('button', { name: 'Record assessment', exact: true }).click();
  await waitStatus(page, /Saved/);
  check((await page.locator('.cmp-review').innerText()).includes('Developer assessment'), tag + ': developer assessment labelled separately');
  const details = await page.locator('.cmp-choices').innerText();
  check(/Digest/.test(details) && /Target/.test(details) && /Unresolved risks/.test(details), tag + ': exact version, digest, target and risks shown before Prepare coding handoff');
  await page.locator('.cmp-choices input[type=checkbox]').check();
  await m.getByRole('button', { name: 'Prepare coding handoff', exact: true }).click();
  await m.getByRole('button', { name: 'Copy approved handoff', exact: true }).waitFor({ timeout: 15000 });
  check(/ordinary Claude Code turn/.test(await m.locator('.cmp-handoff').innerText()) && /not evidence that work started/.test(await m.locator('.cmp-handoff').innerText()),
    tag + ': Handoff says where to paste and that copying is not execution');
  await m.getByRole('button', { name: 'Copy approved handoff', exact: true }).click();
  await waitStatus(page, /Prepared; not submitted/);
  check(true, tag + ': copy says Prepared; not submitted');
  await shot('5-handoff');
  // 6. pause (capture keeps running) and prepare a continuation
  await pickTask(page, 'ABC-1004');
  await m.getByRole('button', { name: 'Pause task (capture keeps running)', exact: true }).click();
  await waitStatus(page, /Saved/);
  check((await page.locator('.cmp-task > .sec-head .sub').innerText()).includes('Paused'), tag + ': task paused');
  check(/Nothing is submitted or run\./.test(await m.locator('[data-section="continuation"]').innerText()), tag + ': Prepare continuation says nothing is submitted or run');
  await m.getByText('I reviewed the continuation').click();
  await m.getByRole('button', { name: 'Prepare continuation', exact: true }).click();
  await waitStatus(page, /Saved/);
  check((await page.locator('.cmp-task > .sec-head .sub').innerText()).includes('Continuation ready; not submitted'), tag + ': Prepare continuation prepared a continuation');
  await shot('6-resume');
  // 7. recheck saved evidence: ledger with three separate measures (no tests run)
  await pickTask(page, 'ABC-1006');
  await openTab(page, 'Evidence');
  check(/does not run tests/.test(await m.locator('.cmp-verify').innerText()), tag + ': Recheck saved evidence says it does not run tests');
  await m.getByRole('button', { name: 'Recheck saved evidence', exact: true }).click();
  await waitStatus(page, /Saved/);
  const ver = await page.locator('.cmp-verify').innerText();
  check(/Plan coverage/.test(ver) && /Implementation progress/.test(ver) && /Functional verification/.test(ver), tag + ': three separate measures');
  check(/no current applicable evidence|earlier evidence/.test(ver), tag + ': applicability stated in words');
  await shot('7-verify');
  // 8. drafts: generate (deterministic, no model), edit -> new version, regenerate keeps the edit (diff), copy
  await openTab(page, 'Handoff');
  await page.locator('#cmp-dr-h').waitFor({ timeout: 15000 });
  await m.getByRole('button', { name: 'QA tester', exact: true }).click();
  check((await page.locator('.cmp-drafts').innerText()).includes('Preview (not saved)'), tag + ': a draft starts as an unsaved preview');
  await m.getByRole('button', { name: 'Generate draft', exact: true }).click();
  await waitStatus(page, /Saved/);
  check(/Version 1 · Generated/.test(await page.locator('.cmp-drafts').innerText()), tag + ': Generate draft saved version 1');
  const drafted = await page.locator('pre[aria-label="Draft text"]').innerText();
  check(drafted.includes('## Missing information') && !/all tests pass|deployed|accepted/i.test(drafted), tag + ': draft has a missing-information section and no unevidenced claims');
  await m.getByRole('button', { name: 'Edit draft', exact: true }).click();
  const box = m.getByLabel('Draft text', { exact: true });
  await box.fill((await box.inputValue()) + '\nQA note (mine): check the rounding of shipping estimates.');
  await m.getByRole('button', { name: 'Save new version', exact: true }).click();
  await waitStatus(page, /Saved/);
  check(/Version 2 · Your edit/.test(await page.locator('.cmp-drafts').innerText()), tag + ': your edit is saved as its own version');
  await m.getByRole('button', { name: 'Generate draft', exact: true }).click();
  await waitStatus(page, /Your edit stays current/);
  check((await page.locator('pre[aria-label="Draft text"]').innerText()).includes('QA note (mine)'), tag + ': regenerating never overwrites your edit');
  check(await page.locator('pre[aria-label="Draft diff"]').count() === 1, tag + ': the regenerated version is shown beside the edit as a diff');
  await m.getByRole('button', { name: 'Copy draft', exact: true }).click();
  await waitStatus(page, /copied\. Nothing was sent/);
  const clip = await page.evaluate(() => navigator.clipboard.readText());
  check(clip.includes('QA note (mine)') && !/@|[A-Za-z]:\\/.test(clip), tag + ': copy re-reads the current draft, redacted');
  await shot('8-drafts');
  // 9. Updates: snooze a required delivery reminder (it stays inspectable in the quiet list), show it again;
  // acknowledge an item on page 3 and the same page is read again
  await page.getByRole('link', { name: /^Updates/ }).first().click();
  await page.locator('.cmp-range').waitFor({ timeout: 15000 });
  const total0 = +(/(\d+) active alerts?/.exec(await page.locator('.cmp-up-total').innerText()) || [0, 0])[1];
  check(total0 >= 50, tag + ': Updates lists every active alert (' + total0 + ')');
  await page.locator('.cmp-att-item', { hasText: 'View UAT evidence' }).first().getByRole('combobox').selectOption('1d');
  await waitStatus(page, /Snoozed for 1 day/);
  await waitText(page, '.cmp-up-total', new RegExp('^' + (total0 - 1) + ' active alert'));
  check(true, tag + ': a snooze leaves ' + (total0 - 1) + ' active alerts');
  await page.getByLabel('Acknowledged & snoozed').check();
  await page.locator('.cmp-att-item', { hasText: 'View UAT evidence' }).waitFor({ timeout: 15000 });
  const quiet = await page.locator('.cmp-att-item', { hasText: 'View UAT evidence' }).innerText();
  check(/\(required\)/.test(quiet) && /Snoozed until/.test(quiet), tag + ': the snoozed required item stays listed and labelled');
  await shot('9-updates-quiet');
  await page.locator('.cmp-att-item', { hasText: 'View UAT evidence' }).getByRole('button', { name: /^Show again/ }).click();
  await waitStatus(page, /Shown again/);
  await page.getByLabel('Active', { exact: true }).check();
  await waitText(page, '.cmp-range', new RegExp('Showing 1–10 of ' + total0));
  check(true, tag + ': Show again restores it (' + total0 + ' active)');
  for (const want of ['Showing 11–', 'Showing 21–']) {
    await page.getByRole('button', { name: 'Next', exact: true }).click();
    await page.waitForFunction((w) => document.querySelector('.cmp-range').innerText.startsWith(w), want, { timeout: 15000 });
  }
  const acked = await page.locator('[data-alert]').first().getAttribute('data-alert');
  await page.locator('[data-alert]').first().getByRole('button', { name: /^Acknowledge/ }).click();
  await waitStatus(page, /Acknowledged/);
  await waitText(page, '.cmp-range', new RegExp('Showing 21–30 of ' + (total0 - 1)));
  check(await page.locator('[data-alert="' + acked + '"]').count() === 0, tag + ': acknowledging on page 3 reads page 3 again without that alert');
  await page.getByLabel('Acknowledged & snoozed').check();
  await page.locator('[data-alert="' + acked + '"]').waitFor({ timeout: 15000 });
  await page.locator('[data-alert="' + acked + '"]').getByRole('button', { name: /^Show again/ }).click();
  await waitStatus(page, /Shown again/);
  check(true, tag + ': and Show again returns it');
  await shot('9-updates');
  check(!(await overflow(page)), tag + ': no overflow after the walkthrough');
}

async function keyboard(page, tag) {
  await page.goto(base + '#/companion');
  await page.locator('.cmp-pick', { hasText: 'ABC-1001' }).first().focus();
  // Check the first frame, before a late heading focus could steal the next keystroke.
  await page.evaluate(() => {
    const observer = new MutationObserver(() => {
      if (!document.getElementById('cmp-tab-resume')) return;
      observer.disconnect();
      window.taskFocusAtOpen = document.activeElement.id;
    });
    observer.observe(document.body, { childList: true, subtree: true });
  });
  await page.keyboard.press('Enter');
  await page.locator('#cmp-tab-resume').waitFor({ timeout: 15000 });
  check(await page.evaluate(() => window.taskFocusAtOpen === 'cmp-task-h'), tag + ': the task heading has focus when the views appear');
  await page.keyboard.press('Tab');
  check(await page.locator('#cmp-tab-resume:focus').count() === 1, tag + ': Tab reaches Overview from the task heading');
  await page.keyboard.press('ArrowRight');
  const plan = page.locator('#cmp-tab-plan[aria-selected="true"]:focus');
  check(await plan.waitFor({ timeout: 5000 }).then(() => true, () => false), tag + ': Right Arrow selects and focuses Plan');
  for (let i = 0; i < 8; i++) await page.keyboard.press('Tab');
  const visible = await page.evaluate(() => { const el = document.activeElement; if (!el || el === document.body) return false; const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; });
  check(visible, tag + ': keyboard focus stays on a visible control');
  // Updates by keyboard: Next moves the page and focus stays on the page
  await page.goto(base + '#/companion?view=updates');
  await page.locator('.cmp-range').waitFor({ timeout: 15000 });
  await page.getByRole('button', { name: 'Next', exact: true }).focus();
  await page.keyboard.press('Enter');
  await page.waitForFunction(() => document.querySelector('.cmp-range').innerText.startsWith('Showing 11–'), null, { timeout: 15000 });
  const range = page.locator('.cmp-range:focus');
  check(await range.waitFor({ timeout: 5000 }).then(() => true, () => false), tag + ': paging Updates by keyboard keeps focus on the list position');
}

main().catch((e) => { console.error(e); process.exitCode = 1; });
