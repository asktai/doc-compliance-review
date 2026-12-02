#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# net-tier: E0  纯本地零网络：diff/审计为纯文本；注入层用本地 python-docx/lxml，无任何网络调用
import sys as _sys
try:
    _sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    _sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass
_sys.dont_write_bytecode = True   # 不在技能目录留下 __pycache__（避免缓存残留）

"""
保真修订引擎 · revision-engine（v3.47.15 新增，挂能力 11：原稿级修订）
===============================================================================
**保真修订机制从此单一真源。** 此前三处各管一段：细粒度 diff 在 doc-ir.py、
原稿级修订注入在 make-docx.py、保真口径散在 SKILL.md——改一处忘其余，且
「未改动内容被整段删除重写」这类病态产出（使用者 2026-12-02 实证截图：原文整句
删除线＋重打一遍，审查元语「优先级／柔性话术」混进修订文本）没有任何一道闸拦得住。
现归集本引擎：

  · 细粒度 diff      _units / _tokenize / _char_ops / _merge_ops / inline_diff /
                     md_diff_text —— 自 doc-ir.py **逐字迁入**，算法一字未动
                     （doc-ir 引用本引擎 re-export，format-engine 经 doc_ir 引用不变）。
  · 原稿级修订注入   _rev_norm / _rev_para_text / _rev_plain_runs / _rev_merge_runs /
                     _rev_rpr / _rev_make_run / _rev_existing_ids / _rev_next_id /
                     _rev_write_para / _rev_rpr_key / _rev_style_mark / _rev_all_paras /
                     _rev_locate / _rev_find_span —— 自 make-docx.py **逐字迁入**；
                     编排器 from_source_docx_rev 仍在 make-docx（它要读 spec／挂批注／
                     写降级台账，属渲染编排，不是保真机制本身）。
  · 保真审计（新增） 三道闸，任一命中即**硬阻断不出件（退码 2）**：
    ① meta_leak_violations   spec.original／revised **禁混入审查元语**——「优先级／
                             柔性话术／不可让步底线／评级／风险描述／修改建议／法律依据」
                             这类意见文字一旦混进条款文本，diff 会把它们当成"要改的
                             内容"整段删除重写（正是截图缺陷的直接形态）；
    ② ops_identity_ok        diff 序列数学恒等：equal＋delete 重拼须逐字等于原文、
                             equal＋insert 逐字等于改后。注入前必查——破缺即引擎自身
                             bug，宁可不出件也不能错改一字；
    ③ verify_trackchanges    出件前自检：逐段重建「拒绝全部修订」文本，须**逐字等于**
                             注入前原稿段落——这就是"未改动内容零丢失零改写"的物理证明，
                             也是 WPS/MS Office 修订规则（只标真改动、原句保留）的
                             机器可验形态。

**修订两条硬规则（SKILL.md 同步固化，本引擎是它们的执行者）**：
  1. spec.original 必须**逐字照录**原稿——AI 不得改写未改动句子、不得顺手调整标点措辞；
  2. spec.revised 只写**改后条款文本**——未改动句子原样保留，审查意见／元语一律不得混入。
"""
import re
import copy
import difflib
import unicodedata

_sys_stdout_note = None    # 占位：本引擎不直接 print，报错由调用方（make-docx）落终端

# 顶层**不得** import python-docx/lxml（内容层 doc-ir 引用本引擎的 diff/审计部分，
# 不能被迫拖起渲染依赖）；注入函数在调用时才取用，缺失即抛错给调用方转降级。
try:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import RGBColor
    from lxml import etree as _etree
    _DOCX_OK = True
except Exception:
    OxmlElement = qn = RGBColor = _etree = None
    _DOCX_OK = False


# ---------------------------------------------------------------- 细粒度修订
# 句读对齐 ＋ 块内字符级细分：只标到改动的最小范围
_SUB_SPLIT = re.compile(r"([。；！？：，、\n])")


