const { chromium } = require('/tmp/uitest/node_modules/playwright-core');
const path = require('path');
const FILE = 'file://' + path.resolve(__dirname, 'law-search/index.html');
(async () => {
  const b = await chromium.launch({ executablePath: '/root/.cache/ms-playwright/chromium-1208/chrome-linux64/chrome', args: ['--no-sandbox'] });
  const p = await b.newPage({ viewport: { width: 1280, height: 1000 } });
  await p.goto(FILE); await p.waitForTimeout(300);
  await p.fill('#q', '不可抗力'); await p.click('#go'); await p.waitForTimeout(400);
  await p.screenshot({ path: '/tmp/shot-search.png' });
  await p.click('#tab-c'); await p.waitForTimeout(500);
  await p.screenshot({ path: '/tmp/shot-catalog.png' });
  await b.close(); console.log('截图完成');
})();
