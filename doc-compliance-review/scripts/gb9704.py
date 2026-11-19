#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# net-tier: E0  接触文档内容 → 绝对离线，不得引入任何网络库
"""公文格式引擎 —— 按 GB/T 9704《党政机关公文格式》排版与体检

用途：①排版——把 Markdown 要素按国标版式出成 .docx；
      ②体检——对已有 .docx 逐项比对国标，输出符合/不符合＋偏差值。

参照标准：GB/T 9704—2012《党政机关公文格式》
           GB/T 9704 的版式要求是**公开国家标准**，非某单位内部规范。

设计红线
  · **只报可测项**。页边距、字号、行数、字数这些能算的才报；「文风好不好」
    「层次序号用得对不对」这类需人工判断的，标「需人工」——不冒充机器结论。
  · **不符合就给偏差值**。只说「不符合」没有用，必须说清「应为 X，实为 Y，
    差 Z」，否则用户无从改起。
  · **核验引擎第四维的判据来源**。verify.py 的「格式核验」此前是占位，
    本脚本的 check() 就是它的真判据。

国标要点（本脚本覆盖的部分）
  ┌ 版心：156mm × 225mm
  ├ 页边距：上 37mm、下 35mm、左 28mm、右 26mm
  ├ 正文：三号仿宋（16pt），每页 22 行、每行 28 字
  ├ 标题：二号小标宋（22pt），居中
  ├ 一级标题「一、」：三号黑体
  ├ 二级标题「（一）」：三号楷体
  ├ 三级标题「1.」：三号仿宋加粗
  └ 页码：四号半角宋体，单页右空一字、双页左空一字

用法：
  python scripts/gb9704.py --check 某公文.docx          # 体检
  python scripts/gb9704.py --check 某公文.docx --json o.json
  python scripts/gb9704.py --rules                       # 列出本脚本覆盖的国标项

退出码：0 全部符合或仅提示；1 存在不符合项；2 输入不可读。
"""
import sys as _sys
_sys.dont_write_bytecode = True   # 不在技能目录留下 __pycache__

# 输出编码自钉：本脚本可能被 check.py 等**作为子进程 spawn**，父侧按 UTF-8 解码 stdout。
# 不钉的话，中文 Windows（GBK 控制台）下会按 GBK 写出 → 父侧 UTF-8 解出 U+FFFD 乱码 →
# 判据一条都匹配不上，父侧误报「判据被删／脚本崩了」（v3.26.2 在千问办公实测到的假红）。
try:
    _sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    _sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# ─────────────────────────── 国标常量 ───────────────────────────
# 单位换算：1 mm = 56.6929 twips（1 twip = 1/1440 英寸 = 1/20 磅）
TWIP_PER_MM = 1440.0 / 25.4
PT_PER_MM = 72.0 / 25.4

STD = {
    "page": {"w_mm": 210.0, "h_mm": 297.0},          # A4
    "margin": {"top": 37.0, "bottom": 35.0, "left": 28.0, "right": 26.0},
    "body": {"font": "仿宋", "size_pt": 16.0, "lines": 22, "chars": 28},
    "title": {"font": "小标宋", "size_pt": 22.0},
    "h1": {"font": "黑体", "size_pt": 16.0},
    "h2": {"font": "楷体", "size_pt": 16.0},
    "h3": {"font": "仿宋", "size_pt": 16.0, "bold": True},
    "page_no": {"font": "宋体", "size_pt": 14.0},
}

STD_NAME = "GB/T 9704—2012"

TOL_MM = 1.0        # 页边距容差（排印误差）
TOL_PT = 0.5        # 字号容差


def _mm_to_twip(mm):
    return mm * TWIP_PER_MM


def _twip_to_mm(t):
    return t / TWIP_PER_MM


# ─────────────────────────── 体检 ───────────────────────────

