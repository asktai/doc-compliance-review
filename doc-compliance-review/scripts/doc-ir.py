#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# net-tier: E0  纯文本与 spec 的中间表示 → 绝对离线，不得引入任何网络库
"""
文档内容层 · doc-ir（v3.31.0 新增）
===============================================================================
**这一层只回答「要写什么内容」，不回答「写成什么样子」**——一个函数都不得 import
python-docx / openpyxl / python-pptx / matplotlib / PIL。格式引擎（format-engine.py）
与风格引擎（style-engine.py）都依赖本层，本层不反向依赖任何一个渲染器。

为什么单独成层（v3.31.0 重构动因）
-------------------------------------------------------------------------------
重构前三件事混在一个 2900 行的 make-docx.py 里：内容怎么组织、产物什么格式、版面什么风格。
加格式要动内容函数、调风格会碰格式分支，改一处炸三处，且无法单独回归。
拆开后依赖单向：**渲染器 → 内容层**，内容层零渲染依赖，改格式不必读懂内容逻辑。

本层提供
-------------------------------------------------------------------------------
  · Artifact      渲染器统一返回契约（slug/ext/filename/payload/degraded）
  · RenderCtx     渲染上下文物件（审查人／轮次／时间／源类型／当前档位）
  · clauses() / title() / template_spec() / template_name() / original_text()
  · 差异台账      diff_rows() 及其句读对齐、字符级细分、相似度配对
  · 导图树        mm_tree()（HTML／PNG／SVG／PDF／OPML 各渲染器共用同一棵树）
  · md_diff_text() / meta_line()  与渲染器无关的文本级产出

**不改行为**：本层代码全部自 make-docx.py 原样搬迁＋改签名（全局变量改显式入参），
算法一字未动；搬迁前后由 core/_byte-golden.json 逐字节比对守护（同输入同内容）
"""
import sys as _sys

# 输出编码保护：非 UTF-8 终端（Windows GBK 控制台、重定向到文件时）print 中文会抛
# UnicodeEncodeError 直接崩；统一按 UTF-8 输出，无法编码的字符替换而非崩溃。
try:
    _sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    _sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass
_sys.dont_write_bytecode = True   # 不在技能目录留下 __pycache__（避免缓存残留）

import os
import re
import difflib
from dataclasses import dataclass, field


# ---------------------------------------------------------------- 契约对象
@dataclass
class Artifact:
    """一次渲染的产物契约。**渲染器只准返回这个**，不再各返回各的类型。

    重构前五种返回形态并存：Document（docx）／str（md/html/svg）／Workbook（xlsx）／
    list[str]（pdf 多件）／None 或 ""（生成失败只说一句原因）。调用方要按类型分支判断，
    每加一种格式就得再改一次调度循环。收成一个对象后，调度只看 ext 与 payload：

      slug       交付物类型（tracked/report/…），与 SLUGS 同键
      ext        文件扩展名，不含点（docx/md/xlsx/html/pdf/pptx/svg/png/…）
      filename   完整文件名（outname() 产出，含审查人／轮次／时间戳）
      payload    Document 对象 / 文本 / bytes / Workbook，由对应写出器消费
      degraded   降级原因；非空表示「这件是降级产物」，须在文件名与文档属性两处外显
    """
    slug: str
    ext: str
    filename: str = ""
    payload: object = None
    degraded: str = ""

    @property
    def ok(self):
        """payload 为空＝这件没出（而非出了个空文件）。"""
        return self.payload is not None and self.payload != ""


@dataclass
class RenderCtx:
    """渲染上下文：把原先的模块级全局（REVIEWER/ROUND/TS/SOURCE/档位）收成显式对象。

    全局变量的毛病是「谁改的、什么时候改的」看不出来——report 类被挪到最后生成，
    就为了等 TIER_LEDGER 填满，这种时序耦合藏在全局里没人看得出来。收成对象后，
    渲染器只拿到自己该看的字段，改上下文必须显式传。
    """
    reviewer: str = ""
    round: str = "1"
    ts: str = ""
    source: str = "contract"
    # 当前正在写入的档位（不属于档位体系的类保持空串）
    tier: str = ""
    tier_reason: str = ""
    src_kind: str = ""
    # 全轮档位台账：slug → (tier, reason)；报告类注记由此读取
    tier_ledger: dict = field(default_factory=dict)

    def meta_line(self, slug, slugs=None):
        """md/html 顶部元信息行。与渲染器无关，故留在本层。"""
        name = (slugs or {}).get(slug, slug)
        return "> %s ｜ 审查人：%s ｜ 轮次：r%s" % (name, self.reviewer, self.round)


