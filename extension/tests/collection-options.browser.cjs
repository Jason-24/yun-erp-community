// node --test extension/tests/collection-options.browser.cjs (requires Playwright).
const { test } = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const root = path.resolve(__dirname, '..');

test('optional collection details save together, survive failure and reset after success', async () => {
  const browser = await chromium.launch({ headless: true, ...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE ? { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE } : {}) });
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/*', route => route.fulfill({ contentType: 'text/html; charset=utf-8', body: '<!doctype html><html><head><meta charset="utf-8"><title>儿童花车生日礼物</title></head><body></body></html>' }));
    await page.goto('https://detail.1688.com/offer/12345678.html');
    for (const file of ['core/namespace.js', 'components/design-tokens.js', 'core/dom-utils.js']) {
      await page.addScriptTag({ path: path.join(root, file) });
    }
    await page.evaluate(() => {
      localStorage.setItem('yunERP-fb-collapsed', 'expanded');
      window.__messages = [];
      window.__payloads = [];
      window.__response = { code: 500, msg: '临时离线' };
      window.__listener = null;
      window.__treeFailure = false;
      window.__categoryRequests = [];
      window.chrome = { runtime: { getURL: () => 'data:image/svg+xml,<svg xmlns="http://www.w3.org/2000/svg"/>',
        onMessage: { addListener: listener => { window.__listener = listener; } } } };
      YunERP.components.Toast = { show: (text, type) => __messages.push({ text, type }) };
      YunERP.core.ApiClient = {
        get: async url => {
          __categoryRequests.push(url);
          if (__treeFailure) return { code: -1 };
          return { code: 200, data: [{ description_category_id: 100, category_name_zh: '玩具', children: [
            { description_category_id: 200, category_name_zh: '车辆玩具', children: [
              // Real synced leaves have no description_category_id of their own.
              { type_id: 300, description_category_id: null, type_name_zh: '儿童玩具车', type_name_ru: 'Детская машина' },
              { type_id: 301, type_name_zh: '禁用玩具', disabled: true },
            ] },
          ] }] };
        },
        collectProduct: async data => { __payloads.push(data); return __response; },
      };
      window.__yunERPCollect = async extra => {
        __payloads.push(extra || {});
        await new Promise(resolve => setTimeout(resolve, 100));
        return __response;
      };
    });
    await page.addScriptTag({ path: path.join(root, 'features/floating-bar/floating-bar.js') });
    const host = page.locator('#yunerp-floating-bar-host');
    const details = host.locator('#goFbCollectOptions');
    const note = host.locator('#goFbCollectNote');
    const search = host.locator('#goFbCategorySearch');
    const status = host.locator('#goFbCategoryStatus');
    const collect = host.locator('#goFbCollect');
    await host.waitFor();
    assert.equal(await details.getAttribute('open'), null);
    const screenshotDir = path.resolve(root, '../outputs/collection-options');
    fs.mkdirSync(screenshotDir, { recursive: true });
    await host.locator('.go-fb-panel').screenshot({ path: path.join(screenshotDir, 'collapsed.png'), animations: 'disabled' });
    await host.locator('summary').click();
    await host.getByRole('button', { name: '玩具', exact: true }).click();
    await host.locator('.go-fb-category-result', { hasText: '车辆玩具' }).click();
    assert.equal(await host.locator('.go-fb-category-result').count(), 1);
    await host.locator('.go-fb-category-result', { hasText: '儿童玩具车' }).click();
    assert.match(await host.locator('#goFbCategoryLabel').innerText(), /玩具 \/ 车辆玩具 \/ 儿童玩具车/);
    await host.locator('#goFbCategoryClear').click();
    await note.fill('先拿样，主推粉色');
    await search.fill('旧词');
    await page.waitForTimeout(300);
    await search.fill('玩具');
    await host.locator('.go-fb-category-result').waitFor();
    await page.waitForTimeout(750);
    assert.match(await host.locator('#goFbCategoryResults').innerText(), /儿童玩具车/);
    assert.doesNotMatch(await host.locator('#goFbCategoryResults').innerText(), /旧结果/);
    await host.locator('.go-fb-category-result').click();
    assert.equal(await search.isVisible(), false);
    assert.equal(await host.locator('#goFbOptionsSummary').innerText(), '已加备注 · 已选类目');
    await host.locator('.go-fb-panel').screenshot({ path: path.join(screenshotDir, 'expanded.png'), animations: 'disabled' });
    await collect.click();
    await page.waitForFunction(() => !document.querySelector('#yunerp-floating-bar-host').shadowRoot.querySelector('#goFbCollect').disabled);
    assert.equal(await note.inputValue(), '先拿样，主推粉色');
    assert.equal(await host.locator('#goFbCategorySelected').isVisible(), true);
    assert.deepEqual(await page.evaluate(() => __payloads[0]), { collectionOptions: {
      note: '先拿样，主推粉色', category: { descriptionCategoryId: 200, typeId: 300 },
    } });

    // Popup/keyboard messages must receive the real collection result.
    const failed = await page.evaluate(() => new Promise(resolve => __listener({ type: 'TRIGGER_COLLECT' }, {}, resolve)));
    assert.equal(failed.success, false);
    await page.evaluate(() => { __response = { code: 200, msg: '采集成功' }; });
    const succeeded = await page.evaluate(() => new Promise(resolve => __listener({ type: 'TRIGGER_COLLECT' }, {}, resolve)));
    assert.equal(succeeded.success, true);
    assert.equal(await note.inputValue(), '');
    assert.equal(await details.getAttribute('open'), null);
    assert.equal(await host.locator('#goFbOptionsSummary').innerText(), '选填');

    // Failed loading can be retried, and cached browsing/search both use the
    // existing tree endpoint instead of the old search-ID response shape.
    await host.locator('summary').click();
    await page.evaluate(() => { __treeFailure = true; });
    await host.locator('#goFbCategoryReload').click();
    await page.waitForFunction(() => document.querySelector('#yunerp-floating-bar-host').shadowRoot.querySelector('#goFbCategoryStatus').textContent.includes('暂时无法加载'));
    assert.equal(await collect.isEnabled(), true);
    await page.evaluate(() => { __treeFailure = false; });
    await host.locator('#goFbCategoryReload').click();
    await host.locator('.go-fb-category-result').waitFor();
    await search.fill('空');
    await page.waitForFunction(() => document.querySelector('#yunerp-floating-bar-host').shadowRoot.querySelector('#goFbCategoryStatus').textContent.includes('未找到'));
    assert.match(await status.innerText(), /未找到/);
    await search.fill('машина');
    await host.locator('.go-fb-category-result').click();
    await host.locator('#goFbCategoryClear').click();
    assert.equal(await search.isVisible(), true);
    assert.deepEqual(await page.evaluate(() => [...new Set(__categoryRequests)]), ['/api/categories']);
    await collect.click();
    await page.waitForFunction(() => !document.querySelector('#yunerp-floating-bar-host').shadowRoot.querySelector('#goFbCollect').disabled);
    assert.deepEqual(await page.evaluate(() => __payloads.at(-1)), {});

    // The scan-only fallback also carries the user's metadata, and no-scanner
    // failures return immediately instead of redispatching to this listener.
    await page.evaluate(async () => {
      delete window.__yunERPCollect;
      window.__yunERPScanAsync = async () => ({ title: '兜底商品', platform: '1688' });
      const bar = new YunERP.features.FloatingBar();
      await bar.doCollect({ collectionOptions: { note: 'fallback' } });
    });
    assert.equal(await page.evaluate(() => __payloads.at(-1).collectionOptions.note), 'fallback');
    assert.equal(await page.evaluate(async () => {
      delete window.__yunERPScanAsync;
      return (await new YunERP.features.FloatingBar().doCollect()).code;
    }), -1);

    // Expanded form remains within small viewports and scrolls internally.
    await page.setViewportSize({ width: 390, height: 480 });
    await host.locator('summary').click();
    await note.fill('手机尺寸检查');
    await search.fill('玩具');
    await host.locator('.go-fb-category-result').waitFor();
    await page.waitForTimeout(250);
    const rect = await host.locator('.go-fb-panel').boundingBox();
    assert.ok(rect.x >= 0 && rect.x + rect.width <= 390);
    assert.ok(rect.y >= 0 && rect.y + rect.height <= 480, JSON.stringify(rect));
    await host.locator('.go-fb-panel').screenshot({ path: path.join(screenshotDir, 'mobile.png'), animations: 'disabled' });
    assert.deepEqual(errors, []);
  } finally { await browser.close(); }
});