class Item:
    """一项体检结果。

    delta／delta_text 是**给报告用的结构化偏差**，与 got 里内联的「（差 +3.0 mm）」
    并列存在，不是替代关系——终端输出维持原样（改它会牵动既有冒烟判据与文档样例），
    报告则单独取一列「偏差」。delta 为数值便于排序，delta_text 为已格式化的可读串
    （二维差值如纸张尺寸无法压成一个数，此时 delta 为 None 而 delta_text 照给）。
    """

    def __init__(self, name, want, got, ok, note="", manual=False,
                 delta=None, delta_text="", got_plain=None):
        self.name, self.want, self.got = name, want, got
        self.ok, self.note, self.manual = ok, note, manual
        self.delta, self.delta_text = delta, delta_text
        # 报告里「实测」列要干净：got 把偏差内联成「25.0 mm（差 -12.0 mm）」是为了
        # 终端一眼看全，而报告另有「偏差」列，再内联一次就成了重复。故单给一份纯值，
        # 而不是在报告侧用正则从 got 里往回剥（字符串解析比结构字段脆）。
        self.got_plain = got if got_plain is None else got_plain

    def as_dict(self):
        return {"item": self.name, "standard": self.want, "actual": self.got,
                "ok": self.ok, "note": self.note, "manual": self.manual,
                "delta": self.delta, "delta_text": self.delta_text}


# 待改项的修改顺序（越靠前越先改）。
# 依据是「改这一项会不会连带让别项也变」，不是主观重要性：
#   · 纸张错 → 版心与整页布局全错，且改别项补不回来；
#   · 页边距错 → **版心必错**（版心＝纸张减页边距推得，它不是独立设置项），
#     所以页边距必须排在版心之前——先改因，别去调果；
#   · 字号／对齐错只影响该处文字，不动布局，排在后面。
# 用显式序列而非权重数字，是因为同权重的项会退化成字典序（「右边距」排到
# 「左边距」前面），而国标里的边距次序是固定的上→下→左→右。
FIX_SEQ = ["纸张", "上边距", "下边距", "左边距", "右边距", "版心尺寸",
           "正文字号", "标题字号", "标题对齐"]


def _fix_key(name):
    try:
        return (0, FIX_SEQ.index(name))
    except ValueError:
        return (1, 0)


def _read_docx(path):
    """读 docx 的节属性与段落。缺 python-docx 时如实报错，不静默返回空。"""
    try:
        import docx                                    # noqa: F401
        from docx import Document
        from docx.shared import Twips
    except ImportError:
        return None, "未安装 python-docx，无法读取 .docx（pip install python-docx）"

    try:
        d = Document(path)
    except Exception as e:                             # noqa: BLE001
        return None, "无法打开 %s：%s" % (path, e)

    secs = []
    for s in d.sections:
        secs.append({
            "pw": _twip_to_mm(s.page_width.twips) if s.page_width else None,
            "ph": _twip_to_mm(s.page_height.twips) if s.page_height else None,
            "mt": _twip_to_mm(s.top_margin.twips) if s.top_margin else None,
            "mb": _twip_to_mm(s.bottom_margin.twips) if s.bottom_margin else None,
            "ml": _twip_to_mm(s.left_margin.twips) if s.left_margin else None,
            "mr": _twip_to_mm(s.right_margin.twips) if s.right_margin else None,
        })
    return {"doc": d, "sections": secs}, None


