// Run with node --test extension/tests/alibaba-images.browser.cjs (requires Playwright).
const { test } = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const root = path.resolve(__dirname, '..');
const cdn = 'https://cbu01.alicdn.com/img/ibank/';
const icon = 'https://img.alicdn.com/imgextra/i2/O1CN01-ui-2-tps-32-32.png';
const placeholder = 'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7';

test('1688 collection keeps original product images and excludes lazy placeholders and page assets', async () => {
  const browser = await chromium.launch({ headless: true, ...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE ? { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE } : {}) });
  try {
    const page = await browser.newPage();
    // Fixtures use a real 1688 URL shape, with all network responses isolated.
    await page.route('**/*', route => route.fulfill({ contentType: 'text/html', body: '<!doctype html><html><body></body></html>' }));
    await page.goto('https://detail.1688.com/offer/734880163355.html');
    await page.addScriptTag({ path: path.join(root, 'core/namespace.js') });
    await page.evaluate(() => {
      YunERP.core.ApiClient = { collectProduct: async data => ({ code: 200, data }) };
      YunERP.core.DomUtils = { waitForElement: async () => null };
    });
    for (const file of ['core/scanner-base.js', 'core/structured-data.js', 'features/scanners/alibaba-scanner.js']) {
      await page.addScriptTag({ path: path.join(root, file) });
    }
    const scan = async html => {
      await page.setContent(html);
      return page.evaluate(() => __yunERPScan());
    };
    const first = await scan(`
      <div class="title-content"><h1>圣诞袜</h1></div>
      <header><div class="gallery-img"><img src="${icon}" width="32" height="32"></div></header>
      <div class="detail-gallery-img"><img src="${placeholder}" data-lazyload-src="//cbu01.alicdn.com/img/ibank/primary.jpg_300x300.jpg_.webp?token=keep" width="48" height="48"></div>
      <button class="thumbnail"><img src="${placeholder}" data-original="${cdn}second.png_60x60.jpg" width="48" height="48"></button>
      <div class="thumbnail"><img src="${icon}" width="32" height="32"></div>
      <div class="thumbnail"><img src="https://cbu01.alicdn.com/s3/video-cover/poster.jpg"></div>
      <div class="sku-item-wrapper"><span class="sku-item-name">红色</span><img class="sku-item-image" src="${placeholder}" data-ks-lazyload="${cdn}variant.jpg_64x64q90.jpg"></div>
      <div id="detailContentContainer"><img src="${placeholder}" data-src="${cdn}detail.jpg_sum.jpg"></div>
      <script type="application/json">{"assets":["${icon}","${cdn}recommendation.jpg"]}</script>
    `);
    assert.deepEqual(first.images, [cdn + 'primary.jpg?token=keep', cdn + 'second.png']);
    assert.equal(first.mainImage, first.images[0]);
    assert.deepEqual(first.skus[0].images, [cdn + 'variant.jpg']);
    assert.deepEqual(first.detailImages, [cdn + 'detail.jpg']);
    assert.equal(first.images.some(url => url.includes('.jpg.jpg')), false);

    const single = await scan(`
      <div class="title-content"><h1>单主图商品</h1></div>
      <div class="gallery-img"><img src="${cdn}single_300x300.jpg"></div>
      <script type="application/json">{"assets":["${icon}"],"recommendations":["${cdn}unrelated.jpg"]}</script>
    `);
    assert.deepEqual(single.images, [cdn + 'single_300x300.jpg'], 'a genuine single-image gallery is not padded with unrelated script assets');

    const structured = await scan(`
      <div class="title-content"><h1>结构化商品</h1></div>
      <script type="application/ld+json">${JSON.stringify({ '@type': 'Product', image: [cdn + 'structured.jpg_200x200q90.jpg', { url: cdn + 'structured-2.jpg' }] })}</script>
      <script type="application/json">{"assets":["${icon}"]}</script>
    `);
    assert.deepEqual(structured.images, [cdn + 'structured.jpg', cdn + 'structured-2.jpg']);

    const gallery = await scan(`
      <div class="title-content"><h1>异步画廊商品</h1></div>
      <script type="application/json">${JSON.stringify({ imageModelList: [{ originalImageUrl: cdn + 'gallery.jpg_300x300.jpg?x=1' }], assets: [icon], recommendations: [cdn + 'unrelated.jpg'] })}</script>
    `);
    assert.deepEqual(gallery.images, [cdn + 'gallery.jpg?x=1']);

    const missing = await scan(`
      <div class="title-content"><h1>尚未加载商品图片</h1></div>
      <div class="gallery-img"><img src="${placeholder}"></div>
      <script type="application/json">{"assets":["${icon}","${cdn}unrelated.jpg"]}</script>
    `);
    assert.deepEqual(missing.images, [], 'missing product images must not be reported as successfully captured site icons');
    assert.equal(missing.collectionDiagnostics.images, 0);

    await page.setContent(`
      <div class="title-content"><h1>提交采集测试</h1></div>
      <meta property="og:image" content="${icon}">
      <script type="application/ld+json">${JSON.stringify({ '@type': 'Product', image: [icon, cdn + 'submitted.jpg_300x300.jpg'] })}</script>
    `);
    const submitted = await page.evaluate(() => __yunERPCollect());
    assert.equal(submitted.code, 200);
    assert.deepEqual(submitted.data.images, [cdn + 'submitted.jpg'], 'the actual submission also filters images added by the shared structured-data fallback');
    assert.equal(submitted.data.mainImage, cdn + 'submitted.jpg');
    assert.equal(submitted.data.collectionDiagnostics.images, 1);

    const mixedPackages = await scan(`
      <div class="title-content"><h1>不同规格包裹</h1></div><div class="price-content">¥18.80 - ¥22.50</div>
      <table><tr><th>长(cm)</th><th>宽(cm)</th><th>高(cm)</th><th>重量(g)</th></tr>
        <tr><td>25</td><td>10</td><td>21</td><td>270</td></tr>
        <tr><td>30</td><td>10</td><td>21</td><td>300</td></tr></table>
    `);
    assert.equal(mixedPackages.price, 18.8, 'a displayed price range must not concatenate into an invalid cost');
    assert.deepEqual([mixedPackages.length, mixedPackages.width, mixedPackages.height], [0, 0, 0],
      'different SKU packages must not be silently applied to all variants');
  } finally { await browser.close(); }
});
