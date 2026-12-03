#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# net-tier: E0  接触文档内容 → 绝对离线，不得引入任何网络库
"""
判定器（decision.py）—— 双维度判定的唯一实现
==================================================================
把 `core/04-decision-rules.json`（判据库）与 `private/decision-profile.md`（企业口径）
装成一个**纯函数**：同一输入永远同一输出，每条结论都能指出**走了三层判定链的哪一步、
依据是法条还是使用者原话**。

为什么要有它（2026-12-03）：
  在此之前，第四节的判据全写在 SKILL.md 的 170 行自然语言里，每次由模型重读执行。
  三个后果：① **不稳定**——同一份合同跑两次，红线数量可能不同；② **不可配**——企业
  内控只能靠使用者口头说一遍，下次换人又要说一遍；③ **不可审**——报告只说「这是红线」，
  不说走了哪一步、凭什么，法务复核得自己重新推一遍。
  本脚本买到的不是「更准」，是 **可复现** 与 **可审计** 这两件事。

分工（三层，不许混）：
  LLM 抽取（条款类型 + 关键数值 + 措辞模态）
     ↓
  本脚本判定（纯函数，可复现，出依据链）      ← 只在这一层
     ↓
  LLM 表述（按 4.6 底线表写成建议话术）
  **抽取错了，判定只会把错误判得更整齐**——本脚本不弥补抽取质量。

用法：
  python decision.py --input case.json                 # 判定一个/一批条款，出 verdict.json
  python decision.py --input case.json --out v.json    # 指定输出
  python decision.py --self-test                       # 内置 16 组正反例
  python decision.py --regress                         # 与 core/_decision-cases.json 逐案比对
  python decision.py --dump-rules                      # 打印判据库摘要
  python decision.py --dump-profile                    # 打印解析到的企业口径

  python decision.py --input -                        # 从 stdin 读（管道用）

红线（本脚本不得越过的五条）：
  1. **不改风险档**：企业口径只能收紧让步轴与增补红线，风险档由法务客观判，配置里写该字段即报错。
  2. **不猜**：「企业大概不会接受」这类推测一律不落红线——判不出依据就降「有条件让」。
  3. **不许宽**：企业底线宽于判据库默认值 → 报 violation，不静默采用。
  4. **不静默降级**：判据库缺失/损坏 → 退出码 2 并说明；profile 缺失才是可跳过的（未启用私有库）。
  5. **不双份**：`check.py::combo_check` 转调本脚本的 `grid_check`，判据只有这一处实现。

退出码：0=正常（含「判定完成但有 violation」）；1=自测/回归失败；2=输入或判据库错误。
"""
import sys as _sys

try:
    _sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    _sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass
_sys.dont_write_bytecode = True

import os
import re
import json
import argparse

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RULES_PATH = os.path.join(ROOT, "core", "04-decision-rules.json")
PROFILE_PATH = os.path.join(ROOT, "private", "decision-profile.md")
CASES_PATH = os.path.join(ROOT, "core", "_decision-cases.json")

# ── 值域规范化：中文（报告口径）↔ 英文（JSON 键），两套都收，出口一律英文 ─────────
RISK_ALIAS = {
    "high": "high", "mid": "mid", "low": "low",
    "高": "high", "高风险": "high",
    "中": "mid", "中风险": "mid",
    "低": "low", "低风险": "low",
}
RISK_CN = {"high": "高", "mid": "中", "low": "低"}

CONC_ALIAS = {
    "redline": "redline", "commercial": "commercial",
    "conditional": "conditional", "free": "free", "no_go": "no_go",
    "红线": "redline", "不可让·商业": "commercial", "不可让商业": "commercial",
    "不可让": "commercial",          # 裸「不可让」= 未明示不签后果 → 4.3 判据式归商业不可让
    "有条件让": "conditional", "可让": "free",
}
CONC_CN = {"redline": "红线", "commercial": "不可让·商业",
           "conditional": "有条件让", "free": "可让", "no_go": "不可让"}

BASIS_CN_INTERNAL = "内控明示"
BASIS_CN_OTHER = "其他"


def norm_risk(v):
    k = (v or "").strip()
    if k not in RISK_ALIAS:
        raise ValueError("风险档取值非法：%r（只收 高/中/低 或 high/mid/low）" % v)
    return RISK_ALIAS[k]


def norm_conc(v):
    k = (v or "").strip()
    if k not in CONC_ALIAS:
        raise ValueError("让步档取值非法：%r（只收 红线/不可让·商业/不可让/有条件让/可让）" % v)
    return CONC_ALIAS[k]


def _norm_a(v):
    """A 码规范化。非法值一律当「无 A 依据」——但要把话说明白，不许静默吞。"""
    s = (v or "").strip().upper()
    if not s:
        return None
    return s if re.fullmatch(r"A[1-5]", s) else None


# ── 判据库加载 ──────────────────────────────────────────────────────────
def load_rules(path=None):
    p = path or RULES_PATH
    if not os.path.exists(p):
        raise SystemExit("[E] 判据库缺失：%s\n    判据库是判定真源，缺了不许静默降级——请还原后再跑。" % p)
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
    except Exception as e:
        raise SystemExit("[E] 判据库解析失败：%s（%s）" % (p, e))
    for key in ("meta", "risk_levels", "concession_levels", "redline", "grid_constraints",
                "signoff", "baseline_tables", "report_trace"):
        if key not in d:
            raise SystemExit("[E] 判据库结构不完整，缺字段 `%s`：%s" % (key, p))
    return d


def rules_by_a(rules):
    return {x["id"]: x for x in rules["redline"]["a_list"]}


# ── 企业口径（profile）解析 ─────────────────────────────────────────────
FORBIDDEN_PROFILE_FIELDS = ("风险档", "风险等级", "评级", "risk")


