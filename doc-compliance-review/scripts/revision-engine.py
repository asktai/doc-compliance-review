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


# ---------------------------------------------------------------- 保真审计·闸④ 形态闸
# 查的是「痕迹长什么样」，与前三闸维度不同：前三闸查数值自洽，本闸查**语义正当性**。
#
# 为什么必须有（2026-12-04 使用者实证截图）：
#   条款正文一字未改、只是序号变了（插入一条导致后续序号整体下移），修订稿里却出现
#   「整段删除气泡＋整段插入」，删除气泡写着完整条款正文——使用者原话：「删除一段文字
#   再插入一模一样的文字，仅仅是修改个序号，不应该修改序号后面的文字啊」。
#
#   根因不在 inline_diff：**引擎在 revised 逐字完整时本来就只标序号**
#   （实测 ops＝delete '1.3'／insert '1.4'／equal 其余，端到端出件为 [-1.3][+1.4]）。
#   触发整段退化的是 spec 的 revised 被截断——此时 splice 出的 newtext 与原段相似度骤降，
#   inline_diff 走整段替换，正文被拖进痕迹。
#
#   所以本闸不判「相似度高不高」，判「**改后内容是不是原文的一部分**」：
#   整段 del＋ins 形态下，若 ins 几乎全都能在 del 里找到（ins ⊆ del），
#   说明所谓「改后内容」其实是原文的某个片段——这不是重写，是**截断**。
#   真正的整条重写，ins 是全新内容，与 del 无对应关系（实测覆盖率仅 0.22–0.24）。
#
# 阈值取值（实测校准）：
#   · 截断场景（ins 是原文片段）覆盖率 ＝ 0.67
#   · 真实整条重写覆盖率 ＝ 0.22–0.24
#   取 0.55：真实重写远低于它、不会误伤；截断高于它、必被拦。
_WHOLEBLOCK_SUBSET = 0.55


def _ops_is_whole_block(ops):
    """ops 是否呈「整段删除＋整段插入」形态（无 equal 残留）。

    判据：序列里恰有一组 delete／insert，且不存在任何 equal 段——即该段被整体换掉，
    而不是「改了其中几个字」。返回 (del_text, ins_text)，非该形态返回 None。
    """
    kinds = [k for k, _ in ops]
    if "equal" in kinds:
        return None
    if kinds.count("delete") != 1 or kinds.count("insert") != 1:
        return None
    d = "".join(t for k, t in ops if k == "delete")
    i = "".join(t for k, t in ops if k == "insert")
    if not d or not i:
        return None
    return d, i


def _subset_cover(big, small):
    """small 有多大比例能在 big 中找到（作为子序列匹配）。"""
    sm = difflib.SequenceMatcher(None, big, small, autojunk=False)
    matched = sum(b.size for b in sm.get_matching_blocks())
    return matched / max(len(small), 1)


