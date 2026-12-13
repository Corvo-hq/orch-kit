// Renders banner.html to banner-light.png and banner-dark.png (1280×640) for the README.
//   cd assets/banner && npm install && npx playwright-core install chromium && npm run render
// Fonts come from fonts/ (subsets), so the result does not depend on the fonts installed on this machine.
import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { join, extname, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright-core';

const here = dirname(fileURLToPath(import.meta.url));
const TYPES = { '.html': 'text/html; charset=utf-8', '.woff2': 'font/woff2' };

const server = createServer(async (req, res) => {
  const path = join(here, decodeURIComponent(new URL(req.url, 'http://x').pathname));
  if (!path.startsWith(here)) { res.writeHead(403).end(); return; }
  try {
    res.writeHead(200, { 'content-type': TYPES[extname(path)] || 'application/octet-stream' }).end(await readFile(path));
  } catch {
    res.writeHead(404).end();
  }
});
await new Promise((ok) => server.listen(0, '127.0.0.1', ok));
const base = `http://127.0.0.1:${server.address().port}/banner.html`;

const browser = await chromium.launch();
try {
  const page = await browser.newPage({ viewport: { width: 1280, height: 640 }, deviceScaleFactor: 1 });
  page.on('pageerror', (e) => { throw e; });
  for (const theme of ['light', 'dark']) {
    await page.goto(`${base}?theme=${theme}`);
    await page.waitForFunction(() => window.bannerReady === true);
    const missing = await page.evaluate(() => [...document.fonts].filter((f) => f.status !== 'loaded').map((f) => f.family));
    if (missing.length) throw new Error(`fonts not loaded: ${missing.join(', ')}`);
    await page.locator('.banner').screenshot({ path: join(here, `banner-${theme}.png`) });
  }
} finally {
  await browser.close();
  server.close();
}
console.log('wrote banner-light.png and banner-dark.png');