def _units(text):
    """按句读切成片段（标点保留在前一片末尾）——中文无词边界，句读是修订的自然粒度。"""
    parts = _SUB_SPLIT.split(text or "")
    us = []
    for i in range(0, len(parts) - 1, 2):
        piece, sep = parts[i], parts[i + 1]
        if piece or sep:
            us.append(piece + sep)
    if parts and parts[-1]:
        us.append(parts[-1])
    return us


def _tokenize(s):
    """把字符串切成「不可再切」的最小单元：数字串（含千分位/小数/百分号）与英文单词各算一个。

    不这么做就会出「30% → 20%」被切成「删 3 / 增 20…4 / 留 0%」这种碎渣式修订——
    显示出来是「320%」，审阅者得逐片接受，人看着累也容易看漏。中文按字切即可（无词边界）。
    """
    return re.findall(
        r"\d{4}\s*年\s*(?:\d{1,2}\s*月(?:\s*\d{1,2}\s*日)?)?"
        r"|\d{1,2}\s*月\s*\d{1,2}\s*日"
        r"|\d[\d,.]*%?"
        r"|[A-Za-z]+(?:['-][A-Za-z]+)*"
        r"|.", s or "")


def _char_ops(a, b):
    """字符级 diff：把一段「整体改写」拆到改动的最小范围（数字与英文词不切开）。"""
    ta, tb = _tokenize(a), _tokenize(b)
    ops = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, ta, tb, autojunk=False).get_opcodes():
        if tag == "equal":
            ops.append(("equal", "".join(ta[i1:i2])))
        elif tag == "delete":
            ops.append(("delete", "".join(ta[i1:i2])))
        elif tag == "insert":
            ops.append(("insert", "".join(tb[j1:j2])))
        else:
            if ta[i1:i2]:
                ops.append(("delete", "".join(ta[i1:i2])))
            if tb[j1:j2]:
                ops.append(("insert", "".join(tb[j1:j2])))
    return ops


def _merge_ops(ops):
    out = []
    for tag, txt in ops:
        if not txt:
            continue
        if out and out[-1][0] == tag:
            out[-1] = (tag, out[-1][1] + txt)
        else:
            out.append((tag, txt))
    return out


def inline_diff(old, new, thr=0.4, max_ops=80):
    """原文→修改后 的差异序列 [(equal|delete|insert, text)]，供修订版与红线版渲染。

    两级比对：先按句读对齐（改动往往只在一两处，其余须原样保留），
    再对"整句被替换"的块降到字符级——这是"只改了某处却整段显示为改动"的根因：
    旧实现一旦发现条款文本不同就整段 del＋ins。
    差异过大（相似度 < thr）或碎片过多（> max_ops，审阅时会难以逐条处理）时
    退化为整段替换，保证可读性优先于极细粒度。
    """
    old, new = old or "", new or ""
    if not old:
        return [("insert", new)] if new else []
    if not new:
        return [("delete", old)]
    if old == new:
        return [("equal", old)]
    if difflib.SequenceMatcher(None, old, new, autojunk=False).ratio() < thr:
        return [("delete", old), ("insert", new)]
    ao, bo = _units(old), _units(new)
    ops = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, ao, bo, autojunk=False).get_opcodes():
        if tag == "equal":
            ops.append(("equal", "".join(ao[i1:i2])))
        elif tag == "delete":
            ops.append(("delete", "".join(ao[i1:i2])))
        elif tag == "insert":
            ops.append(("insert", "".join(bo[j1:j2])))
        else:
            A, B = "".join(ao[i1:i2]), "".join(bo[j1:j2])
            if not A:
                ops.append(("insert", B))
            elif not B:
                ops.append(("delete", A))
            elif difflib.SequenceMatcher(None, A, B, autojunk=False).ratio() < thr:
                ops.append(("delete", A)); ops.append(("insert", B))
            else:
                ops.extend(_char_ops(A, B))
    ops = _merge_ops(ops)
    if len(ops) > max_ops:
        return [("delete", old), ("insert", new)]
    return ops