# ---------------------------------------------------------------- 基础访问
def clauses(spec):
    """条款列表。spec 缺 clauses 时返回空表而非报错——降级由各渲染器自行决定。"""
    return spec.get("clauses", [])


def title(spec):
    """文书标题。缺 name 时退化为「合同」，保证任何 spec 都能出件。"""
    return spec.get("name", "合同")


# ---------------------------------------------------------------- 报告各节（v3.55.0）
#
# 为什么有这一层（2026-12-08）
# ----------------------------------------------------------------------------
# 报告类（type 3）此前只渲染逐条意见四字段，规范第八节要求的十几个节（总体评估、
# 风险分布、让步分布、失衡画像、结构完整性、法律依据索引、让步策略与底线清单、
# 签否建议、判定留痕、上签前置清单）全靠 AI 另写一份完整 MD——docx 里却只有四字段，
# 同一份意见写两遍、两端还不一致。本函数把「能由数据算出的节」交脚本用现有引擎算，
# 「只能 AI 写的叙述节」收进 spec.sections，产出一份有序节列表，docx/md/html 三端共用。
#
# 分层：本层只产出「节标题 + 纯文本正文」，不碰 python-docx / html——符合 doc-ir 零渲染
# 依赖的约定。decision/imbalance 都是纯文本 E0 引擎，import 无副作用（有 __main__ 保护）。
#
# 降级铁律（对齐规范 4.8）：没数据也要出节并写明「为什么没算」——不许静默省节，
# 那等于把「可审计」悄悄换回「凭印象」。
_SECTION_ORDER = (
    ("overall", "一、总体评估"),
    ("risk_dist", "二、风险分布（法务轴）"),
    ("conc_dist", "三、让步分布（业务轴）"),
    ("imbalance", "四、失衡画像"),
    ("structure", "五、结构完整性"),
    ("legal_index", "六、法律依据索引"),
    ("concession", "七、让步策略与底线清单"),
    ("signoff", "八、签否建议"),
    ("trace", "九、判定留痕"),
    ("pre_sign", "十、上签前置清单"),
)
# 叙述节：只能 AI 写，从 spec.sections 读（脚本不代笔、不臆造）
_NARRATIVE_KEYS = {"overall", "structure", "legal_index", "concession", "pre_sign"}
_FIXED_DECL = "让步档为建议值，须业务确认后方可作为谈判口径。"
_TWO_AXES = "两轴分别回答什么：法务轴（风险分布）答「这条法律上多危险」，业务轴（让步分布）答「这条谈判决上能退到哪」——两者并列，不折中。"


def _report_engines():
    """惰性加载两个纯文本引擎；任一缺失返回 None，对应节走降级文案。"""
    try:
        import decision as _dec
    except Exception:
        _dec = None
    try:
        import imbalance as _imb
    except Exception:
        _imb = None
    return _dec, _imb


# 逐条意见之前的节（规范：总体评估→分布→画像→结构完整性→【逐条分析】→…）
_PRE_CLAUSE_KEYS = {"overall", "risk_dist", "conc_dist", "imbalance", "structure"}