def whole_block_violations(spec_ops):
    """形态闸：返回 [(条款, 说明)]，空表＝通过。

    spec_ops：[(条款名, ops)]，由编排器在注入时收集。
    命中＝整段 del＋ins，且 ins 几乎全都能在 del 中找到（＝改后内容其实是原文片段，
    属截断而非重写）——即「未改动内容被整段标成了改动」。

    **命中后还要分清两种成因，给出的处置建议完全不同**（2026-12-04 增补）：
      · **截断型**（ins 明显短于 del）：spec 的 revised 被截断，只写了改动部分。
        → 处置：让 AI 补出「改后整段」。
      · **粒度退化型**（ins 与 del 长度相当）：同一段里改动过多，inline_diff 的
        max_ops（碎片过多）或 thr（相似度过低）保护把痕迹压成了整段替换。
        → 处置：拆成多条小改，别在一段里铺开大量修改。
    两者都是硬阻断，但**误判方向不同**——把粒度退化说成「revised 被截断」，
    会把使用者引向错误的修复方向。

    **本闸抓不到什么**（说清楚，免得误以为它是万能闸）：
    本闸判的是「ins ⊆ del」——即改后内容是原文片段。**反面**形态抓不到：
    若 ins 是全新内容、而 del 整段是**未被改动**的原文（覆盖率低，实测 0.22–0.46），
    本闸放行——因为「整段替换」与「整段未改动内容被误标删」在 ops 形态上长得一样，
    只能靠 ins/del 的内容关系区分，而内容全新时这条关系不存在。
    该形态属已知取舍（宁可放行也不误伤正当整条重写），由闸⑥从 spec 侧拦
    「revised 截断」，二者分工互补，详见各自 docstring。
    """
    out = []
    for name, ops in (spec_ops or []):
        wb = _ops_is_whole_block(ops or [])
        if not wb:
            continue
        d, i = wb
        cover = _subset_cover(d, i)
        if cover <= _WHOLEBLOCK_SUBSET:
            continue
        if len(i) < len(d) * _WHOLEBLOCK_TRUNC_RATIO:
            out.append((name, "整段删除＋整段插入，且「改后内容」的 %.0f%% 都能在原文中找到"
                             "——这不是重写，是 revised 被截断（疑似把未改动内容标成了改动）"
                             % (cover * 100)))
        else:
            out.append((name, "整段删除＋整段插入，且「改后内容」的 %.0f%% 都能在原文中找到，"
                             "但改后长度与原文相当——这是**痕迹粒度退化**（同一段里改动过多，"
                             "差异序列碎片过多被压平），不是 revised 被截断"
                             % (cover * 100)))
    return out


# 整段形态下，ins 短于 del 的多少即判为「截断型」（否则归入「粒度退化型」）。
# 0.8 的由来：截断场景实测 ins 只有 del 的三分之一上下（12/38≈0.32），
# 粒度退化场景 ins 与 del 长度相当（比值 ≥0.95）。
_WHOLEBLOCK_TRUNC_RATIO = 0.8


# ---------------------------------------------------------------- 保真审计·闸⑥ spec 口径（生成前）
# 闸④⑤都是**事后**的：痕迹已经算出来才发现不对。有一类错它们抓不到——
# **AI 把 revised 截断了**（只给「新序号＋条标题」，不给改后整段）。
# 此时引擎忠实地按 revised 执行：接受视图确实等于 revised，两闸都放行；
# 但条款正文已经不在 revised 里，引擎无从知道那些字没改，只能把它们标成改动。
#
# 例：原稿「1.4 乙方所服务的客户，详见附件三。」
#     revised「1.5 乙方所服务的客户」（正文没了）
#     → 引擎把「，详见附件三。」整段标成删除——正是 2026-12-04 截图的形态。
#
# 本闸在**生成前**查 spec 本身：revised 相对 original 若短得不成比例，
# 且短掉的部分**不是**一次合法删改能解释的 → 判为截断，硬阻断并指名道姓地说明。
#
# 判据用「长度比」：len(revised) / len(original) 低于 _SPEC_TRUNC_RATIO 即疑截断。
# 阈值 0.5：合法删改不会砍掉原条款一半以上文字（那属于整条重写，走 revised 整段给全）。
# 同理，revised 远长于 original（> 2.5 倍）也判为异常——多半是把别处文字粘进来了。