def md_diff_text(o, v, kind):
    """Markdown 的细粒度差异文本（与 docx 同一套 inline_diff，粒度一致）。"""
    if not (v and v != o):
        return o or v
    if not o:
        return ("<ins>%s</ins>" if kind == "tracked" else "**%s**") % v
    if not v:
        return ("<del>%s</del>" if kind == "tracked" else "~~%s~~") % o
    dm = ("<del>%s</del>" if kind == "tracked" else "~~%s~~")
    im = ("<ins>%s</ins>" if kind == "tracked" else "**%s**")
    parts, prev = [], None
    for tag, txt in inline_diff(o, v):
        if prev and prev != tag and tag != "equal" and prev != "equal":
            parts.append(" ")          # 删除段与插入段之间留一个空格，避免渲染粘连
        parts.append(txt if tag == "equal" else ((dm % txt) if tag == "delete" else (im % txt)))
        prev = tag
    return "".join(parts)


# ---------------------------------------------------------------- 保真审计·闸① 元语混入
# 审查元语黑名单：这些词只该出现在审查意见／批注里。混进 spec 的 original/revised，
# diff 就会把它们当成"条款被改了"——修订痕迹里出现意见文字、未改动内容被整段删除
# 重写（使用者 2026-12-02 实证截图的直接形态）。命中即硬阻断，不给"带病出件"留口子。
META_LEAK_MARKS = ("优先级：", "柔性话术", "不可让步", "评级：", "风险描述", "修改建议",
                   "法律依据", "建议改为", "建议删除", "⭐", "★", "【风险】", "【意见】")


def meta_leak_marks(text):
    """单段文本命中的元语（去重保序）。"""
    t = text or ""
    seen, out = set(), []
    for k in META_LEAK_MARKS:
        if k in t and k not in seen:
            seen.add(k)
            out.append(k)
    return out


def meta_leak_violations(spec):
    """全 spec 审计：返回 [(条款, 字段, 命中元语)]。空表＝通过。"""
    out = []
    for c in (spec or {}).get("clauses") or []:
        h = (c.get("heading") or (c.get("original") or "")[:16] or "（无标题条款）").strip()
        for field in ("original", "revised"):
            marks = meta_leak_marks(c.get(field))
            if marks:
                out.append((h, field, "、".join(marks)))
    return out


# ---------------------------------------------------------------- 保真审计·闸② diff 恒等
def ops_identity_ok(ops, old, new):
    """diff 序列数学恒等：equal＋delete 重拼须逐字等于原文，equal＋insert 逐字等于改后。

    inline_diff 的构造保证它恒成立；但「重排／合并／渲染路径改动」随时可能破缺——
    注入前必查，破缺＝引擎自身 bug，宁可不出件也不能错改一字。
    """
    o = "".join(t for k, t in ops if k in ("equal", "delete"))
    n = "".join(t for k, t in ops if k in ("equal", "insert"))
    return o == (old or "") and n == (new or "")


# ---------------------------------------------------------------- 原稿级修订注入
# 自 make-docx.py 逐字迁入（v3.47.15），算法一字未动。在原稿既有 run 之间插痕迹，
# 段落属性（pPr）与样式一概不动；定位不到**绝不猜**——猜错会把修订痕迹打到不相干的
# 条款上，比降级严重得多。


def _rev_norm(s):
    """比对用归一：全半角、空白一律抹平，只留实质字符（原稿排版空格多，不归一会永远对不上）。"""
    s = unicodedata.normalize("NFKC", s or "")
    return re.sub(r"[\s\u3000]+", "", s)


def _rev_para_text(p):
    """段落可见文字：w:t 正常文字 ＋ w:delText 已删文字（防二次处理时偏移错位）。"""
    try:
        return "".join(t.text or "" for t in p._p.iter(qn("w:t")))
    except Exception:
        return p.text or ""