def report_sections(spec, ctx=None):
    """产出报告各节的 [(key, 标题, 正文)] 列表（docx/md/html 三端共用同一份）。

    返回三元组而非二元组，是为让渲染器按 key 把节插到逐条意见的正确位置
    （前五节在逐条分析之前，后五节＋固定声明之后）——规范第八节的固定顺序。

    数据来源两类：
      · 能算的（风险/让步分布、失衡画像、签否、判定留痕）——调 decision/imbalance；
      · 叙述的（总体评估、结构完整性、法律依据索引、让步策略清单、上签前置清单）
        ——读 spec.sections[key]，AI 填什么就印什么，脚本不代笔。
    无数据时对应节写明原因，不静默省略。
    """
    spec = spec if isinstance(spec, dict) else {}
    sections = spec.get("sections") if isinstance(spec.get("sections"), dict) else {}
    cs = [c for c in clauses(spec) if isinstance(c, dict)]
    dec, imb = _report_engines()

    # 判定结果：spec.items 非空才算（与 fast.py finish 的判定口径一致）
    verdict, v_reason = None, ""
    items = spec.get("items") if isinstance(spec.get("items"), list) else []
    if dec and items:
        try:
            verdict = dec.judge_all(items, dec.load_rules(), dec.load_profile())
        except Exception as e:                        # noqa: BLE001
            v_reason = "判定器执行失败：%s" % e
    elif not items:
        v_reason = "本轮未提供 items（判定输入），按 4.1-4.6 人工判——判定分布、签否、留痕三节据此降级。"
    elif not dec:
        v_reason = "本版无判定器（纯文本环境），按 4.1-4.6 人工执行。"

    def _narr(key):
        v = sections.get(key)
        return (v or "").strip() if isinstance(v, str) else ""

    out = []
    for key, heading in _SECTION_ORDER:
        if key == "overall":
            body = _narr("overall") or "（本次未填总体评估叙述。）"
        elif key == "risk_dist":
            tally = {"高": 0, "中": 0, "低": 0}
            for c in cs:
                rt = (c.get("rating") or "").strip()
                star = rt.count("★")
                lvl = "高" if star >= 3 else ("中" if star == 2 else ("低" if star == 1 else ""))
                if lvl:
                    tally[lvl] += 1
            body = "★★★ 高：%d 条｜★★ 中：%d 条｜★ 低：%d 条（法务轴，逐条评级取自意见表）" % (
                tally["高"], tally["中"], tally["低"])
        elif key == "conc_dist":
            s = (verdict or {}).get("summary") or {}
            if verdict:
                body = ("⛔ 红线：%d｜不可让·商业：%d｜有条件让：%d｜可让：%d（业务轴，判定器输出）"
                        % (s.get("redline", 0), s.get("commercial", 0),
                           s.get("conditional", 0), s.get("free", 0)))
            else:
                body = "（未调判定器，让步分布未自动统计。）" + (" " + v_reason if v_reason else "")
        elif key == "imbalance":
            side = (spec.get("side") or "").strip()
            if imb and side and cs:
                rows = [{"level": (c.get("rating") or "").strip(),
                         "against": bool(c.get("against_me") or c.get("against")),
                         "dim": (c.get("dim") or "其他").strip(),
                         "clause": (c.get("heading") or "").strip(),
                         "text": (c.get("comment") or "").strip()} for c in cs]
                if any(r["level"] in ("★", "★★", "★★★") for r in rows):
                    try:
                        res = imb.judge(rows, side)
                        body = imb.render(res, "md")
                    except Exception as e:            # noqa: BLE001
                        body = "（失衡画像计算失败：%s）" % e
                else:
                    body = "（意见表无星级评级，失衡画像无输入——请在 clauses[] 给 rating。）"
            else:
                why = "未指定我方立场（side）" if not side else ("无条款数据" if not cs else "失衡引擎不可用")
                body = "（失衡画像未算：%s。同一份合同我方是甲方还是乙方结论相反，立场未定时不印偏向判断。）" % why
        elif key == "structure":
            body = _narr("structure") or "（本次未填结构完整性叙述。）"
        elif key == "legal_index":
            body = _narr("legal_index") or "（本次未填法律依据索引。）"
        elif key == "concession":
            body = _narr("concession") or ("（本次未填让步策略与底线清单。）" if not verdict
                                          else _concession_from_verdict(verdict))
        elif key == "signoff":
            s = (verdict or {}).get("summary") or {}
            if verdict:
                body = s.get("signoff") or "不触发签否"
                for it in (verdict.get("items") or []):
                    so = it.get("signoff") or {}
                    if so.get("trigger"):
                        exits = so.get("exits") or []
                        body += "\n· 出口：" + "；".join("%s %s" % (e.get("id", ""), e.get("name", ""))
                                                       for e in exits[:3])
                        break
            else:
                body = "（未调判定器，签否未自动判定。）" + (" " + v_reason if v_reason else "")
        elif key == "trace":
            its = (verdict or {}).get("items") or []
            if its:
                lines = ["逐条判定留痕（判定器输出）："]
                for i, it in enumerate(its, 1):
                    lines.append("%d. %s：判定链第 %s 层（%s）｜依据类型 %s｜依据 %s｜需业务确认 %s"
                                 % (i, it.get("clause") or "第%d条" % i,
                                    it.get("chain_step", "—"), it.get("chain_name", "—"),
                                    it.get("basis_type", "—"), it.get("evidence") or "—",
                                    "、".join(it.get("need_confirm") or []) or "无"))
                body = "\n".join(lines)
            else:
                body = ("未调判定器——判定留痕节按 4.8 人工执行，AI 须在此逐条写"
                        "「判定链走第几层／依据类型／命中判据／需业务确认」。"
                        + (" " + v_reason if v_reason else ""))
        elif key == "pre_sign":
            body = _narr("pre_sign") or "（本次未填上签前置清单。）"
        else:
            body = ""
        out.append((key, heading, body.strip()))

    # 固定声明：两轴口径 + 让步建议值（规范强制，脚本统一附在末节，AI 不必重复写）
    out.append(("decl", "固定声明", _TWO_AXES + "\n" + _FIXED_DECL))
    return out


