// Modified by Yun-ERP maintainers for the local, authenticated community edition.
// Uses an isolated database and the real pricing API; never touches production data.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const { spawn } = require('node:child_process');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const project = path.resolve(__dirname, '../..');

test('extension pricing: toolbar inputs, real API amounts, percentages, fees and delayed config', async () => {
  const python = process.env.YUN_ERP_TEST_PYTHON || path.join(project, process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python');
  const server = spawn(python, ['backend/tests/cel_browser_server.py'], {
    cwd: project, env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
  });
  let browser, stderr = '';
  server.stderr.on('data', data => { stderr += data; });
  try {
    const ready = await new Promise((resolve, reject) => {
      let output = '';
      const timer = setTimeout(() => reject(new Error('API startup timed out: ' + stderr)), 45000);
      server.stdout.on('data', data => {
        output += data;
        for (const line of output.split('\n')) {
          if (line.startsWith('{')) { clearTimeout(timer); resolve(JSON.parse(line)); return; }
        }
      });
      server.on('exit', code => { clearTimeout(timer); reject(new Error('API exited ' + code + ': ' + stderr)); });
    });
    const base = `http://127.0.0.1:${ready.port}`;
    browser = await chromium.launch({ headless: true, ...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE
      ? { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE } : {}) });
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    const errors = [], requests = [];
    page.on('pageerror', error => errors.push(error.message));
    let releaseConfig, configBlocked = false;
    await page.route('**/*', async route => {
      const request = route.request();
      const url = new URL(request.url());
      if (url.pathname.startsWith('/api/')) {
        if (request.method() === 'OPTIONS') {
          return route.fulfill({ status: 204, headers: { 'Access-Control-Allow-Origin': '*',
            'Access-Control-Allow-Headers': 'Content-Type', 'Access-Control-Allow-Methods': 'GET, POST, PUT, OPTIONS' } });
        }
        if (configBlocked && url.pathname === '/api/config/pricing' && request.method() === 'GET') {
          await new Promise(resolve => { releaseConfig = resolve; });
        }
        const response = await route.fetch({ url: base + url.pathname });
        const data = await response.json();
        requests.push({ path: url.pathname, method: request.method(), body: request.postDataJSON(), data });
        return route.fulfill({ response, headers: { ...response.headers(), 'Access-Control-Allow-Origin': '*' } });
      }
      return route.fulfill({ contentType: 'text/html', body: '<!doctype html><html><body></body></html>' });
    });
    await page.goto('https://seller.ozon.ru/app');
    for (const file of ['core/namespace.js', 'components/design-tokens.js', 'core/dom-utils.js']) {
      await page.addScriptTag({ path: path.join(project, 'extension', file) });
    }
    await page.evaluate(base => {
      localStorage.setItem('yunERP-fb-collapsed', 'expanded');
      YunERP.core.Config = { getApiBaseUrl: async () => base };
      window.chrome = { runtime: { getURL: () => 'data:image/svg+xml,<svg xmlns="http://www.w3.org/2000/svg"/>',
        onMessage: { addListener() {} } } };
      window.__yunERPGetLastProduct = () => ({ sku: '1234', costCny: 100, weightG: 500,
        length: 200, width: 100, height: 50, price: 3000, descriptionCategoryId: 42 });
    }, base);
    for (const file of ['core/api-client.js', 'components/base-component.js', 'components/ui-primitives.js',
      'features/pricing/profit-calculator.js', 'features/floating-bar/floating-bar.js']) {
      await page.addScriptTag({ path: path.join(project, 'extension', file) });
    }
    const toolbar = page.locator('#yunerp-floating-bar-host');
    await toolbar.locator('#goFbPricing').click();
    const drawer = page.locator('#yunerp-profit-calc-host');
    const field = name => drawer.locator(`[data-p="${name}"]`);
    await page.waitForFunction(() => document.querySelector('#yunerp-profit-calc-host').shadowRoot
      .querySelector('#goExchangeRate').value === '12.5');
    assert.equal(await field('displayCurrency').inputValue(), 'CNY');
    await field('displayCurrency').selectOption('RUB');
    assert.equal(await field('costCny').inputValue(), '100');
    assert.equal(await field('weightG').inputValue(), '500');
    assert.equal(await field('lengthMm').inputValue(), '200');
    await drawer.locator('#goAdvancedToggle').click();
    assert.equal(await field('descriptionCategoryId').inputValue(), '42');
    for (const [key, value] of Object.entries({ targetMargin: '25', vatRate: '5', incomeTaxRate: '3',
      returnRate: '2', lossRate: '1', packagingFee: '8', otherCost: '4' })) {
      await field(key).fill(value);
    }
    await drawer.locator('#goCalcPrice').click();
    await page.waitForFunction(() => document.querySelector('#yunerp-profit-calc-host').shadowRoot
      .querySelector('#goResultBox').textContent.includes('建议售价'));
    const priced = requests.findLast(r => r.path === '/api/pricing/calculate');
    assert.equal(priced.data.code, 200);
    assert.equal(priced.body.targetMargin, 0.25);
    assert.equal(priced.body.storeCurrency, 'RUB');
    assert.equal(priced.body.exchangeRate, undefined);
    assert.deepEqual(priced.body.overrides, { vat_rate: 0.05, individual_tax_rate: 0.03,
      return_rate: 0.02, loss_rate: 0.01, packaging_fee: 8, other_cost: 4 });
    const expectedPrice = await page.evaluate(data => ({ price: YunERP.utils.formatRub(data.suggested_price),
      old: YunERP.utils.formatRub(data.old_price), margin: Math.round(data.profit_rate * 10000) / 100 }), priced.data.data);
    const result = await drawer.locator('#goResultBox').innerText();
    assert.ok(result.includes(expectedPrice.price));
    assert.ok(result.includes(expectedPrice.old));
    assert.ok(result.includes(`毛利率 ${expectedPrice.margin}%`));
    assert.ok(priced.data.data.suggested_price > 1000);

    await drawer.locator('#goSaveAdvanced').click();
    await page.waitForFunction(() => document.querySelector('#yunerp-profit-calc-host').shadowRoot.textContent.includes('已保存到后端'));
    const saved = requests.findLast(r => r.method === 'PUT');
    assert.equal(saved.body.profitMargin, 1 / 0.75);
    assert.equal(saved.body.individualTaxRate, 0.03);
    assert.equal(saved.data.data.vat_rate, 0.05);
    assert.equal(saved.data.data.individual_tax_rate, 0.03);

    // The profit entry must also carry the product's selling price.
    await drawer.locator('#goCloseBtn').click();
    if (await toolbar.locator('.go-fb').getAttribute('data-state') === 'collapsed') await toolbar.locator('#goFbToggle').click();
    await toolbar.locator('#goFbProfit').click();
    assert.equal(await field('sellPriceRub').inputValue(), '3000');
    await drawer.locator('#goCalcProfit').click();
    await page.waitForFunction(() => document.querySelector('#yunerp-profit-calc-host').shadowRoot
      .querySelector('#goResultBox').textContent.includes('毛利率'));
    const profited = requests.findLast(r => r.path === '/api/pricing/profit');
    const expectedProfit = await page.evaluate(data => ({ amount: YunERP.utils.formatRub(data.profit),
      margin: Math.round(data.profit_rate * 10000) / 100 }), profited.data.data);
    assert.ok((await drawer.locator('#goResultBox').innerText()).includes(expectedProfit.amount));
    assert.ok((await drawer.locator('#goResultBox').innerText()).includes(`毛利率 ${expectedProfit.margin}%`));

    // A delayed config response must preserve the active input and visible result.
    await drawer.locator('#goCloseBtn').click();
    configBlocked = true;
    if (await toolbar.locator('.go-fb').getAttribute('data-state') === 'collapsed') await toolbar.locator('#goFbToggle').click();
    await toolbar.locator('#goFbPricing').click();
    await field('costCny').fill('123.45');
    await field('costCny').focus();
    for (let i = 0; !releaseConfig && i < 100; i++) await page.waitForTimeout(20);
    assert.ok(releaseConfig);
    const configResponse = page.waitForResponse(r => r.url().endsWith('/api/config/pricing'));
    releaseConfig(); configBlocked = false;
    await configResponse;
    assert.equal(await field('costCny').inputValue(), '123.45');
    assert.equal(await field('costCny').evaluate(el => el.getRootNode().activeElement === el), true);
    await field('targetMargin').fill('100');
    await drawer.locator('#goCalcPrice').click();
    await page.waitForFunction(() => document.querySelector('#yunerp-profit-calc-host').shadowRoot
      .querySelector('#goResultBox').textContent.includes('目标毛利率必须'));
    assert.equal(requests.filter(r => r.path === '/api/pricing/calculate').length, 1);

    // Fresh drawers read snake_case config fields as UI percentages.
    await page.evaluate(async () => {
      window.__yunERPOpenPricingTool().destroy();
      localStorage.removeItem('yunERP-profit-calc-params');
      window.__freshCalculator = new YunERP.features.pricing.ProfitCalculator();
      __freshCalculator.open({ tab: 'pricing' });
      await __freshCalculator.configReady;
    });
    await drawer.locator('#goAdvancedToggle').click();
    assert.equal(await field('targetMargin').inputValue(), '25');
    assert.equal(await field('vatRate').inputValue(), '5');
    assert.equal(await field('incomeTaxRate').inputValue(), '3');
    assert.equal(await field('displayCurrency').inputValue(), 'CNY');
    assert.equal(await field('packagingFee').inputValue(), '0.64');

    // CNY input amounts convert once into canonical RUB API amounts. Switching
    // units preserves values and does not change fees, margins or thresholds.
    await field('packagingFee').fill('2');
    await field('otherCost').fill('1');
    await drawer.locator('#goCalcPrice').click();
    await drawer.locator('#goApplyPricing').waitFor();
    const cnyPriced = requests.findLast(r => r.path === '/api/pricing/calculate');
    assert.equal(cnyPriced.body.storeCurrency, 'RUB');
    assert.equal(cnyPriced.body.overrides.packaging_fee, 25);
    assert.equal(cnyPriced.body.overrides.other_cost, 12.5);
    const cnyPrice = Math.ceil(cnyPriced.data.data.suggested_price / 12.5 * 100 - 1e-8) / 100;
    assert.ok((await drawer.locator('#goResultBox').innerText()).includes('建议售价 ¥' +
      cnyPrice.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })));
    await field('displayCurrency').selectOption('RUB');
    assert.equal(await drawer.locator('#goApplyPricing').count(), 0, 'currency changes require a new confirmation');
    assert.equal(await field('packagingFee').inputValue(), '25');
    await field('displayCurrency').selectOption('CNY');
    assert.equal(await field('packagingFee').inputValue(), '2');
    await drawer.locator('[data-tab="profit"]').click();
    assert.equal(await field('sellPriceRub').inputValue(), '240');
    await field('sellPriceRub').fill('200');
    await drawer.locator('#goCalcProfit').click();
    await page.waitForFunction(() => document.querySelector('#yunerp-profit-calc-host').shadowRoot
      .querySelector('#goResultBox').textContent.includes('毛利率'));
    const cnyProfit = requests.findLast(r => r.path === '/api/pricing/profit');
    assert.equal(cnyProfit.body.sellPriceRub, 2500);
    const profitCny = (cnyProfit.data.data.profit / 12.5).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    assert.ok((await drawer.locator('#goResultBox').innerText()).includes('¥' + profitCny));
    await field('displayCurrency').selectOption('RUB');
    assert.equal(await field('sellPriceRub').inputValue(), '2500');
    await field('displayCurrency').selectOption('CNY');
    const missingRate = await page.evaluate(() => {
      __freshCalculator.params.exchangeRate = null;
      try { __freshCalculator._requestParams(); } catch (error) { return error.message; }
    });
    assert.match(missingRate, /有效的系统汇率/);
    assert.deepEqual(errors, []);
  } catch (error) {
    console.error(error);
    throw error;
  } finally {
    if (browser) await browser.close();
    server.stdin.end('\n');
    if (server.exitCode === null) await new Promise(resolve => server.once('exit', resolve));
  }
});