def _rev_plain_runs(p):
    """可参与改写的 run：排除图形、域、脚注引用、制表与换行（这些 run 动了会丢对象）。"""
    out = []
    for r in p.runs:
        el = r._element
        if any(el.findall(".//" + qn(t)) for t in
               ("w:drawing", "w:pict", "w:object", "w:fldChar", "w:instrText",
                "w:footnoteReference", "w:endnoteReference", "w:br", "w:tab")):
            continue
        if r.text:
            out.append(r)
    return out


def _rev_merge_runs(p):
    """run 合并预处理：同段落相邻纯文字 run 合为一个（保留首个 run 的字符格式）。

    Word 常把一句话切成多个 run（拼写检查、中英混排、格式微差）；不合并则插入位置碎裂、
    痕迹读数失真。返回合并掉的 run 数。
    """
    runs = _rev_plain_runs(p)
    if len(runs) < 2:
        return 0
    head = runs[0]
    for r in runs[1:]:
        head.text = (head.text or "") + (r.text or "")
        r._element.getparent().remove(r._element)
    return len(runs) - 1


def _rev_rpr(run):
    """取 run 字符格式（rPr 深拷贝），供新建 run 继承原样式。"""
    if run is None:
        return None
    rpr = run._element.find(qn("w:rPr"))
    return copy.deepcopy(rpr) if rpr is not None else None


def _rev_make_run(text, rpr, kind, tracked=True):
    """构造 run。

    tracked=True（修订版）：删除文字必须放 `<w:delText>` —— 这是 OOXML 规定，
    放 `w:t` 进 `<w:del>` 里 Word 会当成非法内容；
    tracked=False（红线版）：删除只是"打了个删除线的普通文字"，必须用 `w:t`，
    否则离开修订功能后这段字在 Word 里根本不显示。
    """
    r = OxmlElement("w:r")
    if rpr is not None:
        r.append(copy.deepcopy(rpr))
    t = OxmlElement("w:delText" if (kind == "del" and tracked) else "w:t")
    t.set(qn("xml:space"), "preserve")
    t.text = text
    r.append(t)
    return r


def _rev_existing_ids(doc):
    """收集全文档已用的 w:id，避免新痕迹 id 与原稿已有修订撞号（撞号 Word 会静默合并）。"""
    used = set()
    for el in doc.element.body.iter():
        v = el.get(qn("w:id"))
        if v and v.lstrip("-").isdigit():
            used.add(int(v))
    return used


_REV_IDS = [set()]


def _rev_next_id():
    _REV_IDS[0].add(max(_REV_IDS[0] | {1000}) + 1)
    return max(_REV_IDS[0])


