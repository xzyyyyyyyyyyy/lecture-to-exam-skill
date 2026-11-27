const { chromium } = require('playwright');
const path = require('path');
const fs = require('fs');

const [src, out] = process.argv.slice(2);
(async () => {
  const b = await chromium.launch();
  const p = await b.newPage();
  await p.goto('file:///' + src.replace(/\\/g, '/'), { waitUntil: 'load' });
  await p.waitForTimeout(6000);          // 等 MathJax 全部渲染完
  await p.emulateMedia({ media: 'print' });
  await p.waitForTimeout(1200);
  const buf = await p.pdf({
    path: out,
    format: 'A4',
    printBackground: true,
    preferCSSPageSize: false,
    margin: { top: '10mm', bottom: '10mm', left: '10mm', right: '10mm' },
  });
  const str = buf.toString('latin1');
  const pages = (str.match(/\/Type\s*\/Page[^s]/g) || []).length;
  console.log('PDF:', out);
  console.log('页数:', pages, '| 大小:', (fs.statSync(out).size / 1048576).toFixed(2), 'MB');
  await b.close();
})();