def _concession_from_verdict(verdict):
    """从判定器结果拼让步策略清单（AI 未填 spec.sections.concession 时的兜底）。"""
    lines = []
    for it in (verdict.get("items") or []):
        if it.get("redline"):
            lines.append("⛔ 红线｜%s：%s（破线后果：不签）"
                         % (it.get("clause") or "—", it.get("notes") or "见逐条意见"))
        elif it.get("concession") == "commercial":
            lines.append("不可让·商业｜%s：须业务更高层级决策" % (it.get("clause") or "—"))
        elif it.get("concession") == "conditional":
            lines.append("有条件让｜%s：%s" % (it.get("clause") or "—",
                                             "；".join(it.get("need_confirm") or []) or "见逐条意见"))
        else:
            lines.append("可让｜%s：可作谈判筹码" % (it.get("clause") or "—"))
    return "\n".join(lines) if lines else "（判定器未产出让步明细。）"


def original_text(spec):
    """原文全文（原文照录版／原文脱敏版用）。缺 original_text 时由条款拼出。"""
    t = spec.get("original_text") or ""
    if not t and clauses(spec):
        t = "\n".join((c.get("heading", "") + "\n" + (c.get("original") or "")).strip()
                      for c in clauses(spec))
    return t


# 第 10 类「模板版」：撰写合同模板与转模板两条链路共用
# spec.template 结构（全部可选，缺哪一项就少哪一节，不会报错）：
#   {"name": "模板名称",
#    "placeholders": [{"name": "{{甲方全称}}", "meaning": "…", "example": "…", "required": true}],
#    "body": "模板正文全文（含占位符）",
#    "optional": [{"name": "竞业限制", "scene": "…", "advice": "…"}],
#    "notes": "使用须知"}
def template_spec(spec):
    """读 spec.template；缺省时退化为「用条款拼一份骨架」，保证任何 spec 都能出件。"""
    t = spec.get("template")
    t = t if isinstance(t, dict) else {}
    body = (t.get("body") or "").strip()
    if not body and clauses(spec):
        parts = []
        for c in clauses(spec):
            h = (c.get("heading") or "").strip()
            b = (c.get("revised") or c.get("original") or "").strip()
            parts.append((h + "\n" + b) if h else b)
        body = "\n\n".join([p for p in parts if p.strip()])
    return {"name": (t.get("name") or "").strip(),
            "placeholders": [p for p in (t.get("placeholders") or []) if isinstance(p, dict)],
            "body": body,
            "optional": [o for o in (t.get("optional") or []) if isinstance(o, dict)],
            "notes": (t.get("notes") or "").strip(),
            # v3.34.0：《转模板溯源说明》的数据源。缺该段＝撰写模板链路（本来就没有源件），
            # 出件时不硬造一节；有该段才出，且逐项照录、不替使用者补写。
            "provenance": t.get("provenance") if isinstance(t.get("provenance"), dict) else {}}


def template_name(spec):
    return template_spec(spec)["name"] or (title(spec) + "（模板版）")


# ---------------------------------------------------------------- 细粒度修订（v3.47.15 归集保真修订引擎）
# 句读对齐＋块内字符级细分的 diff 原语已**逐字迁入** scripts/revision-engine.py
# （第 37 号引擎：保真修订）——保真修订机制从此单一真源；本层 re-export 维持
# 既有 API（format-engine 经 doc_ir 引用不变）。算法未动，行为不变。
#
# 引擎自引导：本文件可能经 make-docx 的 _load_engine 链加载（引擎已注册则跳过），
# 也可能被 format-engine 独立引导（此处自注册兜底）。载入方式同 make-docx.py 的
# _load_engine（连字符脚本须按下划线名注册进 sys.modules，坑见 make-docx.py 注释①②③）。
import importlib.util as _ilu
from importlib.machinery import SourceFileLoader as _SFL