def check(path):
    """逐项比对国标。返回 (items, err)。"""
    got, err = _read_docx(path)
    if err:
        return None, err

    items = []
    secs = got["sections"] or []
    if not secs:
        return None, "文档没有节属性（可能是空文档）"

    s0 = secs[0]

    # ① 纸张
    w, h = s0.get("pw"), s0.get("ph")
    ok = (w is not None and h is not None
          and abs(w - STD["page"]["w_mm"]) <= TOL_MM
          and abs(h - STD["page"]["h_mm"]) <= TOL_MM)
    dtext = "" if ok else _dim2(
        (w - STD["page"]["w_mm"]) if w is not None else 0.0,
        (h - STD["page"]["h_mm"]) if h is not None else 0.0)
    items.append(Item("纸张", "A4（210×297 mm）",
                      "%.0f×%.0f mm" % (w or 0, h or 0), ok,
                      delta_text=dtext))

    # ② 页边距（四项分别报，便于直接改）
    for key, label in (("mt", "上边距"), ("mb", "下边距"),
                       ("ml", "左边距"), ("mr", "右边距")):
        want = STD["margin"][{"mt": "top", "mb": "bottom",
                              "ml": "left", "mr": "right"}[key]]
        actual = s0.get(key)
        ok = actual is not None and abs(actual - want) <= TOL_MM
        diff = "" if ok or actual is None else "（差 %+.1f mm）" % (actual - want)
        items.append(Item(label, "%.0f mm" % want,
                          "%.1f mm%s" % (actual, diff) if actual is not None else "未设置",
                          bool(ok),
                          delta=None if actual is None else round(actual - want, 2),
                          delta_text="" if actual is None or ok
                          else "%+.1f mm" % (actual - want),
                          got_plain="%.1f mm" % actual if actual is not None else "未设置"))

    # ③ 版心尺寸（由纸张减页边距推得）
    if all(s0.get(k) is not None for k in ("pw", "ph", "mt", "mb", "ml", "mr")):
        bw = s0["pw"] - s0["ml"] - s0["mr"]
        bh = s0["ph"] - s0["mt"] - s0["mb"]
        ok = abs(bw - 156.0) <= TOL_MM * 2 and abs(bh - 225.0) <= TOL_MM * 2
        items.append(Item("版心尺寸", "156×225 mm", "%.0f×%.0f mm" % (bw, bh), ok,
                          "版心由纸张与页边距推得，不是单独设置项",
                          delta_text="" if ok else _dim2(bw - 156.0, bh - 225.0)))
    else:
        items.append(Item("版心尺寸", "156×225 mm", "无法推算（页边距不全）", False))

    # ④ 正文与标题字号（抽样：正文取最长段，标题取首段）
    d = got["doc"]
    paras = [p for p in d.paragraphs if (p.text or "").strip()]
    body_size = None
    if paras:
        longest = max(paras, key=lambda p: len(p.text))
        for r in longest.runs:
            if r.font.size:
                body_size = r.font.size.pt
                break
    items.append(Item("正文字号", "三号（16 pt）",
                      ("%.1f pt" % body_size) if body_size else "未显式设置（继承样式）",
                      body_size is not None and abs(body_size - 16.0) <= TOL_PT,
                      "字号需显式设置，继承默认样式时无法核验",
                      delta=None if body_size is None else round(body_size - 16.0, 2),
                      delta_text="" if body_size is None
                      or abs(body_size - 16.0) <= TOL_PT
                      else "%+.1f pt" % (body_size - 16.0)))

    title_size = None
    if paras:
        for r in paras[0].runs:
            if r.font.size:
                title_size = r.font.size.pt
                break
    items.append(Item("标题字号", "二号（22 pt）",
                      ("%.1f pt" % title_size) if title_size else "未显式设置",
                      title_size is not None and abs(title_size - 22.0) <= TOL_PT,
                      delta=None if title_size is None else round(title_size - 22.0, 2),
                      delta_text="" if title_size is None
                      or abs(title_size - 22.0) <= TOL_PT
                      else "%+.1f pt" % (title_size - 22.0)))

    # ⑤ 标题居中
    if paras:
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        align = paras[0].alignment
        items.append(Item("标题对齐", "居中",
                          {WD_ALIGN_PARAGRAPH.CENTER: "居中",
                           WD_ALIGN_PARAGRAPH.LEFT: "左对齐",
                           WD_ALIGN_PARAGRAPH.RIGHT: "右对齐",
                           WD_ALIGN_PARAGRAPH.JUSTIFY: "两端对齐"}.get(align, "未设置（左对齐）"),
                          align == WD_ALIGN_PARAGRAPH.CENTER))
    else:
        items.append(Item("标题对齐", "居中", "无段落", False))

    # ⑥ 行数字数：需人工（依赖实际排版引擎的断行，python-docx 算不出）
    items.append(Item("每页行数／每行字数", "22 行 × 28 字", "需人工核对", True,
                      "Word 的断行结果由渲染引擎决定，脚本算不出真实值；"
                      "请在 Word 中「页面设置 → 文档网格」核对", manual=True))

    # ⑦ 层次序号字体（一、（一）、1. 三级）
    h1 = h2 = h3 = False
    for p in paras:
        t = p.text.strip()
        if re.match(r"^[一二三四五六七八九十]+、", t):
            h1 = True
        elif re.match(r"^[（(][一二三四五六七八九十]+[）)]", t):
            h2 = True
        elif re.match(r"^\d+[.．、]", t):
            h3 = True
    items.append(Item("层次序号", "一、／（一）／1. 三级齐全",
                      "一级%s 二级%s 三级%s" % tuple("有" if x else "无" for x in (h1, h2, h3)),
                      True, "序号体例属结构问题，字体是否为国标字体需人工核对", manual=True))

    return items, None


