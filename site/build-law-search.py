#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
生成「法规库在线检索」单页应用（GitHub Pages 形态）
======================================================
形态对标 asktai/KSCTJ、asktai/csctj：一个 index.html + README.md，
用 git 推送到公开仓库即成在线站，无需服务器、无需构建。

数据来源：唯一真值 = 技能库 core/legal-articles.json
  · laws 段 → 已收录法条（22 部法 906 条）
  · _现行有效法律目录 → 全国现行有效法律全景清单（306 件，统计时间 2026-11-06）
  · meta 段 → 各法版本与施行日期

铁律：
  1. **不新增、不改写任何法条内容**——本脚本只做「取数 → 排版 → 嵌入」，
     页面上的每个字都来自库里，查得到出处。
  2. **不编造**——库里没有的法条，页面就没有；目录里没有的法律，页面就不列。
  3. **诚实标注口径**——「已收录 906 条」与「现行有效 306 件」是两回事，
     页面顶部必须并列写清，不许把目录当条文库。
  4. **离线可用**——数据内嵌，无任何外部请求；断网也能搜。

用法：
    python3 build-law-search.py [--out <输出目录>]
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _find_root(start):
    """定位技能库目录（含 core/legal-articles.json）。

    向上找：脚本放在技能目录内的情形。
    向下找一层：脚本放在 dev/site/ 这类「同级工具目录」的情形——
    此时技能目录是兄弟目录（doc-compliance-review/），向上走是找不到的。
    """
    def is_root(d):
        return os.path.isfile(os.path.join(d, "core", "legal-articles.json"))

    d = start
    for _ in range(6):
        if is_root(d):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent

    # 向下找一层：同级子目录里哪个含 core/legal-articles.json
    base = os.path.dirname(os.path.abspath(start))
    for _ in range(3):
        try:
            entries = sorted(os.listdir(base))
        except OSError:
            entries = []
        for name in entries:
            cand = os.path.join(base, name)
            if os.path.isdir(cand) and is_root(cand):
                return cand
        base = os.path.dirname(base)
        if base == "/":
            break

    raise SystemExit("[build-law-search] 找不到技能库 core/legal-articles.json（从 %s 起找）" % start)


ROOT = _find_root(HERE)


def _esc(s):
    """转义为可安全嵌入 <script> 的 JSON 字符串（防 </script> 截断与引号破口）。"""
    return (s.replace("\\", "\\\\").replace('"', '\\"')
             .replace("<", "\\u003c").replace(">", "\\u003e")
             .replace("&", "\\u0026").replace("\u2028", "\\u2028")
             .replace("\u2029", "\\u2029"))


def build_data(root):
    db_path = os.path.join(root, "core", "legal-articles.json")
    with open(db_path, encoding="utf-8") as f:
        db = json.load(f)

    laws, meta = db["laws"], db.get("meta", {})
    cat = db.get("_现行有效法律目录") or {}

    law_list = []
    for name, arts in laws.items():
        items = []
        for no, a in arts.items():
            items.append({
                "no": str(no),
                "t": (a.get("text") or "").strip(),
                "s": a.get("status") or "",
                "v": bool(a.get("verified")),
            })
        # 条号排序：先按位数再按字典序，保证 6 在 137 前、1202 在 137 前
        items.sort(key=lambda x: (len(x["no"]), x["no"]))
        m = meta.get(name, {}) or {}
        law_list.append({
            "name": name,
            "ver": m.get("version", "") or "",
            "eff": m.get("effective", "") or "",
            "note": m.get("note", "") or "",
            "n": len(items),
            "a": items,
        })

    # 按条数降序，便于默认排序展示
    law_list.sort(key=lambda x: (-x["n"], x["name"]))

    catalog = []
    for dept in (cat.get("部门") or []):
        entries = []
        for e in (dept.get("条目") or []):
            nm = e.get("名称") or ""
            ver = e.get("版本") or e.get("版本说明") or ""
            entries.append({"name": nm, "ver": ver})
        catalog.append({
            "name": dept.get("部门") or dept.get("名称") or "",
            "count": dept.get("件数"),
            "entries": entries,
        })
    # 件数合计 = 目录声明的总件数（306）；条目数 = 实际列出条目（311）。
    # 两者相差 5：宪法「1 件」对应「宪法本体 + 5 个修正案」共 6 个文本条目。
    cat_count_sum = sum((d.get("count") or 0) for d in catalog)
    cat_entry_sum = sum(len(d["entries"]) for d in catalog)

    data = {
        "laws": law_list,
        "catalog": catalog,
        "catalogTitle": cat.get("标题") or "",
        "catalogTime": cat.get("统计时间") or "",
        "catalogTotal": cat.get("总件数") or 0,
        "catalogCountSum": cat_count_sum,
        "catalogEntrySum": cat_entry_sum,
        "generated": db.get("generated", "") or "",
    }
    data["total"] = sum(x["n"] for x in law_list)
    data["lawCount"] = len(law_list)
    return data


