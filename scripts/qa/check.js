const { chromium } = require('playwright');
const path = require('path');

const files = process.argv.slice(2);
(async () => {
  const browser = await chromium.launch();
  for (const f of files) {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    const errs = [];
    page.on('pageerror', e => errs.push('JS:' + e.message));
    page.on('console', m => { if (m.type() === 'error') errs.push('CONSOLE:' + m.text().slice(0, 120)); });
    await page.goto('file:///' + f.replace(/\\/g, '/'), { waitUntil: 'load' });
    await page.waitForTimeout(4500);
    const r = await page.evaluate(() => {
      const merr = document.querySelectorAll('mjx-merror, [data-mml-node="merror"]').length;
      const svgs = document.querySelectorAll('mjx-container[jax="SVG"] > svg');
      let stretch = 0, maxw = 0;
      for (const s of svgs) {
        const aw = s.getAttribute('width') || '';
        if (!aw.includes('ex')) continue;
        const ex = parseFloat(aw);
        const fs = parseFloat(getComputedStyle(s.parentElement).fontSize) || 16;
        const exp = ex * fs * 0.5;
        const act = s.getBoundingClientRect().width;
        if (act > exp * 1.8 && act - exp > 50) stretch++;
        if (act > maxw) maxw = act;
      }
      const fig = document.querySelectorAll('.fig>svg').length;
      const qa = document.querySelectorAll('.qa').length;
      const h2 = document.querySelectorAll('h2').length;
      const badLinks = [...document.querySelectorAll('.toc a, .side a.item')]
        .filter(a => a.getAttribute('href') && a.getAttribute('href').startsWith('#') && !document.querySelector(a.getAttribute('href'))).length;
      return { merr, stretch, maxw: Math.round(maxw), fig, qa, h2, badLinks, title: document.title };
    });
    console.log(path.basename(path.dirname(f)), '|', JSON.stringify(r), '| errs', errs.length ? errs.slice(0, 3).join(' ; ') : 0);
    await page.close();
  }
  await browser.close();
})();