def _md_tables(md):
    """按 `## ` 分节解析 md 表格 → [(节标题, [行 dict...]), ...]。"""
    res, cur, header, rows = [], "", None, []

    def flush():
        if header and rows:
            res.append((cur, list(rows)))

    for raw in md.splitlines():
        line = raw.strip()
        if line.startswith("## "):
            flush()
            cur, header, rows = line[3:].strip(), None, []
            continue
        if not line.startswith("|"):
            if header and rows:
                flush()
                header, rows = None, []
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if header is None:
            header = cells
            continue
        if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            continue
        if len(cells) < len(header):
            cells += [""] * (len(header) - len(cells))
        rows.append(dict(zip(header, cells)))
    flush()
    return res


def load_profile(path=None):
    """读企业口径。**文件不存在是正常态**（未启用私有库），返回空口径并标记 enabled=False。"""
    p = path or PROFILE_PATH
    prof = {"enabled": False, "path": p, "redlines": [], "floors": {},
            "owner": "", "last_revised": "", "warnings": []}
    if not os.path.exists(p):
        return prof
    with open(p, encoding="utf-8") as f:
        md = f.read()
    prof["enabled"] = True

    m = re.search(r"^---\n(.*?)\n---", md, re.S)
    if m:
        for line in m.group(1).splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                k, v = k.strip(), v.strip()
                if k in ("owner", "last_revised"):
                    prof[k] = v
                if k in FORBIDDEN_PROFILE_FIELDS:
                    raise SystemExit(
                        "[E] 企业口径里出现 `%s` 字段：风险档按法条与文本事实客观判，**企业口径不得改写**"
                        "（可改的只有让步轴底线与红线增补）。见 core/04-decision-rules.json 的 meta.tunable。" % k)

    for sec, rows in _md_tables(md):
        if "红线" in sec:
            for r in rows:
                rid = (r.get("ID") or "").strip()
                trig = (r.get("触发关键词") or r.get("触发条件") or "").strip()
                if not rid or not trig:
                    continue
                prof["redlines"].append({
                    "id": rid,
                    "trigger": trig,
                    "basis": (r.get("依据说明") or "").strip(),
                })
        elif "让步" in sec or "底线" in sec:
            for r in rows:
                item = (r.get("项") or "").strip()
                if not item:
                    continue
                prof["floors"][item] = {
                    "value": (r.get("企业底线") or "").strip(),
                    "note": (r.get("说明") or "").strip(),
                }
    # 文件在、却一条都没解析到 → 多半是表头被改了名（改了名不会报错，只会静默走默认值）
    if not prof["redlines"] and not prof["floors"]:
        prof["warnings"].append(
            "口径文件存在，却没解析到任何红线或底线条目——请核对表头是否仍为"
            "「ID | 触发关键词 | 依据说明」与「项 | 企业底线 | 说明」（改了名不会报错，只会静默走默认值）")
    return prof


def _match_profile_redline(text, profile):
    """命中的企业红线项。**只在文本真的出现关键词时命中**，不做语义猜测。"""
    for r in profile.get("redlines", []):
        keys = [k.strip() for k in re.split(r"[／/、,，|]", r["trigger"]) if k.strip()]
        if any(k in text for k in keys):
            return r
    return None


# ── 数值宽窄校验（企业底线只能更严，不许更宽）──────────────────────────
_NUM_RE = re.compile(r"(\d+(?:\.\d+)?)")


def _nums(s):
    return [float(x) for x in _NUM_RE.findall(s or "")]


def loosen_check(default_str, profile_str, direction):
    """企业底线是否宽于默认。返回 None=合法，字符串=违规原因。

    **解析不出数值也算违规**：数值型底线填「不设上限」「三成」这类文本时，原版直接 `return None`
    当合法，等于给了企业一条绕过校验的路——预付款填「不设上限」就能过（独立审查第 3 条）。
    文本型（direction="text"）无法机械比，交上层挂「须人工确认」，不在此判。
    """
    if direction == "text":
        return None
    d, p = _nums(default_str), _nums(profile_str)
    if not d:
        return None                      # 默认值本身没有数值，无从比较（判据库有误时才可能）
    if not p:
        return ("企业底线「%s」解析不出数值——%s 型底线须填数值（如「20%%」「5%%–8%%」「3 年」），"
                "否则无法证明严于默认「%s」" % (profile_str, direction, default_str))
    if direction == "max":
        if max(p) > max(d):
            return "企业底线「%s」宽于判据库默认「%s」（max 型：数值越小越严）" % (
                profile_str, default_str)
    elif direction == "min":
        if min(p) < min(d):
            return "企业底线「%s」宽于判据库默认「%s」（min 型：数值越大越严）" % (
                profile_str, default_str)
    elif direction == "range":
        # range 型：上下限都不得放宽（原版只比上限，「3%–10%」相对默认「5%–10%」判合法）
        if min(p) < min(d) or max(p) > max(d):
            return ("企业底线「%s」宽于判据库默认「%s」（range 型：上下限都不得放宽）"
                    % (profile_str, default_str))
    return None


def _find_case(rules, item):
    """定位本条对应哪一项让步底线（K1–K10）。先认显式 profile_key，再认条款类型名。"""
    cases = rules["baseline_tables"]["conditional_cases"]
    key = (item.get("profile_key") or "").strip().upper()
    if key:
        for c in cases:
            if c["id"] == key:
                return c
    text = item.get("text") or ""
    name = (item.get("clause_type") or "").strip()
    for c in cases:
        if name and name == c["item"]:
            return c
        if c["item"] in text:
            return c
    return None