def _is_prefix_truncation(o, v):
    """改后内容是否为原文的**前缀截断**（真截断的鉴别信号）。

    **为什么长度比单独不够**（独立审查 2026-12-04 实测）：
    长度比把两类相反的形态混在一起——
      · 真截断：revised 只写了原条款的开头一段（如「1.5 乙方所服务的客户」），
        ratio 0.63，**尾巴被 splice 吃掉**；
      · 合法删改：审查意见里「删掉整款」「删掉后半段」是**常规动作**，
        revised 给的是删改后的完整条款，ratio 可以低到 0.34。
    两者在长度上不可分——「砍掉一半以上」不等于「截断」。

    **前缀性才是鉴别信号**：真截断的 revised 是原文的**开头一段**
    （抹掉序号后 revised 落在 original 的前缀上，且比它短）；
    合法删改的 revised 含有**原文没有的新内容**（如「应当交付货物」替换
    「应当按照本合同约定的时间、地点、方式交付全部货物并承担运输费用」），
    不是原文前缀。

    序号须先抹掉再比——「1.4 甲方…」改成「1.5 甲方…」是**序号变更**，
    正文一字未动，不该判成截断。
    """
    o2 = re.sub(r"^[0-9]+(?:\.[0-9]+)*\s*", "", "".join((o or "").split()))
    v2 = re.sub(r"^[0-9]+(?:\.[0-9]+)*\s*", "", "".join((v or "").split()))
    if not v2:
        # 抹掉序号后 revised 什么都不剩（如 revised 只有「1.5」）→ 必是截断
        return True
    if len(v2) >= len(o2):
        return False
    return o2.startswith(v2)


def spec_truncation_violations(spec):
    """返回 [(条款, 说明)]，空表＝通过。

    **判据是两条独立信号取并集**（2026-12-04 独立审查实证后重写）：

    旧版只有「长度比 < 0.5 即硬拦」，被独立审查判定**误伤合规删改**：
    「删掉整款」「删掉后半段」是合规审查的常规动作，revised 给的是删改后
    的完整条款，长度比可以低到 0.34——按旧判据直接退码 2，把合规修订
    挡在出件之外。这比漏拦更坏：**假红阻断出件**。

    新判据：
      · **信号一（极端异常）**：长度比 < 0.25——砍掉四分之三以上，
        无论意图如何都超出「常规删改」范围，直接硬拦；
      · **信号二（前缀截断）**：改后内容是原文的前缀截断
        （见 _is_prefix_truncation）——这是真截断的**鉴别信号**，
        与长度无关，故能兼顾「轻度截断（ratio 0.63）」与
        「合法删改（ratio 0.34）」这对反向案例。

    旧版只能靠长度比，硬拦不了 ratio 0.63 的轻度截断（实测两闸皆放行，
    而 splice 确实把条款尾巴吃掉了）；新版靠前缀性补上了这个漏报。
    """
    out = []
    for c in (spec or {}).get("clauses") or []:
        o = (c.get("original") or "").strip()
        v = (c.get("revised") or "").strip()
        if not o or not v:
            continue
        h = (c.get("heading") or o[:16] or "（无标题条款）").strip()
        # 原句太短时不判：短句本就可以被改写得很长或很短（"第三条"→"第三条 交付"），
        # 长度比在小基数上噪声极大；且短 original 多半是「定位不到」的条款，
        # 那条路由既有的「定位失败→降级标注」流程处理，不该被本闸提前拦。
        if len(o) < _SPEC_MIN_ORIG_LEN:
            continue
        ratio = len(v) / max(len(o), 1)
        if ratio < _SPEC_TRUNC_RATIO:
            out.append((h, "revised 只有 original 的 %.0f%%（%d 字 → %d 字）——"
                           "疑似只写了改动部分、漏掉了改后整段；条款正文会因此被整段标成删除。"
                           "revised 必须给该条款的**改后整段**（含序号、含未改动的原句）"
                           % (ratio * 100, len(o), len(v))))
        elif _is_prefix_truncation(o, v):
            out.append((h, "revised 是原条款的**开头一段**（去掉序号后是原文的前缀，"
                           "%d 字 → %d 字）——这是「只写了改动部分、漏掉了改后整段」的形态，"
                           "条款尾部会被整段标成删除。revised 必须给该条款的**改后整段**"
                           "（含序号、含未改动的原句）" % (len(o), len(v))))
    return out


