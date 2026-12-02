#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# net-tier: E0  接触文档内容 → 绝对离线，不得引入任何网络库
"""预读引擎 —— 在"审之前"先把这份文件看清楚

**它产的是事实，不是意见。** 文件名、体量、章节骨架、疑似类型、预读覆盖范围——
一律可由脚本复算；不写一句"这份合同风险较高"，那是审查环节的事。

为什么单独成一个脚本（v3.40.0）
    此前"用户给了文件"到"开始审查"之间是空的：模型凭第一眼印象就往下走，
    使用者却还没被告知"你给我的其实是 43 页、11 章、附 3 张表的框架协议"。
    更糟的是字数——让模型"数一下字数"，五万字的长文它一定数错，而字数错会
    连带把"是否需要分批"的判断带偏。数字必须由脚本给，模型只负责说人话。

三条红线
  · **摘要零判断**：预读卡只复述事实（这是什么、多大、几章、疑似何类），
    **不得出现风险评价、修改建议、合规结论**。混进判断会让人以为已经审过。
  · **超长必降级**：正文超阈值（默认 3 万字）不假装通读——**按章分块取材**
    （每章标「全文／本章中段未纳入预读」），并把 `coverage` 如实写进卡里。
    整体概要摘要只许按块内可见内容写，看不见的中段一个字都不许编。
  · **抽不出就说抽不出**：无文字层、加密、格式不支持，一律明写缺失原因，
    不用猜测填空。

用法：
  python scripts/brief.py 某合同.docx                 # 人读预读卡
  python scripts/brief.py 某合同.docx --json out.json  # 结构化（供后续步骤消费）
  python scripts/brief.py 某合同.docx --threshold 20000  # 改抽样阈值
  python scripts/brief.py --text "甲方应…"             # 直接给文本（调试用）

退出码：0 出卡（含降级）；2 文件不可读。
"""
import sys as _sys
_sys.dont_write_bytecode = True   # 不在技能目录留下 __pycache__

# 输出编码自钉：本脚本会被 check.py 作为子进程 spawn，父侧按 UTF-8 解码 stdout，
# 不钉则中文 Windows（GBK 控制台）下父侧解出乱码、误判"判据被删"。
try:
    _sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    _sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import argparse
import hashlib
import io
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_sys.path.insert(0, HERE)

# 抽样阈值：超过就不装通读。3 万字约等于 40 页 A4 正文，已是"一眼看不完"的量。
SAMPLE_THRESHOLD = 30000
HEAD_CHARS = 3000      # 抽样时取的头部字数（含标题、当事人、鉴于条款，判断类型够用）
TAIL_CHARS = 1200      # 尾部（签署页、落款、附件清单常在这里）
MAX_HEADINGS = 14      # 卡里最多列这么多条标题，多了没人看

# ── 体量档 ──────────────────────────────────────────────
BANDS = ((3000, "短文"), (30000, "常规"), (100000, "长文"), (10 ** 9, "超长"))

# ── 标题识别 ─────────────────────────────────────────────
HEADING_STYLE_RE = re.compile(r"^(Heading|标题|Title|Subtitle)\s*(\d)?$", re.I)
# 中文文书层级：第X章(1) 第X节(2) 第X条(3)；一、(1) （一）(2)；1.1(按点数)
CN_CHAPTER_RE = re.compile(r"^第\s*[一二三四五六七八九十百零〇\d]+\s*[章篇部分]")
CN_SECTION_RE = re.compile(r"^第\s*[一二三四五六七八九十百零〇\d]+\s*节")
CN_ARTICLE_RE = re.compile(r"^第\s*[一二三四五六七八九十百零〇\d]+\s*条")
CN_ITEM1_RE = re.compile(r"^[一二三四五六七八九十]+\s*[、．.]")
CN_ITEM2_RE = re.compile(r"^[（(]\s*[一二三四五六七八九十]+\s*[）)]")
NUM_DOTTED_RE = re.compile(r"^(\d+(?:\.\d+)+)[\s、．.]?\s*\S")

# ── 类型判定词表 ─────────────────────────────────────────
# 每条：类型名 → 特征词。命中数排序，第一名与第二名接近时提示"待用户确认"，
# 因为"合同"与"协议"、"起诉状"与"答辩状"用词高度重叠，脚本不该硬判。
TYPE_WORDS = [
    ("合同／协议", ["甲方", "乙方", "鉴于", "本合同", "本协议", "第一条", "违约责任", "签订"]),
    ("民事判决书", ["原告", "被告", "本院认为", "判决如下", "审判员", "书记员", "本院查明"]),
    ("起诉状", ["诉讼请求", "事实与理由", "具状人", "此致", "人民法院", "原告："]),
    ("答辩状", ["答辩人", "答辩意见", "答辩如下", "此致"]),
    ("律师函", ["律师函", "本所", "特此函告", "委托", "律师事务所"]),
    ("法律意见书", ["法律意见", "出具本意见", "本所律师", "核查", "结论性意见"]),
    ("规章制度", ["员工", "制度", "本办法", "考勤", "奖惩", "适用范围"]),
    ("授权委托书", ["授权", "委托", "代理人", "权限", "兹委托"]),
    ("通知书／告知函", ["通知", "告知", "请于", "逾期", "限期"]),
    ("审查／分析报告", ["报告", "分析", "结论", "建议", "摘要", "风险"]),
]


def sha256_short(path, n=16):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:n]