def _rev_write_para(p, ops, kind, author, date):
    """按 diff 结果重建段落内的 run 序列，段落属性（pPr）与样式一概不动。

    kind=tracked：新增包 `<w:ins>`、删除包 `<w:del>`（内为 `<w:delText>`）——Word 可逐条接受/拒绝；
    kind=redline：不生成修订标记，改为红字下划线／灰字删除线。
    返回痕迹处数。
    """
    runs = _rev_plain_runs(p)
    if not runs:
        return 0
    base = _rev_rpr(runs[0])
    # 原文逐字符 → 归属格式（"没改的字"尽量保持原样，中英混排不会整段变字体）
    flat = []
    for r in runs:
        rpr = _rev_rpr(r) or base
        for ch in r.text or "":
            flat.append((ch, rpr))
    for r in runs:
        r._element.getparent().remove(r._element)

    pend = []
    marks = [0]

    def flush():
        if not pend:
            return
        buf = []
        for txt, rpr, k in pend:
            if buf and buf[-1][2] == k and _rev_rpr_key(buf[-1][1]) == _rev_rpr_key(rpr):
                buf[-1] = (buf[-1][0] + txt, buf[-1][1], k)
            else:
                buf.append((txt, rpr, k))
        for txt, rpr, k in buf:
            el = _rev_make_run(txt, rpr, k, tracked=(kind == "tracked"))
            if kind == "tracked" and k in ("ins", "del"):
                wrap = OxmlElement("w:ins" if k == "ins" else "w:del")
                wrap.set(qn("w:id"), str(_rev_next_id()))
                wrap.set(qn("w:author"), author)
                wrap.set(qn("w:date"), date)
                wrap.append(el)
                p._p.append(wrap)
            else:
                p._p.append(el)
                if kind == "redline" and k in ("ins", "del"):
                    from docx.text.run import Run as _Run
                    _rev_style_mark(_Run(el, p), k)
        pend.clear()

    pos = 0
    for op, txt in ops:
        if op == "equal":
            for ch in txt:
                rpr = flat[pos][1] if pos < len(flat) else base
                pos += 1
                pend.append((ch, rpr, "keep"))
        elif op == "delete":
            rpr = flat[pos][1] if pos < len(flat) else base
            pos += len(txt)
            marks[0] += 1
            pend.append((txt, rpr, "del"))
        else:
            rpr = flat[pos][1] if pos < len(flat) else (flat[-1][1] if flat else base)
            marks[0] += 1
            pend.append((txt, rpr, "ins"))
        flush()
    flush()
    return marks[0]


def _rev_rpr_key(rpr):
    try:
        return _etree.tostring(rpr) if rpr is not None else b""
    except Exception:
        return b""


def _rev_style_mark(run, kind):
    """红线版：删除→灰色删除线；新增→红色下划线（与既有红线版同色值）。"""
    try:
        if kind == "del":
            run.font.strike = True
            run.font.color.rgb = RGBColor(0x80, 0x80, 0x80)
        elif kind == "ins":
            run.font.underline = True
            run.font.color.rgb = RGBColor(0xC0, 0x00, 0x00)
    except Exception:
        pass


def _rev_all_paras(doc):
    """全文档段落（含表格内）——表格里的条款同样要能改。"""
    out = list(doc.paragraphs)
    for tb in doc.tables:
        for row in tb.rows:
            for cell in row.cells:
                out.extend(cell.paragraphs)
    return out


def _rev_locate(paras, c, start=0):
    """定位条款段落的索引：先标题精确等值，再标题包含，最后原文片段。

    返回 (index, mode)，找不到返回 (-1, None)。start 用于顺序前进，避免同一标题重复命中。
    **标题命中不算数**：标题对上但 original 不在该段时，视同没找到——否则修订痕迹会
    打到不相干的段落上（AI 给的 heading 常带前缀，如把前言当标题、把条款正文当 original）。
    """
    texts = [_rev_norm(_rev_para_text(p)) for p in paras]
    o = _rev_norm(c.get("original"))

    def _fits(i):
        if not o:
            return True
        return o[:40] in texts[i] if len(o) > 8 else True

    h = _rev_norm(c.get("heading"))
    if h:
        for i in range(start, len(texts)):
            if texts[i] == h and _fits(i):
                return i, "heading"
        for i in range(start, len(texts)):
            if texts[i] and h in texts[i] and _fits(i):
                return i, "heading~"
    if len(o) >= 8:
        probe = o[:24]
        for i in range(start, len(texts)):
            if probe and probe in texts[i]:
                return i, "fragment"
    # 标题/片段都对不上，但标题段存在 → 仍然返回标题段（调用方会因 original 不匹配而跳过）
    if h:
        for i in range(start, len(texts)):
            if texts[i] and h in texts[i]:
                return i, "heading!"
    return -1, None


