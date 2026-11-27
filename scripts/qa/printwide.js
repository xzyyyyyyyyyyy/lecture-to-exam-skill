const { chromium } = require('playwright');
const path = require('path');

const files = process.argv.slice(2);
(async () => {
  const browser = await chromium.launch();
  for (const f of files) {
    const page = await browser.newPage({ viewport: { width: 794, height: 1123 } });
    await page.goto('file:///' + f.replace(/\\/g, '/'), { waitUntil: 'load' });
    await page.emulateMedia({ media: 'print' });
    await page.waitForTimeout(5000);
    const r = await page.evaluate(() => {
      const doc = document.documentElement;
      const W = doc.clientWidth;
      const bad = [];
      document.querySelectorAll('main, .wrap, .content, table, .fig, .fig>svg, pre, .ex, .qa').forEach(el => {
        const b = el.getBoundingClientRect();
        if (b.width > W + 2) bad.push(el.tagName + (el.className ? '.' + String(el.className).split(' ')[0] : '') + '=' + Math.round(b.width));
      });
      return { W, scrollW: doc.scrollWidth, bad: [...new Set(bad)].slice(0, 8) };
    });
    console.log(path.basename(path.dirname(f)), '| 页面宽', r.W, '| scrollW', r.scrollW, '| 超宽', r.bad.length ? r.bad.join(' , ') : 0);
    await page.close();
  }
  await browser.close();
})();
