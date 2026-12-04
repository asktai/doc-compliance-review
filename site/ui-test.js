// 真实浏览器 UI 测试：打开页面、点标签、检索、翻页，验证交互真能用
const { chromium } = require('/tmp/uitest/node_modules/playwright-core');
const path = require('path');

const FILE = 'file://' + path.resolve(__dirname, 'law-search/index.html');

(async () => {
  const browser = await chromium.launch({
    executablePath: '/root/.cache/ms-playwright/chromium-1208/chrome-linux64/chrome',
    args: ['--no-sandbox', '--disable-dev-shm-usage'],
  });
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });

  const errors = [];
  page.on('pageerror', e => errors.push('pageerror: ' + e.message));
  page.on('console', m => { if (m.type() === 'error') errors.push('console: ' + m.text()); });
  page.on('request', r => {
    // 离线性验证：页面不得发任何外部请求
    if (!r.url().startsWith('file://') && !r.url().startsWith('data:')) {
      errors.push('外部请求: ' + r.url());
    }
  });

  const fails = [];
  const ok = (cond, msg, extra) => {
    console.log((cond ? '  ✓ ' : '  ✗ ') + msg + (extra !== undefined ? '  → ' + extra : ''));
    if (!cond) fails.push(msg);
  };

  await page.goto(FILE, { waitUntil: 'load' });
  await page.waitForTimeout(300);

  console.log('① 页面加载');
  const title = await page.title();
  ok(title.includes('法规库'), '标题正确', title);
  const bodyText = await page.textContent('body');
  ok(bodyText.includes('22') && bodyText.includes('906'), '首屏显示 22 部法 / 906 条');
  ok(bodyText.includes('306'), '首屏显示现行有效法律 306 件');
  ok(bodyText.includes('2026-11-06'), '显示统计时间 2026-11-06');
  ok(bodyText.includes('两套口径') || bodyText.includes('口径'), '提示目录与条文库口径不同');

  console.log('② 条文检索');
  await page.fill('#q', '不可抗力');
  await page.click('#go');
  await page.waitForTimeout(300);
  const stat1 = await page.textContent('#qstat');
  ok(/命中\s*\d+/.test(stat1.replace(/\s+/g, ' ')) || stat1.includes('命中'), '检索出统计行', stat1.trim().slice(0, 60));
  const hitCount = await page.locator('#qres .art').count();
  ok(hitCount > 0, '检索有命中结果', hitCount + ' 条');
  const marks = await page.locator('#qres mark').count();
  ok(marks > 0, '关键词高亮生效', marks + ' 处');
  const firstHit = await page.textContent('#qres .art .txt');
  ok(firstHit.includes('不可抗力'), '命中内容正确', firstHit.trim().slice(0, 40));

  console.log('③ 多关键词（AND 语义）');
  await page.fill('#q', '违约金 赔偿');
  await page.click('#go');
  await page.waitForTimeout(300);
  const multi = await page.locator('#qres .art').count();
  const texts = await page.locator('#qres .art .txt').allTextContents();
  const allBoth = texts.every(t => t.includes('违约金') && t.includes('赔偿'));
  ok(multi > 0, '多关键词有命中', multi + ' 条');
  ok(allBoth, '每条命中都同时含两个关键词');

  console.log('④ 无命中时的兜底文案');
  await page.fill('#q', 'zzzz不存在的词xyz');
  await page.click('#go');
  await page.waitForTimeout(300);
  const emptyTxt = await page.textContent('#qres');
  ok(emptyTxt.includes('未命中'), '显示未命中');
  ok(emptyTxt.includes('待核验'), '提示「未收录＝待核验」而非断言无效');

  console.log('⑤ 按法律浏览');
  await page.click('#tab-l');
  await page.waitForTimeout(400);
  const details = await page.locator('#llist details').count();
  ok(details === 22, '列出 22 部法', details + ' 部');
  await page.locator('#llist details').first().click();
  await page.waitForTimeout(300);
  const opened = await page.locator('#llist details[open] .art').count();
  ok(opened > 0, '展开后条文可见', opened + ' 条');
  const filterBtns = await page.locator('#lfilters button').count();
  ok(filterBtns === 4, '筛选档位 4 个', filterBtns + ' 个');
  await page.locator('#lfilters button', { hasText: '≥30 条' }).click();
  await page.waitForTimeout(300);
  const vis = await page.locator('#llist details:visible').count();
  ok(vis > 0 && vis < 22, '筛选生效', vis + ' 部可见');

  console.log('⑥ 现行有效法律目录');
  await page.click('#tab-c');
  await page.waitForTimeout(400);
  const depts = await page.locator('#clist .dept').count();
  ok(depts === 9, '列出 9 个部门', depts + ' 个');
  const catStat = await page.textContent('#clist .stat');
  ok(catStat.includes('306'), '目录统计显示 306 件', catStat.trim().slice(0, 60));
  ok(catStat.includes('311'), '目录统计标明 311 个文本并解释差异', catStat.trim().slice(0, 90));
  const deptHeads = await page.locator('#clist .dept h3').allTextContents();
  ok(deptHeads.some(h => h.includes('宪法') && h.includes('1 件')), '宪法部显示 1 件');
  ok(deptHeads.some(h => h.includes('6 个文本')), '宪法部标明 6 个文本', deptHeads[0]);
  await page.fill('#cq', '公司法');
  await page.waitForTimeout(400);
  const filtered = await page.locator('#clist .dept li').count();
  ok(filtered > 0 && filtered < 311, '目录按名称过滤生效', filtered + ' 条');
  const names = await page.locator('#clist .dept li span:first-child').allTextContents();
  ok(names.every(n => n.includes('公司法')), '过滤结果均含关键词');

  console.log('⑦ 移动端视口');
  await page.setViewportSize({ width: 375, height: 700 });
  await page.click('#tab-q');
  await page.waitForTimeout(300);
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 2);
  ok(!overflow, '375px 下无横向溢出');

  console.log('⑧ 无 JS 报错 / 无外部请求');
  ok(errors.length === 0, '无报错、无外部请求', errors.slice(0, 3).join(' | ') || '干净');

  await browser.close();
  console.log('\n结论：' + (fails.length ? 'FAIL ' + fails.length + ' 项 → ' + fails.join('; ') : '全部通过'));
  process.exit(fails.length ? 1 : 0);
})();