# revised 相对 original 的长度比下界：低于此值判为截断（硬拦）。
# 0.25 的取舍：**「砍掉一半以上」不等于「截断」**——删整款、删后半段都是合规审查的
# 常规动作，合法删改的 revised 可以低到 0.34，按旧阈值 0.5 会把合规修订
# 假红阻断在出件之前。故此处只拦「极端异常」（砍掉四分之三以上），
# 轻度截断交给前缀截断判据（_is_prefix_truncation）去认——它才有鉴别力。
_SPEC_TRUNC_RATIO = 0.25
# original 短于此字数时不做长度比判定（小基数噪声大，且多为定位失败的条款）。
_SPEC_MIN_ORIG_LEN = 12
#
# **没有上界（膨胀不拦）**：原句短、改后长是常态——把「乙方应尽快交货，甲方及时验收。」
# 写成可量化的「乙方应于收到订单后15个工作日内交货；甲方应于收货后7个工作日内完成验收……」
# 是 15 字 → 52 字（3.47 倍），这是**修订做对了**的典型形态，不是异常。
# 曾设「>2.5 倍判为粘错」，实测把这类正当改写全拦了——已撤。


# ---------------------------------------------------------------- 保真审计·闸⑤ 接受视图不变量
def accept_view(ops):
    """「接受全部修订」视角下的文本：equal＋insert（剔除 delete）。

    使用者在 Word/WPS 里点「接受所有修订」看到的就应是**改后定稿**——
    本函数是它的机器等价物。
    """
    return "".join(t for k, t in (ops or []) if k in ("equal", "insert"))


def accept_view_violations(spec_ops):
    """闸⑤：返回 [(条款, 期望, 实得)]，空表＝通过。

    **本闸是六道闸里唯一直接对着「改后定稿应该长什么样」的**——前四闸查的是痕迹自身的
    数值自洽（reject 视图回原样），恒等式成立与否跟「改对了没有」无关。故本闸补上
    这一维。

    两道口径（2026-12-04 定稿，经独立审查复核后增补第二道）：

    **口径一·包含**：接受全部修订后的文本，必须**包含** spec.revised 的全部内容。

    为什么不是「逐字等于」：revised 可能是**区间改后版**（只改条款里的一段），
    此时接受视图＝「原前缀＋revised＋原尾部」，本就与 revised 不相等——逐字相等会误报。
    为什么不是「以 revised 开头」：区间改后版的原前缀会被保留，接受视图以**前缀**开头，
    不是以 revised 开头——同样误报（独立审查实测「第一条 甲方向乙方支付费用。」改
    「支付服务费」一例即被误拦）。

    **包含**判定兼容三种情形：
      · revised 是改后整段 → 接受视图＝revised，包含成立；
      · revised 是区间改后版 → 接受视图含 revised 这一段，包含成立；
      · revised 被截断／定位错位 → 接受视图丢了 revised 的内容，包含不成立 → 报出。

    **口径二·无凭空**（2026-12-04 增补，独立审查指出「包含」口径对重复无鉴别力后补）：
    接受视图里**相对 revised 多出来的那部分，必须逐字来自原稿段落**。
    多出来的部分正常情况下只可能是「原前缀＋原尾部」（未改动的原文）；
    若是凭空造出来的字、或痕迹落到了不相干的段落，就抓得到。

    **口径二为什么不会误伤**：它只在口径一已通过（即 want 是 got 的**连续子串**）时
    才跑，此时「多出来的部分」＝got 去掉 want 剩下的头尾两段，位置是确定的，
    不依赖 diff 对齐——不依赖对齐就不会有「对齐切错、把 revised 自己的新文字
    误判成多余」的误伤（2026-12-04 实测：把 want 对 got 做字符级 diff 取
    insert 段的做法，在 legit 的整段改写场景会把 revised 自身的新字误判为多余）。

    **口径二抓不到什么**（说清楚，免得误以为它是万能闸）：
    「尾部被接两遍」这类错，重复的那一段本身就是原文，来源合法 → 口径二放行。
    该类错已由 _rev_splice 的「最小改动量」判据从源头根治（见其 docstring），
    并有专项冒烟用例守着（3.81 组）。

    spec_ops 的元素支持两种形态：
      · (条款名, ops, revised)         —— 只跑口径一；
      · (条款名, ops, revised, 原段落) —— 两道口径都跑（编排层拿得到原段落）。
    返回项为 (条款名, 期望, 实得, 原因)。
    """
    out = []
    for item in (spec_ops or []):
        name, ops, want = item[0], item[1], item[2]
        orig = item[3] if len(item) > 3 else None
        got = accept_view(ops)
        want = want or ""
        if not want:
            continue
        if want not in got:
            out.append((name, want, got, "接受视图未包含 revised 的全部内容"
                        "（revised 被截断、或痕迹落错了位置）"))
            continue
        if orig:
            for seg in _extra_beyond(got, want):
                if seg and seg not in orig:
                    out.append((name, want, got,
                                "接受视图多出「%s」——这段字既不在 revised 里、也不在原稿里，"
                                "是凭空多出来的" % seg[:40]))
                    break
    return out