if "revision_engine" not in _sys.modules:
    _de_lob = _SFL("revision_engine", os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "revision-engine.py"))
    _de_mod = _ilu.module_from_spec(
        _ilu.spec_from_loader("revision_engine", _de_lob))
    _sys.modules["revision_engine"] = _de_mod
    _de_lob.exec_module(_de_mod)

from revision_engine import inline_diff, md_diff_text   # noqa: E402  re-export 供下游

# ---------------------------------------------------------------- 差异台账
# 文件比对报告：变更内容命中以下词时，提示"涉实质条款、建议复核"
DIFF_KEY_TERMS = ["赔偿", "责任", "违约金", "定金", "付款", "支付", "价款", "价格", "税率", "发票",
                  "期限", "交付", "验收", "质量", "管辖", "仲裁", "诉讼", "保密", "知识产权",
                  "数据", "个人信息", "解除", "终止", "担保", "保证", "质保金", "转让", "独家"]
DIFF_HEADERS = ["序号", "差异定位", "变更类型", "相似度", "旧版内容", "新版内容", "影响提示"]
DIFF_KEYS = ("no", "loc", "kind", "sim", "old", "new", "hint")


def _cmp_texts(spec):
    c = spec.get("compare") or {}
    a = c.get("a_text") or spec.get("compare_a_text") or ""
    b = c.get("b_text") or spec.get("compare_b_text") or ""
    la = c.get("a_label") or spec.get("compare_a_label") or "旧版"
    lb = c.get("b_label") or spec.get("compare_b_label") or "新版"
    return a, b, la, lb


def _diff_hint(text):
    hits = [k for k in DIFF_KEY_TERMS if k in (text or "")]
    return ("涉实质条款（%s），建议复核" % "、".join(hits[:4])) if hits else "建议核对上下文"


def _sim(a, b):
    if not a or not b:
        return ""
    return "%.0f%%" % (difflib.SequenceMatcher(None, a, b).ratio() * 100)


def _drow(no, kind, loc, old, new):
    old = (old or "").strip(); new = (new or "").strip()
    return {"no": str(no), "loc": loc, "kind": kind, "sim": _sim(old, new),
            "old": old or "—", "new": new or "—", "hint": _diff_hint(old + new)}


def _pair_replace(al, bl, i1, i2, j1, j2, thr=0.55):
    """替换块内按相似度配对：≥阈值视为「修改」，配不上的分别记为「删除」/「新增」。

    解决逐行比对把整段无完全相同行的文本并成一条「修改」的问题——
    合同文本常整段改写，需拆成可逐条核对的差异项。
    """
    news = list(range(j1, j2)); used = set(); pairs = []
    for oi in range(i1, i2):
        best, br = None, thr
        for nj in news:
            if nj in used:
                continue
            r = difflib.SequenceMatcher(None, al[oi], bl[nj]).ratio()
            if r >= br:
                best, br = nj, r
        if best is None:
            pairs.append((oi, None))
        else:
            used.add(best); pairs.append((oi, best))
    for nj in news:
        if nj not in used:
            pairs.append((None, nj))
    pairs.sort(key=lambda p: (p[0] if p[0] is not None else 10 ** 9,
                              p[1] if p[1] is not None else 10 ** 9))
    return pairs


def diff_rows(spec):
    """差异台账。返回 (rows, note)；rows 项含 no/loc/kind/sim/old/new/hint。

    优先按两份全文（spec.compare.a_text/b_text）逐行比对；
    未提供全文时降级为条款级变更台账（原文 ↔ 修改后），保证该类型始终可产出。
    """
    a, b, la, lb = _cmp_texts(spec)
    rows = []
    if a.strip() or b.strip():
        al, bl = a.splitlines(), b.splitlines()
        sm = difflib.SequenceMatcher(None, al, bl)
        n = 0
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == "equal":
                continue
            if tag == "insert":
                for j in range(j1, j2):
                    n += 1; rows.append(_drow(n, "新增", f"{lb} 第 {j + 1} 行", "", bl[j]))
            elif tag == "delete":
                for i in range(i1, i2):
                    n += 1; rows.append(_drow(n, "删除", f"{la} 第 {i + 1} 行", al[i], ""))
            else:
                for oi, nj in _pair_replace(al, bl, i1, i2, j1, j2):
                    n += 1
                    if oi is None:
                        rows.append(_drow(n, "新增", f"{lb} 第 {nj + 1} 行", "", bl[nj]))
                    elif nj is None:
                        rows.append(_drow(n, "删除", f"{la} 第 {oi + 1} 行", al[oi], ""))
                    else:
                        rows.append(_drow(n, "修改",
                                          f"{la} 第 {oi + 1} 行 → {lb} 第 {nj + 1} 行",
                                          al[oi], bl[nj]))
        note = "数据来源：%s ↔ %s 全文逐行比对（difflib），共 %d 处差异。" % (la, lb, len(rows))
        if not rows:
            note += "两版文本经逐行比对无差异。"
        return rows, note
    for i, c in enumerate(clauses(spec), 1):
        o = (c.get("original") or "").strip(); v = (c.get("revised") or "").strip()
        if not o and not v:
            continue
        kind = "新增" if not o else ("删除" if not v else ("未变更" if o == v else "修改"))
        row = _drow(i, kind, c.get("heading") or "第 %d 条" % i, o, v)
        if kind == "未变更":
            row["hint"] = "无需处理"
        rows.append(row)
    return rows, "数据来源：未提供两份全文，已按条款级（原文 ↔ 修改后）生成变更台账。"