def build_html(data):
    js_data = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    js_data = js_data.replace("\\", "\\\\").replace('"', '\\"')
    js_data = js_data.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    js_data = js_data.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")

    law_count = data["lawCount"]
    total = data["total"]
    cat_total = data["catalogTotal"]
    cat_time = data["catalogTime"] or "—"
    gen = data["generated"] or "—"

    html = HTML_TEMPLATE
    html = html.replace("/*__DATA__*/", js_data)
    html = html.replace("__LAW_COUNT__", str(law_count))
    html = html.replace("__TOTAL__", str(total))
    html = html.replace("__CAT_TOTAL__", str(cat_total))
    html = html.replace("__CAT_TIME__", cat_time)
    html = html.replace("__GENERATED__", gen)
    return html


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>法规库在线检索 · 文档合规审查助手</title>
<!-- 内联 favicon：避免浏览器自动请求 /favicon.ico 而在控制台留 404 记录 -->
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='7' fill='%231e3a8a'/%3E%3Ctext x='16' y='23' font-size='19' text-anchor='middle' fill='white' font-family='serif'%3E%E6%B3%95%3C/text%3E%3C/svg%3E">
<style>
*{margin:0;padding:0;box-sizing:border-box}
:root{
  --primary:#1e3a8a;--primary-d:#172554;--accent:#0ea5e9;
  --bg:#f8fafc;--card:#fff;--text:#1e293b;--text-l:#64748b;
  --border:#e2e8f0;--head:linear-gradient(135deg,#1e40af 0%,#1e3a8a 100%);
  --r:10px;--shadow:0 1px 3px rgba(0,0,0,.06),0 8px 24px rgba(0,0,0,.05);
}
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
  background:var(--bg);color:var(--text);line-height:1.7;-webkit-font-smoothing:antialiased}