# ── 九格组合校验（唯一实现；check.py::combo_check 转调此处）──────────────
def grid_check(risk, basis, concession, boundary="", user_quote=""):
    """SKILL.md 4.4「九格组合一致性校验」的可执行判据。

    risk      : "高" / "中" / "低"（法务轴，也收 high/mid/low）
    basis     : "A1".."A5" / "内控明示" / "其他"（法律依据来源）
    concession: "红线" / "不可让·商业" / "不可让" / "有条件让" / "可让"（业务轴）
    boundary  : 三段式让步边界文本
    user_quote: 使用者原话（内控红线须原文引用）
    返回 None 表示组合合法；返回字符串说明违规原因。

    **与 check.py::combo_check 同签名同语义**——那边已改为转调本函数，判据只有一份。
    """
    r = norm_risk(risk)
    c = norm_conc(concession)
    b = (basis or "").strip()
    legal = bool(re.fullmatch(r"A[1-5]", b.upper()))

    # ① 风险高 × A1–A5 法定强制：锁配红线，禁降格
    if r == "high" and legal and c != "redline":
        return ("风险高且依据属 A1–A5 法定强制，让步档必须锁配「红线」；"
                "判成「%s」等于把无效条款降格成可放行的商业底线" % concession)
    # ② 风险低 × 不可让：只认使用者原话明示
    if r == "low" and c in ("redline", "commercial") and not (user_quote or "").strip():
        return "风险低却判为不可让，须原文引用使用者明示的内控口径；AI 不得臆测"
    # ③ 风险高 × 可让：必须写明换什么对价
    if r == "high" and c == "free":
        if not any(k in (boundary or "") for k in ("换", "对价")):
            return "风险高却判为「可让」，让步边界须写明「换什么对价」，不得无偿让步"
    # ④ 红线项：破线后果必须是「不签／退出」
    if c == "redline" and "不签" not in (boundary or "") and "退出" not in (boundary or ""):
        return "红线项的让步边界须写明破线后果「不签／退出交易」"
    return None


# ── 判定主体 ────────────────────────────────────────────────────────────
BAN_QUOTE_WORDS = ("不得", "禁止", "不允许", "绝不", "不能", "必须", "一律", "概不", "硬性", "不接受")


def _quote_supports_redline(quote, text):
    """使用者原话是否足以支撑红线。两道任一即可：① 原话本身带禁令语义；② 与条款文本有 ≥3 字实质重叠。

    **为什么不能只判「非空」**：v3.50.0 首版见 `user_quote` 非空就抬红线，「客户希望尽快签」
    这种纯商务话也能把普通条款抬成红线（独立审查第 7 条）。原话必须与条款相关，或本身就是禁令。
    """
    q = (quote or "").strip()
    if not q:
        return False
    if any(w in q for w in BAN_QUOTE_WORDS):
        return True
    qs = re.sub(r"\W", "", q)
    ts = re.sub(r"\W", "", text or "")
    return any(qs[k:k + 3] in ts for k in range(max(0, len(qs) - 2)))