def _extra_beyond(got, want):
    """got 中相对 want 多出来的片段。

    **只在 want 是 got 的连续子串时调用**（闸⑤口径一的先决条件），
    故用字符串定位即可确定位置，不做 diff 对齐——避免对齐误差带来的误判。
    """
    if not got or not want or want not in got:
        return []
    i = got.find(want)
    return [got[:i], got[i + len(want):]]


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
    # 把归一化下标映射回原文下标。
    #
    # 2026-12-04 修正（其一）：原实现建索引映射时按**原文**字符数递增（k 每字符 +1），
    # 却拿它去索引**归一化后**的坐标——NFKC 归一化会把全角字符折成半角、可能改变字符
    # 个数（如 ︰→: 之类），于是归一化坐标与 idx_map 错位，取到的 span 是错的。
    # 实测随机样本中 165/4000 例取错 span，表现为「明明该条款却定位不上」→ 漏改或改错段。
    # 修法：索引映射与 _rev_norm 用**同一套归一化规则**逐字符构建——
    # 对每个原文字符先做 NFKC 归一化，再去空白，得到它归一化后的坐标；
    # 若该字符归一化后为空（纯空白），则不占坐标。
    #
    # 2026-12-04 修正（其二，组合字符边界）：上面那个「逐字符归一化」**仍与 _rev_norm
    # 的整串归一化不等价**——组合字符处两者长度不同：
    #   整串 NFKC：'e'+U+0301 → 'é'（1 字）
    #   逐字 NFKC：'e' → 'e'（1 字）、U+0301 → 组合符（1 字）＝共 2 字
    # 于是 idx_map 比 nc 长一位，映射整体右移，取回错误 span。
    # 实测新版（`第三条 甲方应当履行义务`）取得 (10,23)，应为 (11,24)，
    # 取回的是 '。第三条 甲方应当履行义务'（多带了一个前导句号）。
    # 中文法律文本罕见组合字符，但错 span 的后果是**改错段落**，不能靠「罕见」放过。
    #
    # 现行修法：**以整串归一化为准**重建映射——
    #   ① 先算出每个原字符在「整串 NFKC」中实际占几个字符（_rev_per_char_norm）；
    #   ② 按贡献量展开成「归一化坐标 → 原文字符下标」；
    #   ③ 归一化把多个原字符并成一个（组合字符）时，映射落在**该组首字符**下标，
    #      保证 span 起点不落在组合字符中间；
    #   ④ 映射长度须与归一化串长度严格一致，否则宁可不匹配（返回 -1,-1），
    #      也不返回错 span——**宁可漏改，不可改错**。
    idx_map = _rev_build_index(cur, len(nc))
    if idx_map is None:
        return -1, -1
    if j >= len(idx_map) or j + len(no_) - 1 >= len(idx_map):
        return -1, -1
    return idx_map[j], idx_map[j + len(no_) - 1] + 1


