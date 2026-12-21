// Real manifest scripts, isolated supplier page and API fixtures.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const root = path.resolve(__dirname, '..');

test('selected category follows supplier pricing, profit, picker changes and confirmed collection', async () => {
  const browser = await chromium.launch({ headless: true, ...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE
    ? { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE } : {}) });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
    const errors = [], requests = [];
    let treeFailure = false;
    page.on('pageerror', error => errors.push(error.message));
    const tree = [{ description_category_id: 100, category_name_zh: '小百货和配饰', children: [
      { description_category_id: 200, category_name_zh: '配饰', children: [
        { type_id: 300, type_name_zh: '包/袋', type_name_ru: 'Сумки' },
        { type_id: 301, type_name_zh: '背包', type_name_ru: 'Рюкзаки' },
        { type_id: 302, type_name_zh: '禁用类型', disabled: true },
      ] },
    ] }];
    await page.route('**/*', route => {
      const request = route.request();
      const pathname = new URL(request.url()).pathname;
      if (!pathname.startsWith('/api/')) return route.fulfill({ contentType: 'text/html; charset=utf-8', body: `<!doctype html><html><head><meta charset="utf-8"></head><body>
        <div class="title-content"><h1>女式单肩斜挎包</h1></div><div class="price-content">¥18.80 起</div>
        <div class="sku-item-wrapper"><span class="sku-item-name">紫色</span></div>
        <table><tr><th>颜色</th><th>长(cm)</th><th>宽(cm)</th><th>高(cm)</th><th>体积(cm³)</th><th>重量(g)</th></tr>
          <tr><td>紫色</td><td>25</td><td>10</td><td>21</td><td>5250</td><td>270</td></tr>
          <tr><td>黑色</td><td>25</td><td>10</td><td>21</td><td>5250</td><td>270</td></tr></table></body></html>` });
      const headers = { 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': 'Content-Type',
        'Access-Control-Allow-Methods': 'GET, POST, OPTIONS' };
      if (request.method() === 'OPTIONS') return route.fulfill({ status: 204, headers });
      if (request.method() === 'POST') requests.push({ path: pathname, body: request.postDataJSON() });
      if (pathname === '/api/categories') return route.fulfill({ headers, json: treeFailure
        ? { code: 503, msg: '暂时离线' } : { code: 200, data: tree } });
      const data = pathname === '/api/config/pricing' ? { exchange_rate_cny_to_rub: 12.5, exchangeRateSettings: { revision: 1 } }
        : pathname === '/api/products/collect' ? { price: 80, currency: 'CNY' }
        : { suggested_price: 1000, old_price: 1200, profit: 250, profit_rate: .25,
          commission_source: 'category', commission_rate: .15, cost_breakdown: { est_commission_rate: .15 } };
      return route.fulfill({ headers, json: { code: 200, data } });
    });
    await page.goto('https://detail.1688.com/offer/12345678.html');
    await page.evaluate(() => {
      localStorage.setItem('yunERP-fb-collapsed', 'expanded');
      localStorage.setItem('yunERP-profit-calc-params', JSON.stringify({ descriptionCategoryId: 999, typeId: 888, costCny: 777 }));
      window.chrome = { runtime: { getURL: () => 'data:image/svg+xml,<svg xmlns="http://www.w3.org/2000/svg"/>',
        onMessage: { addListener() {} } }, storage: { local: { get: (_keys, callback) => callback({}),
        set: (_items, callback) => callback && callback() }, onChanged: { addListener() {} } } };
    });
    const manifest = JSON.parse(fs.readFileSync(path.join(root, 'manifest.json'), 'utf8'));
    for (const file of manifest.content_scripts.find(entry => entry.matches.includes('https://*.1688.com/*')).js) {
      await page.addScriptTag({ path: path.join(root, file) });
    }
    const bar = page.locator('#yunerp-floating-bar-host');
    await bar.locator('summary').click();
    await bar.locator('#goFbCollectNote').fill('先拿样');
    await bar.locator('#goFbCategorySearch').fill('包/袋');
    await bar.locator('.go-fb-category-result').click();
    await bar.locator('#goFbPricing').click();
    const drawer = page.locator('#yunerp-profit-calc-host');
    const field = name => drawer.locator(`[data-p="${name}"]`);
    assert.equal(await field('displayCurrency').inputValue(), 'CNY');
    assert.match(await drawer.locator('#goCategoryLabel').innerText(), /小百货和配饰 \/ 配饰 \/ 包\/袋/);
    for (const [name, value] of Object.entries({ costCny: '18.8', weightG: '270', lengthMm: '250', widthMm: '100', heightMm: '210' })) {
      assert.equal(await field(name).inputValue(), value);
    }
    assert.equal(await field('descriptionCategoryId').count(), 0, 'raw IDs stay out of the main form');
    await drawer.locator('#goCalcPrice').click();
    await drawer.locator('#goApplyPricing').waitFor();
    assert.equal(requests.at(-1).body.descriptionCategoryId, 200);
    assert.equal(requests.at(-1).body.typeId, 300);
    assert.match(await drawer.locator('#goResultBox').innerText(), /类目费率 · 15%/);
    assert.match(await drawer.locator('#goResultBox').innerText(), /建议售价 ¥80\.00/);
    assert.match(await drawer.locator('#goResultBox').innerText(), /划线价 ¥96\.00 · 利润 ¥20\.00/);
    await drawer.locator('#goAdvancedToggle').click();
    assert.equal(await field('typeId').inputValue(), '300');
    assert.equal(await drawer.locator('#goApplyPricing').isEnabled(), true, 'opening advanced settings preserves a valid result');
    await drawer.locator('#goAdvancedToggle').click();
    await drawer.locator('#goChooseCategory').click();
    await drawer.locator('#goCategorySearch').fill('Рюкзаки');
    await drawer.locator('.go-category-option').click();
    assert.match(await bar.locator('#goFbCategoryLabel').textContent(), /背包/);
    assert.equal(await drawer.locator('#goApplyPricing').isDisabled(), true, 'changing category invalidates confirmation');
    await drawer.locator('#goCalcPrice').click();
    await drawer.locator('#goApplyPricing').waitFor({ state: 'visible' });
    await drawer.locator('#goApplyPricing').click();
    await page.waitForFunction(() => document.querySelector('#yunerp-profit-calc-host').shadowRoot.querySelector('#goPricingSaveStatus').textContent.includes('已保存到采集箱'));
    const saved = requests.findLast(row => row.path === '/api/products/collect').body;
    assert.deepEqual(saved.collectionOptions.category, { descriptionCategoryId: 200, typeId: 301 });
    assert.equal(saved.collectionOptions.note, '先拿样');
    assert.equal(saved.collectionOptions.pricing.weightG, 270);
    assert.equal(saved.collectionOptions.pricing.sellPriceRub, 1000);
    assert.equal(saved.collectionOptions.pricing.oldPriceRub, 1200);
    assert.equal(requests.findLast(row => row.path === '/api/pricing/calculate').body.typeId, 301);
    fs.mkdirSync(path.join(root, '../outputs'), { recursive: true });
    await page.screenshot({ path: path.join(root, '../outputs/plugin-pricing-category.png'), animations: 'disabled' });
    await drawer.locator('[data-tab="profit"]').click();
    await field('sellPriceRub').fill('80');
    await drawer.locator('#goCalcProfit').click();
    await page.waitForFunction(() => document.querySelector('#yunerp-profit-calc-host').shadowRoot.querySelector('#goResultBox').textContent.includes('毛利率'));
    assert.equal(requests.at(-1).body.typeId, 301);
    assert.equal(requests.at(-1).body.sellPriceRub, 1000);

    // Clearing the left selection must clear IDs in the existing singleton.
    await drawer.locator('#goCloseBtn').click();
    if (await bar.locator('.go-fb').getAttribute('data-state') === 'collapsed') await bar.locator('#goFbToggle').click();
    await bar.locator('#goFbCategoryClear').click();
    await page.evaluate(() => { window.__yunERPGetLastProduct = () => ({ title: '另一件商品', sku: '2', currency: 'CNY', price: 12, weight: .5, weightUnit: 'kg' }); });
    await bar.locator('#goFbPricing').click();
    assert.match(await drawer.locator('#goCategoryLabel').innerText(), /尚未选择/);
    assert.equal(await field('costCny').inputValue(), '12');
    assert.equal(await field('weightG').inputValue(), '500');
    assert.equal(await field('lengthMm').inputValue(), '');
    treeFailure = true;
    await drawer.locator('#goChooseCategory').click();
    await drawer.locator('#goCategoryRetry').click();
    await page.waitForFunction(() => document.querySelector('#yunerp-profit-calc-host').shadowRoot.querySelector('#goCategoryStatus').textContent.includes('点击刷新'));
    treeFailure = false;
    await drawer.locator('#goCategoryRetry').click();
    await drawer.locator('.go-category-option', { hasText: '小百货和配饰' }).click();
    await drawer.locator('.go-category-option', { hasText: '配饰' }).click();
    assert.equal(await drawer.locator('.go-category-option').count(), 2, 'disabled leaves are excluded');
    await drawer.locator('.go-category-option', { hasText: '包/袋' }).click();
    await page.setViewportSize({ width: 390, height: 480 });
    const bounds = await drawer.locator('#goDrawer').boundingBox();
    const action = await drawer.locator('#goCalcPrice').boundingBox();
    assert.ok(bounds.x >= 0 && bounds.width <= 390);
    assert.ok(action.y >= 0 && action.y + action.height <= 480, 'calculate remains visible on small screens');
    await page.screenshot({ path: path.join(root, '../outputs/plugin-pricing-category-mobile.png'), animations: 'disabled' });
    assert.deepEqual(errors, []);
  } finally { await browser.close(); }
});