def judge(item, rules=None, profile=None):
    """判定单条。返回 dict（含判定档、判定链位置、依据链、违规项、需业务确认项、签否）。

    `item` 字段（LLM 抽取结果，多填无害、少填会进 need_confirm）：
      clause              条款号，如 "9.2"
      text                条款原文
      clause_type         条款类型名（如「违约金」「管辖」），用于匹配让步底线项
      risk                high/mid/low（按 4.1，由 LLM 判）
      a_code              A1–A5（属法定强制时填）
      retreat_plan        使用者给的退让方案（空=未给）
      retreat_floor       退让链条末端底线文本（空=未给）
      retreat_floor_a_code  末端底线触哪条 A（**显式标注；不填即视为未触**——不从文本猜）
      user_quote          使用者原话（内控口径 / 「守不住就不签」）
      user_statement      使用者原话（另一字段名，兼容）
      explicit_no_sign    bool，使用者是否明示「守不住就不签」
      concession_hint     抽取侧初判让步档（参与判定：判出「不可让」而依据不足时落商业不可让）
      consequence         "不签" / "升级决策" / ""
      consideration       「换 Y」（可让时的对价）
      boundary            三段式边界文本
      profile_key         企业口径项号（K1–K10）
    """
    rules = rules if rules is not None else load_rules()
    profile = profile or {"enabled": False, "redlines": [], "floors": {}}

    evidence, violations, need_confirm, applied, notes = [], [], [], [], []

    risk = norm_risk(item.get("risk"))
    text = item.get("text") or ""
    a_code = _norm_a(item.get("a_code"))
    if item.get("a_code") and not a_code:
        notes.append("a_code「%s」不是合法 A 码（只收 A1–A5），按无 A 依据处理" % item.get("a_code"))
    retreat = (item.get("retreat_plan") or "").strip()
    floor = (item.get("retreat_floor") or "").strip()
    quote = (item.get("user_quote") or "").strip()
    boundary = (item.get("boundary") or "").strip()
    consideration = (item.get("consideration") or "").strip()
    consequence = (item.get("consequence") or "").strip()
    no_sign = (bool(item.get("explicit_no_sign"))
               or "守不住就不签" in (item.get("user_statement") or "")
               or "守不住就不签" in quote)

    hint_raw = (item.get("concession_hint") or "").strip()
    hint = None
    if hint_raw:
        try:
            hint = norm_conc(hint_raw)
        except ValueError:
            violations.append("concession_hint「%s」不是合法让步档" % hint_raw)

    a_map = rules_by_a(rules)
    # 禁令词 = 正文所列 ＋ 其一般化写法（「不得」）；后者只影响走第几层，不直接定红线
    ban_words = (rules["redline"]["modality_ban"]["words"]
                 + rules["redline"]["modality_ban"].get("generalized", []))
    num_words = rules["redline"]["modality_numeric"]["words"]
    ban_hit = [w for w in ban_words if w in text]
    num_hit = [w for w in num_words if w in text]
    # 数值／偏好式 = 命中量化界限词，或「数字 ＋ 量化单位」。**不认裸「应」**——
    # 「应赔偿一切损失」是义务、不是数值偏好，按「应」判会把大批条款误判到第 2 层。
    if not num_hit and re.search(r"\d", text):
        num_hit = [u for u in (rules["redline"]["modality_numeric"].get("quantifier_units") or [])
                   if u in text]
    prof_hit = _match_profile_redline(text, profile)
    floor_prof = _match_profile_redline(floor, profile) if floor else None
    quote_ok = _quote_supports_redline(quote, text)

    # ── 三层判定链（依次判，全部机械）──────────────────────────────────
    a_eff = None          # 退让后**仍然成立**的 A 依据——basis 只认它，不认原条款的 a_code
    if retreat:
        step, chain_name = 1, "退让路径优先"
        evidence.append("使用者给了退让方案「%s」→ 该规定是谈判锚点，整条落「有条件让」" % retreat)
        floor_a = _norm_a(item.get("retreat_floor_a_code"))
        if floor_a:
            conc, a_eff = "redline", floor_a
            evidence.append("退让链条末端底线触 %s（%s，抽取侧显式标注 retreat_floor_a_code）"
                            "——红线判定只作用于底线，此处触线" % (floor_a, a_map[floor_a]["basis"]))
        elif floor_prof:
            conc = "redline"
            evidence.append("退让链条末端底线命中企业口径红线「%s」（触发：%s）"
                            % (floor_prof["id"], floor_prof["trigger"]))
            applied.append(floor_prof["id"])
        else:
            conc = "conditional"
            evidence.append("末端底线未标注触 A1–A5、也未命中企业红线，整条落「有条件让」")
            if a_code:
                evidence.append("原条款依据属 %s，但既已给出退让路径，红线判定只作用于末端底线" % a_code)
            need_confirm.append("退让末端底线是否触 A1–A5 须人工核——判定器不从文本猜"
                                "（曾把「本条款无效时按法定标准执行」误判为触 A）")
        if not floor:
            need_confirm.append("已给退让路径但未写末端底线：红线判定无从作用于底线，须补「能退到哪」")

    elif a_code:
        step, chain_name = 2, "没给退让路径 → 看措辞模态"
        conc, a_eff = "redline", a_code
        evidence.append("依据属 %s（%s）——法定强制，属默认入口、无需谁明说"
                        % (a_code, a_map[a_code]["basis"]))
        if not ban_hit:
            notes.append("A1–A5 是默认入口，措辞不必是禁令式（本例未见禁令词，仍判红线）")

    elif prof_hit:
        step, chain_name = 2, "没给退让路径 → 看措辞模态"
        conc = "redline"
        evidence.append("命中企业口径红线「%s」（触发：%s）——使用者明示的禁令式内控"
                        % (prof_hit["id"], prof_hit["trigger"]))
        if prof_hit.get("basis"):
            evidence.append("该口径的依据按企业自述：%s" % prof_hit["basis"])
        notes.append("企业口径红线的依据栏只写内控口径，不许编法条（见判据库 pitfalls P2）")
        applied.append(prof_hit["id"])

    elif ban_hit and (quote_ok or no_sign):
        step, chain_name = 2, "没给退让路径 → 看措辞模态"
        conc = "redline"
        if quote_ok:
            evidence.append("禁令式措辞（%s）＋ 使用者原话「%s」（与条款相关）"
                            % ("／".join(ban_hit), quote))
        else:
            evidence.append("禁令式措辞（%s）＋ 使用者明示「守不住就不签」" % "／".join(ban_hit))
        if hint == "conditional":
            violations.append("抽取侧判「有条件让」，但禁令式措辞＋明示依据已构成红线；"
                              "以引擎为准，请按依据栏复核")

    elif hint in ("commercial", "no_go"):
        step, chain_name = 3, "破线后果"
        if no_sign or (consequence == "不签" and quote_ok):
            conc = "redline"
            evidence.append("抽取侧判不可让，且使用者明示破线后果为「不签」→ 红线")
        else:
            conc = "commercial"
            evidence.append("抽取侧判不可让，但判不出 A1–A5、也未见明示「守不住就不签」"
                            "→ 按 4.3「不可让 ∩ 未明示不签后果」落「不可让·商业」")

    elif ban_hit:
        step, chain_name = 2, "没给退让路径 → 看措辞模态"
        conc = "conditional"
        evidence.append("禁令式措辞（%s）但判不出依据——按「判不出依据一律降「有条件让」」降级"
                        % "／".join(ban_hit))
        need_confirm.append("禁令式措辞须补依据：法条号，或与条款相关的使用者原话；指不出则维持「有条件让」")

    elif num_hit and not no_sign:
        step, chain_name = 2, "没给退让路径 → 看措辞模态"
        conc = "conditional"
        evidence.append("数值／偏好式措辞（%s）→ 默认「有条件让」，未明示「守不住就不签」"
                        % "／".join(num_hit[:3]))

    elif no_sign:
        step, chain_name = 3, "破线后果"
        conc = "redline"
        evidence.append("使用者明示「守不住就不签」，破线后果为不签")

    elif consequence == "不签" and quote_ok:
        step, chain_name = 3, "破线后果"
        conc = "redline"
        evidence.append("破线后果为「不签」且引用了与条款相关的使用者原话「%s」" % quote)

    else:
        step, chain_name = 3, "破线后果"
        conc = "conditional"
        evidence.append("无退让路径、无 A1–A5、非禁令式、未明示不签——按默认值落「有条件让」")
        if consequence == "不签":
            need_confirm.append("item 声称破线后果「不签」但未附相关使用者原话：AI 不得推测，先按默认值处理")

    # 可让：只有抽取侧明示「可让」**且**写明对价才落；否则留「有条件让」（4.4：高风险可让不得无偿）
    if hint == "free" and conc == "conditional":
        if consideration:
            conc = "free"
            evidence.append("抽取侧判「可让」且写明对价「%s」" % consideration)
        else:
            evidence.append("抽取侧判「可让」但未写「换什么对价」→ 不采信，留「有条件让」")

    # ── 有条件让／可让：套企业口径底线，并校验不得宽于默认 ────────────────
    case = None
    if conc in ("conditional", "free"):
        case = _find_case(rules, item)
        if case:
            floor_use, src = case["floor_default"], "判据库默认"
            pv = (profile.get("floors") or {}).get(case["item"])
            if pv and pv.get("value"):
                why = loosen_check(case["floor_default"], pv["value"], case["direction"])
                if why:
                    violations.append(why + "；已按默认值处理，企业口径须改严后再启用")
                    need_confirm.append("企业口径「%s」未通过宽窄校验，口径文件需修正" % case["item"])
                elif case["direction"] == "text":
                    floor_use, src = pv["value"], "企业口径（文本型，无法机械比宽窄）"
                    applied.append("%s:%s" % (case["item"], pv["value"]))
                    need_confirm.append("企业口径「%s＝%s」为文本型，须人工确认不宽于「%s」"
                                        % (case["item"], pv["value"], case["floor_default"]))
                else:
                    floor_use, src = pv["value"], "企业口径"
                    applied.append("%s:%s" % (case["item"], pv["value"]))
            evidence.append("让步底线：%s（%s；底线条款「%s」）" % (floor_use, src, case["limit_default"]))

    # ── 判据库陷阱检测（P1/P2）：命中即提醒，不改判定 ────────────────
    joined = " ".join([text, retreat, floor, quote])
    if "原告方所在地" in joined:
        need_confirm.append("「原告方所在地」须先判断哪方更可能先起诉——我方为付款方时它可能等于把"
                            "管辖送到对方门口（判据库 pitfalls P1）")
    if "仲裁" in joined and ("禁止" in quote or "禁止" in text):
        notes.append("「禁止仲裁」依据栏只写「使用者明示内控口径」，不许编法条——"
                     "禁止仲裁本身合法（仲裁法 4、5、9），无效的是「既仲裁又诉讼」（pitfalls P2）")

    # ── 九格约束 + 红线破线后果 ─────────────────────────────────────
    # basis：只有「退让后仍成立 A」才用 A 码；否则记「其他」——否则九格会把合法的
    # 「有条件让」误判成「A 类必须红线」（独立审查第 1 条，见判据库 grid_constraints[0].note）
    basis_cn = a_eff or (BASIS_CN_INTERNAL if (prof_hit and step != 1) else BASIS_CN_OTHER)
    quote_for_grid = quote or (prof_hit["trigger"] if prof_hit else "")
    gmsg = grid_check(RISK_CN[risk], basis_cn, CONC_CN[conc], boundary, quote_for_grid)
    if gmsg:
        violations.append(gmsg)

    # ── 双检：抽取侧初判 vs 引擎判定（冲突并列报出，以引擎为准，不自动改判）──────
    # 为什么要有这道：模型读完条款常有「感觉该是红线/该可让」的初判，若与三层判定链
    # 冲突而不报，等于判据形同虚设。冲突不自动改判——只并列报出，由复核者按依据栏裁定。
    if hint and hint != conc:
        hmsg = grid_check(RISK_CN[risk], basis_cn, CONC_CN[hint], boundary, quote_for_grid)
        violations.append(
            "抽取侧判「%s」与引擎判定「%s」不一致%s；以引擎为准，请按依据栏复核"
            % (CONC_CN[hint], CONC_CN[conc], ("（且该初判本身违规：%s）" % hmsg) if hmsg else ""))

    # 依据类型（报告「判定留痕」节的依据栏）
    if conc == "redline":
        if a_eff:
            basis_type = "法条号（%s）" % a_eff
        elif prof_hit or floor_prof:
            basis_type = "企业口径项（%s）" % (prof_hit or floor_prof)["id"]
        elif quote_ok:
            basis_type = "使用者原话"
        else:
            basis_type = "使用者明示「守不住就不签」"
    elif a_eff:
        basis_type = "法条号（%s）" % a_eff
    elif prof_hit:
        basis_type = "企业口径项（%s）" % prof_hit["id"]
    elif quote_ok:
        basis_type = "使用者原话"
    else:
        basis_type = "无依据（已降级）"

    if conc in ("conditional", "free"):
        need_confirm.append("让步档为建议值，须业务确认后方可作为谈判口径")

    # ── 签否（只看红线项）─────────────────────────────────────────
    if conc == "redline":
        signoff = {
            "trigger": True,
            "verdict": "不建议签署",
            "exits": [{"id": e["id"], "name": e["name"], "detail": e["detail"]}
                      for e in rules["signoff"]["exits"]],
            "status_options": rules["signoff"]["status_marks"],
        }
    elif conc == "commercial":
        signoff = {"trigger": False, "verdict": "不替业务下不签结论",
                   "note": "列明并提示「须业务更高层级决策」"}
    else:
        signoff = {"trigger": False, "verdict": "不触发签否"}

    return {
        "clause": item.get("clause", ""),
        "risk": risk,
        "risk_mark": next(x["mark"] for x in rules["risk_levels"] if x["id"] == risk),
        "concession": conc,
        "concession_cn": CONC_CN[conc],
        "redline": conc == "redline",
        "chain_step": step,
        "chain_name": chain_name,
        "basis_type": basis_type,
        "basis_cn": basis_cn,
        "evidence": evidence,
        "violations": violations,
        "need_confirm": need_confirm,
        "profile_applied": applied,
        "baseline_key": case["id"] if case else "",
        "signoff": signoff,
        "notes": notes,
        "profile_enabled": bool(profile.get("enabled")),
    }