def render_check(items, src):
    out = []
    out.append("## 公文格式体检：%s" % (src or ""))
    out.append("")
    bad = [x for x in items if not x.ok]
    man = [x for x in items if x.manual]
    out.append("> 依据 GB/T 9704—2012《党政机关公文格式》。"
               "共 %d 项，**不符合 %d 项**，需人工 %d 项。" % (len(items), len(bad), len(man)))
    out.append("")
    out.append("| 项目 | 国标要求 | 实测 | 结论 |")
    out.append("|---|---|---|---|")
    for it in items:
        mark = "✅" if it.ok and not it.manual else ("⚠ 需人工" if it.manual else "❌ 不符合")
        out.append("| %s | %s | %s | %s |" % (it.name, it.want, it.got, mark))
    out.append("")

    if bad:
        out.append("### 待改项")
        out.append("")
        for it in bad:
            out.append("- **%s**：应为 %s，实为 %s" % (it.name, it.want, it.got))
            if it.note:
                out.append("  - %s" % it.note)
        out.append("")

    if man:
        out.append("### 需人工核对（脚本不下机器结论）")
        out.append("")
        for it in man:
            out.append("- **%s**：%s" % (it.name, it.note))
        out.append("")

    out.append("---")
    out.append("")
    out.append("*格式体检只判断版式是否合标，不判断公文内容与文风；"
               "内容合规须另行审查。*")
    return "\n".join(out)


def _dim2(wd, hd, unit="mm"):
    """二维差值（纸张、版心）的可读串：**只列真的偏了的分量**。

    「宽 +0、高 +12 mm」会把读者的注意力分走一半到一个没问题的维度上，
    归档件里每多一个无信息量的数字，就多一次误读机会。
    """
    parts = []
    if abs(wd) >= 0.5:
        parts.append("宽 %+.0f" % wd)
    if abs(hd) >= 0.5:
        parts.append("高 %+.0f" % hd)
    return ("、".join(parts) + " " + unit) if parts else ""


def _sha256(path):
    """归档锚点：报告必须能证明「检的是哪一个文件」。"""
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _meta_of(path):
    import datetime
    st = os.stat(path)
    return {
        "file": os.path.basename(path),
        "size": st.st_size,
        "sha256": _sha256(path),
        "time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "standard": "GB/T 9704—2012",
    }


def _verdict(items):
    """结论段。**纯机械生成**：只统计与排序，不评价文风、不判断内容。

    措辞上刻意区分三态，因为「没有不符合项」和「版式合标」不是一回事：
    需人工项尚未核对时，机器没有资格说合标。
    """
    bad = [x for x in items if not x.ok]
    man = [x for x in items if x.manual]
    auto = [x for x in items if not x.manual]
    lines = []

    lines.append("本次按 %s 可机测项逐项比对：共 %d 项可机测，其中符合 %d 项、"
                 "不符合 %d 项；另有 %d 项需人工核对。"
                 % (STD_NAME, len(auto), len(auto) - len(bad), len(bad), len(man)))

    if bad:
        lines.append("**判定：版式不合标**——存在 %d 项可机测偏差，须按下方「待改项」逐项修正后重检。"
                     % len(bad))
        order = sorted(bad, key=lambda x: _fix_key(x.name))
        names = []
        for it in order:
            if it.name not in names:
                names.append(it.name)
        lines.append("**建议修改顺序**：" + " → ".join(names) + "。")
        if any(n in ("上边距", "下边距", "左边距", "右边距") for n in names) and \
                "版心尺寸" in names:
            lines.append("页边距排在版心之前，因为版心不是独立设置项——它由纸张减页边距推得，"
                         "改页边距是改因，直接调版心是改果。")
    else:
        lines.append("**判定：可机测项全部符合国标要求。**")

    if man:
        lines.append("另有 %d 项需人工核对（%s），**这些项未核之前，"
                     "不能视为版式已合标**——机器算不出的项不等于通过了。"
                     % (len(man), "、".join(x.name for x in man)))
    return lines


