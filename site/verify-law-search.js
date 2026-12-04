// 验证单页应用内嵌数据完整性：抽出 JSON、解析、核对计数
// 用法：node site/verify-law-search.js
const fs = require('fs');
const path = require('path');

const html = fs.readFileSync(path.resolve(__dirname, 'law-search/index.html'), 'utf8');

const m = html.match(/var DATA = "([\s\S]*?)";\s*\nDATA = JSON\.parse/);
if (!m) { console.log('FAIL: 未找到 DATA 赋值'); process.exit(1); }

// 页面里 DATA 是 JS 字符串字面量，先把它还原成真实字符串
let data;
try {
  const asString = JSON.parse('"' + m[1] + '"');
  data = JSON.parse(asString);
} catch (e) {
  console.log('FAIL: JSON 解析失败 —', e.message.slice(0, 300));
  process.exit(1);
}

const fail = [];
const ok = (cond, msg) => { console.log((cond ? '  ✓ ' : '  ✗ ') + msg); if (!cond) fail.push(msg); };

console.log('数据规模：');
console.log('  部法 =', data.laws.length, '| 条数 =', data.total, '| 目录 =', data.catalogTotal,
            '| 统计时间 =', data.catalogTime);

console.log('核对：');
const sum = data.laws.reduce((a, l) => a + l.a.length, 0);
ok(data.laws.length === 22, '部法数 = 22（实际 ' + data.laws.length + '）');
ok(sum === 906, '逐部累加条数 = 906（实际 ' + sum + '）');
ok(sum === data.total, '累加值与 total 字段一致');
ok(data.catalogTotal === 306, '目录总件数 = 306（实际 ' + data.catalogTotal + '）');
ok(data.catalogCountSum === 306, '目录件数合计 = 306（实际 ' + data.catalogCountSum + '）');
ok(data.catalogEntrySum === 311, '目录条目合计 = 311（实际 ' + data.catalogEntrySum + '）');
ok(data.catalog.length === 9, '目录部门数 = 9（实际 ' + data.catalog.length + '）');
ok(!!data.catalogTime, '统计时间非空');

console.log('抽样：');
const s = data.laws[0];
console.log('  ' + s.name + ' 第' + s.a[0].no + '条：' + s.a[0].t.slice(0, 40) + '…');
ok(data.laws.every(l => l.a.every(a => a.t && a.t.length > 0)), '906 条全部有正文（无空值）');

console.log('排序：');
const badOrder = data.laws.filter(l => {
  for (let i = 1; i < l.a.length; i++) {
    const p = l.a[i - 1].no, c = l.a[i].no;
    if (p.length > c.length || (p.length === c.length && p > c)) return true;
  }
  return false;
});
ok(badOrder.length === 0, '各法条号按位数+字典序排列');

console.log('目录抽样：');
const d0 = data.catalog[0];
console.log('  ' + d0.name + '（' + d0.count + ' 件）首条：' + d0.entries[0].name + ' ' + (d0.entries[0].ver || ''));
ok(d0.count === 1 && d0.entries.length === 6, '宪法部：1 件 / 6 个文本（本体+5 修正案）');

console.log('\n结论：' + (fail.length ? 'FAIL ' + fail.length + ' 项' : '全部通过'));
process.exit(fail.length ? 1 : 0);