def judge_all(items, rules=None, profile=None):
    rules = rules if rules is not None else load_rules()
    profile = profile if profile is not None else load_profile()
    out = [judge(it, rules, profile) for it in items]
    red = [x for x in out if x["redline"]]
    summary = {
        "total": len(out),
        "redline": len(red),
        "commercial": sum(1 for x in out if x["concession"] == "commercial"),
        "conditional": sum(1 for x in out if x["concession"] == "conditional"),
        "free": sum(1 for x in out if x["concession"] == "free"),
        "violations": sum(len(x["violations"]) for x in out),
        "need_confirm": sum(len(x["need_confirm"]) for x in out),
        "signoff": "不建议签署（%d 项红线未解决）" % len(red) if red else "不触发签否",
        "profile_enabled": bool(profile.get("enabled")),
        "profile_path": profile.get("path", ""),
    }
    if len(red) > rules["redline"]["warning"]["over_count"]:
        summary["warning"] = ("红线 %d 条，超过 %d 条——基本可判为把「我不确定」全写成了红线，"
                              "请逐条回看依据栏" % (len(red), rules["redline"]["warning"]["over_count"]))
    return {"meta": {"rules_version": rules["meta"]["version"], "rules_date": rules["meta"]["date"]},
            "summary": summary, "items": out}


