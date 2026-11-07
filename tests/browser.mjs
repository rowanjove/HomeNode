import assert from 'node:assert/strict';
import { mkdir, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { performance } from 'node:perf_hooks';

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_CORE || 'playwright-core');
const base = process.env.HOMENODE_URL || 'http://127.0.0.1:18848';
const out = process.env.HOMENODE_TEST_OUTPUT || '.test-output';
const mock = process.env.HOMENODE_MOCK === '1';
const browser = await chromium.launch({
  executablePath: process.env.CHROMIUM_PATH || undefined,
  headless: true,
  args: ['--no-proxy-server', '--disable-background-networking'],
});
const errors = [];
const results = {};
await mkdir(out, { recursive: true });

try {
  for (const width of [1280, 1440, 1920, 375, 390, 430]) {
    const mobile = width < 768;
    const context = await browser.newContext({ viewport: { width, height: mobile ? 844 : 1000 },
      isMobile: mobile, hasTouch: mobile, deviceScaleFactor: 1, locale: 'zh-CN', timezoneId: 'UTC' });
    const page = await context.newPage();
    page.on('pageerror', error => errors.push(error.message));
    const started = performance.now();
    await page.goto(base, { waitUntil: 'domcontentloaded' });
    await page.getByText('连接正常', { exact: true }).waitFor();
    const ready = performance.now() - started;
    const status = await page.evaluate(() => ({
      fcp: Math.round(performance.getEntriesByName('first-contentful-paint')[0]?.startTime ?? 0),
      transfer: performance.getEntriesByType('resource').reduce((sum, item) => sum + item.encodedBodySize, 0),
    }));
    assert.equal(await page.locator('.stat').count(), 4);
    assert.ok(await page.locator('.device-row').count() > 0);
    if (width === 1440 || width === 390) await page.screenshot({ path: `${out}/overview-${width}.png`, fullPage: true, animations: 'disabled' });
    const routes = ['overview', 'devices', 'network', 'services', 'activity'];
    for (const route of routes) {
      await page.evaluate(value => { location.hash = value; }, route);
      await page.waitForFunction(value => document.querySelector('main').dataset.view === value, route);
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `${route} overflows at ${width}px`);
      if ((width === 1440 || width === 390) && ['devices', 'network', 'services'].includes(route)) {
        const region = { devices: '.device-row', network: '.traffic-paused', services: '.task-row' }[route];
        await page.locator(region).first().waitFor();
        await page.screenshot({ path: `${out}/${route}-${width}.png`, fullPage: route !== 'devices', animations: 'disabled' });
      }
    }
    await page.evaluate(() => { location.hash = 'devices/all'; });
    const first = page.locator('.device-row').first();
    await first.waitFor();
    await first.locator('.device-name').press('Enter');
    await page.getByRole('dialog', { name: '设备详情' }).waitFor();
    assert.equal(await page.locator('dialog .facts > div').count(), 6);
    if (width === 390 || width === 1440) await page.screenshot({ path: `${out}/drawer-${width}.png`, animations: 'disabled' });
    await page.keyboard.press('Escape');
    await page.getByRole('dialog').waitFor({ state: 'hidden' });
    if (mobile) {
      await page.locator('#mobile-more').click();
      await page.getByRole('dialog', { name: '更多' }).getByRole('link', { name: '服务' }).click();
      await page.waitForFunction(() => document.querySelector('main').dataset.view === 'services');
    }
    results[width] = { readyMs: Math.round(ready), ...status, pages: routes.length };
    await context.close();
  }

  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(base + '/#devices');
  const rows = page.locator('.device-row');
  await rows.first().waitFor();
  const total = await rows.count();
  if (mock) assert.equal(total, 30);
  await page.locator('#device-search').fill('zz-no-device-zz');
  await page.getByText('没有匹配的设备').waitFor();
  await page.locator('#device-search').clear();
  await page.locator('#device-sort').selectOption('ip');
  await page.locator('[data-filter="online"]').click();
  assert.ok(await rows.count() < total);
  await page.locator('[data-filter="all"]').click();
  assert.equal(await rows.count(), total);
  await rows.first().evaluate(row => { row.dataset.sentinel = 'preserved'; });
  await page.getByRole('button', { name: '刷新数据' }).click();
  await page.waitForTimeout(600);
  assert.equal(await rows.first().getAttribute('data-sentinel'), 'preserved');
  await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
  assert.ok(await page.evaluate(() => scrollY > 0));
  await page.evaluate(() => window.scrollTo(0, 0));

  const cdp = await page.context().newCDPSession(page);
  await cdp.send('Performance.enable');
  async function heap() {
    await cdp.send('HeapProfiler.collectGarbage');
    const result = await cdp.send('Runtime.getHeapUsage');
    const { nodes, jsEventListeners } = await cdp.send('Memory.getDOMCounters');
    return { used: result.usedSize, nodes, jsEventListeners };
  }
  const before = await heap();
  for (let iteration = 0; iteration < 100; iteration++) {
    await rows.nth(iteration % Math.min(total, 10)).locator('.device-name').press('Enter');
    await page.getByRole('dialog', { name: '设备详情' }).waitFor();
    await page.keyboard.press('Escape');
  }
  const after = await heap();
  assert.ok(after.used - before.used < 2_000_000, 'drawer heap retained too much memory');
  assert.ok(after.nodes - before.nodes < 150, 'drawer retained DOM nodes');
  results.drawers = { count: 100, total, before, after };
  if (mock) {
    const dialog = page.getByRole('dialog');
    const row = ip => rows.filter({ has: page.locator(`.device-ip[data-ip="${ip}"]`) });
    const open = async ip => {
      await row(ip).locator('.device-name').press('Enter');
      await dialog.waitFor();
    };
    const close = async () => {
      await page.keyboard.press('Escape');
      await dialog.waitFor({ state: 'hidden' });
    };
    await page.getByText('Mock 演示', { exact: true }).waitFor();
    const laptop = row('192.0.2.2');
    await laptop.locator('.device-name').dblclick();
    const inline = page.getByRole('textbox', { name: '编辑设备名称' });
    await inline.fill('保留输入');
    await page.getByRole('button', { name: '刷新数据' }).evaluate(button => button.click());
    await page.waitForTimeout(400);
    assert.equal(await inline.inputValue(), '保留输入');
    await inline.press('Escape');
    await laptop.locator('.device-name').dblclick();
    await inline.fill('端到端验收电脑');
    await inline.press('Enter');
    await laptop.getByRole('button', { name: '端到端验收电脑', exact: true }).waitFor();
    await open('192.0.2.2');
    await dialog.locator('[name=category]').selectOption('computer');
    await dialog.getByRole('button', { name: '保存修改' }).click();
    await dialog.getByText('设备资料已保存').waitFor();
    await dialog.getByRole('button', { name: '标记已知' }).click();
    await dialog.getByText('已标记为已知设备').waitFor();
    assert.equal(await laptop.locator('.new-tag').count(), 0);
    await close();
    for (const [ip, message] of [['192.0.2.1', 'ms'], ['192.0.2.3', '无法连接'], ['192.0.2.4', '请求超时']]) {
      await open(ip);
      await dialog.getByRole('button', { name: '立即 Ping' }).click();
      await dialog.locator('#detail-ping').filter({ hasText: message }).waitFor();
      assert.match(await dialog.locator('.facts').textContent(), /在线/);
      await close();
    }
    await open('192.0.2.30');
    await dialog.getByText(/没有可用的 MAC/).waitFor();
    await close();
    await page.getByRole('button', { name: '重新扫描' }).click();
    assert.equal(await page.locator('#scan-button').isDisabled(), true);
    await page.getByText('局域网扫描完成', { exact: true }).waitFor();
    await open('192.0.2.5');
    await dialog.getByRole('button', { name: '忘记此设备' }).click();
    await dialog.getByText(/再次被发现/).waitFor();
    await dialog.getByRole('button', { name: '取消' }).click();
    await dialog.getByRole('button', { name: '忘记此设备' }).click();
    await dialog.getByRole('button', { name: '确认忘记' }).click();
    await row('192.0.2.5').waitFor({ state: 'detached' });
    assert.equal(await rows.count(), 29);

    await page.evaluate(() => { location.hash = 'network'; });
    await page.getByRole('button', { name: '扫描热点' }).click();
    await page.locator('.wifi-results').getByText('隐藏网络').waitFor();
    await page.getByRole('button', { name: '信道分布' }).click();
    assert.equal(await page.locator('.channels > div').count(), 3);
    await page.evaluate(() => { location.hash = 'services'; });
    await page.getByRole('button', { name: 'PicoClaw详情' }).click();
    await dialog.getByText('demo-model').waitFor();
    await close();
    await page.getByRole('button', { name: '执行历史' }).click();
    await dialog.locator('.history-list > li').first().waitFor();
    assert.equal(await dialog.locator('.history-list > li').count(), 5);
    await close();
    await page.evaluate(() => { location.hash = 'activity'; });
    await page.getByRole('button', { name: '加载更多' }).click();
    await page.waitForFunction(() => document.querySelectorAll('#events-body li').length > 50);
    await page.locator('#event-type').selectOption('automation');
    await page.waitForFunction(() => [...document.querySelectorAll('#events-body .event-meta span')].length &&
      [...document.querySelectorAll('#events-body .event-meta span')].every(node => node.textContent === '自动化'));

    await page.evaluate(() => { location.hash = 'devices'; });
    await rows.first().waitFor();
    await page.route('**/api/devices', route => route.abort());
    await page.getByRole('button', { name: '刷新数据' }).click();
    await page.getByText('无法连接设备', { exact: true }).waitFor();
    assert.equal(await rows.count(), 29);
    await page.unroute('**/api/devices');
    await page.getByRole('button', { name: '刷新数据' }).click();
    await page.getByText('连接正常', { exact: true }).waitFor();

    let requests = 0;
    page.on('request', req => { if (req.url().includes('/api/')) requests++; });
    await page.evaluate(() => {
      Object.defineProperty(document, 'hidden', { configurable: true, value: true });
      document.dispatchEvent(new Event('visibilitychange'));
    });
    const baseline = requests;
    await page.waitForTimeout(6300);
    assert.equal(requests, baseline);
    await page.evaluate(() => {
      delete document.hidden;
      document.dispatchEvent(new Event('visibilitychange'));
    });
    await page.waitForTimeout(500);
    assert.ok(requests > baseline);
    results.mock = { initialDevices: 30, tested: ['inline edit', 'category', 'acknowledge', 'ICMP outcomes', 'missing MAC',
      'single scan', 'delete and cancel', 'nearby scan and channels', 'service and history', 'event filters and pagination',
      'last known state and recovery', 'hidden-tab scheduler'] };
  }
  await page.close();
  assert.deepEqual(errors, []);
  await writeFile(`${out}/browser-results.json`, JSON.stringify(results, null, 2));
  console.log(JSON.stringify(results, null, 2));
} finally {
  await browser.close();
}