# ---------------------------------------------------------------- 思维导图树
# 覆盖集见各渲染器的 MINDMAP_TYPES；原稿操作件不出导图（内容是逐句 diff，压成节点丢信息）。
# **数据结构单一真源**：HTML／PNG／SVG／PDF／OPML／MD 大纲各渲染器共用同一棵树，
# 不许各写一套（铁律第 12 条：一物多件须单一真源）。

def _mm_clip(s, limit=24):
    """节点文字 ≤limit 字截断（SKILL 第二十一节「一行以内」口径）；数值段不截（数字节点照录数值）。"""
    s = re.sub(r"<[^>]+>", "", s or "").strip().replace("\n", " ")
    if len(s) <= limit:
        return s
    m = re.match(r"^(.{0,%d}?)(\d[\d,.%%％]*)\s*(.*)$" % (limit - 6), s)
    if m and m.group(2) and len(m.group(3)) > 4:
        return m.group(1) + m.group(2) + "…"
    return s[:limit] + "…"


def mm_tree(slug, spec):
    """→ (root_label, [node])；node = {"text": str, "children": [node]}。层级固定 3 层（根/枝/叶）。"""
    if slug in ("report", "reportc"):
        root = spec.get("report_title", "文档合规审查意见报告")
        nodes = []
        for i, c in enumerate(clauses(spec), 1):
            leaf = []
            for k, lab in (("comment", "风险"), ("basis", "依据"), ("revised", "建议")):
                v = (c.get(k) or "").strip()
                if v:
                    leaf.append({"text": "%s：%s" % (lab, _mm_clip(v, 22)), "children": []})
            nodes.append({"text": "%d. %s %s" % (i, _mm_clip(c.get("heading") or "条款"),
                                                 c.get("rating") or ""),
                          "children": leaf})
        return root, nodes
    if slug == "diff":
        rows, note = diff_rows(spec)
        root = title(spec) + "（文件比对）"
        nodes = [{"text": "%s %s" % (r.get("loc") or ("差异" + str(r.get("no") or "")),
                                     _mm_clip(r.get("kind") or "", 10)),
                  "children": [{"text": "%s：%s" % (lab, _mm_clip(r.get(k) or "", 22)), "children": []}
                               for k, lab in (("old", "原文"), ("new", "对方稿"), ("hint", "提示"))
                               if (r.get(k) or "").strip()]}
                 for r in rows]
        return root, nodes
    if slug == "compare":
        root = title(spec) + "（新旧比对）"
        nodes = [{"text": _mm_clip(c.get("heading") or "条款"), "children": [
                    {"text": "原文：" + _mm_clip(c.get("original") or "—", 22), "children": []},
                    {"text": "修改后：" + _mm_clip(c.get("revised") or "—", 22), "children": []}]}
                 for c in clauses(spec)]
        return root, nodes
    if slug == "template":
        t = template_spec(spec)
        root = template_name(spec)
        nodes = [{"text": "占位符（%d）" % len(t["placeholders"]),
                  "children": [{"text": _mm_clip(p.get("name", "")) + ("（必填）" if p.get("required") else ""), "children": []}
                               for p in t["placeholders"][:12]]},
                 {"text": "可选条款（%d）" % len(t["optional"]),
                  "children": [{"text": _mm_clip(o.get("name") or "可选条款"), "children": []}
                               for o in t["optional"][:12]]},
                 {"text": "使用须知", "children": ([{"text": _mm_clip(t["notes"], 40), "children": []}]
                                                  if t["notes"] else [])}]
        return root, nodes
    return "", []