def render_report_md(items, meta):
    """可归档的体检报告（Markdown）。与终端输出分开：终端是看一眼，报告是留档。"""
    bad = [x for x in items if not x.ok]
    man = [x for x in items if x.manual]
    # 章节号按实际出现的节递增：合标件没有「待改项」一节，写死编号会跳号
    seq = iter("一二三四五六七八九十")

    def sec(title):
        return "## %s、%s" % (next(seq), title)

    out = []
    out.append("# 公文格式体检报告")
    out.append("")
    out.append("> 依据 **%s《党政机关公文格式》** 逐项比对。"
               "本报告只评价**版式**，不评价内容——文种是否选对、主送机关是否遗漏、"
               "行文方向是否恰当、表述是否规范，均不在范围内。" % meta["standard"])
    out.append("")

    out.append(sec("受检文件"))
    out.append("")
    out.append("| 项 | 内容 |")
    out.append("|---|---|")
    out.append("| 文件名 | `%s` |" % meta["file"])
    out.append("| 文件大小 | %s 字节 |" % format(meta["size"], ","))
    out.append("| SHA-256 | `%s` |" % meta["sha256"])
    out.append("| 体检时间 | %s |" % meta["time"])
    out.append("| 检验依据 | %s |" % meta["standard"])
    out.append("")
    out.append("> SHA-256 用于锚定受检原件：日后如对「当时检的是哪一份」有争议，"
               "重算该文件摘要与本行比对即可。同一份文件改过一字节，本行即失效。")
    out.append("")

    out.append(sec("结论"))
    out.append("")
    for ln in _verdict(items):
        out.append("- " + ln)
    out.append("")

    out.append(sec("逐项比对"))
    out.append("")
    out.append("| # | 项目 | 国标要求 | 实测 | 偏差 | 结论 |")
    out.append("|---|---|---|---|---|---|")
    for i, it in enumerate(items, 1):
        if it.manual:
            mark = "⚠ 需人工"
        elif it.ok:
            mark = "✅ 符合"
        else:
            mark = "❌ 不符合"
        out.append("| %d | %s | %s | %s | %s | %s |"
                   % (i, it.name, it.want, it.got_plain, it.delta_text or "—", mark))
    out.append("")
    out.append("> 「偏差」为**实测减标准**：正数＝超出，负数＝不足。"
               "二维差值（纸张、版心）与不可机测项不给单值。")
    out.append("")

    if bad:
        out.append(sec("待改项"))
        out.append("")
        order = sorted(bad, key=lambda x: _fix_key(x.name))
        for i, it in enumerate(order, 1):
            out.append("%d. **%s**：应为 %s，实为 %s%s"
                       % (i, it.name, it.want, it.got_plain,
                          ("，偏差 " + it.delta_text) if it.delta_text else ""))
            if it.note:
                out.append("   - %s" % it.note)
        out.append("")

    if man:
        out.append(sec("需人工核对（脚本不下机器结论）"))
        out.append("")
        for it in man:
            out.append("- **%s**（国标要求 %s）：%s" % (it.name, it.want, it.note or "需人工核对"))
        out.append("")

    out.append("---")
    out.append("")
    out.append("**本报告的效力边界**：")
    out.append("")
    out.append("1. 只判断**版式**是否符合 GB/T 9704—2012 中**可机测**的项。"
               "「每页行数／每行字数」「层次序号字体」等依赖渲染引擎或人工判断的项标为"
               "「需人工」，本报告不对其作出结论。")
    out.append("2. **体检合标不等于公文合规**：文种选用、行文方向、主送与抄送、"
               "发文字号、成文日期、内容表述均不在本报告范围内。"
               "格式正确而内容有误的公文，依然是错的。")
    out.append("3. 本报告由脚本机械生成，不含法律意见；"
               "如需确认公文可否定稿发出，应由公文承办部门与审核人核签。")
    return "\n".join(out)


def _docx_font(run, name):
    """python-docx 设中文字体必须同时写 w:eastAsia，否则 Word 里回退成默认字体。"""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    run.font.name = name
    rpr = run._element.get_or_add_rPr()
    rf = rpr.find(qn("w:rFonts"))
    if rf is None:
        rf = OxmlElement("w:rFonts")
        rpr.insert(0, rf)
    for attr in ("w:eastAsia", "w:ascii", "w:hAnsi"):
        rf.set(qn(attr), name)


