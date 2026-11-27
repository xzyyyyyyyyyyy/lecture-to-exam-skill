const { chromium } = require('playwright');
(async () => {
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 1280, height: 900 } });
  await p.goto('file:///' + process.argv[2].replace(/\\/g,'/'), { waitUntil: 'load' });
  await p.waitForTimeout(4500);
  const out = await p.evaluate(() => [...document.querySelectorAll('mjx-merror, [data-mml-node="merror"]')].map(e => {
    let c = e.closest('mjx-container'); let src = c ? (c.getAttribute('aria-label')||'') : '';
    let txt = e.getAttribute('title') || e.getAttribute('data-mjx-error') || e.textContent.slice(0,120);
    return { src: src.slice(0,200), txt };
  }));
  console.log(JSON.stringify(out, null, 1));
  await b.close();
})();