# ── 自测：16 组正反例（改了判据就会红）────────────────────────────────
def _selftest_cases():
    S = dict  # 简写
    return [
        ("高 ＋ A1，无退让 → 红线（第 2 层：法定强制默认入口）",
         S(risk="高", a_code="A1", text="违反强制性规定的条款"),
         S(concession="redline", chain_step=2, redline=True)),

        ("高 ＋ A1 ＋ 退让到合法底线 → 有条件让（第 1 层：退让路径优先）",
         S(risk="高", a_code="A1", text="限制条款", retreat_plan="可改为合法表述",
           retreat_floor="按法定标准执行", boundary="可让至法定标准→底线→破线升级决策"),
         S(concession="conditional", chain_step=1, redline=False)),

        ("高 ＋ A5 ＋ 退让末端底线**显式标注**触 A → 红线（第 1 层：红线只作用于底线）",
         S(risk="高", a_code="A5", text="免责条款", retreat_plan="可调整措辞",
           retreat_floor="无论何种原因概不负责", retreat_floor_a_code="A5", boundary="不签"),
         S(concession="redline", chain_step=1, redline=True)),

        ("退让底线含「无效」二字但未标注 A 码 → 仍有条件让（判定器不从文本猜）",
         S(risk="高", a_code="A1", text="限制条款", retreat_plan="可调整",
           retreat_floor="本条款无效时按法定标准执行", boundary="不签"),
         S(concession="conditional", chain_step=1, redline=False)),

        ("禁令式措辞但无 A、无原话 → 降有条件让（判不出依据）",
         S(risk="中", text="乙方绝不允许转让本合同项下权利义务"),
         S(concession="conditional", chain_step=2, redline=False)),

        ("禁令式措辞 ＋ 使用者原话 → 红线（第 2 层：明示内控）",
         S(risk="中", text="本合同争议不得提交仲裁", user_quote="公司硬性禁止约定仲裁",
           boundary="不签"),
         S(concession="redline", chain_step=2, redline=True)),

        ("数值式措辞、无明示 → 有条件让（默认值）",
         S(risk="中", text="付款账期应不超过 90 天"),
         S(concession="conditional", chain_step=2, redline=False)),

        ("无任何信号 → 有条件让（第 3 层兜底）",
         S(risk="低", text="通知以电子邮件方式送达双方联系人"),
         S(concession="conditional", chain_step=3, redline=False)),

        ("使用者明示「守不住就不签」→ 红线（第 3 层：破线后果）",
         S(risk="中", text="质保金比例按合同金额 5% 计取", explicit_no_sign=True, boundary="不签"),
         S(concession="redline", chain_step=3, redline=True)),

        ("企业口径命中禁令关键词 → 红线（不需法条）",
         S(risk="中", text="争议提交中国国际经济贸易仲裁委员会仲裁"),
         S(concession="redline", chain_step=2, redline=True),
         {"enabled": True, "redlines": [{"id": "PR-D-01", "trigger": "仲裁", "basis": "内控"}],
          "floors": {}}),

        ("抽取侧判「不可让」但无原话 → 双检报冲突（禁臆测）",
         S(risk="低", text="附件清单以双方确认版本为准", concession_hint="不可让", boundary="不签"),
         S(violation_contains="风险低却判为不可让", redline=False)),

        ("抽取侧判「可让」但无对价 → 双检报冲突（禁无偿）",
         S(risk="高", text="违约金按日万分之五累计", concession_hint="可让", boundary="适当让步"),
         S(violation_contains="换什么对价")),

        ("红线 ＋ 边界无「不签/退出」→ 九格违规",
         S(risk="高", a_code="A4", text="账外收付货款", boundary="建议进一步核实"),
         S(violation_contains="破线后果")),

        ("企业口径收紧（预付款 20% < 默认 30%）→ 采用企业值",
         S(risk="中", text="预付款比例为合同总价 20%", clause_type="预付款",
           boundary="可让至 20%→底线→破线升级决策"),
         S(concession="conditional", applied_contains="预付款:20%"),
         {"enabled": True, "redlines": [], "floors": {"预付款": {"value": "20%", "note": ""}}}),

        ("企业口径放宽（预付款 50% > 默认 30%）→ 报违规并按默认",
         S(risk="中", text="预付款比例为合同总价 50%", clause_type="预付款",
           boundary="可让至 30%→底线→破线升级决策"),
         S(violation_contains="宽于判据库默认"),
         {"enabled": True, "redlines": [], "floors": {"预付款": {"value": "50%", "note": ""}}}),

        ("「原告方所在地」→ 必须提醒「谁更可能先起诉」",
         S(risk="中", text="任何一方均应向原告方所在地人民法院提起诉讼",
           retreat_plan="可改为原告方所在地", retreat_floor="原告方所在地",
           boundary="可让至原告方所在地→底线→破线升级决策"),
         S(need_contains="更可能先起诉")),

        ("「禁止仲裁」→ 依据栏不许编法条（提示 P2）",
         S(risk="中", text="争议不得提交仲裁", user_quote="公司禁止仲裁", boundary="不签"),
         S(note_contains="不许编法条")),

        ("来源原话与条款无关（「客户希望尽快签」）→ 不抬红线，仍是有条件让",
         S(risk="中", text="乙方不得将本合同项下义务转委托第三方", user_quote="客户希望尽快签",
           boundary="可让至允许分包但须书面通知→底线保留审核权→破线升级决策"),
         S(concession="conditional", redline=False)),

        ("抽取侧判「不可让」但无 A、无原话、未明示不签 → 落商业不可让（4.3 判据式）",
         S(risk="中", text="基于本合同完成的开发成果知识产权归甲方所有",
           concession_hint="不可让", boundary="不签"),
         S(concession="commercial", redline=False)),

        ("抽取侧判「可让」且写明对价 → 落可让",
         S(risk="中", text="通知方式以电子邮件为准", concession_hint="可让",
           consideration="换对方账期缩至 30 天", boundary="让通知方式，换 Y"),
         S(concession="free", redline=False)),

        ("抽取侧判「可让」但无对价 → 不采信，留有条件让",
         S(risk="中", text="通知方式以电子邮件为准", concession_hint="可让",
           boundary="适当让步"),
         S(concession="conditional", redline=False, violation_contains="不一致")),

        ("企业底线填「不设上限」（数值型解析不出数）→ 必报违规，不许静默采用",
         S(risk="中", text="预付款比例为合同总价 50%", clause_type="预付款",
           boundary="可让至 30%→底线→破线升级决策"),
         S(violation_contains="解析不出数值"),
         {"enabled": True, "redlines": [], "floors": {"预付款": {"value": "不设上限", "note": ""}}}),

        ("range 型下限放宽（质保金 3%–10% vs 默认 5%–10%）→ 必报违规",
         S(risk="中", text="质保金按合同金额 8% 计取", clause_type="质保金",
           boundary="可让至 10%→底线→破线升级决策"),
         S(violation_contains="上下限都不得放宽"),
         {"enabled": True, "redlines": [], "floors": {"质保金": {"value": "3%–10%", "note": ""}}}),
    ]


