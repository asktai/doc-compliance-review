#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# net-tier: E0  只做本地渲染与截图，不联网
"""
生成宣传稿配图两张（全部基于真实运行输出，不是示意图）

  图1  判定留痕卡片  ← doc-compliance-review/scripts/decision.py 实跑该条款的 JSON
  图2  冒烟终端截图  ← doc-compliance-review/scripts/smoke-test.py --full 的输出末尾

用法：
  python gen-promo-images.py                  # 图2 现跑一次全量冒烟（约 70 秒）
  python gen-promo-images.py --smoke-file X   # 复用已有冒烟日志，省去重跑
"""

import html
import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.join(os.path.dirname(HERE), "doc-compliance-review")
OUT = os.path.join(HERE, "images")
TMP = tempfile.mkdtemp(prefix="promo-")

CASE = {
    "items": [
        {
            "clause": "第五条 违约责任",
            "text": "乙方逾期交付的，每逾期一日按合同总价的千分之五向甲方支付违约金。",
            "clause_type": "违约金",
            "risk": "高",
            "boundary": "可让至日万分之五，总额不超过合同总价 10%",
        }
    ]
}


def shoot(html_path, out_png, width, height):
    url = "file://" + html_path
    subprocess.run(
        [
            "chromium", "--headless", "--no-sandbox", "--disable-gpu",
            "--hide-scrollbars", "--force-device-scale-factor=2",
            "--window-size=%d,%d" % (width, height),
            "--screenshot=%s" % out_png, url,
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    trim(out_png)


def trim(path, pad=46):
    """裁掉底部纯背景色留白（截图高度是预估的，实际内容可能更短）"""
    from PIL import Image
    im = Image.open(path).convert("RGB")
    w, h = im.size
    px = im.load()
    bg = px[2, h - 3]
    last = h - 1
    for y in range(h - 1, -1, -1):
        if any(sum(abs(a - b) for a, b in zip(px[x, y], bg)) > 14
               for x in range(0, w, 5)):
            last = y
            break
    nh = min(h, last + pad)
    if nh < h - 4:
        im.crop((0, 0, w, nh)).save(path)


def verdict():
    case_path = os.path.join(TMP, "case.json")
    json.dump(CASE, open(case_path, "w", encoding="utf-8"), ensure_ascii=False)
    raw = subprocess.run(
        [sys.executable, os.path.join(SKILL, "scripts", "decision.py"),
         "--input", case_path, "--quiet"],
        capture_output=True, text=True, encoding="utf-8", check=True,
    ).stdout
    d = json.loads(raw)
    return d["meta"], d["items"][0]


def fig1(meta, it):
    rows = [
        ("条款", it["clause"]),
        ("风险档", '<span class="risk">%s</span>　%s' % (it["risk_mark"], "高" if it["risk"] == "high" else it["risk"])),
        ("让步档", '<b class="amber">%s</b>' % it["concession_cn"]),
        ("判定链", "第 %d 层 · %s" % (it["chain_step"], it["chain_name"])),
        ("依据类型", '<span class="muted">%s</span>' % it["basis_type"]),
        ("命中判据", "%s · 违约金 ≤ 实际损失的 130%%（底线须有上限、可举证）" % it["baseline_key"]),
        ("证据", it["evidence"][0]),
        ("需业务确认", it["need_confirm"][0] if it["need_confirm"] else "否"),
        ("签否建议", it["signoff"].get("verdict", "不触发签否") if isinstance(it.get("signoff"), dict) else "不触发签否"),
    ]
    tr = "\n".join(
        '<tr><th>%s</th><td>%s</td></tr>' % (k, v if v.startswith("<") else html.escape(v))
        for k, v in rows
    )
    doc = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><style>
*{box-sizing:border-box;margin:0;padding:0}
body{width:1080px;background:#eef1f5;padding:36px;
 font-family:-apple-system,"PingFang SC","Noto Sans CJK SC","Microsoft YaHei",sans-serif}
.card{background:#fff;border-radius:6px;padding:42px 46px 34px;box-shadow:0 2px 14px rgba(31,58,95,.08)}
.hd{display:flex;align-items:baseline;justify-content:space-between;border-bottom:2px solid #1f3a5f;padding-bottom:14px;margin-bottom:26px}
.h1{font-size:30px;font-weight:700;color:#1f3a5f;letter-spacing:1px}
.h2{font-size:17px;color:#8a97a6}
table{width:100%%;border-collapse:collapse;font-size:18.5px;line-height:1.65}
th{width:170px;text-align:left;vertical-align:top;padding:13px 16px 13px 0;color:#5a6b7d;font-weight:400;
 border-bottom:1px solid #eef1f5;white-space:nowrap}
td{padding:13px 0;color:#222;border-bottom:1px solid #eef1f5;vertical-align:top}
tr:last-child th,tr:last-child td{border-bottom:none}
b.amber{color:#b26a00}
.risk{color:#c0392b;font-weight:700}
.muted{color:#6b7a8c}
.ft{margin-top:24px;padding-top:14px;border-top:1px dashed #dfe5ec;font-size:14px;color:#93a1b1;
 display:flex;justify-content:space-between}
</style></head><body><div class="card">
<div class="hd"><div class="h1">判定留痕</div><div class="h2">技术服务合同 · 样例</div></div>
<table>%s</table>
<div class="ft"><span>由 scripts/decision.py 输出（同一输入永远同一输出）</span><span>判据库 %s · %s</span></div>
</div></body></html>""" % (tr, meta["rules_version"], meta["rules_date"])

    p = os.path.join(TMP, "fig1.html")
    open(p, "w", encoding="utf-8").write(doc)
    out = os.path.join(OUT, "fig1-判定留痕.png")
    shoot(p, out, 1080, 830)
    return out


def fig2(log_text):
    lines = [ln.rstrip() for ln in log_text.splitlines() if ln.strip()]
    # 取末尾一段：从最后一条「[PASS]」前文起，保证含结果块
    tail = lines[-9:]
    body = []
    for ln in tail:
        esc = html.escape(ln)
        if "[PASS]" in ln:
            esc = esc.replace("[PASS]", '<span class="ok">[PASS]</span>')
        if ln.startswith("======"):
            esc = '<span class="dim">%s</span>' % esc
        if ln.startswith("结果："):
            esc = '<span class="res">%s</span>' % esc
        if ln.startswith("全部通过"):
            esc = '<span class="ok">%s</span>' % esc
        body.append('<div class="ln">%s</div>' % (esc or "&nbsp;"))

    doc = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><style>
*{box-sizing:border-box;margin:0;padding:0}
body{width:960px;background:#e8ebef;padding:30px;
 font-family:"SFMono-Regular",Menlo,Consolas,"Noto Sans Mono CJK SC",monospace}
.term{background:#1b1f26;border-radius:8px;overflow:hidden;box-shadow:0 6px 22px rgba(0,0,0,.22)}
.bar{background:#252a33;padding:12px 16px;display:flex;align-items:center;gap:9px}
.dot{width:12px;height:12px;border-radius:50%%}
.d1{background:#ff5f57}.d2{background:#febc2e}.d3{background:#28c840}
.ttl{margin-left:12px;color:#9aa7b8;font-size:15px}
.body{padding:20px 24px 24px;font-size:17px;line-height:1.62;color:#c9d1d9}
.ln{white-space:pre-wrap;word-break:break-all}
.ok{color:#4ade80}
.dim{color:#5c6773}
.res{color:#f0f6fc;font-weight:700}
</style></head><body><div class="term">
<div class="bar"><span class="dot d1"></span><span class="dot d2"></span><span class="dot d3"></span>
<span class="ttl">smoke-test.py --full</span></div>
<div class="body">%s</div></div></body></html>""" % "\n".join(body)

    p = os.path.join(TMP, "fig2.html")
    open(p, "w", encoding="utf-8").write(doc)
    out = os.path.join(OUT, "fig2-452项冒烟.png")
    shoot(p, out, 960, 640)
    return out


def main():
    os.makedirs(OUT, exist_ok=True)
    smoke_file = None
    if "--smoke-file" in sys.argv:
        smoke_file = sys.argv[sys.argv.index("--smoke-file") + 1]

    meta, it = verdict()
    print("图1 →", fig1(meta, it))

    if smoke_file:
        log = open(smoke_file, encoding="utf-8").read()
    else:
        print("跑全量冒烟…")
        log = subprocess.run(
            [sys.executable, os.path.join(SKILL, "scripts", "smoke-test.py"), "--full"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        ).stdout
    print("图2 →", fig2(log))


if __name__ == "__main__":
    main()
