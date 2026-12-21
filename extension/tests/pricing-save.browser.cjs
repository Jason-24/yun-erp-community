// Modified by Yun-ERP maintainers for the local, authenticated community edition.
// Real extension -> collection API -> ERP editor, against an isolated database.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const { spawn } = require('node:child_process');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const project = path.resolve(__dirname, '../..');

test('confirm estimate saves price and package to collection only after confirmation', async () => {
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
        for (const line of output.split('\n')) if (line.startsWith('{')) {
          clearTimeout(timer); resolve(JSON.parse(line)); return;
        }
      });
      server.on('exit', code => { clearTimeout(timer); reject(new Error('API exited ' + code + ': ' + stderr)); });
    });
    const base = `http://127.0.0.1:${ready.port}`;
    browser = await chromium.launch({ headless: true, ...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE
      ? { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE } : {}) });
    const page = await browser.newPage({ viewport: { width: 1440, height: 1100 } });
    page.setDefaultTimeout(10000);
    const sourceUrl = 'https://detail.1688.com/offer/12345678.html';
    const source = { title: '测试收纳盒', sku: '12345678', platform: '1688', sourceUrl, price: 10,
      sourcePrice: 10, images: ['https://example.com/product.png'],
      skus: [{ sourceSku: 'red', title: '红色', price: 10, sourcePrice: 10, stock: 7, combo: { color: '红色' } },
        { sourceSku: 'blue', title: '蓝色', price: 12, sourcePrice: 12, stock: 9, combo: { color: '蓝色' } }] };
    // Seed an edited draft so confirmation must update it without re-collecting its content.
    const seeded = await (await page.request.post(base + '/api/products/collect', { data: { ...source, platform: 'manual' } })).json();
    assert.equal(seeded.code, 200);
    const id = seeded.data.id;
    await page.request.put(base + '/api/products/' + id, { data: { platform: '1688' } });
    const readSaved = async () => (await (await page.request.get(base + '/api/products/' + id)).json()).data;
    const errors = [], requests = [];
    let failSave = true, delayCalc = false, releaseCalc;
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/*', async route => {
      const request = route.request(), url = new URL(request.url());
      const headers = { 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': 'Content-Type',
        'Access-Control-Allow-Methods': 'GET, POST, OPTIONS' };
      if (!url.pathname.startsWith('/api/')) return route.fulfill({ contentType: 'text/html',
        body: '<!doctype html><html><head><meta charset="utf-8"><title>测试收纳盒</title></head><body><h1>测试收纳盒</h1></body></html>' });
      if (request.method() === 'OPTIONS') return route.fulfill({ status: 204, headers });
      if (url.pathname === '/api/pricing/calculate' && delayCalc) await new Promise(resolve => { releaseCalc = resolve; });
      if (url.pathname === '/api/products/collect' && failSave) {
        failSave = false;
        return route.fulfill({ headers, json: { code: 503, msg: '测试保存失败，可重试' } });
      }
      const response = await route.fetch({ url: base + url.pathname + url.search });
      const data = await response.json();
      requests.push({ path: url.pathname, method: request.method(), body: request.postDataJSON(), data });
      return route.fulfill({ response, headers: { ...response.headers(), ...headers } });
    });
    await page.goto(sourceUrl);
    await page.evaluate(({ base, source }) => {
      localStorage.setItem('yunERP-fb-collapsed', 'expanded');
      window.chrome = { runtime: { getURL: () => 'data:image/svg+xml,<svg xmlns="http://www.w3.org/2000/svg"/>',
        onMessage: { addListener() {} } }, storage: { local: {
        get: (_keys, callback) => callback({ yunERPSettings: { apiBaseUrl: base } }),
        set: (_items, callback) => callback && callback() }, onChanged: { addListener() {} } } };
      window.__source = source;
    }, { base, source });
    const manifest = JSON.parse(fs.readFileSync(path.join(project, 'extension/manifest.json'), 'utf8'));
    const entry = manifest.content_scripts.find(entry => entry.matches.includes('https://*.1688.com/*'));
    for (const file of entry.js) await page.addScriptTag({ path: path.join(project, 'extension', file) });
    await page.evaluate(() => { window.__yunERPGetLastProduct = () => __source; });
    await page.locator('#yunerp-floating-bar-host').locator('#goFbPricing').click();
    const drawer = page.locator('#yunerp-profit-calc-host');
    const field = name => drawer.locator(`[data-p="${name}"]`);
    assert.equal(await field('displayCurrency').inputValue(), 'CNY');
    for (const [name, value] of Object.entries({ costCny: '100', weightG: '550', lengthMm: '220', widthMm: '150', heightMm: '80', targetMargin: '25' })) {
      await field(name).fill(value);
    }
    const calculate = async () => {
      await drawer.locator('#goCalcPrice').click();
      await drawer.locator('#goApplyPricing').waitFor();
    };
    await calculate();
    assert.equal((await readSaved()).price, 10, 'calculating alone must not modify the draft');
    await drawer.locator('#goApplyPricing').click();
    assert.match(await drawer.locator('#goPricingSaveStatus').innerText(), /请选择/);
    await drawer.locator('#goPricingScope').selectOption('all');
    await drawer.locator('#goApplyPricing').click();
    await page.waitForFunction(() => document.querySelector('#yunerp-profit-calc-host').shadowRoot.textContent.includes('测试保存失败'));
    assert.equal((await readSaved()).price, 10);
    assert.equal(await drawer.locator('#goApplyPricing').isEnabled(), true);
    await drawer.locator('#goApplyPricing').click();
    await page.waitForFunction(() => document.querySelector('#yunerp-profit-calc-host').shadowRoot.querySelector('#goPricingSaveStatus').textContent.includes('已保存到采集箱'));
    const result = requests.findLast(r => r.path === '/api/pricing/calculate').data.data;
    const saved = await readSaved();
    const expected = Math.ceil(result.suggested_price / 12.5 * 100 - 1e-8) / 100;
    assert.ok((await drawer.locator('#goResultBox').innerText()).includes('建议售价 ¥' +
      expected.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })),
      'the CNY price displayed must match the amount saved without double conversion');
    assert.equal(saved.id, id); assert.equal(saved.price, expected); assert.equal(saved.currency, 'CNY');
    assert.deepEqual([saved.weight, saved.length, saved.width, saved.height], [550, 220, 150, 80]);
    assert.deepEqual(saved.skus.map(sku => sku.sourcePrice), [10, 12]);
    assert.deepEqual(saved.skus.map(sku => sku.price), [expected, expected]);
    assert.deepEqual(saved.skus.map(sku => sku.weight), [550, 550]);
    assert.equal(saved.platform, '1688');
    assert.equal(requests.filter(r => r.path === '/api/publish').length, 0);
    assert.equal(await drawer.locator('#goApplyPricing').isDisabled(), true);
    const screenshot = path.join(project, 'outputs/plugin-pricing-confirmation.png');
    await page.screenshot({ path: screenshot, animations: 'disabled' });

    // Any changed package invalidates confirmation, and late replies cannot re-enable an old estimate.
    await field('weightG').fill('600');
    assert.equal(await drawer.locator('#goApplyPricing').isDisabled(), true);
    delayCalc = true;
    await drawer.locator('#goCalcPrice').click();
    for (let i = 0; !releaseCalc && i < 100; i++) await page.waitForTimeout(20);
    assert.ok(releaseCalc);
    await field('lengthMm').fill('230');
    releaseCalc(); delayCalc = false;
    await page.waitForTimeout(200);
    assert.equal(await drawer.locator('#goApplyPricing').count(), 0);
    await calculate();
    await drawer.locator('#goPricingScope').selectOption('sku:blue');
    await drawer.locator('#goApplyPricing').click();
    await page.waitForFunction(() => document.querySelector('#yunerp-profit-calc-host').shadowRoot.querySelector('#goPricingSaveStatus').textContent.includes('已保存到采集箱'));
    const single = await readSaved();
    assert.equal(single.skus[0].weight, 550); assert.equal(single.skus[1].weight, 600);
    assert.equal(single.skus[0].length, 220); assert.equal(single.skus[1].length, 230);
    assert.equal(single.weight, 550);
    assert.deepEqual(errors, []);

    // The real collection editor opens with the persisted selling prices and package values.
    const editor = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
    await editor.route('**/*', route => new URL(route.request().url()).origin === base ? route.continue() : route.abort());
    await editor.goto(base + '/#/collect');
    await editor.locator('.erp-prod-title').first().click();
    await editor.waitForURL(base + '/#/collect/edit/' + id);
    await editor.locator('#tab-skus').click();
    const rows = editor.locator('#pane-skus .el-table__body tr');
    await rows.nth(1).waitFor();
    for (const [i, sku] of single.skus.entries()) {
      const row = rows.nth(i);
      assert.equal(Number(await row.locator('[data-field="sku-price"] input').inputValue()), sku.price);
      assert.equal(Number(await row.locator('[data-field="sku-weight"] input').inputValue()), sku.weight);
      for (const [placeholder, key] of [['长', 'length'], ['宽', 'width'], ['高', 'height']]) {
        assert.equal(Number(await row.getByPlaceholder(placeholder, { exact: true }).inputValue()), sku[key]);
      }
    }
  } finally {
    if (browser) await browser.close();
    server.stdin.end('\n');
    if (server.exitCode === null) await new Promise(resolve => server.once('exit', resolve));
  }
});