def _grid_cases():
    """九格组合校验独立用例——与 `check.py` 原有 9 组同源，证明转调后行为不变。"""
    return [
        # (risk, basis, concession, boundary, user_quote, 期望合法?, 说明)
        ("高", "A1", "红线", "能退到哪→底线→破线后果：不签", "", True, "法定强制锁红线"),
        ("高", "A1", "不可让·商业", "升级决策", "", False, "法定强制不得降为商业不可让"),
        ("高", "A1", "有条件让", "可让至→底线→破线后果", "", False, "法定强制不得谈替代"),
        ("低", "内控明示", "红线", "破线：不签", "公司硬性禁止仲裁", True, "低风险内控红线须原话"),
        ("低", "其他", "红线", "破线：不签", "", False, "低风险无原话不得臆测红线"),
        ("高", "其他", "可让", "让 X 换 Y", "", True, "高风险可让但须有对价"),
        ("高", "其他", "可让", "适当让步", "", False, "高风险可让无对价"),
        ("中", "其他", "有条件让", "可让至 20%→底线→破线后果", "", True, "中风险有条件让（自由格）"),
        ("高", "A5", "红线", "破线：退出交易", "", True, "A5 格式条款锁红线"),
    ]


def self_test(verbose=True):
    rules = load_rules()
    cases = _selftest_cases()
    bad = []
    for c in cases:
        name, item, exp = c[0], c[1], c[2]
        prof = c[3] if len(c) > 3 else {"enabled": False, "redlines": [], "floors": {}}
        try:
            got = judge(item, rules, prof)
        except Exception as e:
            bad.append("%s —— 抛异常：%s" % (name, e))
            continue
        for k, want in exp.items():
            if k == "violation_contains":
                hit = any(want in v for v in got["violations"])
                if not hit:
                    bad.append("%s —— 期望 violation 含「%s」，实得 %s" % (name, want, got["violations"]))
            elif k == "applied_contains":
                if not any(want in a for a in got["profile_applied"]):
                    bad.append("%s —— 期望 profile_applied 含「%s」，实得 %s"
                               % (name, want, got["profile_applied"]))
            elif k == "need_contains":
                if not any(want in n for n in got["need_confirm"]):
                    bad.append("%s —— 期望 need_confirm 含「%s」，实得 %s"
                               % (name, want, got["need_confirm"]))
            elif k == "note_contains":
                if not any(want in n for n in got["notes"]):
                    bad.append("%s —— 期望 notes 含「%s」，实得 %s" % (name, want, got["notes"]))
            elif got.get(k) != want:
                bad.append("%s —— %s 期望 %r，实得 %r" % (name, k, want, got.get(k)))

    # 九格组合校验独立跑一遍（直接喂档位，不经 judge）
    gc = _grid_cases()
    for risk, basis, conc, bnd, quote, ok, why in gc:
        got = grid_check(risk, basis, conc, bnd, quote)
        if (got is None) != ok:
            bad.append("九格「%s」—— 期望%s，实得%s" % (why, "合法" if ok else "违规", got or "合法"))

    if bad:
        print("[E] 判定器自测失败 %d 项：" % len(bad))
        for b in bad:
            print("    · " + b)
        return 1
    if verbose:
        print("[OK] 判定器自测通过：判定 %d 组 ＋ 九格 %d 组"
              "（三层判定链／企业口径宽窄／双检／陷阱提醒）" % (len(cases), len(gc)))
        print("     判据库 %s（%s）｜ 企业口径：%s" % (
            rules["meta"]["version"], rules["meta"]["date"],
            "已启用" if load_profile().get("enabled") else "未启用（走默认底线）"))
    return 0