header{background:var(--head);color:#fff;padding:1.4rem 1rem;text-align:center;position:relative}
header h1{font-size:1.32rem;font-weight:700;letter-spacing:.5px}
header .sub{font-size:.8rem;opacity:.85;margin-top:.35rem}
.badge{display:inline-block;margin:.5rem .25rem 0;padding:.2rem .6rem;border-radius:20px;
  background:rgba(255,255,255,.16);font-size:.74rem;border:1px solid rgba(255,255,255,.22)}
.wrap{max-width:1080px;margin:0 auto;padding:1.1rem 1rem 3rem}
.card{background:var(--card);border:1px solid var(--border);border-radius:var(--r);
  box-shadow:var(--shadow);padding:1rem;margin-bottom:1rem}
.card h2{font-size:.98rem;font-weight:700;margin-bottom:.7rem;display:flex;
  align-items:center;gap:.45rem;color:var(--primary)}
.card h2 .tag{font-size:.68rem;font-weight:500;background:#eff6ff;color:var(--primary-d);
  border:1px solid #dbeafe;padding:.1rem .45rem;border-radius:4px}
.tip{font-size:.76rem;color:var(--text-l);background:#f8fafc;border-left:3px solid var(--accent);
  padding:.55rem .7rem;border-radius:0 6px 6px 0;margin-bottom:.8rem}
.tip b{color:var(--primary-d)}
.tabs{display:flex;gap:.4rem;margin-bottom:.9rem;border-bottom:2px solid var(--border)}
.tabs button{border:none;background:none;padding:.55rem .9rem;font-size:.87rem;color:var(--text-l);
  cursor:pointer;border-bottom:2px solid transparent;margin-bottom:-2px;font-family:inherit}
.tabs button.on{color:var(--primary);border-bottom-color:var(--primary);font-weight:600}
.search{display:flex;gap:.5rem;margin-bottom:.8rem}
.search input{flex:1;padding:.65rem .8rem;border:1px solid var(--border);border-radius:8px;
  font-size:.92rem;font-family:inherit;outline:none}
.search input:focus{border-color:var(--primary);box-shadow:0 0 0 3px rgba(30,58,138,.08)}
.btn{padding:.62rem 1rem;border:1px solid var(--primary);background:var(--primary);color:#fff;
  border-radius:8px;font-size:.87rem;cursor:pointer;font-family:inherit;white-space:nowrap}
.btn:hover{background:var(--primary-d)}
.btn.ghost{background:#fff;color:var(--primary)}
.btn.ghost:hover{background:#eff6ff}
.filters{display:flex;flex-wrap:wrap;gap:.35rem;margin-bottom:.8rem}
.filters button{padding:.3rem .62rem;border:1px solid var(--border);background:#fff;border-radius:16px;
  font-size:.78rem;cursor:pointer;color:var(--text-l);font-family:inherit}
.filters button.on{background:var(--primary);border-color:var(--primary);color:#fff;font-weight:600}
.stat{font-size:.78rem;color:var(--text-l);margin-bottom:.7rem}
.stat b{color:var(--primary);font-weight:700}
.lawbox{border:1px solid var(--border);border-radius:8px;overflow:hidden;margin-bottom:.55rem}
.lawbox>summary{padding:.62rem .8rem;background:#f8fafc;cursor:pointer;font-size:.88rem;
  font-weight:600;display:flex;justify-content:space-between;align-items:center;gap:.6rem;
  list-style:none;user-select:none}
.lawbox>summary::-webkit-details-marker{display:none}
.lawbox>summary:hover{background:#f1f5f9}
.lawbox .meta{font-size:.72rem;color:var(--text-l);font-weight:400;text-align:right;
  flex-shrink:0;line-height:1.45}
.lawbox[open]>summary{background:#eff6ff}
.arts{border-top:1px solid var(--border);background:#fff}
.art{padding:.5rem .8rem;border-bottom:1px solid #f1f5f9;font-size:.84rem;display:flex;gap:.6rem}
.art:last-child{border-bottom:none}
.art .no{color:var(--primary);font-weight:600;flex-shrink:0;min-width:3.2rem}
.art .txt{flex:1}
.art mark{background:#fef08a;padding:0 1px;border-radius:2px}
.art .vbadge{font-size:.66rem;color:#16a34a;flex-shrink:0;align-self:flex-start}
.art .vbadge.pending{color:#f59e0b}
.hit{border:1px solid var(--border);border-radius:8px;padding:.65rem .8rem;margin-bottom:.5rem}
.hit .h{font-size:.79rem;color:var(--primary);font-weight:600;margin-bottom:.25rem;
  display:flex;justify-content:space-between;gap:.5rem}
.hit .h .n{font-weight:400;color:var(--text-l);font-size:.74rem}
.hit .c{font-size:.85rem}
.empty{text-align:center;padding:2rem 1rem;color:var(--text-l);font-size:.87rem}
.dept{margin-bottom:.9rem}
.dept h3{font-size:.87rem;font-weight:700;color:var(--primary-d);margin-bottom:.45rem;
  padding-left:.5rem;border-left:3px solid var(--primary)}
.dept ul{list-style:none;display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:.35rem}
.dept li{font-size:.8rem;padding:.4rem .55rem;border:1px solid var(--border);border-radius:6px;
  background:#fcfdff;display:flex;justify-content:space-between;gap:.5rem;align-items:baseline;
  min-width:0}
.dept li .nm{flex:1;min-width:0;overflow-wrap:anywhere;line-height:1.45}
.dept li .v{font-size:.7rem;color:var(--text-l);text-align:right;flex-shrink:0;max-width:46%;
  overflow-wrap:anywhere;line-height:1.4}
footer{text-align:center;font-size:.76rem;color:var(--text-l);padding:1.5rem 1rem 2.5rem;line-height:1.9}
footer a{color:var(--primary)}
.warn{background:#fffbeb;border:1px solid #fde68a;color:#92400e;border-radius:8px;
  padding:.7rem .85rem;font-size:.79rem;margin-bottom:.9rem;line-height:1.75}
@media(max-width:640px){
  header h1{font-size:1.08rem}
  .wrap{padding:.8rem .7rem 2rem}
  .dept ul{grid-template-columns:1fr}
  .search{flex-direction:column}
  .lawbox>summary{flex-direction:column;align-items:flex-start;gap:.2rem}
  .lawbox .meta{text-align:left}
}
</style>
</head>
<body>
<header>
  <h1>📚 法规库在线检索</h1>
  <div class="sub">文档合规审查助手 · 随包核验库公开查询版</div>
  <div>
    <span class="badge">已收录 __LAW_COUNT__ 部法</span>
    <span class="badge">__TOTAL__ 条法条</span>
    <span class="badge">现行有效法律 __CAT_TOTAL__ 件</span>
    <span class="badge">库生成日 __GENERATED__</span>
  </div>
</header>

<div class="wrap">
  <div class="warn">
    <b>两套口径，别混：</b>上方「__TOTAL__ 条法条」是本库<b>已收录条文</b>（__LAW_COUNT__ 部法），可逐条查原文；
    「现行有效法律 __CAT_TOTAL__ 件」是全国<b>现行有效法律全景清单</b>（统计时间 __CAT_TIME__），
    只列法律名称与版本，<b>不代表条文已收录</b>。<b>库里没有的条号＝待核验，不等于该条不存在或无效。</b>
  </div>

  <div class="tabs">
    <button id="tab-q" class="on">🔍 条文检索</button>
    <button id="tab-l">📖 按法律浏览</button>
    <button id="tab-c">🗂 现行有效法律目录</button>
  </div>

  <!-- 条文检索 -->
  <div id="pane-q">
    <div class="card">
      <div class="search">
        <input id="q" placeholder="输入关键词检索条文，如：违约金、不可抗力、知识产权、个人信息…">
        <button class="btn" id="go">检索</button>
        <button class="btn ghost" id="clr">清空</button>
      </div>
      <div class="tip">
        <b>用法：</b>支持多关键词（空格分隔，需同时命中）；输入法律名可定位该法（如「民法典」）。
        <b>数据全部内嵌本页</b>——断网也能查，不上传任何检索内容。
      </div>
      <div class="stat" id="qstat"></div>
      <div id="qres"></div>
    </div>
  </div>

  <!-- 按法律浏览 -->
  <div id="pane-l" style="display:none">
    <div class="card">
      <h2>按法律浏览 <span class="tag">__LAW_COUNT__ 部 · __TOTAL__ 条</span></h2>
      <div class="tip">点标题展开条文；条文按条号排序，<span style="color:#16a34a">✓</span> 表示该条已通过多源交叉校验。</div>
      <div class="filters" id="lfilters"></div>
      <div id="llist"></div>
    </div>
  </div>

  <!-- 现行有效法律目录 -->
  <div id="pane-c" style="display:none">
    <div class="card">
      <h2>现行有效法律目录 <span class="tag">__CAT_TOTAL__ 件 · 统计时间 __CAT_TIME__</span></h2>
      <div class="tip">
        来源：全国人大网官方《现行有效法律目录》PDF（29 页）为主源，交叉比对后写入库顶层。
        <b>这是全国现行有效法律的「全景清单」，不是本库已收录的条文</b>——两项数据口径不同，勿混用。<br>
        <b>关于件数与条目数：</b>全表 <b>306 件</b>；其中「宪法」按法律计 <b>1 件</b>，
        但它对应 <b>6 个文本</b>（宪法本体 ＋ 5 个修正案），故逐条列出时会看到 311 行——
        <b>两者不矛盾，是同一部法的两种计法</b>。其余各部「件数＝条目数」，逐一对齐。
      </div>
      <div class="search">
        <input id="cq" placeholder="按法律名称过滤目录…">
      </div>
      <div id="clist"></div>
    </div>
  </div>
</div>

<footer>
  数据来源：随包核验库 <code>core/legal-articles.json</code>（库生成日 __GENERATED__）｜
  目录主源：全国人大网《现行有效法律目录》官方 PDF<br>
  本页为<b>离线只读检索</b>，不提供法律意见、不预测个案结果；引用前请核对官方原文。<br>
  <a href="https://github.com/asktai/doc-compliance-review" target="_blank">文档合规审查助手 · GitHub</a>
</footer>

<script>
var DATA = "/*__DATA__*/";
DATA = JSON.parse(DATA);

/* ---------- 工具 ---------- */
function esc(s){return String(s==null?"":s)
  .replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");}
function hl(text, kws){
  var out = esc(text);
  if(!kws || !kws.length) return out;
  kws.forEach(function(k){
    if(!k) return;
    var re = new RegExp("("+k.replace(/[.*+?^${}()|[\]\\]/g,"\\$&")+")","gi");
    out = out.replace(re,"<mark>$1</mark>");
  });
  return out;
}
function el(id){return document.getElementById(id);}

/* ---------- 数据索引 ---------- */
var LAW_INDEX = {};
DATA.laws.forEach(function(l){ LAW_INDEX[l.name]=l; });
/* 反查：法律名 → 该法全部条文（用于「输入法律名定位」） */
var NAME_LAW = {};
DATA.laws.forEach(function(l){
  NAME_LAW[l.name] = l;
  // 去掉「法」「条例」等后缀的短名也建索引，便于「民法典」这类输入
  NAME_LAW[l.name.replace(/法$|条例$/,"")] = l;
});

/* ---------- 标签页 ---------- */
var panes = {q:"pane-q", l:"pane-l", c:"pane-c"};
Object.keys(panes).forEach(function(k){
  el("tab-"+k).onclick = function(){
    Object.keys(panes).forEach(function(k2){ el(panes[k2]).style.display = (k2===k?"":"none"); });
    Object.keys(panes).forEach(function(k2){ el("tab-"+k2).classList.toggle("on", k2===k); });
    if(k==="l"){ ensureLawList(); }
    if(k==="c"){ ensureCatalog(); }
  };
});

/* ---------- 条文检索 ---------- */
var lastQuery = "";
function doSearch(){
  var raw = el("q").value.trim();
  lastQuery = raw;
  var box = el("qres"), stat = el("qstat");
  if(!raw){ box.innerHTML=""; stat.textContent=""; return; }

  var kws = raw.split(/\s+/).filter(Boolean);
  var hits = [];

  for(var i=0;i<DATA.laws.length;i++){
    var law = DATA.laws[i];
    for(var j=0;j<law.a.length;j++){
      var a = law.a[j];
      var text = a.t;
      var ok = true;
      for(var k=0;k<kws.length;k++){
        if(text.indexOf(kws[k]) === -1){ ok=false; break; }
      }
      if(ok) hits.push({law:law, art:a});
    }
  }
  stat.innerHTML = "检索「<b>"+esc(raw)+"</b>」：命中 <b>"+hits.length+"</b> 条法条，涉及 "
    + new Set(hits.map(function(h){return h.law.name;})).size + " 部法律";

  if(!hits.length){
    box.innerHTML = '<div class="empty">未命中。'
      + (DATA.total? "本库共收录 "+DATA.total+" 条法条，可换个关键词试试。"
                    : "库中暂无条文。")
      + '<br><span style="font-size:.78rem">若该内容确实存在但本库未收录，请以官方原文为准'
      + '（本库原则：<b>未收录＝待核验</b>，不等于该规定无效或不存在）。</span></div>';
    return;
  }
  /* 同一部法聚在一起，读起来才像查书 */
  var grouped = {};
  hits.forEach(function(h){ (grouped[h.law.name]=grouped[h.law.name]||[]).push(h); });
  var html = "";
  Object.keys(grouped).forEach(function(name){
    html += '<div class="lawbox" open><summary><span>'+esc(name)+'</span>'
      + '<span class="meta">'+esc(grouped[name][0].law.ver)+' ｜ 命中 '+grouped[name].length+' 条</span></summary>'
      + '<div class="arts">';
    grouped[name].forEach(function(h){
      html += '<div class="art"><span class="no">第'+esc(h.art.no)+'条</span>'
        + '<span class="txt">'+hl(h.art.t, kws)+'</span>'
        + (h.art.v?'<span class="vbadge">✓</span>':'<span class="vbadge pending">待核</span>')
        + '</div>';
    });
    html += '</div></div>';
  });
  box.innerHTML = html;
}
el("go").onclick = doSearch;
el("q").onkeydown = function(e){ if(e.key==="Enter") doSearch(); };
el("clr").onclick = function(){ el("q").value=""; doSearch(); el("q").focus(); };

/* ---------- 按法律浏览 ---------- */
var lawListDone = false;
function ensureLawList(){
  if(lawListDone) return;
  lawListDone = true;
  var box = el("llist");
  var html = "";
  DATA.laws.forEach(function(l){
    html += '<details class="lawbox"><summary><span>'+esc(l.name)+'</span>'
      + '<span class="meta">'+esc(l.ver)+(l.eff?" ｜ 施行 "+esc(l.eff):"")+' ｜ '+l.n+' 条</span></summary>'
      + '<div class="arts">';
    l.a.forEach(function(a){
      html += '<div class="art"><span class="no">第'+esc(a.no)+'条</span>'
        + '<span class="txt">'+esc(a.t)+'</span>'
        + (a.v?'<span class="vbadge">✓</span>':'<span class="vbadge pending">待核</span>')
        + '</div>';
    });
    html += '</div></details>';
  });
  box.innerHTML = html;

  /* 部门筛选：按法律名首字归组太粗，改为按条数分档更实用 */
  var f = el("lfilters");
  f.innerHTML = '<button class="on" data-k="all">全部（'+DATA.lawCount+'）</button>'
    + '<button data-k="30">≥30 条</button><button data-k="10">10–29 条</button>'
    + '<button data-k="1">1–9 条</button>';
  Array.prototype.forEach.call(f.querySelectorAll("button"), function(btn){
    btn.onclick = function(){
      Array.prototype.forEach.call(f.querySelectorAll("button"), function(b){b.classList.remove("on");});
      btn.classList.add("on");
      var k = btn.getAttribute("data-k");
      var ds = Array.prototype.slice.call(box.querySelectorAll("details"));
      ds.forEach(function(d){
        var n = parseInt(d.querySelector(".meta").textContent.match(/(\d+) 条/)[1], 10);
        var show = k==="all" || (k==="30" && n>=30) || (k==="10" && n>=10 && n<30) || (k==="1" && n<10);
        d.style.display = show ? "" : "none";
      });
    };
  });
}

/* ---------- 现行有效法律目录 ---------- */
var catDone = false;
function ensureCatalog(){
  if(catDone) return;
  catDone = true;
  renderCatalog("");
}
function renderCatalog(kw){
  var box = el("clist");
  var html = "";
  var shownEntries = 0, shownCount = 0;
  DATA.catalog.forEach(function(d){
    var items = d.entries.filter(function(e){
      return !kw || e.name.indexOf(kw) !== -1 || (e.ver||"").indexOf(kw) !== -1;
    });
    if(!items.length) return;
    shownEntries += items.length;
    // 件数按「条目所属部门」折算：同部门内条目数多于件数时（宪法部：1 件＝本体+5 修正案），
    // 按比例折算，避免把条目数直接当件数报出去。
    var cnt = d.count;
    if(cnt != null && d.entries.length !== cnt){
      cnt = Math.max(1, Math.round(cnt * items.length / d.entries.length));
    } else if(cnt != null){
      cnt = items.length === d.entries.length ? cnt : items.length;
    } else {
      cnt = items.length;
    }
    shownCount += cnt;
    var extra = (d.entries.length !== cnt) ? ' ｜ '+d.entries.length+' 个文本' : '';
    html += '<div class="dept"><h3>'+esc(d.name)
      + '（'+cnt+' 件'+extra+'）</h3><ul>';
    items.forEach(function(e){
      /* 版本说明可能极长（如「1979 年通过,1982 年修正,1986 年修正,1995 年修正…」），
         直接铺开会把法律名挤成竖排单字。改为：短则直出，长则只出首段＋悬停看全文。 */
      var v = e.ver || "";
      var vShort = v;
      if(v.length > 22){
        var cut = v.indexOf(",");
        if(cut > 0 && cut < 22) vShort = v.slice(0, cut) + "…";
        else vShort = v.slice(0, 20) + "…";
      }
      html += '<li><span class="nm">'+esc(e.name)+'</span>'
        + (v ? '<span class="v" title="'+esc(v)+'">'+esc(vShort)+'</span>' : '') + '</li>';
    });
    html += '</ul></div>';
  });
  if(!html){
    box.innerHTML = '<div class="empty">未匹配到法律名称。</div>';
    return;
  }
  var head = '共 <b>'+shownCount+'</b> 件'
    + (kw?'（过滤「'+esc(kw)+'」）':'');
  if(!kw && shownEntries !== DATA.catalogCountSum){
    head += '（含宪法本体及其 5 个修正案，共 '+shownEntries+' 个文本）';
  }
  box.innerHTML = '<div class="stat">'+head+'</div>' + html;
}
el("cq").onkeydown = function(e){
  if(e.key==="Enter"){ renderCatalog(el("cq").value.trim()); }
};
el("cq").addEventListener("input", function(){ renderCatalog(el("cq").value.trim()); });

/* 首屏给个提示，不预填关键词（不替使用者做主） */
el("qstat").innerHTML = "本库共收录 <b>"+DATA.total+"</b> 条法条（"+DATA.lawCount+" 部法），"
  + "另有现行有效法律目录 <b>"+DATA.catalogTotal+"</b> 件（统计时间 "+esc(DATA.catalogTime)+"）。";
</script>
</body>
</html>
"""


def main():
    ap = argparse.ArgumentParser(description="生成法规库在线检索单页应用")
    ap.add_argument("--out", default=os.path.join(HERE, "law-search"),
                    help="输出目录（默认 site/law-search）")
    args = ap.parse_args()

    data = build_data(ROOT)
    html = build_html(data)

    os.makedirs(args.out, exist_ok=True)
    idx = os.path.join(args.out, "index.html")
    with open(idx, "w", encoding="utf-8") as f:
        f.write(html)
    print("[build-law-search] 已生成 %s（%.1f KB）" % (idx, os.path.getsize(idx) / 1024))
    print("[build-law-search] 数据：%d 部法 / %d 条法条 / 目录 %d 件（统计时间 %s）"
          % (data["lawCount"], data["total"], data["catalogTotal"], data["catalogTime"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
