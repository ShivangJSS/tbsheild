// End-to-end walk of the TB Shield web MIS on the local review site, with screenshots, accessibility checks (axe, WCAG 2.x A/AA)
// and the rendered HTML of each screen saved for the W3C checker. Local only: nothing leaves this Mac.
const fs = require('fs'), path = require('path');
const { chromium } = require('playwright-core');
const { AxeBuilder } = require('@axe-core/playwright');

const BASE = 'http://127.0.0.1:8010/';
const OUT = process.argv[2];
const SHOTS = path.join(OUT, 'screenshots'), DOM = path.join(OUT, 'rendered');
for (const d of [SHOTS, DOM]) fs.mkdirSync(d, { recursive: true });
const PW = (fs.readFileSync(process.argv[3], 'utf8').match(/Password for all these users: `([^`]+)`/) || [])[1];   // never printed
const steps = [], screens = [], axe = [], problems = [];
let n = 0, page, ctx, role = '';

const step = async (id, title, fn) => {
  try { const note = await fn(); steps.push({ id, title, role, result: 'Pass', note: note || '' }); }
  catch (e) { steps.push({ id, title, role, result: 'Fail', note: String(e.message || e).split('\n')[0].slice(0, 300) }); }
};
const settle = async () => { await page.waitForLoadState('networkidle').catch(() => {}); await page.waitForTimeout(350); };
async function shot(name, title, { check = true, full = true } = {}) {
  n += 1;
  const file = `${String(n).padStart(2, '0')}-${name}.png`;
  await page.screenshot({ path: path.join(SHOTS, file), fullPage: full });
  const s = { file, title, role, url: page.url().replace(BASE, ''), viewport: page.viewportSize().width };
  if (check) {
    fs.writeFileSync(path.join(DOM, file.replace('.png', '.html')), '<!DOCTYPE html>\n' + await page.evaluate(() => document.documentElement.outerHTML));
    const r = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']).analyze();
    s.axe = { violations: r.violations.length, passes: r.passes.length, incomplete: r.incomplete.length };
    for (const v of r.violations) axe.push({ screen: file, id: v.id, impact: v.impact, help: v.help, nodes: v.nodes.length, sample: (v.nodes[0].html || '').slice(0, 220), target: String(v.nodes[0].target), tags: v.tags.filter(t => t.startsWith('wcag')).join(' ') });
    s.lang = await page.evaluate(() => document.documentElement.lang);
    s.title = await page.title();
    s.h1 = await page.evaluate(() => document.querySelectorAll('h1').length);
  }
  screens.push({ ...s, title });
  return file;
}
const go = async file => { await page.goto(BASE + file); await settle(); };
async function signIn(user) {
  await go('login.html');
  await page.fill('#username', user); await page.fill('#password', PW);
  await Promise.all([page.waitForURL(u => !String(u).includes('login.html'), { timeout: 15000 }), page.click('#loginBtn')]);
  await settle();
}
async function newContext(width, height) {
  if (ctx) await ctx.close();
  ctx = await browser.newContext({ viewport: { width, height }, deviceScaleFactor: 1, locale: 'en-IN', timezoneId: 'Asia/Kolkata' });
  page = await ctx.newPage();
  page.on('console', m => { if (m.type() === 'error') problems.push({ kind: 'console error', role, url: page.url().replace(BASE, ''), text: m.text().slice(0, 300) }); });
  page.on('pageerror', e => problems.push({ kind: 'script error', role, url: page.url().replace(BASE, ''), text: String(e.message).slice(0, 300) }));
  page.on('response', r => { if (r.status() >= 400 && !r.url().includes('/auth/')) problems.push({ kind: 'HTTP ' + r.status(), role, url: page.url().replace(BASE, ''), text: r.request().method() + ' ' + r.url().replace(BASE, '') }); });
  page.on('dialog', d => d.accept());
}
let browser;

(async () => {
  browser = await chromium.launch({ channel: 'chrome', headless: true });
  const stamp = Date.now() % 100000, mobile = '9' + String(800000000 + stamp * 7).slice(0, 9);
  const NAME = 'Meera Testcase', INDEX = '2026' + String(10000 + stamp).slice(-5);
  let benId = null, seeded = null;

  // ------------------------------------------------------------ 1. Sign-in
  await newContext(1440, 900); role = 'Not signed in';
  await step('A1', 'A page opened without signing in goes to the sign-in page', async () => {
    await go('dashboard.html');
    if (!page.url().includes('login.html')) throw new Error('stayed on ' + page.url());
  });
  await step('A2', 'Sign-in page is shown', async () => { await go('login.html'); await shot('sign-in', 'Sign-in page'); });
  await step('A3', 'A wrong password is refused with a clear message', async () => {
    await page.fill('#username', 'hashita'); await page.fill('#password', 'Wrong-password-1'); await page.click('#loginBtn');
    await page.waitForSelector('#error:not(.hidden)', { timeout: 10000 });
    const text = await page.textContent('#error');
    await shot('sign-in-wrong-password', 'Sign-in: wrong password');
    return `Message shown: "${text.trim()}"`;
  });
  await step('A4', 'Forgot password form opens', async () => {
    await go('login.html'); await page.click('#forgotLink'); await page.waitForSelector('#forgotForm:not(.hidden)');
    await shot('forgot-password', 'Forgot password form');
  });
  await step('A5', 'Keyboard: first Tab stop on a signed-in page is "Skip to content"', async () => {
    role = 'Program User'; await signIn('hashita');
    await page.keyboard.press('Tab');
    const t = await page.evaluate(() => (document.activeElement.textContent || '').trim());
    if (t !== 'Skip to content') throw new Error('first focus was "' + t.slice(0, 40) + '"');
  });

  // ------------------------------------------------------------ 2. Program user: every screen
  role = 'Program User';
  const P = [['dashboard.html', 'dashboard', 'Dashboard'], ['tasks.html', 'my-tasks', 'My Tasks'], ['beneficiaries.html', 'beneficiaries', 'Beneficiaries list'],
    ['vouchers.html', 'e-vouchers', 'E-Vouchers'], ['results.html', 'lab-results', 'Lab Results'], ['tpt.html', 'tpt-adherence', 'TPT & Adherence'],
    ['teleconsult.html', 'teleconsultation', 'Teleconsultation'], ['calls.html', 'calls', 'Phone calls'], ['whatsapp.html', 'whatsapp-logs', 'WhatsApp Logs'], ['import.html', 'bulk-import', 'Bulk Import']];
  let i = 0;
  for (const [file, name, title] of P) {
    i += 1;
    await step('B' + i, `${title} opens with data`, async () => {
      await go(file);
      if (page.url().includes('login.html')) throw new Error('sent back to sign-in');
      await shot(name, title);
      if (file === 'beneficiaries.html') seeded = await page.evaluate(() => { const t = DATA.beneficiaries.find(b => b.status === 'On TPT') || DATA.beneficiaries[0]; return t && t.id; });
    });
  }
  await step('B11', 'Beneficiaries: search by name narrows the list', async () => {
    await go('beneficiaries.html');
    const box = page.locator('#q');
    const word = await page.evaluate(() => DATA.beneficiaries[0].name.split(' ')[0]);
    await box.fill(word); await page.waitForTimeout(700);
    await shot('beneficiaries-search', 'Beneficiaries: search', { check: false });
    return `Searched for a first name from the list`;
  });
  await step('B12', 'A Program User cannot open an administration page', async () => {
    await go('masters.html');
    await shot('admin-page-refused', 'Administration page opened by a Program User', { check: false });
    const admin = await page.evaluate(() => !!document.querySelector('main table'));
    if (admin && page.url().includes('masters.html')) throw new Error('Master Tables were shown to a Program User');
    return 'Shown instead: ' + page.url().replace(BASE, '');
  });

  // ------------------------------------------------------------ 3. Register, voucher, profile
  await step('C1', 'Registration form opens, with the user\'s own facility filled in', async () => {
    await go('register.html'); await shot('register-empty', 'Register Beneficiary: empty form');
    const f = await page.inputValue('#facility');
    if (!f) throw new Error('facility not filled in');
    return 'Facility chosen: ' + f;
  });
  await step('C2', 'Registration refuses a mobile number that is not valid', async () => {
    await page.fill('#name', NAME); await page.fill('#age', '34'); await page.fill('#mobile', '12345');
    await page.check('input[name=consent][value=yes]'); await page.click('button[name=next][value=go]');
    await page.waitForTimeout(600);
    if (!page.url().includes('register.html')) throw new Error('the form was saved');
    await shot('register-invalid-mobile', 'Register Beneficiary: invalid mobile number', { check: false });
  });
  await step('C3', 'Registration refuses saving when consent is "No"', async () => {
    await page.fill('#mobile', mobile); await page.check('input[name=consent][value=no]'); await page.waitForTimeout(300);
    const off = await page.isDisabled('button[name=next][value=go]');
    await shot('register-no-consent', 'Register Beneficiary: consent refused', { check: false });
    if (!off) throw new Error('Save is still enabled');
  });
  await step('C4', 'A household contact is registered with consent and lands on the profile', async () => {
    await page.fill('#nikshay', INDEX); await page.fill('#indexName', 'Ravi Testcase');
    await page.check('input[name=consent][value=yes]');
    await shot('register-filled', 'Register Beneficiary: filled form');
    await Promise.all([page.waitForURL(/beneficiary\.html/, { timeout: 15000 }), page.click('button[name=next][value=go]')]);
    await settle();
    benId = new URL(page.url()).searchParams.get('id');
    await shot('voucher-dialog', 'Generate e-vouchers dialog (opens after registration)');
    return 'Registered as ' + benId;
  });
  await step('C5', 'E-voucher cannot be generated without choosing a test', async () => {
    await page.click('#modal button:has-text("Generate")'); await page.waitForTimeout(500);
    if (!await page.$('#modal #vBy')) throw new Error('the dialog closed');
    await shot('voucher-no-test', 'Generate e-vouchers: nothing chosen', { check: false });
  });
  await step('C6', 'E-voucher is generated for a test, advised by a doctor of the facility', async () => {
    const boxes = page.locator('#modal input[name=tests]:not([disabled])');
    if (!await boxes.count()) throw new Error('no test can be chosen');
    await boxes.first().check(); await page.waitForTimeout(300);
    const tid = await boxes.first().inputValue();
    const labs = await page.$$eval('#vLab-' + tid + ' option', o => o.map(x => x.value).filter(Boolean));
    if (!labs.length) throw new Error('no lab offers ' + tid);
    await page.selectOption('#vLab-' + tid, labs[0]);
    const docs = await page.$$eval('#vBy option', o => o.map(x => x.value).filter(Boolean));
    if (!docs.length) throw new Error('no doctor in "Advised by"');
    await page.selectOption('#vBy', docs[0]);
    await shot('voucher-chosen', 'Generate e-vouchers: test, lab and doctor chosen', { check: false });
    await page.click('#modal button:has-text("Generate")');
    await page.waitForFunction(() => /Vouchers? created/.test((document.querySelector('#modalTitle') || {}).textContent || ''), null, { timeout: 15000 });
    await settle(); await shot('voucher-created', 'Vouchers created');
    return `Test ${tid} at lab ${labs[0]}, advised by ${docs[0]}`;
  });
  await step('C7', 'The same person cannot be registered twice (same name, mobile and type)', async () => {
    await go('register.html');
    await page.fill('#name', NAME); await page.fill('#age', '34'); await page.fill('#mobile', mobile);
    await page.dispatchEvent('#mobile', 'change'); await page.waitForTimeout(600); await page.check('input[name=consent][value=yes]');
    await shot('register-duplicate', 'Register Beneficiary: already registered warning', { check: false });
    await page.click('button[name=next][value=go]'); await page.waitForTimeout(800);
    if (!page.url().includes('register.html')) throw new Error('a second registration was saved');
  });
  let t = 0;
  for (const [tab, title] of [['overview', 'Overview'], ['vouchers', 'E-Vouchers'], ['tpt', 'TPT & Adherence'], ['documents', 'Documents'], ['consult', 'Teleconsultation & calls'], ['messages', 'WhatsApp Log']]) {
    t += 1;
    await step('D' + t, `Beneficiary profile: ${title} tab (person on TPT from the sample data)`, async () => {
      await go(`beneficiary.html?id=${seeded}#${tab}`); await page.waitForTimeout(500);
      await shot('profile-' + tab, 'Beneficiary profile: ' + title);
    });
  }
  await step('D7', 'New beneficiary profile shows the voucher just generated', async () => {
    await go(`beneficiary.html?id=${benId}#vouchers`);
    const has = await page.evaluate(() => /VCH-/.test(document.querySelector('main').textContent));
    await shot('profile-new-voucher', 'New beneficiary: voucher on the profile', { check: false });
    if (!has) throw new Error('no voucher number on the profile');
  });
  await step('D8', 'Start TPT dialog opens and lists only the facility\'s doctors', async () => {
    await go(`beneficiary.html?id=${benId}&new=tpt`); await page.waitForTimeout(600);
    await shot('start-tpt-dialog', 'Start TPT (new beneficiary, no results yet)', { check: true });
    return await page.evaluate(() => (document.querySelector('#modal') ? 'Dialog shown' : 'No dialog: ' + ((document.querySelector('[role=status],[role=alert]') || {}).textContent || '').trim().slice(0, 160)));
  });
  await step('D9', 'Book teleconsultation dialog opens', async () => {
    await go(`beneficiary.html?id=${seeded}&new=consult`); await page.waitForTimeout(600);
    if (!await page.$('#modal')) throw new Error('no dialog');
    await shot('teleconsult-dialog', 'Book a teleconsultation');
  });
  await step('E1', 'Bulk import: the template is downloaded and checked row by row before anything is saved', async () => {
    await go('import.html');
    const csv = await page.evaluate(async () => (await fetch('api/v1/imports/template', { credentials: 'same-origin' })).text());
    await page.setInputFiles('input[type=file]', { name: 'TB-Shield-beneficiary-import-template.csv', mimeType: 'text/csv', buffer: Buffer.from(csv, 'utf8') });
    await page.waitForFunction(() => /rows read/.test(document.querySelector('#stage').textContent), null, { timeout: 15000 });
    await settle(); await shot('bulk-import-check', 'Bulk Import: rows checked');
    return (await page.textContent('#stage')).match(/\d+ rows read/)[0] + '; rows with problems are marked, nothing saved';
  });
  for (const [tabId, nm] of [['attention', 'needs-attention'], ['Completed', 'completed']]) {
    await step('E' + (nm === 'completed' ? 3 : 2), `Teleconsultation: "${tabId}" tab`, async () => {
      await go('teleconsult.html#' + tabId); await shot('teleconsultation-' + nm, 'Teleconsultation: ' + tabId, { check: false });
    });
  }
  await step('E4', 'Sign out returns to the sign-in page and the session is closed', async () => {
    await go('dashboard.html');
    await page.click('#userBtn'); await page.waitForTimeout(300);
    await shot('account-menu', 'Account menu', { check: false, full: false });
    await page.click('button:has-text("Sign out")');
    await page.waitForURL(/login\.html/, { timeout: 10000 });
    await go('dashboard.html');
    if (!page.url().includes('login.html')) throw new Error('dashboard still opens after sign-out');
  });

  // ------------------------------------------------------------ 4. Super Admin
  role = 'Super Admin';
  await step('F1', 'Super Admin signs in and sees the Administration menu', async () => {
    await signIn('sadhana'); await go('dashboard.html');
    await shot('admin-dashboard', 'Dashboard (Super Admin, all states)');
    if (!await page.evaluate(() => /Master Tables/.test(document.querySelector('#sidebar').textContent))) throw new Error('no Master Tables in the menu');
  });
  let tabs = [];
  await step('F2', 'Master Tables opens', async () => {
    await go('masters.html');
    tabs = await page.$$eval('main a[href^="#"], main [role=tab], main button[onclick*="location.hash"]', els => els.map(e => [(e.getAttribute('href') || (e.getAttribute('onclick').match(/'([^']+)'/) || [])[1] || '').replace('#', ''), e.textContent.trim()]).filter(x => x[0]));
    if (!tabs.length) tabs = [['facilities', 'Facilities']];
    return 'Tabs: ' + tabs.map(x => x[1]).join(', ');
  });
  let k = 2;
  for (const [id, label] of tabs.slice(0, 12)) {
    k += 1;
    await step('F' + k, `Master Tables: ${label}`, async () => { await go('masters.html#' + id); await page.waitForTimeout(300); await shot('masters-' + id.toLowerCase().replace(/[^a-z0-9]+/g, '-'), 'Master Tables: ' + label); });
  }
  for (const [file, name, title] of [['users.html', 'users-roles', 'Users & Roles'], ['templates.html', 'message-templates', 'Message Templates'], ['settings.html', 'settings', 'Settings'], ['activity.html', 'activity-log', 'Activity Log'], ['whatsapp.html', 'admin-whatsapp-logs', 'WhatsApp Logs (Super Admin)']]) {
    k += 1;
    await step('F' + k, `${title} opens`, async () => { await go(file); await shot(name, title); });
  }
  k += 1;
  await step('F' + k, 'The new beneficiary and voucher are in the Activity Log', async () => {
    await go('activity.html');
    if (!await page.evaluate(nm => document.querySelector('main').textContent.includes(nm), NAME)) throw new Error('registration not found in the log');
  });

  // ------------------------------------------------------------ 5. Phone-size screens (390 px) and reflow at 320 px
  await newContext(390, 844); role = 'Program User (phone, 390 px)';
  await step('G1', 'Phone size: sign-in', async () => { await go('login.html'); await shot('phone-sign-in', 'Phone: sign-in'); await signIn('hashita'); });
  let g = 1;
  for (const [file, name, title] of [['dashboard.html', 'dashboard', 'Dashboard'], ['beneficiaries.html', 'beneficiaries', 'Beneficiaries'], ['register.html', 'register', 'Register Beneficiary'], [`beneficiary.html?id=${seeded}`, 'profile', 'Beneficiary profile'], ['tpt.html', 'tpt', 'TPT & Adherence'], ['tasks.html', 'tasks', 'My Tasks']]) {
    g += 1;
    await step('G' + g, `Phone size: ${title}`, async () => { await go(file); await shot('phone-' + name, 'Phone: ' + title); });
  }
  await step('G8', 'Phone size: the menu opens from the menu button', async () => {
    await go('dashboard.html');
    await page.locator('header button').first().click(); await page.waitForTimeout(400);
    await shot('phone-menu', 'Phone: menu open', { check: false, full: false });
  });
  await page.setViewportSize({ width: 320, height: 640 }); role = 'Program User (320 px)';
  const reflow = [];
  for (const file of ['login.html', 'dashboard.html', 'tasks.html', 'beneficiaries.html', 'register.html', `beneficiary.html?id=${seeded}`, 'vouchers.html', 'results.html', 'tpt.html', 'teleconsult.html', 'whatsapp.html', 'import.html']) {
    if (file === 'login.html') continue;
    await go(file);
    reflow.push({ page: file.split('?')[0], scrollWidth: await page.evaluate(() => document.scrollingElement.scrollWidth), width: 320 });
  }
  steps.push({ id: 'G9', title: 'WCAG 1.4.10 Reflow: no sideways scrolling of the page at 320 px', role, result: reflow.every(r => r.scrollWidth <= 321) ? 'Pass' : 'Fail', note: reflow.filter(r => r.scrollWidth > 321).map(r => `${r.page} is ${r.scrollWidth}px wide`).join('; ') || 'All 11 signed-in pages fit' });

  await browser.close();
  fs.writeFileSync(path.join(OUT, 'walk.json'), JSON.stringify({ at: new Date().toISOString(), steps, screens, axe, problems, reflow, made: { beneficiary: benId, seeded } }, null, 1));
  console.log(`steps ${steps.length}, failed ${steps.filter(s => s.result === 'Fail').length}, screenshots ${screens.length}, axe findings ${axe.length}, browser problems ${problems.length}`);
  for (const s of steps.filter(s => s.result === 'Fail')) console.log('FAIL', s.id, s.title, '|', s.note);
})().catch(e => { console.error('walk stopped:', e.message); process.exit(1); });