# ── 跨合同一致性回归 ────────────────────────────────────────────────────
def regress(path=None, verbose=True, use_profile=False):
    """与 golden 逐案比对：判定变了就必须说明为什么（防「悄悄改判据」）。

    **默认不套企业口径**：golden 是「判据库本身」的基线。若读 live profile，
    使用者一配口径门禁就红，还误报成「判据被改动」——那会把人逼到干脆不配（独立审查第 6 条）。
    要看「配了口径之后判成什么」，加 `--regress-with-profile`。
    """
    p = path or CASES_PATH
    if not os.path.exists(p):
        print("[E] 回归用例缺失：%s（跨合同一致性回归无基线可比）" % p)
        return 1
    with open(p, encoding="utf-8") as f:
        d = json.load(f)
    rules = load_rules()
    prof = load_profile() if use_profile else {"enabled": False, "redlines": [], "floors": {}}
    bad = []
    for c in d.get("cases", []):
        got = judge(c["item"], rules, prof)
        exp = c.get("expect", {})
        diff = []
        for k, want in exp.items():
            if got.get(k) != want:
                diff.append("%s：期望 %r，实得 %r" % (k, want, got.get(k)))
        if diff:
            bad.append("%s（%s）：%s" % (c.get("id", "?"), c.get("desc", ""), "；".join(diff)))
    if bad:
        print("[E] 判定一致性回归失败 %d 例（判据被改动？改则须同步更新 golden 并留痕）：" % len(bad))
        for b in bad:
            print("    · " + b)
        return 1
    if verbose:
        print("[OK] 判定一致性回归 %d 例全一致（%s）"
              % (len(d.get("cases", [])), "已套企业口径" if use_profile else "不套企业口径，只验判据库"))
    return 0


# ── CLI ────────────────────────────────────────────────────────────────
def main(argv=None):
    ap = argparse.ArgumentParser(
        description="双维度判定器：判据库 + 企业口径 → 可复现判定与依据链")
    ap.add_argument("--input", help="条款清单 JSON（含 items 数组，或直接是数组）；- 表示 stdin")
    ap.add_argument("--out", help="输出 verdict JSON 路径（默认 stdout）")
    ap.add_argument("--rules", help="判据库路径（默认 core/04-decision-rules.json）")
    ap.add_argument("--profile", help="企业口径路径（默认 private/decision-profile.md）")
    ap.add_argument("--self-test", action="store_true", help="跑内置正反例")
    ap.add_argument("--regress", action="store_true", help="与 core/_decision-cases.json 比对（不套企业口径）")
    ap.add_argument("--regress-with-profile", action="store_true",
                    help="回归时套用企业口径（要看「配了口径后判成什么」才用）")
    ap.add_argument("--dump-rules", action="store_true", help="打印判据库摘要")
    ap.add_argument("--dump-profile", action="store_true", help="打印解析到的企业口径")
    ap.add_argument("--quiet", action="store_true", help="只出结果，不打提示")
    a = ap.parse_args(argv)

    if a.self_test:
        return self_test(verbose=not a.quiet)
    if a.regress or a.regress_with_profile:
        return regress(verbose=not a.quiet, use_profile=a.regress_with_profile)
    if a.dump_rules:
        r = load_rules(a.rules)
        print("判据库 %s（%s）" % (r["meta"]["version"], r["meta"]["date"]))
        print("  风险档：%s" % "／".join("%s %s %s" % (x["mark"], x["name"], x["color"])
                                     for x in r["risk_levels"]))
        print("  让步档：%s" % "／".join(x["name"] for x in r["concession_levels"]))
        print("  A 类  ：%s" % "／".join(x["id"] for x in r["redline"]["a_list"]))
        print("  判定链：%s" % " → ".join(x["name"] for x in r["redline"]["chain"]))
        print("  九格  ：%d 条硬约束 + %d 格自由" % (len(r["grid_constraints"]), r["grid_free_cells"]))
        print("  底线项：%s" % "／".join(c["item"] for c in
                                   r["baseline_tables"]["conditional_cases"]))
        print("  陷阱  ：%s" % "／".join(p["id"] for p in r["pitfalls"]))
        return 0
    if a.dump_profile:
        p = load_profile(a.profile)
        if not p["enabled"]:
            print("企业口径未启用（%s 不存在）——判定走判据库默认底线。" % p["path"])
            return 0
        print("企业口径：%s ｜ owner=%s ｜ last_revised=%s"
              % (p["path"], p["owner"] or "-", p["last_revised"] or "-"))
        print("  红线增补 %d 条：%s" % (len(p["redlines"]),
                                   "／".join("%s(%s)" % (x["id"], x["trigger"]) for x in p["redlines"]) or "无"))
        print("  底线收紧 %d 项：%s" % (len(p["floors"]),
                                   "／".join("%s=%s" % (k, v["value"]) for k, v in p["floors"].items()) or "无"))
        for _w in (p.get("warnings") or []):
            print("  ⚠ " + _w)
        return 0

    if not a.input:
        ap.print_help()
        return 2

    if a.input == "-":
        raw = _sys.stdin.read()
    else:
        if not os.path.exists(a.input):
            print("[E] 输入不存在：%s" % a.input)
            return 2
        with open(a.input, encoding="utf-8") as f:
            raw = f.read()
    try:
        data = json.loads(raw)
    except Exception as e:
        print("[E] 输入不是合法 JSON：%s" % e)
        return 2

    items = data.get("items") if isinstance(data, dict) else data
    if not isinstance(items, list) or not items:
        print("[E] 输入须为条款数组，或含非空 `items` 数组的对象")
        return 2

    try:
        res = judge_all(items, load_rules(a.rules), load_profile(a.profile))
    except ValueError as e:                      # 输入字段非法（如 risk 缺失/取值不对）
        print("[E] %s" % e)
        return 2
    out = json.dumps(res, ensure_ascii=False, indent=2)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(out + "\n")
        if not a.quiet:
            s = res["summary"]
            print("[OK] 判定 %d 条 → %s" % (s["total"], a.out))
            print("     红线 %d ／ 商业不可让 %d ／ 有条件让 %d ／ 可让 %d ｜ 违规 %d ｜ 待确认 %d"
                  % (s["redline"], s["commercial"], s["conditional"], s["free"],
                     s["violations"], s["need_confirm"]))
            print("     签否：%s" % s["signoff"])
            if s.get("warning"):
                print("     ⚠ " + s["warning"])
    else:
        print(out)
    return 0


if __name__ == "__main__":
    _sys.exit(main())
