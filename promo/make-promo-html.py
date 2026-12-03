#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# net-tier: E0  纯本地文本转换，不联网
"""把宣传稿 markdown 转成公众号可粘贴的 HTML（内联样式，复制到编辑器即生效）"""

import re
import sys

import markdown

SRC = sys.argv[1] if len(sys.argv) > 1 else "公众号推文-v3.50.0.md"
DST = SRC.replace(".md", ".html")

text = open(SRC, encoding="utf-8").read()

# 去掉标题后的「底稿说明」引用块（给编辑看的，不进正文）
lines = text.split("\n")
out = []
skipping = False
for ln in lines:
    if ln.startswith("# "):
        out.append(ln)
        continue
    if ln.startswith("> 底稿说明"):
        skipping = True
        continue
    if skipping:
        if ln.strip() == "" or ln.startswith(">"):
            continue
        skipping = False
    out.append(ln)
text = "\n".join(out).replace("\n---\n\n## 一、", "\n\n## 一、", 1)

body = markdown.markdown(text, extensions=["tables", "fenced_code", "sane_lists"])

# 插图位渲染成虚线占位框（公众号编辑器里一眼能看见该往哪放图）
body = re.sub(
    r"<p>\s*(?:<strong>)?\s*(【插图】[^<]*?)\s*(?:</strong>)?\s*</p>",
    r'<div class="ph">\1</div>',
    body,
)

STYLE = """
body{margin:0;padding:0;background:#ffffff;}
.wrap{max-width:680px;margin:0 auto;padding:28px 20px 48px;
  font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif;
  font-size:16px;line-height:1.9;color:#333;letter-spacing:.5px;}
h1{font-size:22px;line-height:1.5;color:#1f3a5f;font-weight:700;margin:0 0 26px;padding-bottom:16px;
  border-bottom:2px solid #1f3a5f;}
h2{font-size:19px;line-height:1.6;color:#1f3a5f;font-weight:700;margin:38px 0 16px;padding-left:11px;
  border-left:4px solid #1f3a5f;}
p{margin:0 0 18px;text-align:justify;}
strong{color:#1a1a1a;font-weight:700;}
blockquote{margin:20px 0;padding:14px 16px;background:#f5f7fa;border-left:3px solid #8fa8c4;
  color:#444;font-size:15px;}
blockquote p{margin:0 0 8px;}
blockquote p:last-child{margin-bottom:0;}
table{width:100%;border-collapse:collapse;margin:20px 0;font-size:14.5px;line-height:1.7;}
th{background:#eef2f7;color:#1f3a5f;font-weight:700;text-align:left;}
th,td{border:1px solid #dce3ec;padding:9px 11px;vertical-align:top;}
hr{border:none;border-top:1px solid #e6e6e6;margin:36px 0;}
ol,ul{margin:0 0 18px;padding-left:24px;}
li{margin-bottom:8px;}
em{color:#777;font-style:normal;font-size:14.5px;}
.ph{margin:22px 0;padding:34px 14px;border:1px dashed #b9c6d6;background:#fafbfd;color:#8a97a6;font-size:14px;text-align:center;border-radius:4px;}
img{display:block;max-width:100%;height:auto;margin:24px auto 10px;border-radius:4px;}
.foot{margin-top:38px;padding-top:18px;border-top:1px solid #e6e6e6;color:#888;font-size:13.5px;line-height:1.8;}
"""

html = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>一份合同丢给 AI，五分钟后你收到什么？——v3.50.0</title>
<style>%s</style>
</head>
<body>
<div class="wrap">
%s
</div>
</body>
</html>
""" % (STYLE, body)

open(DST, "w", encoding="utf-8").write(html)
print("已生成:", DST, len(html), "字节")