def _rev_find_span(cur, o):
    """在段落现存文字里找原文片段起止（归一化匹配后映射回原始下标）。"""
    if not o:
        return -1, -1
    i = cur.find(o)
    if i >= 0:
        return i, i + len(o)
    # 归一化差异（多空格/全角）时的模糊定位：逐字符在归一化后的串上定位
    nc, no_ = _rev_norm(cur), _rev_norm(o)
    j = nc.find(no_)
    if j < 0:
        return -1, -1
    # 把归一化下标映射回原文下标
    idx_map, k = [], 0
    for ch in cur:
        if not re.match(r"[\s\u3000]", ch):
            idx_map.append(k)
        k += 1
    if j >= len(idx_map) or j + len(no_) - 1 >= len(idx_map):
        return -1, -1
    return idx_map[j], idx_map[j + len(no_) - 1] + 1


# ---------------------------------------------------------------- 保真审计·闸③ 出件前自检
def snapshot_texts(paras):
    """注入前逐段快照——保真校验的基准线。

    口径与 reject_all_text **同一视角**（w:ins 内文字剔除、w:delText 保留）：原稿可能
    自带未接受修订（冒烟 3.z 实证），注入不得改变「拒绝全部修订」视图——这才是
    校验的不变量。若快照用"可见文本"口径、校验用"拒绝全部"口径，原稿自带修订时
    两者天然不等，审计③会假红（v3.47.15 首跑冒烟实测踩过）。
    """
    return [reject_all_text(p) for p in paras]


def reject_all_text(p):
    """「拒绝全部修订」视角下的段落文本：w:ins 内文字剔除、w:delText（被删原文）保留。

    使用者在 Word/WPS 里点「拒绝所有修订」看到的就应是**原稿本身**——
    本函数是它的机器等价物。
    """
    out = []
    for el in p._p.iter():
        if el.tag == qn("w:t"):
            anc, in_ins = el.getparent(), False
            while anc is not None:
                if anc.tag == qn("w:ins"):
                    in_ins = True
                    break
                anc = anc.getparent()
            if not in_ins:
                out.append(el.text or "")
        elif el.tag == qn("w:delText"):
            out.append(el.text or "")
    return "".join(out)


def verify_trackchanges(paras, snaps):
    """出件前自检（**仅 tracked 修订版**）：逐段「拒绝全部修订」重建文本须**逐字等于**注入前快照。

    返回 [(段序, 快照, 重建)]——空表＝通过。这是"未改动内容零丢失零改写"的物理证明：
    任何整段重写、漏保原句、痕迹结构写坏都会在这里现形。
    **红线版不适用本函数**——红线版没有 w:ins/w:del 元素（痕迹是纯格式），
    「拒绝全部修订」语义不存在，用 verify_redline 的字符流恒等口径。
    """
    bad = []
    for i, p in enumerate(paras):
        if i >= len(snaps):
            bad.append((i, "（快照缺段）", reject_all_text(p)[:40]))
            continue
        cur = reject_all_text(p)
        if cur != snaps[i]:
            bad.append((i, "LEN=%d|" % len(snaps[i]) + snaps[i][:200],
                        "LEN=%d|" % len(cur) + cur[:200]))
    return bad


def verify_redline(paras, streams):
    """出件前自检（**仅 redline 红线版**）：段落字符流恒等。

    红线版的痕迹是纯格式（删除线/下划线），不是修订元素，「拒绝全部」重建不适用
    （v3.47.15 首跑冒烟实测：对 redline 套 reject_all 口径会把插入文字也算进
    「原文」，LEN 51→52 假红）。红线版退而取**真的不变量**：段落全文（w:t 流）
    须等于 ops 全量拼接（equal＋delete＋insert 依序）——写入即 ops 逐序落段，
    不多一字、不少一字、不错位；未改动内容是否原样保留由审计②恒等校验保证。
    streams：{段序: 期望字符流}，由编排器在注入时记录。
    """
    bad = []
    for i, exp in (streams or {}).items():
        cur = _rev_para_text(paras[i])
        if cur != exp:
            bad.append((i, "LEN=%d|" % len(exp) + exp[:200],
                        "LEN=%d|" % len(cur) + cur[:200]))
    return bad