def _tbl_setup(t, widths_mm, header=True, no_split=True):
    """固定列宽 ＋ 表头跨页重复 ＋ 行不跨页断开。

    这三件是归档件的硬要求，不是美化：表格一跨页，续页没表头就成了一堆无标题
    数字；一行被拆到两页，读的人会以为上半截和下半截是两行。
    """
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Mm

    t.autofit = False
    for row in t.rows:
        for i, wmm in enumerate(widths_mm):
            if i < len(row.cells):
                row.cells[i].width = Mm(wmm)
        if no_split:
            trpr = row._tr.get_or_add_trPr()
            if trpr.find(qn("w:cantSplit")) is None:
                trpr.append(OxmlElement("w:cantSplit"))
    if header and len(t.rows):
        trpr = t.rows[0]._tr.get_or_add_trPr()
        if trpr.find(qn("w:tblHeader")) is None:
            trpr.append(OxmlElement("w:tblHeader"))


def _footer_pageno(sec):
    """页脚「第 X 页　共 Y 页」。归档件必须有页码，否则散页后无法复原顺序。"""
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt

    p = sec.footer.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER

    def field(p, code):
        r = p.add_run()
        b = OxmlElement("w:fldChar"); b.set(qn("w:fldCharType"), "begin")
        it = OxmlElement("w:instrText"); it.set(qn("xml:space"), "preserve"); it.text = code
        e = OxmlElement("w:fldChar"); e.set(qn("w:fldCharType"), "end")
        r._r.append(b); r._r.append(it); r._r.append(e)
        _docx_font(r, "宋体")
        r.font.size = Pt(9)

    r = p.add_run("第 "); _docx_font(r, "宋体"); r.font.size = Pt(9)
    field(p, "PAGE")
    r = p.add_run(" 页　共 "); _docx_font(r, "宋体"); r.font.size = Pt(9)
    field(p, "NUMPAGES")
    r = p.add_run(" 页"); _docx_font(r, "宋体"); r.font.size = Pt(9)


