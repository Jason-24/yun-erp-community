// Modified by Yun-ERP maintainers for the local, authenticated community edition.
// Rasterize the existing ERP vector for Chromium's PNG extension icons.
// Run with node extension/scripts/generate-icons.cjs; PLAYWRIGHT_MODULE and
// PLAYWRIGHT_CHROMIUM_EXECUTABLE can point to an existing local installation.
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');

(async () => {
  const assets = path.resolve(__dirname, '../assets');
  const svg = fs.readFileSync(path.join(assets, 'yunerp.svg'), 'utf8');
  const brand = fs.readFileSync(path.resolve(__dirname, '../../frontend-next/public/favicon.svg'), 'utf8');
  if (svg.trim().replace(/\r/g, '') !== brand.trim().replace(/\r/g, '')) throw new Error('Extension and ERP brand vectors must match');
  const browser = await chromium.launch({ headless: true, ...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE ? { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE } : {}) });
  try {
    const page = await browser.newPage({ deviceScaleFactor: 1 });
    await page.setContent(`<style>html,body{margin:0;background:transparent}svg{display:block;width:100vw;height:100vh}</style>${svg}`);
    for (const size of [16, 32, 48, 128]) {
      await page.setViewportSize({ width: size, height: size });
      const png = await page.screenshot({ path: path.join(assets, `icon-${size}.png`), omitBackground: true });
      if (png.readUInt32BE(16) !== size || png.readUInt32BE(20) !== size) throw new Error(`Incorrect ${size}px icon dimensions`);
      process.stdout.write(`Generated icon-${size}.png\n`);
    }
  } finally {
    await browser.close();
  }
})().catch(error => { process.stderr.write(error.stack + '\n'); process.exitCode = 1; });
