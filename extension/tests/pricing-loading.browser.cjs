// Verify the actual manifest script lists, including supplier pages.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const root = path.resolve(__dirname, '..');
const manifest = JSON.parse(fs.readFileSync(path.join(root, 'manifest.json'), 'utf8'));
const pricing = 'features/pricing/profit-calculator.js';
const toolbar = 'features/floating-bar/floating-bar.js';

test('every manifest toolbar entry loads pricing and its dependencies first', () => {
  for (const entry of manifest.content_scripts.filter(entry => entry.js.includes(toolbar))) {
    const label = entry.matches.join(', ');
    const pricingIndex = entry.js.indexOf(pricing);
    assert.ok(pricingIndex >= 0, `missing pricing module: ${label}`);
    assert.ok(pricingIndex < entry.js.indexOf(toolbar), `pricing must precede toolbar: ${label}`);
    for (const dependency of ['core/namespace.js', 'core/config.js', 'core/api-client.js',
      'core/dom-utils.js', 'components/design-tokens.js', 'components/base-component.js']) {
      assert.ok(entry.js.indexOf(dependency) >= 0 && entry.js.indexOf(dependency) < pricingIndex,
        `missing or misordered ${dependency}: ${label}`);
    }
  }
});

test('supplier pages open pricing and profit using exactly the manifest scripts', async () => {
  const browser = await chromium.launch({ headless: true, ...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE
    ? { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE } : {}) });
  try {
    const entries = manifest.content_scripts.filter(entry => entry.js.some(file => file.startsWith('features/scanners/')));
    for (const entry of entries) {
      const url = entry.matches[0].includes('1688.com') ? 'https://detail.1688.com/offer/12345678.html'
        : entry.matches[0].replace('https://*.', 'https://www.').replace('/*', '/');
      const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
      const errors = [], payloads = [];
      page.on('pageerror', error => errors.push(error.message));
      await page.route('**/*', route => {
        const request = route.request();
        const pathname = new URL(request.url()).pathname;
        if (pathname.startsWith('/api/')) {
          const headers = { 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': 'Content-Type',
            'Access-Control-Allow-Methods': 'GET, POST, OPTIONS' };
          if (request.method() === 'OPTIONS') return route.fulfill({ status: 204, headers });
          if (request.method() === 'POST') payloads.push({ path: pathname, body: request.postDataJSON() });
          const data = pathname === '/api/config/pricing'
            ? { exchange_rate_cny_to_rub: 12.5, profit_margin: 1.3333333333333333 }
            : { suggested_price: 2083.33, old_price: 2500, profit: 520.83, profit_rate: 0.25 };
          return route.fulfill({ headers, json: { code: 200, data } });
        }
        return route.fulfill({ contentType: 'text/html', body: '<!doctype html><html><head><meta charset="utf-8"><title>商品测试页</title></head><body><h1>商品测试页</h1></body></html>' });
      });
      await page.goto(url);
      await page.evaluate(() => {
        localStorage.setItem('yunERP-fb-collapsed', 'expanded');
        window.chrome = {
          runtime: { getURL: () => 'data:image/svg+xml,<svg xmlns="http://www.w3.org/2000/svg"/>',
            onMessage: { addListener() {} } },
          storage: { local: { get: (_keys, callback) => callback({}), set: (_items, callback) => callback && callback() },
            onChanged: { addListener() {} } },
        };
      });
      // No extra scripts are injected outside the manifest: this catches modules
      // that work in isolation but are missing from a particular site's bundle.
      for (const file of entry.js) await page.addScriptTag({ path: path.join(root, file) });
      assert.equal(await page.evaluate(() => typeof __yunERPOpenPricingTool), 'function', url);
      assert.equal(await page.evaluate(() => typeof __yunERPOpenProfitCalculator), 'function', url);
      // Supply a cached scan so this module-loading test does not wait for each
      // site's remote product widgets to render on the isolated fixture page.
      await page.evaluate(() => {
        window.__yunERPGetLastProduct = () => ({ sku: '12345678', title: '商品测试页', costCny: 100 });
      });
      const floating = page.locator('#yunerp-floating-bar-host');
      await floating.locator('#goFbPricing').click();
      const drawer = page.locator('#yunerp-profit-calc-host');
      await drawer.locator('#goCalcPrice').waitFor();
      await drawer.locator('[data-p="costCny"]').fill('100');
      await drawer.locator('#goCalcPrice').click();
      await page.waitForFunction(() => document.querySelector('#yunerp-profit-calc-host').shadowRoot
        .querySelector('#goResultBox').textContent.includes('建议售价'));
      assert.equal(payloads[0].path, '/api/pricing/calculate', url);
      assert.equal(payloads[0].body.costCny, 100, url);
      assert.equal(payloads[0].body.targetMargin, 0.25, url);
      if (url.includes('1688.com')) {
        const output = path.resolve(root, '../outputs/plugin-pricing-1688.png');
        fs.mkdirSync(path.dirname(output), { recursive: true });
        await page.screenshot({ path: output, animations: 'disabled' });
      }
      await drawer.locator('#goCloseBtn').click();
      if (await floating.locator('.go-fb').getAttribute('data-state') === 'collapsed') {
        await floating.locator('#goFbToggle').click();
      }
      await floating.locator('#goFbProfit').click();
      await drawer.locator('#goCalcProfit').waitFor();
      assert.deepEqual(errors, [], url);
      await page.close();
    }
  } finally { await browser.close(); }
});