def write_report_docx(items, meta, path):
    """可归档的体检报告（Word）。返回 None 表示成功，否则返回错误说明。

    依赖 python-docx —— 与 `--check` 读 docx 是同一个依赖，**不新增任何依赖**：
    没装它本来就跑不了体检，这里不存在「体检能跑、出报告跑不了」的落差。
    """
    try:
        from docx import Document
        from docx.enum.table import WD_TABLE_ALIGNMENT
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Mm, Pt
    except ImportError:
        return "未安装 python-docx，无法生成 Word 报告（pip install python-docx）；" \
               "也可改用 `--report 文件名.md` 出 Markdown 版"

    d = Document()
    for s in d.sections:
        s.page_width, s.page_height = Mm(210), Mm(297)
        s.top_margin = s.bottom_margin = Mm(25)
        s.left_margin = s.right_margin = Mm(25)

    st = d.styles["Normal"]
    st.font.size = Pt(11)
    _docx_font_style(st, "宋体")

    h = d.add_paragraph()
    h.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = h.add_run("公文格式体检报告")
    _docx_font(r, "黑体")
    r.font.size = Pt(20)
    r.bold = True

    sub = d.add_paragraph()
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = sub.add_run("依据 %s《党政机关公文格式》" % meta["standard"])
    _docx_font(r, "楷体")
    r.font.size = Pt(11)

    note = d.add_paragraph()
    r = note.add_run("本报告只评价版式，不评价内容——文种是否选对、主送机关是否遗漏、"
                     "行文方向是否恰当、表述是否规范，均不在范围内。")
    _docx_font(r, "楷体")
    r.font.size = Pt(10)
    r.italic = True

    # 章节号随实际出现的节递增，与 Markdown 版同一口径：合标件没有「待改项」，
    # 写死编号会从「三」跳到「五」。
    _seq = iter("一二三四五六七八九十")

    def head(txt, numbered=True):
        p = d.add_paragraph()
        p.paragraph_format.space_before = Pt(10)
        rr = p.add_run(("%s、%s" % (next(_seq), txt)) if numbered else txt)
        _docx_font(rr, "黑体")
        rr.font.size = Pt(13)
        rr.bold = True

    head("受检文件")
    rows = [("文件名", meta["file"]),
            ("文件大小", "%s 字节" % format(meta["size"], ",")),
            ("SHA-256", meta["sha256"]),
            ("体检时间", meta["time"]),
            ("检验依据", meta["standard"])]
    t = d.add_table(rows=0, cols=2)
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    for k, v in rows:
        c = t.add_row().cells
        r0 = c[0].paragraphs[0].add_run(k)
        _docx_font(r0, "宋体"); r0.font.size = Pt(9.5); r0.bold = True
        r1 = c[1].paragraphs[0].add_run(v)
        _docx_font(r1, "宋体"); r1.font.size = Pt(9.5)
    _tbl_setup(t, [30, 130], header=False)
    p = d.add_paragraph()
    r = p.add_run("SHA-256 用于锚定受检原件：日后如对「当时检的是哪一份」有争议，"
                  "重算该文件摘要与本行比对即可。同一份文件改过一字节，本行即失效。")
    _docx_font(r, "楷体"); r.font.size = Pt(9); r.italic = True

    head("结论")
    for ln in _verdict(items):
        p = d.add_paragraph()
        p.paragraph_format.left_indent = Mm(4)
        p.paragraph_format.first_line_indent = Mm(-4)
        r = p.add_run("· " + re.sub(r"\*\*", "", ln))
        _docx_font(r, "宋体"); r.font.size = Pt(10.5)

    head("逐项比对")
    t = d.add_table(rows=1, cols=6)
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    heads = ("#", "项目", "国标要求", "实测", "偏差", "结论")
    for i, x in enumerate(heads):
        pc = t.rows[0].cells[i].paragraphs[0]
        pc.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = pc.add_run(x)
        _docx_font(r, "黑体"); r.font.size = Pt(9.5); r.bold = True
    for i, it in enumerate(items, 1):
        # 报告面向归档，结论列用纯中文：emoji 在本机有字体、在别人机器上常缺字形，
        # 渲染成方框比不写还糟——归档件不能依赖「收件人装了什么字体」。
        mark = "需人工" if it.manual else ("符合" if it.ok else "不符合")
        vals = (str(i), it.name, it.want, it.got_plain, it.delta_text or "—", mark)
        cells = t.add_row().cells
        for j, v in enumerate(vals):
            pc = cells[j].paragraphs[0]
            if j in (0, 4, 5):
                pc.alignment = WD_ALIGN_PARAGRAPH.CENTER
            r = pc.add_run(v)
            _docx_font(r, "宋体"); r.font.size = Pt(9)
            if j == 5 and not it.ok and not it.manual:
                r.bold = True
    _tbl_setup(t, [7, 30, 37, 33, 28, 21])
    p = d.add_paragraph()
    r = p.add_run("「偏差」为实测减标准：正数＝超出，负数＝不足。二维差值（纸张、版心）"
                  "与不可机测项不给单值。")
    _docx_font(r, "楷体"); r.font.size = Pt(9); r.italic = True

    bad = [x for x in items if not x.ok]
    if bad:
        head("待改项")
        order = sorted(bad, key=lambda x: _fix_key(x.name))
        for i, it in enumerate(order, 1):
            p = d.add_paragraph()
            r = p.add_run("%d. %s：应为 %s，实为 %s%s"
                          % (i, it.name, it.want, it.got_plain,
                             ("，偏差 " + it.delta_text) if it.delta_text else ""))
            _docx_font(r, "宋体"); r.font.size = Pt(10)
            if it.note:
                p2 = d.add_paragraph()
                p2.paragraph_format.left_indent = Mm(6)
                r2 = p2.add_run("— " + it.note)
                _docx_font(r2, "楷体"); r2.font.size = Pt(9)

    man = [x for x in items if x.manual]
    if man:
        head("需人工核对（脚本不下机器结论）")
        for it in man:
            p = d.add_paragraph()
            r = p.add_run("· %s（国标要求 %s）：%s"
                          % (it.name, it.want, it.note or "需人工核对"))
            _docx_font(r, "宋体"); r.font.size = Pt(10)

    head("本报告的效力边界", numbered=False)
    for i, txt in enumerate([
        "只判断版式是否符合 %s 中可机测的项。「每页行数／每行字数」「层次序号字体」等"
        "依赖渲染引擎或人工判断的项标为「需人工」，本报告不对其作出结论。" % meta["standard"],
        "体检合标不等于公文合规：文种选用、行文方向、主送与抄送、发文字号、成文日期、"
        "内容表述均不在本报告范围内。格式正确而内容有误的公文，依然是错的。",
        "本报告由脚本机械生成，不含法律意见；如需确认公文可否定稿发出，"
        "应由公文承办部门与审核人核签。",
    ], 1):
        p = d.add_paragraph()
        r = p.add_run("%d. %s" % (i, txt))
        _docx_font(r, "宋体"); r.font.size = Pt(9.5)

    _footer_pageno(d.sections[0])

    try:
        d.save(path)
    except Exception as e:                                 # noqa: BLE001
        return "无法写出 %s：%s" % (path, e)
    return None


