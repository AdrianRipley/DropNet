// SPDX-License-Identifier: GPL-3.0-or-later
// Optional rendered checks. From node/ run node tests/web_page.cjs with Playwright and
// the node dependencies available. Set PYTHON or FIREFOX to use a specific executable.
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const { createInterface } = require('node:readline');
const { firefox } = require('playwright');
const words = require('../dropnet_node/web/static/strings.json');

async function check(page, address) {
  const issues = [];
  const expect = (ok, reason) => { if (!ok) issues.push(reason); };
  page.setDefaultTimeout(7500);
  page.on('pageerror', error => issues.push(error.name));
  page.on('console', line => {
    if (['error', 'warning'].includes(line.type())) issues.push(line.type());
  });
  const click = selector => page.locator(selector).click();
  const focus = selector => page.locator(selector).evaluate(async node => {
    await new Promise(requestAnimationFrame);
    return document.activeElement === node;
  });
  const key = async (selector, code = 'Enter') => page.locator(selector).press(code);
  const wait = selector => page.locator(selector).first().waitFor();
  const zoom = value => page.evaluate(size => { document.documentElement.style.fontSize = size; }, value);
  const fits = () => page.evaluate(() => [document.documentElement, ...document.querySelectorAll(
    '.page,.list,.conversation,.composer,.chathead,.scroll,.banner,dialog,.row'
  )].every(node => node.scrollWidth <= node.clientWidth + 1));
  await page.addInitScript(() => {
    const fetch = window.fetch;
    window.fetch = (url, options) => {
      if (url === '/strings.json') window.cleaned = location.hash === '#/chats';
      return fetch(url, options);
    };
  });
  await page.goto(address);
  await wait('.center button.primary');
  expect(!await page.evaluate(() => data.running), 'welcome starts paused');
  await key('.center button:not(.primary)');
  await wait('.list .row');
  expect(!await page.evaluate(() => data.running || data.welcome), 'keep paused');
  await page.evaluate(() => { data.welcome = true; render(); });
  await key('.center button.primary');
  await page.waitForFunction(() => data.running && !data.welcome);
  await wait('.list .row');
  expect(await page.evaluate(() => window.cleaned), 'address before language load');
  expect(await page.evaluate(() => time(Date.UTC(2001, 2, 1)).includes('2001')), 'previous year');
  expect(page.url().endsWith('#/chats') && (await page.title()).endsWith('DropNet'), 'page identity');
  expect(await focus('.list h1'), 'focus after introduction');
  expect(await page.evaluate(() => {
    const saved = data;
    const bt = { kind: 'bluetooth', state: 'off' };
    data = { ...data, links: [bt, { kind: 'network', state: 'on' }],
      overview: { ...data.overview, held_back: 1, encounters: 0, travelling: 1 } };
    const box = document.getElementById('banners');
    const shows = (key, n) => { banners(); return box.textContent.includes(t(key, { n })); };
    try {
      if (!shows('banner.bluetoothOff') || !shows('banner.held', 1) || !box.querySelector('a[href="#/contacts"]')) return false;
      data.overview.held_back = 2;
      bt.state = 'denied';
      if (!shows('banner.bluetoothDenied') || !shows('banner.held', 2)) return false;
      bt.state = 'on';
      data.overview.held_back = 0;
      data.privacyWarning = 'banner.privacyOff';
      if (!shows('banner.noMeeting') || !shows('banner.privacyOff') || box.querySelector('a[href="#/contacts"]')) return false;
      data.running = false;
      return shows('banner.off') && !shows('banner.noMeeting') && !shows('banner.privacyOff');
    } finally {
      data = saved;
      banners();
    }
  }), 'link state, privacy and held messages in chats');
  await key('.skip');
  expect(await focus('#main'), 'skip navigation');
  expect(await page.getByRole('link', {name: /unread: 1/}).count() === 2, 'names for unread counts');
  expect(await page.locator('.row .badge').getAttribute('aria-label') ||
    await page.locator('.row .badge [aria-hidden=true]').count() === 1, 'announce unread count once');
  await key('a[href="#/chat/1"]');
  await wait('.messages li');
  expect(await focus('.chathead h1'), 'focus after opening chat');
  expect(await page.locator('.scroll').getAttribute('aria-label'), 'scroll area name');
  expect(await page.locator('#days').inputValue() === '3', 'initial lifetime');
  expect(await page.locator('.messages .day').count() >= 1, 'message day');
  expect(await page.locator('.messages li:not(.mine) .state').first().innerText() === words.en['state.received'],
    'incoming state');
  expect(await page.locator('.messages .state svg[aria-hidden=true]').count() ===
    await page.locator('.messages li').count(), 'one decorative sign per message');
  const more = '.messages li:last-child [data-focus="more"]';
  await key(more);
  await key('[data-focus="cancel"]');
  await wait('dialog');
  expect(await focus('dialog button:first-child'), 'safe default');
  expect(await page.locator('dialog').getAttribute('aria-describedby'), 'dialog description');
  await page.keyboard.press('Escape');
  expect(await focus('[data-focus="cancel"]'), 'return from dialog');
  await key('[data-focus="cancel"]');
  await key('[data-confirm]');
  await page.locator('.messages').getByText(/Cancelled$/).first().waitFor();
  expect(await focus(more), 'focus after cancellation');
  const input = page.locator('#text');
  await input.fill('a'.repeat(799));
  expect((await page.locator('.composer .note').innerText()).includes('1 byte') &&
    !(await page.locator('.composer .note').innerText()).includes('1 bytes'), 'byte singular');
  expect((await input.getAttribute('aria-describedby')).split(' ').length > 1, 'byte counter description');
  await input.fill('💬'.repeat(199) + 'abc\n');
  expect((await page.locator('.composer .note').innerText()).includes('1 byte'), 'UTF-8 without outer spaces');
  await input.fill('a'.repeat(801));
  expect(await page.locator('.composer .note').innerText() === '1 byte too long', 'over by one');
  await input.fill('a');
  expect(await page.locator('.composer .note').textContent() === '', 'no stale byte description');
  await input.fill('שלום 123\nhello');
  expect(await input.evaluate(node => getComputedStyle(node).direction === 'rtl'), 'RTL draft');
  await input.press('Enter');
  await page.waitForFunction(() => document.getElementById('text').value === '');
  expect(await page.locator('.bubble').last().evaluate(node => getComputedStyle(node).direction === 'rtl'), 'RTL bubble');
  await page.evaluate(async () => {
    const fetch = window.fetch;
    window.restore = () => { window.fetch = fetch; };
    window.fetch = (url, options) => url.includes('/chat/') ? new Response('', { status: 500 }) : fetch(url, options);
    await refresh();
  });
  await wait('.scroll [role="alert"]');
  expect(await page.locator('.messages li').count() === 0, 'failed chat refresh');
  await page.evaluate(() => window.restore());
  await page.evaluate(() => refresh());
  await wait('.messages li');

  await page.setViewportSize({width: 320, height: 640});
  await input.fill('separate copies');
  await key('.composer button[type=button]');
  expect(await page.locator('dialog input').count() === 2, 'verified contacts only');
  expect(await page.locator('dialog .primary').isDisabled(), 'choose another contact');
  await key('dialog input:not(:disabled)', 'Space');
  expect((await page.locator('dialog .primary').innerText()).includes('2'), 'count before send');
  await key('dialog .primary');
  await page.waitForFunction(() => data.chats.filter(c => c.last.text === 'separate copies').length === 2);
  await key('.back');
  expect(await focus('a[href="#/chat/1"]'), 'return to row');
  await key('[data-section="contacts"]');
  await key('a[href="#/contact/4"]');
  await wait('.changed');
  await key('.changed button');
  await key('dialog [data-confirm]');
  await page.waitForFunction(() => document.querySelector('.toast')?.textContent === t('detail.stopped', { n: 0 }));
  const verify = page.locator('.comparison .primary');
  expect(await verify.isDisabled(), 'new code starts unconfirmed');
  await key('.comparison .check input', 'Space');
  expect(await verify.isEnabled(), 'checkbox enables verification');
  await page.evaluate(() => {
    contact(4).code = contact(1).code;
    render();
  });
  expect(await verify.isDisabled() && !await page.locator('.comparison .check input').isChecked(),
    'changing the displayed code clears confirmation');
  await click('[data-section="network"]');
  await wait('#language');
  await page.evaluate(() => { data.clockWaiting = true; render(); });
  expect(await page.getByText(words.en['banner.clockWaiting'], { exact: true }).isVisible(), 'clock warning');
  expect(await page.locator('#import').isHidden() && await page.locator('a[download="messages.dropnet"]').isHidden(),
    'no file exchanges while waiting for the clock');
  await page.evaluate(() => { data.clockWaiting = false; render(); });
  expect(await page.locator('#import').isVisible(), 'clock restored');
  await key('.network summary');
  for (const face of ['RethinkSans', 'SplineSansMono']) {
    expect(await page.locator(`.licences a[href="/OFL-${face}.txt"]`).isVisible(), face + ' licence');
  }
  const running = page.locator('.check input').first();
  const before = await running.isChecked();
  await page.evaluate(() => {
    const fetch = window.fetch;
    window.fetch = (url, options) => url.endsWith('/running') ? new Response('', {status: 500}) : fetch(url, options);
  });
  await running.press('Space');
  await page.getByText(words.en['app.failed'], { exact: true }).last().waitFor();
  await page.waitForFunction(value => document.querySelector('.check input').checked === value, before);
  expect(await running.isChecked() === before, 'failed setting restored');
  for (const [language, catalog] of Object.entries(words)) {
    await page.selectOption('#language', language);
    await page.getByRole('heading', { name: catalog['net.title'], exact: true }).waitFor();
    expect(await focus('#language'), language + ' language focus');
    expect(await fits(), language + ' network width');
    await zoom('200%');
    expect(await fits(), language + ' network at 200%');
    await click('[data-section="contacts"]');
    await wait('.code');
    expect(await fits(), language + ' contacts at 200%');
    await click('[data-section="chats"]');
    await wait('.list .row');
    expect(await fits(), language + ' list at 200%');
    await zoom('');
    await key('a[href="#/chat/1"]');
    await wait('.messages li');
    expect(await fits(), language + ' chat width');
    await zoom('200%');
    expect(await fits(), language + ' chat at 200%');
    expect(await page.locator('.messages .count').first().evaluate(node =>
      node.clientHeight <= parseFloat(getComputedStyle(node).lineHeight) + 1), language + ' counted state');
    await zoom('');
    await click('[data-section="network"]');
  }
  await page.evaluate(() => { say('private', false); gate(); });
  await page.waitForTimeout(75);
  expect(await page.locator('#live').textContent() === '', 'pending announcement after lock');
  await page.addInitScript(() => {
    Object.defineProperty(window, 'localStorage', { get() { throw new DOMException('unavailable'); } });
  });
  await page.reload();
  await page.waitForLoadState('networkidle');
  expect(await page.locator('.center h1').isVisible(), 'locked page without local storage');
  assert.deepEqual(issues, []);
}

(async () => {
  const server = spawn(process.env.PYTHON || 'python3', ['-m', 'dropnet_node.web.demo']);
  server.stderr.pipe(process.stderr);
  let browser;
  try {
    const lines = createInterface({input: server.stdout});
    const {value: line} = await lines[Symbol.asyncIterator]().next();
    assert.ok(line, 'demo stopped before becoming ready');
    const address = line.toString().trim().split(' ').pop();
    browser = await firefox.launch(process.env.FIREFOX
      ? { channel: 'moz-firefox', executablePath: process.env.FIREFOX } : {});
    console.log('Firefox', browser.version());
    const page = await browser.newPage({ viewport: {width: 1000, height: 720}, locale: 'en' });
    await check(page, address);
  } finally {
    server.kill();
    await browser?.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
