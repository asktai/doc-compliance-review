// 线上实测：真实访问 GitHub Pages 地址，验证部署成功且交互可用
const { chromium } = require('/tmp/uitest/node_modules/playwright-core');
const URL = 'https://asktai.github.io/law-search/';
(async () => {
  const b = await chromium.launch({ executablePath: '/root/.cache/ms-playwright/chromium-1208/chrome-linux64/chrome', args: ['--no-sandbox'] });
  const p = await b.newPage({ viewport: { width: 1280, height: 900 } });
  const errs = [];
  p.on('pageerror', e => errs.push('pageerror: ' + e.message));
  p.on('console', m => { if (m.type() === 'error') errs.push('console: ' + m.text()); });

  const resp = await p.goto(URL, { waitUntil: 'load', timeout: 60000 });
  const fails = [];
  const ok = (c, m, x) => { console.log((c ? '  ✓ ' : '  ✗ ') + m + (x !== undefined ? '  → ' + x : '')); if (!c) fails.push(m); };

  console.log('① 线上可达');
  ok(resp.status() === 200, 'HTTP 200', resp.status());
  const title = await p.title();
  ok(title.includes('法规库'), '标题正确', title);

  console.log('② 线上交互可用');
  const txt = await p.textContent('body');
  ok(txt.includes('906') && txt.includes('306') && txt.includes('22'), '数据已正确部署');
  ok(txt.includes('2026-11-06'), '统计时间正确');
  await p.fill('#q', '不可抗力'); await p.click('#go'); await p.waitForTimeout(500);
  const n = await p.locator('#qres .art').count();
  ok(n > 0, '线上检索有命中', n + ' 条');
  const marks = await p.locator('#qres mark').count();
  ok(marks > 0, '高亮生效', marks + ' 处');
  await p.click('#tab-c'); await p.waitForTimeout(600);
  const depts = await p.locator('#clist .dept').count();
  ok(depts === 9, '目录 9 个部门', depts + ' 个');
  const stat = await p.textContent('#clist .stat');
  ok(stat.includes('306'), '目录显示 306 件', stat.trim().slice(0, 50));

  console.log('③ 无报错');
  ok(errs.length === 0, '无 JS 报错', errs.slice(0, 2).join(' | ') || '干净');

  await p.screenshot({ path: '/tmp/online-shot.png' });
  await b.close();
  console.log('\n结论：' + (fails.length ? 'FAIL ' + fails.length + ' 项' : '线上全部通过'));
  process.exit(fails.length ? 1 : 0);
})();