def _rev_per_char_norm(cur):
    """算每个原字符在**整串 NFKC** 中占几个字符。

    组合字符（'e'+U+0301）在整串 NFKC 里合并成 1 字，逐字符看却是 2 字——
    只看「单字符 NFKC 长度」会算错贡献量。故用序列对齐：
    把「整串 NFKC 结果」与「逐字符 NFKC 拼接结果」对齐，
    取每个原字符在整串结果中的实际跨度。
    对齐失败（理论上不该发生）时退回逐字符长度——略偏但不崩。
    """
    per = [unicodedata.normalize("NFKC", ch) for ch in cur]
    flat = "".join(per)
    full = unicodedata.normalize("NFKC", cur)
    if flat == full:
        return [len(x) for x in per]
    # flat 中每个原字符的起点
    starts, acc = [], 0
    for p in per:
        starts.append(acc)
        acc += len(p)
    counts = [0] * len(cur)
    sm = difflib.SequenceMatcher(None, flat, full, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag != "equal":
            continue
        for off in range(i2 - i1):
            fpos = i1 + off
            lo = 0
            for idx, st in enumerate(starts):
                if st <= fpos:
                    lo = idx
                else:
                    break
            counts[lo] += 1
    if sum(counts) != len(full):
        return [len(x) for x in per]
    return counts


def _rev_build_index(cur, target_len):
    """建「归一化坐标 → 原文字符下标」映射，坐标口径与 _rev_norm **完全一致**。

    _rev_norm 做两件事：①整串 NFKC ②去空白。本函数必须把两步都算进去，
    否则映射长度与归一化串对不上（实测：只算 NFKC 时原文里的空格还在，
    映射比目标长 → 误判「算不齐」→ 整段定位失败，能力反退）。

    步骤：
      A. cur → 整串 NFKC：算出每个原字符占几个 NFKC 字符（_rev_per_char_norm）；
      B. 整串 NFKC → 去空白：在 NFKC 串上标出哪些位置是空白（不占归一化坐标），
         每个非空白位置归到它所属的原字符名下；
      C. 按归属展开成「归一化坐标 → 原文字符下标」。

    返回长度等于 target_len 的列表；算不齐时返回 None
    （宁可匹配失败不返回错 span——**宁可漏改，不可改错**）。
    """
    counts_full = _rev_per_char_norm(cur)
    full = unicodedata.normalize("NFKC", cur)
    # A→B：整串 NFKC 每个位置归属哪个原字符
    owner = []
    for k, cnt in enumerate(counts_full):
        owner.extend([k] * cnt)
    if len(owner) != len(full):
        return None
    # B：整串 NFKC → 去空白（与 _rev_norm 的 re.sub(r"[\\s\\u3000]+","") 同规则）
    idx_map = []
    for pos, ch in enumerate(full):
        if re.match(r"[\s\u3000]", ch):
            continue          # 空白不占归一化坐标
        idx_map.append(owner[pos])
    if len(idx_map) != target_len:
        return None
    return idx_map


def _change_cost(a, b):
    """a→b 的改动量（删除字符数＋插入字符数）。**越小＝改动越少。**

    用 difflib 的字符级对齐算：equal 段不计，非 equal 段按「删掉的字数＋加的字数」累计。
    字符级而非句子级，是因为要的是「这份稿子被改动得有多厉害」的量化口径，
    与 inline_diff 的切分粒度无关——inline_diff 切得再碎，代价也是同一批字符。
    """
    if a == b:
        return 0
    sm = difflib.SequenceMatcher(None, a or "", b or "", autojunk=False)
    cost = 0
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag != "equal":
            cost += (i2 - i1) + (j2 - j1)
    return cost


# 拼接处可能出现的重复句读：revised 侧去重时只认这一类。
_SPLICE_PUNCT = "。，、；：？！,.;:?!"


def _splice_dedup(head, v, tail):
    """拼接处标点归一：**原侧保留、revised 侧去重**。

    定位到的 original 区间边界与 revised 的边界未必对齐——AI 引用原句时常把句末
    句读省掉（original「双方应当遵循诚实信用原则」／revised「……及自愿公平原则。」），
    于是拼接后会冒出「。。」这种双句读。

    **为什么去 revised 侧而不是原侧**：原侧是「未改动内容」，动它会留下一枚
    「删除原文标点」的痕迹噪声，且与保真审计③（拒绝全部修订须逐字回到原稿）冲突；
    revised 侧多出来的那一个句读是冗余的，删掉它后整段仍由原侧收尾，痕迹干净。

    返回修订后的 revised 文本。
    """
    if head and v and head[-1] in _SPLICE_PUNCT and v[0] == head[-1]:
        v = v[1:]
    if tail and v and v[-1] in _SPLICE_PUNCT and tail[0] == v[-1]:
        v = v[:-1]
    return v


def _rev_splice(cur, v, s, e):
    """把 revised 拼回原段落。**2026-12-04 重写：判据由「长度比」改为「最小改动量」。**

    **为什么不能用长度比判「改后整段 vs 区间改后版」**（v3.51.0 曾经的 0.7 阈值）：
    长度比与内容形态无关，阈值取哪边都会错——0.7 偏低时把「区间改后版」误判成整段，
    未改动的原文整段丢失（独立审查 P1 实证）；调高则把截断型 spec 放过去。
    长度比这类「拍一个数」的判据在本处没有可靠的分界线。

    **新判据：取「改动最少」的那个拼法**。这是本引擎的第一原则——
    「未改动内容零丢失零改写」——的直接机械化：
      · 候选 A（区间拼）：cur[:s] + revised + cur[e:]——原前缀、原尾部原样保留；
      · 候选 B（整段拼）：revised——原前缀、原尾部一并交给 revised 承担。
      · 用字符级 diff 算两稿对原稿的改动量，**取小的那个**。

    为什么它能同时解决两类相反的错误：
      · revised 只是片段（标题级）→ B 会把未改动的正文整段丢掉，改动量必然更大 → 取 A；
      · revised 是改后整段（含新尾部）→ A 会把旧尾部接两遍，改动量必然更大 → 取 B；
      · revised 与原稿重合度高 → B 的改动量最小 → 取 B（正文逐字保留）；
      · revised 缺尾句（写残了）→ B 会丢原文尾巴，改动量更大 → 取 A（宁可留残句，不丢原文）。

    实测十例全对（2026-12-04）：截图同款取 A 且正文完整；标题级＋尾部同改取 B 且不接两遍；
    片段＋整段取 B；前缀片段取 A 且前缀保留；区间改后版取 A；真重写取 B；
    revised 写残取 A 且原文零丢失；原段落比 original 长取 A 且尾句保留；短条款改日期取 B。

    **拼接处句读归一**（_splice_dedup）：定位边界与 revised 边界不齐时会出现「。。」，
    去重在 revised 侧做，原文一个字不动。

    参数：cur＝原段落全文；v＝revised；s,e＝original 在 cur 中的定位区间。
    """
    if not cur or s < 0 or e < 0:
        return v
    head, tail = cur[:s], cur[e:]
    # 候选 A（区间拼）：**有拼接边界**，故在拼接处做句读归一。
    v_a = _splice_dedup(head, v, tail)
    a = head + v_a + tail
    if a == v:
        return a
    # 候选 B（整段拼）：revised 承担整段，**根本没有拼接边界**——
    # 此时做句读归一是错的：它会削掉 revised 自带的句末标点，
    # 而下游保真审计⑤要拿「返回结果」与「原始 revised」比，
    # 削过标点的版本不含原始 revised → 口径一「包含 revised」判不成立 → 假红硬阻断。
    # 独立审查 2026-12-04 实测复现：original=「甲方向乙方支付费用」、
    # revised=「甲方向乙方支付服务费。逾期违约金为百分之十。」时，
    # splice 削掉末尾句号，闸⑤报「期望含『百分之十。』实得『百分之十』」→ 退码 2。
    # 结论：**去重只作用于候选 A**。
    return a if _change_cost(cur, a) <= _change_cost(cur, v) else v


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