def sniff(path):
    """按文件头判真实格式——扩展名不可信（.docx 实为 .doc 的老格式很常见）。"""
    ext = os.path.splitext(path)[1].lower()
    try:
        with open(path, "rb") as f:
            head = f.read(8)
    except OSError:
        return "unreadable", ext
    if head[:4] == b"%PDF":
        return "pdf", ext
    if head[:2] == b"PK":
        return "zip-office", ext
    if head[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return "ole", ext
    if head[:3] == b"\xff\xd8\xff" or head[:8] == b"\x89PNG\r\n\x1a\n":
        return "image", ext
    return "text", ext


def _utf8_env():
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def pdf_text(path):
    """pdftotext -layout 取文本层。取不到返回空串（不在此处做 OCR——那是 preprocess 的事）。"""
    try:
        r = subprocess.run(["pdftotext", "-layout", path, "-"],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", env=_utf8_env())
        return (r.stdout or "").strip()
    except Exception:
        return ""


def pdf_pages(path):
    try:
        r = subprocess.run(["pdfinfo", path], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", env=_utf8_env())
        m = re.search(r"^Pages:\s*(\d+)", r.stdout or "", re.M)
        return int(m.group(1)) if m else None
    except Exception:
        return None


def docx_struct(path):
    """读 docx 的段落样式与表格/图片计数。返回 (行列表, 结构统计)。

    行列表每项：{"text","style","level"}——level 为 None 表示非标题。
    python-docx 不可用时退回 zipfile+正则（保功能不保样式层级）。
    """
    rows, tables, images = [], 0, 0
    try:
        from docx import Document
        doc = Document(path)
        for p in doc.paragraphs:
            t = (p.text or "").strip()
            if not t:
                continue
            style = ""
            try:
                style = (p.style.name or "").strip()
            except Exception:
                style = ""
            lvl = None
            m = HEADING_STYLE_RE.match(style)
            if m:
                lvl = int(m.group(2) or 1)
            rows.append({"text": t, "style": style, "level": lvl})
        tables = len(doc.tables)
        try:
            images = len(doc.inline_shapes)
        except Exception:
            images = 0
        # 表格文字只供当事人抽取用（v3.41.0）：「甲方 ｜ 某某公司」两列表格是最常见的
        # 当事人写法之一，段落正则扫不到。**不计入体量**——体量口径按段落算，
        # 表格是否计入是另一件事，不在这里顺手改口径。
        table_lines = []
        for tb in doc.tables:
            for row in tb.rows:
                cells = [(c.text or "").strip() for c in row.cells]
                if len(cells) >= 2 and cells[0] and cells[1]:
                    table_lines.append("%s：%s" % (cells[0], cells[1]))
                elif cells and cells[0]:
                    table_lines.append(cells[0])
        return rows, {"tables": tables, "images": images, "reader": "python-docx",
                      "table_lines": table_lines}
    except Exception:
        pass

    # —— 退路：直接读 OOXML ——
    try:
        import zipfile
        with zipfile.ZipFile(path) as z:
            xml = z.read("word/document.xml").decode("utf-8", "ignore")
        for para in re.findall(r"<w:p[ >].*?</w:p>", xml, re.S):
            txt = "".join(re.findall(r"<w:t[^>]*>(.*?)</w:t>", para, re.S))
            txt = re.sub(r"<[^>]+>", "", txt).strip()
            if not txt:
                continue
            lvl = None
            ms = re.search(r'w:pStyle w:val="([^"]*)"', para)
            if ms and re.search(r"heading|标题", ms.group(1), re.I):
                md = re.search(r"(\d)", ms.group(1))
                lvl = int(md.group(1)) if md else 1
            rows.append({"text": txt, "style": "", "level": lvl})
        tables = xml.count("<w:tbl>")
        images = len(re.findall(r"<w:drawing>|<w:pict>", xml))
        # 表格行同样提取（与 python-docx 分支同口径，只供当事人抽取）
        table_lines = []
        for tbl in re.findall(r"<w:tbl>.*?</w:tbl>", xml, re.S):
            for tr in re.findall(r"<w:tr[ >].*?</w:tr>", tbl, re.S):
                cells = []
                for tc in re.findall(r"<w:tc>.*?</w:tc>", tr, re.S):
                    t = "".join(re.findall(r"<w:t[^>]*>(.*?)</w:t>", tc, re.S))
                    cells.append(re.sub(r"<[^>]+>", "", t).strip())
                if len(cells) >= 2 and cells[0] and cells[1]:
                    table_lines.append("%s：%s" % (cells[0], cells[1]))
                elif cells and cells[0]:
                    table_lines.append(cells[0])
        return rows, {"tables": tables, "images": images, "reader": "ooxml",
                      "table_lines": table_lines}
    except Exception as e:                                     # noqa: BLE001
        return rows, {"tables": 0, "images": 0, "reader": "failed: %s" % e}


def guess_level(text, style_level):
    """层级判定：先信样式，样式没给就按编号形态猜。猜的依据写死在这里，便于复核。"""
    if style_level:
        return style_level
    if CN_CHAPTER_RE.match(text):
        return 1
    if CN_SECTION_RE.match(text):
        return 2
    if CN_ARTICLE_RE.match(text):
        return 3
    if CN_ITEM1_RE.match(text):
        return 1
    if CN_ITEM2_RE.match(text):
        return 2
    m = NUM_DOTTED_RE.match(text)
    if m:
        return min(len(m.group(1).split(".")), 4)
    return None


def analyse_text(text):
    """体量统计。字数一律用"非空白字符数"，与 Word 的"字符数(不计空格)"同一口径。"""
    nonblank = re.sub(r"\s", "", text or "")
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text or ""))
    paras = [p for p in re.split(r"\n\s*\n|\n", text or "") if p.strip()]
    lens = [len(p.strip()) for p in paras] or [0]
    return {
        "chars_nonblank": len(nonblank),
        "chars_cjk": cjk,
        "chars_latin": len(nonblank) - cjk,
        "paragraphs": len(paras),
        "avg_para_len": round(sum(lens) / len(lens), 1) if lens else 0,
        "longest_para": max(lens) if lens else 0,
    }


def guess_type(text):
    """类型判定：返回 (首选, 次选)。次选与首选接近时由上层提示"待确认"。

    全篇扫（v3.40.4）：此前只扫前 2 万字，超长件里中后段才出现的关键词不参与
    判型——判决书的「本院认为」、合同的「违约责任」未必都挤在开头。`in` 是
    线性扫描但极快，十万字量级毫秒级完成，不必再设窗口。
    """
    body = text or ""
    scored = []
    for name, words in TYPE_WORDS:
        hits = [w for w in words if w in body]
        scored.append({"type": name, "hits": hits, "score": len(hits)})
    scored.sort(key=lambda x: -x["score"])
    top = scored[0] if scored else {"type": "未能判定", "hits": [], "score": 0}
    second = scored[1] if len(scored) > 1 else None
    if top["score"] == 0:
        top = {"type": "未能判定", "hits": [], "score": 0}
    return top, (second if second and second["score"] >= 2 else None)


def band(chars):
    for limit, name in BANDS:
        if chars < limit:
            return name
    return "超长"


# ── 当事人识别（v3.41.0）────────────────────────────────
# 律师第一眼看的是「谁跟谁、什么合同」，此前卡面只有体量/骨架，主体方要靠人翻正文。
# 角色词表按实务常见写法收；「甲方（采购方）：」这类括号说明要吞掉。
PARTY_ROLES = ("甲方", "乙方", "丙方", "丁方",
               "委托方", "受托方", "委托人", "受托人", "委托单位", "受托单位",
               "发包方", "承包方", "发包人", "承包人",
               "出租方", "承租方", "出租人", "承租人",
               "买方", "卖方", "需方", "供方", "采购方", "供应方", "采购人", "供应商",
               "借款人", "贷款人", "出借人", "保证人", "担保人", "债权人", "债务人",
               "用人单位", "劳动者", "员工", "公司", "单位",
               "原告", "被告", "上诉人", "被上诉人", "申请人", "被申请人",
               "答辩人", "第三人", "反诉原告", "反诉被告")
PARTY_RE = re.compile(
    r"(?P<role>" + "|".join(sorted(PARTY_ROLES, key=len, reverse=True)) + r")"
    r"\s*(?:[（(【\[]\s*[^）)】\]\n]{0,12}\s*[）)】\]])?"     # 甲方（采购方）／甲方(买方) 的括号说明
    r"\s*[：:]\s*"
    r"(?P<name>[^\n，,；;。|｜]{2,50})"
)
# 姓名后常跟「（以下简称"甲方"）」——截掉，只留名称本体
PARTY_TAIL_RE = re.compile(r"[（(【\[]\s*(?:以下简称|下称|简称|以下简称称)[^）)】\]]*[）)】\]]")


def extract_parties(text):
    """按「角色：名称」抽取当事人，保序去重。返回 [(角色, 名称), ...]。

    事实抽取，不做判断：抽到几方写几方；抽不到返回空表，由上层明写未识别。
    """
    out, seen = [], set()
    for m in PARTY_RE.finditer(text or ""):
        role = m.group("role")
        name = PARTY_TAIL_RE.sub("", m.group("name")).strip().strip("：: 　")
        name = name.strip("“”\"' ")
        if not name or len(name) > 40:
            continue
        # 同角色只留第一次；同名不同角色（如既是甲方又是保证人）保留
        key = (role, name)
        if key in seen:
            continue
        seen.add(key)
        out.append((role, name))
        if len(out) >= 8:          # 卡面列到 8 方足够，多是无意义重复
            break
    return out


def extract_title(rows, body, path):
    """文档标题：先信样式标题，再信首行短文本，最后退回文件名。

    章／条编号开头的行（「第一章 总则」「第一条 …」）不是文档标题，跳过——
    否则骨架首条会被当成标题，卡面写成「预读卡 · 第一章 总则」。
    """
    for r in rows:
        t = (r.get("text") or "").strip()
        if not t or len(t) > 40:
            continue
        if CN_CHAPTER_RE.match(t) or CN_SECTION_RE.match(t) or CN_ARTICLE_RE.match(t):
            continue
        if r.get("level") in (0, 1):
            return t
    for line in (body or "").splitlines():
        s = line.strip()
        if not s or len(s) > 40:
            continue
        if CN_CHAPTER_RE.match(s) or CN_SECTION_RE.match(s) or CN_ARTICLE_RE.match(s):
            continue
        # 标题一般不带句读；带句号/逗号的多半是正文首句
        if any(ch in s for ch in "。；;，,"):
            continue
        if s.endswith("：") or s.endswith(":"):
            continue
        return s
    if path:
        stem = os.path.splitext(os.path.basename(path))[0]
        return stem
    return ""


# ── 文件痕迹（v3.42.0）────────────────────────────────────
# 律师审合同前必须先回答的三件事：这份是谁改过的（修订／批注）、
# 我读到的是不是最终稿（未接受修订会让脚本读到的正文≠任何人看到的定稿）、
# 有没有密级标记（直接决定能不能提交模型）。
MARKS_KW = ("机密", "秘密", "内部资料", "内部", "草案", "草稿", "送审稿", "征求意见稿",
            "不得外传", "禁止外传", "Confidential", "DRAFT", "Draft", "INTERNAL")


def docx_meta(path):
    """读 docx 的属性与痕迹：作者、改者、时间、页数、修订、批注、密级、保护。"""
    out = {}
    try:
        import zipfile
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            if "docProps/core.xml" in names:
                x = z.read("docProps/core.xml").decode("utf-8", "ignore")
                for key, tag in (("author", "creator"), ("last_by", "lastModifiedBy"),
                                 ("created", "created"), ("modified", "modified"),
                                 ("revision", "revision")):
                    m = re.search(r"<%s[^>]*>(.*?)</%s>" % (tag, tag), x, re.S)
                    out[key] = (m.group(1).strip() if m else "")
                for k in ("created", "modified"):
                    if out.get(k):
                        out[k] = out[k][:10]
            if "docProps/app.xml" in names:
                x = z.read("docProps/app.xml").decode("utf-8", "ignore")
                m = re.search(r"<Pages>(\d+)</Pages>", x)
                out["pages"] = int(m.group(1)) if m else None
            out["comments"] = 0
            if "word/comments.xml" in names:
                x = z.read("word/comments.xml").decode("utf-8", "ignore")
                out["comments"] = len(re.findall(r"<w:comment[ >]", x))
            x = z.read("word/document.xml").decode("utf-8", "ignore")
            out["ins"] = len(re.findall(r"<w:ins[ >]", x))
            out["del"] = len(re.findall(r"<w:del[ >]", x))
            if "word/settings.xml" in names:
                sx = z.read("word/settings.xml").decode("utf-8", "ignore")
                m = re.search(r"<w:documentProtection[^>]*w:enforcement=\"(1|true)\"", sx)
                out["protected"] = bool(m)
            marks = []
            for n in names:
                if not re.match(r"word/(header|footer)\d*\.xml$", n):
                    continue
                hx = z.read(n).decode("utf-8", "ignore")
                txt = re.sub(r"<[^>]+>", " ", hx)
                txt += " " + " ".join(re.findall(r'string="([^"]{2,20})"', hx))  # VML 水印文字在属性里
                for kw in MARKS_KW:
                    if kw in txt and kw not in marks:
                        marks.append(kw)
            out["marks"] = marks
    except Exception as e:                                     # noqa: BLE001
        out["error"] = str(e)
    return out


# ── 关键要素（v3.42.0）───────────────────────────────────
# 全部是「抽取」，不是「判断」：金额写疑似值、期限写原文区间、空白写处数、编号写缺号。
# 一个字的评价都不写——那是审查环节的事。
BLANK_RE = re.compile(r"_{3,}|＿{2,}|[（(]\s{2,}[）)]|X{3,}|×{3,}|＿{4,}")


def find_blanks(body):
    """空白待填：连续下划线／空括号／XXX。返回 (总处数, 前 3 处片段)。"""
    hits, snips = 0, []
    for line in (body or "").splitlines():
        if not line.strip():
            continue
        n = len(BLANK_RE.findall(line))
        if n:
            hits += n
            if len(snips) < 3:
                snips.append(_clip(line.strip(), 28))
    return hits, snips


CN_DIGIT = {"零": 0, "〇": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
            "六": 6, "七": 7, "八": 8, "九": 9}


def cn2int(s):
    """中文数字转整数（支持「十二」「二十三」「一百零五」）。只认条款编号量级，超 999 返 None。"""
    s = (s or "").strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    total, cur = 0, 0
    for ch in s:
        if ch in CN_DIGIT:
            cur = CN_DIGIT[ch]
        elif ch == "十":
            total += (cur or 1) * 10
            cur = 0
        elif ch == "百":
            total += (cur or 1) * 100
            cur = 0
        else:
            return None
    total += cur
    return total if 0 < total < 1000 else None


ARTICLE_LINE_RE = re.compile(r"^第\s*([一二三四五六七八九十百零〇\d]+)\s*条")


def article_check(body):
    """条款编号连续性：只认**段落开头**的「第X条」（正文引用「依据第三条第2款」不算）。

    返回 dict：total／missing／dup。纯形态事实，不推断条款内容。
    """
    nums = []
    for line in (body or "").splitlines():
        m = ARTICLE_LINE_RE.match(line.strip())
        if not m:
            continue
        n = cn2int(m.group(1))
        if n:
            nums.append(n)
    if not nums:
        return {"total": 0, "missing": [], "dup": []}
    seen, dup = set(), []
    for n in nums:
        if n in seen and n not in dup:
            dup.append(n)
        seen.add(n)
    mx = max(seen)
    missing = [i for i in range(1, mx + 1) if i not in seen]
    return {"total": len(nums), "missing": missing, "dup": dup}


AMOUNT_RE = re.compile(r"(?:人民币|RMB|￥|¥)\s*([0-9][0-9,，]*(?:\.\d{1,2})?)\s*(万|亿)?")
CN_AMOUNT_RE = re.compile(r"人民币\s*([零壹贰叁肆伍陆柒捌玖拾佰仟万亿]{2,}[元角分整]{0,2})")


def find_amounts(body):
    """疑似金额：只列出现过的值，不判哪个是合同总价。返回 [(显示串, 次数, 首次位置上下文)]。"""
    counts = {}
    order = []
    for m in AMOUNT_RE.finditer(body or ""):
        val = m.group(1).replace("，", "").replace(",", "")
        unit = m.group(2) or ""
        try:
            shown = "¥%s%s" % ("{:,}".format(float(val)).rstrip("0").rstrip(".") if "." in val
                               else "{:,}".format(int(val)), unit)
        except ValueError:
            shown = "%s%s" % (val, unit)
        if shown not in counts:
            counts[shown] = 0
            order.append(shown)
        counts[shown] += 1
    for m in CN_AMOUNT_RE.finditer(body or ""):
        shown = "人民币%s" % m.group(1)
        if shown not in counts:
            counts[shown] = 0
            order.append(shown)
        counts[shown] += 1
    return [(k, counts[k]) for k in order[:5]]


TERM_RE = re.compile(
    r"(?:自|从)\s*(\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日)\s*(?:起)?\s*(?:至|到)\s*"
    r"(\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日)\s*止?")


def find_terms(body):
    """疑似期限：只认「自X年X月X日起至X年X月X日止」的完整区间，返回 [(区间, 次数)]。"""
    counts, order = {}, []
    for m in TERM_RE.finditer(body or ""):
        a = re.sub(r"\s+", "", m.group(1))
        b = re.sub(r"\s+", "", m.group(2))
        k = "%s 至 %s" % (a, b)
        if k not in counts:
            counts[k] = 0
            order.append(k)
        counts[k] += 1
    return [(k, counts[k]) for k in order[:3]]


PII_RULES = (("身份证号", r"(?<!\d)\d{17}[\dXx](?!\d)"),
             ("手机号", r"(?<!\d)1[3-9]\d{9}(?!\d)"),
             ("银行卡号", r"(?<!\d)\d{16,19}(?!\d)"),
             ("邮箱", r"[\w.+-]+@[\w-]+\.[A-Za-z]{2,}"))


def pii_counts(body):
    """疑似个人敏感信息**只报数量、不列原文**——卡面本身会被转交，列原文等于二次泄露。"""
    text = body or ""
    out = []
    idm = list(re.finditer(PII_RULES[0][1], text))
    out.append((PII_RULES[0][0], len(idm)))
    # 身份证占位后再数银行卡，避免 18 位身份证被同时算成卡号
    buf = list(text)
    for m in idm:
        for i in range(m.start(), m.end()):
            buf[i] = " "
    t2 = "".join(buf)
    for name, pat in PII_RULES[1:]:
        out.append((name, len(re.findall(pat, t2))))
    return out


LAW_RE = re.compile(r"《([^》\n]{2,30})》")


def law_cites(body):
    """正文引用的法律法规：按出现次数排序，列前 5 部。"""
    counts, order = {}, []
    for m in LAW_RE.finditer(body or ""):
        k = m.group(1).strip()
        if k not in counts:
            counts[k] = 0
            order.append(k)
        counts[k] += 1
    order.sort(key=lambda k: -counts[k])
    return [(k, counts[k]) for k in order[:5]]


ATTACH_RE = re.compile(r"附件\s*[一二三四五六七八九十\d]|详见附件|见附件|附件[：:]")


def attachment_refs(body):
    """正文对附件的引用次数（附件本身是否随附，预读无法判断，只报引用）。"""
    return len(ATTACH_RE.findall(body or ""))


# ── 按章分块（取材机制：超长件按章给素材，保证中段不漏；摘要形态为整体概要，与此解耦）──
SAMPLE_BUDGET = 12000   # 超阈值时纳入素材的总字数预算
MIN_CH_QUOTA = 300      # 每章最低配额；再低就概括不出东西


def split_chapters(items):
    """按章切块。items=[(text, level)]，level<=2 视为章级、开新章。

    为什么要按章切：素材若还是「前 3000＋末 1200」，中段整章都没进上下文——
    概要要据实写，没读到的部分就只能编。分块让长件各章都有可读正文，
    截断的章也明写截断，写作边界才有据。**这是取材机制，与摘要写成整体概要还是逐章无关**。
    """
    chs, cur = [], {"title": "（全文·无章标题）", "level": 0, "lines": []}
    for text, lvl in items:
        t = (text or "").strip()
        if not t:
            continue
        if lvl and lvl <= 2:
            if cur["lines"] or cur["level"]:
                chs.append(cur)
            cur = {"title": t, "level": lvl, "lines": []}
        else:
            cur["lines"].append(t)
    if cur["lines"] or cur["level"]:
        chs.append(cur)
    chs = [c for c in chs if c["lines"] or c["level"]]
    out = []
    for c in chs:
        body = "\n".join(c["lines"])
        out.append({"title": c["title"], "level": c["level"], "text": body,
                    "chars": len(re.sub(r"\s", "", body))})
    return out


def chapter_blocks(chs, budget=SAMPLE_BUDGET, min_quota=MIN_CH_QUOTA, full=False):
    """把章块拼成素材：每块标章号、章名、字数、是否全文。

    超预算时按章均分配额，每章取「首 70%＋尾 30%」。中段丢掉的部分必须写明——
    否则模型把「读了首尾」当「读了整章」，概要就会据没读到的内容编造。
    """
    n = len(chs) or 1
    quota = 10 ** 9 if full else max(min_quota, budget // n)
    blocks, truncated = [], 0
    for i, c in enumerate(chs, 1):
        t = c["text"]
        if c["level"] == 0 and n == 1 and (full or len(t) <= quota):
            head = "【全文 · 无章标题 ｜ %d 字 ｜ 全文】" % c["chars"]
        elif len(t) <= quota:
            head = "【第 %d/%d 章 · %s ｜ %d 字 ｜ 全文】" % (i, n, c["title"], c["chars"])
        else:
            h = int(quota * 0.7)
            tail = quota - h
            mid = max(0, c["chars"] - quota)
            head = ("【第 %d/%d 章 · %s ｜ %d 字 ｜ 本章中段约 %d 字未纳入预读"
                    "（取首约 %d＋尾约 %d）】" % (i, n, c["title"], c["chars"], mid, h, tail))
            c["truncated"] = True
            truncated += 1
            blocks.append("%s\n%s\n……［本章中段约 %d 字未纳入预读］……\n%s"
                          % (head, t[:h], mid, t[-tail:]))
            continue
        c["truncated"] = False
        blocks.append("%s\n%s" % (head, t))
    return "\n\n".join(blocks), truncated


def build(path=None, text=None, threshold=SAMPLE_THRESHOLD):
    """产出预读数据。`path` 与 `text` 二选一；路径优先。"""
    info = {"source": path or "(inline)", "degraded": [], "structure_missing": []}
    rows, struct = [], {"tables": 0, "images": 0, "reader": "n/a"}

    if path:
        fmt, ext = sniff(path)
        info.update({
            "format": fmt, "ext": ext,
            "size": os.path.getsize(path),
            "sha256_16": sha256_short(path),
        })
        if fmt == "pdf":
            body = pdf_text(path)
            info["pages"] = pdf_pages(path)
            if not body:
                info["degraded"].append("PDF 无文字层（疑似扫描件）——正文未取到，需走 OCR")
        elif fmt == "zip-office" and ext in (".docx", ".dotx", ".docm", ".dotm"):
            rows, struct = docx_struct(path)
            body = "\n".join(r["text"] for r in rows)
            if struct.get("reader", "").startswith("failed"):
                info["degraded"].append("docx 解析失败：%s" % struct["reader"])
        elif fmt in ("ole", "zip-office"):
            info["degraded"].append("老格式/非 Word 容器（%s）——本脚本不转换，"
                                    "请先用 preprocess.py 转出文本" % ext)
            body = ""
        elif fmt == "image":
            info["degraded"].append("图片输入——需 OCR，本脚本不取文本")
            body = ""
        else:
            body = io.open(path, encoding="utf-8", errors="ignore").read()
        info["tables"], info["images"] = struct.get("tables", 0), struct.get("images", 0)
        info["reader"] = struct.get("reader", "n/a")
    else:
        body = text or ""
        info.update({"format": "text", "ext": "", "size": len(body.encode("utf-8")),
                     "sha256_16": hashlib.sha256(body.encode("utf-8")).hexdigest()[:16],
                     "pages": None, "tables": 0, "images": 0, "reader": "inline"})

    stats = analyse_text(body)
    info["band"] = band(stats["chars_nonblank"])
    info["doc_title"] = extract_title(rows, body, path)
    # 当事人：段落优先，表格补盲（表格文字只进这一处，不进体量、不进骨架）
    party_src = body
    tlines = struct.get("table_lines") or []
    if tlines:
        party_src = body + "\n" + "\n".join(tlines)
    info["parties"] = extract_parties(party_src)

    # —— 文件痕迹与关键要素（v3.42.0）——
    is_docx = bool(path) and info.get("format") == "zip-office" \
        and (info.get("ext") or "").lower() in (".docx", ".dotx", ".docm", ".dotm")
    info["meta"] = docx_meta(path) if is_docx else {}
    if not info.get("pages") and (info["meta"].get("pages") or 0) > 0:
        info["pages"] = info["meta"]["pages"]
        info["pages_from"] = "docx"
    info["blanks"] = find_blanks(body)
    info["article_check"] = article_check(body)
    info["amounts"] = find_amounts(body)
    info["terms"] = find_terms(body)
    info["pii"] = pii_counts(body)
    info["laws"] = law_cites(body)
    info["attach_refs"] = attachment_refs(body)

    # —— 标题骨架 ——
    heads = []
    for r in rows:
        lvl = guess_level(r["text"], r.get("level"))
        if not lvl:
            continue
        t = r["text"]
        # 样式判定的标题按原样留；靠编号正则判定的长段落只留标题片段——
        # 「第一条 项目内容：乙方应……」这种整段式条款，把正文灌进骨架等于没骨架
        heads.append({"level": lvl,
                      "text": t if (r.get("level") or len(t) <= 80) else _clip(t, 30)})
    # 行结构拿不到（pdf/纯文本）时，按行形态再扫一遍
    if not heads and body:
        for line in body.splitlines():
            s = line.strip()
            if not s:
                continue
            lvl = guess_level(s, None)
            if lvl:
                heads.append({"level": lvl, "text": s if len(s) <= 80 else _clip(s, 30)})
    info["headings"] = heads[:2000]
    info["heading_count"] = len(heads)
    info["max_depth"] = max([h["level"] for h in heads], default=0)
    info["headings_by_level"] = {str(k): sum(1 for h in heads if h["level"] == k)
                                 for k in sorted({h["level"] for h in heads})}

    # —— 按章分块（取材机制，供整体概要摘要据实写；v3.43.0 引入）——
    if rows:
        items = [(r["text"], guess_level(r["text"], r.get("level"))) for r in rows]
    else:
        items = [(ln, guess_level(ln.strip(), None)) for ln in (body or "").splitlines()]
    chs = split_chapters(items)
    # 首块常是文档标题本身（「技术服务合同」），标成「首部」——否则摘要会把它当第 1 章
    if chs and chs[0]["level"] <= 2 and info.get("doc_title") \
            and chs[0]["title"].startswith(info["doc_title"][:12]):
        chs[0]["title"] = "首部 · " + chs[0]["title"]
    n = stats["chars_nonblank"]
    plain = len(chs) == 1 and chs[0]["level"] == 0
    if n > threshold:
        text_block, n_trunc = chapter_blocks(chs)
        info["sampled"] = True
        info["coverage"] = ("正文 %d 字超出抽样阈值 %d 字：按章分块取材（共 %d 章，"
                            "%d 章截断），**未通读全文**"
                            % (n, threshold, len(chs), n_trunc))
        info["brief_text"] = text_block
    else:
        info["sampled"] = False
        info["coverage"] = ("全文 %d 字，已全部纳入预读" % n) if plain else \
                           ("全文 %d 字，已全部纳入预读（%d 章）" % (n, len(chs)))
        info["brief_text"] = chapter_blocks(chs, full=True)[0]
    info["chapters"] = [{"index": i, "title": c["title"], "level": c["level"],
                         "chars": c["chars"], "truncated": bool(c.get("truncated"))}
                        for i, c in enumerate(chs, 1)]

    top, second = guess_type(body)
    info["type"] = top["type"]
    info["type_hits"] = top["hits"]
    info["type_score"] = top["score"]
    info["type_alt"] = second["type"] if second else None
    info["type_alt_hits"] = second["hits"] if second else []
    # 首选与次选只差一个词以内 → 不硬判，交给用户
    info["type_uncertain"] = bool(second and top["score"] - second["score"] <= 1 and top["score"] > 0)

    info["stats"] = stats
    info["has_text"] = bool(n)
    return info


def fmt_label(fmt, ext, has_text):
    """格式要写人话。"zip-office ｜ .docx" 是给我自己看的，不是给律师看的。"""
    if fmt == "pdf":
        return "PDF" + ("（有文字层）" if has_text else "（无文字层，疑似扫描件）")
    if fmt == "zip-office":
        return "Word 文档（OOXML）" if (ext or "").lower() in (".docx", ".dotx", ".docm", ".dotm") \
            else "ZIP 容器（可能是 docx／odt，未识别）"
    if fmt == "ole":
        return "Word 97-2003 老格式（.doc／.wps／.rtf）——需先转换"
    if fmt == "image":
        return "图片（需 OCR）"
    if fmt == "text":
        return "纯文本"
    return fmt or "?"


def _clip(s, n=30):
    s = (s or "").strip().replace("\n", " ")
    return s if len(s) <= n else s[:n] + "…"


def render(info):
    """人读预读卡。字段顺序写死——每次都一样的位置，人才不用重新找。"""
    s = info["stats"]
    out = ["## 预读卡 · %s" % os.path.basename(info["source"])]
    if not info["has_text"]:
        out.append("")
        out.append("> ⚠ 未能取到正文文字，以下只有文件级信息。**这不是「看过」，是「没看到」。**")
        for d in info["degraded"]:
            out.append("> - %s" % d)
    out.append("")

    fmt = info.get("format") or "?"
    size = info.get("size") or 0
    meta = info.get("meta") or {}
    out.append("**一、文件与痕迹**")
    out.append("")
    out.append("| 项 | 值 |")
    out.append("|---|---|")
    out.append("| 格式 | %s |" % fmt_label(fmt, info.get("ext"), info["has_text"]))
    out.append("| 大小 | %.1f KB |" % (size / 1024.0))
    out.append("| SHA-256（前 16 位） | `%s` |" % info.get("sha256_16", ""))
    if info.get("pages"):
        if info.get("pages_from") == "docx":
            out.append("| 页数 | %d（Word 属性所记，实际排版可能差 1–2 页） |" % info["pages"])
        else:
            out.append("| 页数 | %d |" % info["pages"])
    if meta:
        who = " ／ ".join([x for x in (meta.get("author"), meta.get("last_by")) if x])
        when = " ／ ".join([x for x in (meta.get("created"), meta.get("modified")) if x])
        if who:
            out.append("| 作者／最后修改人 | %s |" % who)
        if when:
            out.append("| 创建／最后修改 | %s |" % when)
        ins, dele = meta.get("ins") or 0, meta.get("del") or 0
        if ins or dele:
            out.append("| **修订痕迹** | **未接受修订：插入 %d 处／删除 %d 处**——"
                       "脚本读到的是「含插入、不含删除」的文本，与你看到的定稿可能不同；"
                       "审前宜先接受或确认修订 |" % (ins, dele))
        else:
            out.append("| 修订痕迹 | 无未接受修订 |")
        if meta.get("comments"):
            out.append("| 批注 | %d 条（批注内容未纳入预读） |" % meta["comments"])
        if meta.get("marks"):
            out.append("| **密级／水印** | **检出「%s」字样**——提交模型前请先核涉密门 |"
                       % "」「".join(meta["marks"][:4]))
        if meta.get("protected"):
            out.append("| 文档保护 | 已限制编辑 |")
    out.append("")

    out.append("**二、主题与主体**")
    out.append("")
    out.append("| 项 | 值 |")
    out.append("|---|---|")
    title = (info.get("doc_title") or "").strip()
    out.append("| 文档标题 | %s |" % (title if title else "—（未取到标题，请以文件名与正文为准）"))
    parties = info.get("parties") or []
    if parties:
        for role, name in parties:
            out.append("| %s | %s |" % (role, name))
    else:
        out.append("| 当事人 | 未识别到「甲方：」「乙方：」等当事人条款——"
                   "可能以表格列示或在页眉/扫描层，请确认主体双方 |")
    out.append("")

    # —— 关键要素：全部是抽取不是判断，值前一律写「疑似」——
    out.append("**三、关键要素**（机器抽取，均须以正文核对；此处不作判断）")
    out.append("")
    out.append("| 项 | 值 |")
    out.append("|---|---|")
    amts = info.get("amounts") or []
    if amts:
        out.append("| 疑似金额 | %s |" % "；".join("%s（%d 处）" % (k, c) for k, c in amts))
    else:
        out.append("| 疑似金额 | 未抽到「人民币／¥＋数字」形式——请自行确认标的额 |")
    terms = info.get("terms") or []
    if terms:
        out.append("| 疑似期限 | %s |" % "；".join("%s（%d 处）" % (k, c) for k, c in terms))
    else:
        out.append("| 疑似期限 | 未抽到「自…起至…止」完整区间——请自行确认合同期 |")
    nb, snips = info.get("blanks") or (0, [])
    if nb:
        out.append("| **空白待填** | **%d 处**%s |"
                   % (nb, "：" + "；".join(snips) if snips else ""))
    else:
        out.append("| 空白待填 | 未检出连续下划线／空括号 |")
    ac = info.get("article_check") or {}
    if ac.get("total"):
        if ac.get("missing") or ac.get("dup"):
            bits = []
            if ac.get("missing"):
                bits.append("缺第 %s 条" % "、".join(str(x) for x in ac["missing"][:8]))
            if ac.get("dup"):
                bits.append("第 %s 条重号" % "、".join(str(x) for x in ac["dup"][:8]))
            out.append("| 条款编号 | 共 %d 条｜**%s**（改稿常见，逐条审时须核对） |"
                       % (ac["total"], "；".join(bits)))
        else:
            out.append("| 条款编号 | 共 %d 条，编号连续 |" % ac["total"])
    else:
        out.append("| 条款编号 | 未抽到「第X条」式编号（可能用「一、」「1.1」或在表格内） |")
    ar = info.get("attach_refs") or 0
    if ar:
        out.append("| 附件引用 | 正文引用 **%d 处**——本次只收到 1 份文件，附件是否随附请确认 |" % ar)
    else:
        out.append("| 附件引用 | 未见「附件」引用 |")
    pii = info.get("pii") or []
    if any(c for _, c in pii):
        out.append("| 疑似个人敏感信息 | %s（**只报数量，不列原文**） |"
                   % "／".join("%s %d" % (k, c) for k, c in pii))
    else:
        out.append("| 疑似个人敏感信息 | 未检出身份证号／手机号／银行卡号／邮箱 |")
    laws = info.get("laws") or []
    if laws:
        out.append("| 引用法律法规 | %s |" % "；".join("《%s》%d 处" % (k, c) for k, c in laws))
    else:
        out.append("| 引用法律法规 | 未抽到《》式引用 |")
    out.append("")

    out.append("**四、体量**（字数＝非空白字符数，同 Word「字符数(不计空格)」）")
    out.append("")
    out.append("| 项 | 值 |")
    out.append("|---|---|")
    out.append("| 总字符 | %d |" % s["chars_nonblank"])
    # v3.47.17：页数进「体量」节（使用者截图要求这一行带页数）。
    # 口径：PDF 按实际页数、Word 按属性所记；属性没记就写「未标注」——
    # 不许按字数/段数估算，那是把猜测当事实塞进会被转交的卡面。
    _pg = info.get("pages")
    if _pg:
        if info.get("pages_from") == "docx":
            _pg_txt = "%d 页（Word 属性所记，实际排版可能差 1–2 页）" % _pg
        else:
            _pg_txt = "%d 页" % _pg
    else:
        _pg_txt = "未标注（原文未记页数；不按字数估算）"
    out.append("| 页数 | %s |" % _pg_txt)
    out.append("| 其中中文 | %d（%.0f%%） |" % (s["chars_cjk"],
               (s["chars_cjk"] * 100.0 / s["chars_nonblank"]) if s["chars_nonblank"] else 0))
    out.append("| 段落 | %d（平均 %.0f 字／段，最长 %d 字） |"
               % (s["paragraphs"], s["avg_para_len"], s["longest_para"]))
    out.append("| 标题 | %d 个，最深 %d 级 |" % (info["heading_count"], info["max_depth"]))
    out.append("| 表格／图片 | %d ／ %d |" % (info.get("tables", 0), info.get("images", 0)))
    out.append("| 体量档 | %s |" % info["band"])
    out.append("")

    out.append("**五、结构骨架**")
    out.append("")
    heads = info.get("headings") or []
    major = [h for h in heads if h["level"] <= 2]
    minor = [h for h in heads if h["level"] >= 3]
    if not heads:
        out.append("> 未识别到标题层级（可能是无编号的连续文本，或标题样式未生效）。")
    else:
        if major:
            for h in major[:MAX_HEADINGS]:
                out.append("%s- %s" % ("  " * max(0, h["level"] - 1), h["text"]))
            if len(major) > MAX_HEADINGS:
                out.append("- ……另有 %d 个章／节级标题未列出" % (len(major) - MAX_HEADINGS))
        else:
            out.append("> 无章／节级标题，全文按条款平铺——这种结构最容易漏条，审查时按条清点。")
        if minor:
            out.append("")
            out.append("- 条款级（第 N 条等）共 **%d** 个 ｜ 首条：%s ｜ 末条：%s"
                       % (len(minor), _clip(minor[0]["text"], 22), _clip(minor[-1]["text"], 22)))
    out.append("")

    out.append("**六、疑似文档类型**")
    out.append("")
    if info["type_score"] == 0:
        out.append("> 未能判定——特征词一个都没命中。请输入时告诉我它是什么。")
    else:
        out.append("- **%s**（命中 %d 个特征词：%s）"
                   % (info["type"], info["type_score"], "、".join(info["type_hits"][:6])))
        if info["type_alt"]:
            out.append("- 次选：%s（命中：%s）"
                       % (info["type_alt"], "、".join(info["type_alt_hits"][:5])))
        if info["type_uncertain"]:
            out.append("- ⚠ 首选与次选只差一词，**不作判定**——请确认是哪一类。")
    out.append("")

    out.append("**七、预读范围**")
    out.append("")
    out.append("- %s" % info["coverage"])
    chs = info.get("chapters") or []
    if len(chs) > 1:
        out.append("- 分章块 **%d** 章（其中 %d 章正文被截断），摘要可按章逐条对应"
                   % (len(chs), sum(1 for c in chs if c["truncated"])))
    if info["sampled"]:
        out.append("- 抽样件**不得**据此下「全文已看」的结论；要逐条审必须分批读全文。")
    out.append("")
    out.append("> 以上均为**可复算的事实**，不含审查判断、不含修改建议。"
               "风险与合规结论一律留到审查环节，按规则库出。")
    out.append("")
    out.append("**八、摘要**")
    out.append("")
    out.append("—（未生成：本节由模型按「整体概要」口径填写；已选「出摘要」而此处仍为此行，"
               "说明这一步漏了）")
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(description="文档预读（体量／结构／疑似类型）")
    ap.add_argument("file", nargs="?", help="输入文档")
    ap.add_argument("--text", help="直接给文本（调试用）")
    ap.add_argument("--json", help="结构化结果写到该路径")
    ap.add_argument("--threshold", type=int, default=SAMPLE_THRESHOLD,
                    help="抽样阈值（字符数，默认 %d）" % SAMPLE_THRESHOLD)
    a = ap.parse_args()

    if not a.file and not a.text:
        ap.print_help()
        return 2

    if a.file and not os.path.exists(a.file):
        print("[brief] 文件不存在：%s" % a.file)
        return 2

    info = build(path=a.file, text=a.text, threshold=a.threshold)
    print(render(info))

    if a.json:
        with io.open(a.json, "w", encoding="utf-8") as f:
            json.dump(info, f, ensure_ascii=False, indent=2)
        print("\n[已写出] %s" % a.json, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