def _docx_font_style(style, name):
    """样式级中文字体（Normal 的 rPr）。"""
    from docx.oxml.ns import qn
    rpr = style.element.get_or_add_rPr()
    rf = rpr.find(qn("w:rFonts"))
    if rf is None:
        from docx.oxml import OxmlElement
        rf = OxmlElement("w:rFonts")
        rpr.insert(0, rf)
    for attr in ("w:eastAsia", "w:ascii", "w:hAnsi"):
        rf.set(qn(attr), name)


def rules():
    out = ["## 本脚本覆盖的 GB/T 9704 项", "",
           "| 项目 | 标准值 | 可机器判定 |", "|---|---|---|"]
    rows = [
        ("纸张", "A4 210×297 mm", "是"),
        ("上边距", "37 mm", "是"),
        ("下边距", "35 mm", "是"),
        ("左边距", "28 mm", "是"),
        ("右边距", "26 mm", "是"),
        ("版心", "156×225 mm", "是（由纸张与页边距推算）"),
        ("正文字体字号", "三号仿宋（16 pt）", "字号是；字体名需人工"),
        ("标题字体字号", "二号小标宋（22 pt）", "字号是；字体名需人工"),
        ("标题对齐", "居中", "是"),
        ("每页行数／每行字数", "22 行 × 28 字", "否（依赖渲染引擎断行）"),
        ("一级标题", "三号黑体「一、」", "结构是；字体需人工"),
        ("二级标题", "三号楷体「（一）」", "结构是；字体需人工"),
        ("三级标题", "三号仿宋加粗「1.」", "结构是；字体需人工"),
        ("页码", "四号宋体，单页右空一字、双页左空一字", "否（需人工）"),
    ]
    for a, b, c in rows:
        out.append("| %s | %s | %s |" % (a, b, c))
    out.append("")
    out.append("> **「可机器判定」为「否」的项，脚本明确标「需人工」**——"
               "不拿半吊子判据冒充国标核验。")
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(description="公文格式体检（GB/T 9704）")
    ap.add_argument("--check", metavar="DOCX", help="要体检的 .docx")
    ap.add_argument("--json", help="结果输出到 JSON")
    ap.add_argument("--report", metavar="PATH",
                    help="出可归档的报告：按扩展名分派，.md 出 Markdown、.docx 出 Word；"
                         "报告含受检文件 SHA-256、国标要求／实测／偏差三列与结论段")
    ap.add_argument("--rules", action="store_true", help="列出覆盖项")
    a = ap.parse_args()

    if a.rules:
        print(rules())
        return 0

    if not a.check:
        ap.print_help()
        return 2

    if not os.path.exists(a.check):
        print("文件不存在：%s" % a.check, file=sys.stderr)
        return 2

    # 扩展名先校验：不认识的扩展名不猜格式，直接拒绝——猜错的代价是用户以为
    # 拿到了 Word，实际是一份改了名的文本。
    rpt_ext = ""
    if a.report:
        rpt_ext = os.path.splitext(a.report)[1].lower()
        if rpt_ext not in (".md", ".docx"):
            print("[gb9704] --report 只支持 .md 与 .docx，收到 %r。"
                  "不给猜测：请显式写成 报告.md 或 报告.docx。"
                  % (rpt_ext or a.report), file=sys.stderr)
            return 2

    items, err = check(a.check)
    if err:
        print("[gb9704] %s" % err, file=sys.stderr)
        return 2

    print(render_check(items, os.path.basename(a.check)))

    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump([x.as_dict() for x in items], f, ensure_ascii=False, indent=2)
        print("\n[已写出体检结果] %s" % a.json, file=sys.stderr)

    if a.report:
        meta = _meta_of(a.check)
        if rpt_ext == ".md":
            with open(a.report, "w", encoding="utf-8") as f:
                f.write(render_report_md(items, meta) + "\n")
            werr = None
        else:
            werr = write_report_docx(items, meta, a.report)
        if werr:
            print("[gb9704] %s" % werr, file=sys.stderr)
            return 2
        print("[已写出体检报告] %s（SHA-256 %s…）"
              % (a.report, meta["sha256"][:16]), file=sys.stderr)

    return 0 if all(x.ok or x.manual for x in items) else 1


if __name__ == "__main__":
    sys.exit(main())
