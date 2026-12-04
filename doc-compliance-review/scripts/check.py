#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# net-tier: E3  门禁自检类：文件内出现网络关键字，但自身不发起联网
"""
文档合规审查助手AI合同 · 结构校验与环境自检（Python 版）
==================================================================
替代原 `check.ps1`：**纯 Python 实现，无需 PowerShell、不绕过任何执行策略**，
跨平台（Windows / macOS / Linux）一致运行，消除「依赖执行策略绕过参数运行脚本」带来的绕过面。

用法：
  python check.py                    结构 + 字段 + 头标 + 去企业化 + 规则ID + 配置 + 安全项 自检
  python check.py --sign             生成/刷新脚本完整性指纹（scripts/.integrity.json）
  python check.py --verify           仅校验脚本指纹是否与记录一致（防篡改）
  python check.py --strict           指纹不一致时视为错误（默认仅告警）
  python check.py --clean            清理 __pycache__ / *.pyc（缓存残留）
  python check.py --quiet            只输出结论行

退出码：0=通过（可能有告警）；1=存在错误。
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
import json
import glob
import subprocess
import sys
import hashlib
import argparse
import inspect
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
INTEGRITY = os.path.join(HERE, ".integrity.json")

# 脱敏类数的真源：直接取 desensitize.py 的两个常量，不在本文件另写一份
# （12.2 同一事实只许一个真源；此处一旦抄成字面量，改口径时必漂）。
_sys.path.insert(0, HERE)
try:
    import desensitize as _ds
except Exception:
    _ds = None

ERRS = []
WARNS = []
INFOS = []


def err(m):
    ERRS.append(m)


def warn(m):
    WARNS.append(m)


def info(m):
    INFOS.append(m)


def _load_forbidden():
    """从外部文件加载"企业专属词"表。

    设计要点：**词表不进脚本源码、不进发布包**——避免检查器自身泄露企业名
    （检查器若把企业名写死，"去企业化"检查本身就制造了泄露）。
    路径：`private/deidentify-words.txt`（每行一个词，`#` 开头为注释）；
    该目录默认被 `pack.py` 排除，故不会随发布包外流。文件不存在时返回空表（跳过该项检查）。
    """
    p = os.path.join(ROOT, "private", "deidentify-words.txt")
    if not os.path.exists(p):
        return []
    words = []
    for line in _read(p).splitlines():
        s = line.strip()
        if s and not s.startswith("#"):
            words.append(s)
    return words

REQUIRED_FILES = [
    "SKILL.md",
    "README.md",
    "安装使用教程.md",
    "LICENSE.md",
    "VERSION.md",
    os.path.join("scripts", "TONE.md"),   # 感谢语参考：藏于脚本目录，不入使用者的视线
    "文档合规审查助手AI合同提示词版.md",
    os.path.join("core", "01-general-risk-rules.md"),
    # 按需加载的三份专项口径（SKILL.md 只留索引段指向它们，缺哪一个都是断链）
    "permissions-and-libraries.md", "drafting-guide.md", "template-guide.md",
]

INDUSTRY_KEYS = ["industry", "slug", "display_name", "common_roles", "inherits", "core_version"]
# 通用库规则 ID 形态。组字母须覆盖 core/01 当前全部 21 个组：
# A(标的与定义) B(通用条款完备性) C D E F G H I J K(发票税务付款) L M N P Q S T V W X(逻辑一致性)
# 口径必须与 rule-baseline.py、sample-baseline.py 完全一致（check.py 的
# 「三脚本白名单一致性」项会常驻校验，防止新增组后某一处漏改导致计数漂移）。
CORE_ID_GROUPS = "PVLGICDHEQWMNKJSTFXBA"
CORE_ID_RE = re.compile(r"\|\s*([%s]\d+)\s*\|" % CORE_ID_GROUPS)
ASSET_REF_RE = re.compile(r"!\[[^\]]*\]\((?:\./)?(assets/[^)\s\"']+)\)")


# ---------------------------------------------------------------- 校验项
def _is_distribution():
    """本副本是否**分发包**（`pack.py` 出包时在 version.json 写入 `_分发副本: true`）。

    分发包与开发源在「沿革」这件事上判据正好相反：分发包里**没有** history、**没有**
    VERSION.md（历史不给看）；开发源里**必须有**这两样（否则版本链校验全成空转）。
    只看包内自带标记，不靠 `.git`／`_发布包` 之类的路径特征——那些在别人机器上不成立。
    """
    try:
        with open(os.path.join(ROOT, "version.json"), encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        return False
    return isinstance(d, dict) and d.get("_分发副本") is True


def check_required_files():
    dist = _is_distribution()
    for f in REQUIRED_FILES:
        if f == "VERSION.md" and dist:
            continue          # 分发包按设计不带版本沿革（v3.26.2）
        if not os.path.exists(os.path.join(ROOT, f)):
            err("缺少文件: %s" % f)
    # 反向：分发包里**不得**出现 VERSION.md——130 行历史版本表，正是「历史不给看」
    # 要挡的那一份。只裁 JSON 的 history 不够，文档侧也得挡（两处同一口径）。
    if dist and os.path.exists(os.path.join(ROOT, "VERSION.md")):
        err("分发包内出现 VERSION.md（版本沿革）——沿革不随技能分发，对外只提供最新一版信息；"
            "出包漏排或手工塞入")


def _industry_slugs():
    """行业库 slug 列表。

    **扁平化结构（V3.3.0 起）**：行业库为 `industries/<slug>-rules.md` 与
    `industries/<slug>-meta.md` 两个平铺文件，不再有 `industries/<slug>/` 子目录
    ——平台解析技能包时只接受「根目录/二级目录/文件」两级，三级目录直接拒绝。
    """
    ind = os.path.join(ROOT, "industries")
    if not os.path.isdir(ind):
        return []
    out = []
    for f in sorted(os.listdir(ind)):
        m = re.match(r"^([A-Za-z0-9_]+)-rules\.md$", f)
        if m and m.group(1) != "_template":
            out.append(m.group(1))
    return out


def check_industries():
    ind = os.path.join(ROOT, "industries")
    if not os.path.isdir(ind):
        warn("未发现 industries/ 行业库目录")
        return
    # 平台硬约束：包内至多两级目录，三级（如 industries/<slug>/rules.md）会被拒收
    stray = [d for d in sorted(os.listdir(ind)) if os.path.isdir(os.path.join(ind, d))]
    if stray:
        err("industries/ 下仍有子目录（包内须「根/二级目录/文件」，三级会致平台解析失败）：%s"
            % ", ".join(stray))
    pkgs = _industry_slugs()
    for slug in pkgs:
        for rf in ("%s-meta.md" % slug, "%s-rules.md" % slug):
            if not os.path.exists(os.path.join(ind, rf)):
                err("[%s] 缺少 %s" % (slug, rf))
        meta = os.path.join(ind, "%s-meta.md" % slug)
        if os.path.exists(meta):
            txt = _read(meta)
            for k in INDUSTRY_KEYS:
                if not re.search(r"(?m)^\s*%s\s*:" % k, txt):
                    err("[%s] meta 缺少字段: %s" % (slug, k))
    info("行业包数: %d（%s）" % (len(pkgs), ", ".join(pkgs) if pkgs else "无"))


def check_assets():
    """头标资源：文档中引用的 assets/ 文件必须真实存在。

    动机：`assets/` 是「发布用头标」，README/SKILL 顶部直接引用它；
    一旦资源缺失（漏打包、改名、删图），发布包里就是一张裂图——
    而 .md 渲染不会报错，肉眼也未必在打包环节发现，故在此机器校验。
    """
    adir = os.path.join(ROOT, "assets")
    refs = {}
    for fn in ("SKILL.md", "README.md", "安装使用教程.md", "LICENSE.md", "VERSION.md",
               os.path.join("scripts", "TONE.md"), "文档合规审查助手AI合同提示词版.md", "SECURITY.md"):
        p = os.path.join(ROOT, fn)
        if not os.path.exists(p):
            continue
        for m in ASSET_REF_RE.finditer(_read_doc(p, fn)):
            refs.setdefault(m.group(1), []).append(fn)
    missing = [a for a in refs if not os.path.exists(os.path.join(ROOT, a.replace("/", os.sep)))]
    for a in missing:
        err("文档引用了不存在的资源 %s（引用自 %s）" % (a, ", ".join(refs[a])))
    if refs and not missing:
        info("头标: 文档引用 %d 个 assets 资源，均存在" % len(refs))
    elif not refs:
        info("头标: 文档未引用 assets/ 资源")
    if os.path.isdir(adir):
        n = len([f for f in os.listdir(adir) if os.path.isfile(os.path.join(adir, f))])
        info("assets/: %d 个文件" % n)
    else:
        warn("未发现 assets/ 目录（发布用头标缺失）")


def check_deenterprise():
    """去企业化：.md 文件中不得残留企业专属词（样例/归档/发布包除外）。

    词表来自 `private/deidentify-words.txt`（外部文件，默认不随包分发）。
    未配置词表时跳过本项检查——这是正常状态，不视为缺陷。
    """
    words = _load_forbidden()
    if not words:
        info("去企业化: 未配置专属词表（private/deidentify-words.txt 缺失或为空），已跳过")
        return
    hits = 0
    for p in _walk(ROOT, exts=(".md",)):
        rel = os.path.relpath(p, ROOT)
        if re.search(r"[\\/](samples|_归档|_分发包|测试合同)[\\/]", rel) or rel.startswith("_归档"):
            continue
        txt = _read(p)
        for w in words:
            if w in txt:
                err("发现企业专属词 %r 于 %s（词表：private/deidentify-words.txt）" % (w, rel))
                hits += 1
    if not hits:
        info("去企业化: 未发现企业专属词（词表 %d 条）" % len(words))


def check_rule_ids():
    core = os.path.join(ROOT, "core", "01-general-risk-rules.md")
    if not os.path.exists(core):
        return
    ids = CORE_ID_RE.findall(_read(core))
    dup = sorted({i for i in ids if ids.count(i) > 1})
    if dup:
        warn("core 规则ID重复: %s" % ",".join(dup))
    info("core 规则数: %d" % len(ids))
    ind = os.path.join(ROOT, "industries")
    if os.path.isdir(ind):
        total = 0
        for slug in _industry_slugs():
            rf = os.path.join(ind, "%s-rules.md" % slug)
            if os.path.exists(rf):
                n = len(re.findall(r"[A-Z]{2}-\d+", _read(rf)))
                total += n
        if total:
            info("行业规则条目: %d" % total)


def check_id_group_whitelist():
    """规则ID组字母白名单：(1)三脚本彼此一致 (2)覆盖 core/01 实际用到的全部组。
    背景：新增规则组（如 V3.8.0 的 K 组、既有但漏管的 A/B/X 组）若某脚本漏改，
    会导致规则计数与基线条账静默缺项。此处常驻校验，堵住该漂移面。"""
    scripts = ["check.py", "rule-baseline.py", "sample-baseline.py"]
    found = {}
    for s in scripts:
        p = os.path.join(ROOT, "scripts", s)
        if not os.path.exists(p):
            continue
        m = re.search(r'^CORE_ID_GROUPS\s*=\s*"([A-Z]+)"', _read(p), re.M)
        if not m:
            err("%s 未定义 CORE_ID_GROUPS（三脚本须统一同一口径）" % s)
            continue
        found[s] = "".join(sorted(m.group(1)))
    if not found:
        return
    if len(set(found.values())) > 1:
        for s in sorted(found):
            err("规则ID组字母白名单不一致：%s = %s" % (s, found[s]))
        return
    wl = set(next(iter(found.values())))
    core = os.path.join(ROOT, "core", "01-general-risk-rules.md")
    if not os.path.exists(core):
        return
    real = set(re.findall(r"\|\s*([A-Z])\d+\s*\|", _read(core)))
    if real - wl:
        err("core/01 使用了白名单外的组字母：%s（须补进 CORE_ID_GROUPS）"
            % ",".join(sorted(real - wl)))
    elif wl - real:
        info("规则ID组字母白名单：三脚本一致（%d 组），预留未用组 %s"
             % (len(wl), ",".join(sorted(wl - real))))
    else:
        info("规则ID组字母白名单：三脚本一致，%d 组覆盖完整" % len(wl))


def check_ai_tells_rules():
    """去AI味规则库咬合（v3.32.0）：core/ai-tells.json（机器真源）↔ core/03-ai-tells.md（人读版）。

    两份文件各写一遍必然分家（铁律第 12 条同型风险），故四条断言：
      ① json 可解析、规则组 ID ⊆ {A,B,C,D,E,X}、severity ∈ {high,mid,low}、正则全部可编译；
      ② md 的「规则组数／条数」与 json 实算一致（md 写死数字须与真源同步）;
      ③ md 六个组标题（### A · …）与 json 组 ID/名称咬合；
      ④ json 里的规则条数与「条数：N 条」声明一致。
    另与 scripts/ai-tells.py 的白名单常量咬合（引擎端 load_rules 的 ID 集须一致）。
    """
    jp = os.path.join(ROOT, "core", "ai-tells.json")
    mp = os.path.join(ROOT, "core", "03-ai-tells.md")
    if not (os.path.exists(jp) and os.path.exists(mp)):
        err("去AI味规则库：core/ai-tells.json 与 core/03-ai-tells.md 须同时存在（机器真源＋人读版）")
        return
    try:
        d = json.loads(_read(jp))
        groups = d.get("groups") or []
        n_rules = sum(len(g.get("patterns", [])) for g in groups)
        for g in groups:
            if g.get("id") not in ("A", "B", "C", "D", "E", "X"):
                err("去AI味规则库：组 ID %r 越界（白名单 A/B/C/D/E/X）" % g.get("id"))
            if g.get("severity") not in ("high", "mid", "low"):
                err("去AI味规则库：组 %s severity 非法" % g.get("id"))
            for pat in g.get("patterns", []):
                try:
                    re.compile(pat["pattern"])
                except re.error as e:
                    err("去AI味规则库：组 %s 正则编译失败 %r（%s）" % (g.get("id"), pat["pattern"], e))
    except Exception as e:  # noqa: BLE001
        err("去AI味规则库：ai-tells.json 解析失败（%s）" % e)
        return
    mdsrc = _read(mp)
    m = re.search(r"规则组数[：:]\s*(\d+)\s*组\s*[／/]\s*\*\*?规则条数\*?\*?[：:]\s*(\d+)\s*条", mdsrc)
    if not m:
        err("去AI味规则库：03-ai-tells.md 缺「规则组数：N 组／规则条数：N 条」声明（守卫无从咬合）")
    else:
        if int(m.group(1)) != len(groups):
            err("去AI味规则库：md 写 %s 组，json 实算 %d 组" % (m.group(1), len(groups)))
        if int(m.group(2)) != n_rules:
            err("去AI味规则库：md 写 %s 条，json 实算 %d 条" % (m.group(2), n_rules))
    # 组标题咬合：md 的 "### A · 空洞套话" 与 json 的 (id, name)
    md_heads = dict(re.findall(r"^###\s*([A-Z])\s*·\s*(\S+)", mdsrc, re.M))
    for g in groups:
        if md_heads.get(g["id"]) not in (None, g.get("name")):
            err("去AI味规则库：md 组标题 %s·%s 与 json 组名 %s 不一致"
                % (g["id"], md_heads.get(g["id"]), g.get("name")))
    # 引擎端咬合：ai-tells.py 的 load_rules 白名单
    ep = os.path.join(HERE, "ai-tells.py")
    if os.path.exists(ep):
        esrc = _read(ep)
        m3 = re.search(r'not in \("A", "B", "C", "D", "E", "X"\)', esrc)
        if not m3:
            err("去AI味规则库：ai-tells.py 的组 ID 白名单与守卫口径不一致（须同为 A/B/C/D/E/X）")
    if not ERRS or not any("去AI味规则库" in x for x in ERRS):
        info("去AI味规则库：%d 组 %d 条，json↔md↔引擎三方咬合通过" % (len(groups), n_rules))


def check_rule_baseline():
    """规则库回归基线：与 core/_rules-baseline.json 比对（检出规则增删改与评级变化）。"""
    p = os.path.join(ROOT, "core", "_rules-baseline.json")
    if not os.path.exists(p):
        info("规则基线：未生成（python scripts/rule-baseline.py --update 建立）")
        return
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("_rule_baseline",
                                                      os.path.join(HERE, "rule-baseline.py"))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        meta = json.loads(_read(p))
        # 三层都要传：规则条目 / 行业库文件 / 生效日与最近修订元数据
        d = m.diff((meta.get("rules") or {}, meta.get("files") or {}, meta.get("meta") or {}),
                   m.collect())
        n = sum(len(v) for v in d.values())
        if n:
            warn("规则基线与当前规则库有 %d 处差异（须人工确认是否预期内）："
                 "python scripts/rule-baseline.py" % n)
        else:
            info("规则基线一致（通用库 %d 条）" % meta.get("total", 0))
    except Exception as e:
        warn("规则基线比对失败：%s" % e)


def check_config():
    """config.json 合法性与可移植性。"""
    cfg = os.path.join(HERE, "config.json")
    if not os.path.exists(cfg):
        info("config.json 不存在（将全用内置默认值）")
        return
    try:
        data = json.loads(_read(cfg))
    except Exception as e:
        err("config.json 解析失败: %s" % e)
        return
    try:
        import _config as _cm
    except Exception:
        _cm = None
    # 工具路径：留空＝按 PATH 探测（不是问题）；填了不在本机但 PATH 能兜住＝只提示；
    # 两者都没有＝才算缺失。这里反映 config.json ＋ config.local.json 叠加后的结果。
    tools = ((_cm.load() if _cm else {}) or {}).get("tools") or {}
    custom, via_path, absent = [], [], []
    for k, v in tools.items():
        v = (v or "").strip()
        if not v:
            continue
        if os.path.exists(v):
            custom.append(k)
        elif _cm and _cm.tool_available(_cm.load(), k):
            via_path.append(k)
        else:
            absent.append("%s=%s" % (k, v))
    if custom:
        info("工具路径: %d 项按自定义路径生效（%s）" % (len(custom), "、".join(sorted(custom))))
    if via_path:
        info("工具路径: %d 项配置路径在本机不存在，已按 PATH 自动探测（%s）——功能不受影响"
             % (len(via_path), "、".join(sorted(via_path))))
    if absent:
        warn("以下工具既无有效路径、PATH 中也找不到（相应文档类型将无法解析）: %s —— 跑"
             " detect-tools.py --install-guide 查看安装命令" % "; ".join(sorted(absent)))
    if not (custom or via_path or absent):
        info("工具路径: 全部留空，按 PATH 自动探测（自定义可选，不作强制）")
    base = ((data.get("workdir") or {}).get("base_dir") or "").strip()
    if base and base.lower() not in ("auto", "autodetect", "自动"):
        parent = os.path.dirname(base)
        if parent and not os.path.exists(parent):
            warn("base_dir 的上级目录/盘符不存在（运行时自动顺延到下一候选）: %s" % base)
    else:
        info("base_dir=auto：工作根目录按候选链自动探测，无 D 盘也能落地")
    try:
        import _config as _cm
        _b, _src = _cm.resolve_base(_cm.load(), create=False)
        info("工作根目录解析结果：%s [来源：%s]" % (_b, _src))
    except Exception as e:
        warn("工作根目录解析失败：%s" % e)
    _check_online_gate(data)


# ── 安全引擎：联网分四档（DEV-RULES.md 第 26 条）──────────────────────────
# 口径：**按「数据出域」分档，不按「有没有 urllib」一刀切**。
# 真源是**每个脚本文件头那行 `# net-tier: En`**——不在本文件另立登记表。
# 同一事实两处写必漂（第 12 条）：中央登记表一定与代码分家，写在代码里则改档必须动那个文件。
# 本检查器只做三件事：**读标记 → 与实测比对 → 与 SECURITY.md 双向咬合**。
NET_TIER_RE = re.compile(r"^#[ \t]*net-tier:[ \t]*(E[0-3])\b", re.M)
# 行首匹配真正的 import 语句；检查器自己持有的"关键字清单"是行中间的字符串，不会自指命中。
NET_IMPORT_RE = re.compile(
    r"^[ \t]*(?:import|from)[ \t]+(?:urllib|requests|socket|http\.client|aiohttp|httpx"
    r"|smtplib|ftplib|xmlrpc)\b", re.M)
# 联网动作（含间接）：自己不 import 网络库、但调用在线档模块的网络函数，同样算联网路径。
NET_CALL_RE = re.compile(
    r"urlopen\(|requests\.(?:get|post|put)\(|socket\.(?:socket|create_connection)\("
    r"|(?:PARSE|_PARSE|parse)\.fetch\(", re.M)
TIER_MEANING = {
    "E0": "接触文档内容 → 绝对离线（零网络库）",
    "E1": "在线只读公开信息 → 须可关、离线静默降级",
    "E2": "不联网就用不成 → 须显式调用、离线明示降级",
    "E3": "门禁自检类 → 自身不发起联网",
}


def _net_tiers():
    """读全部脚本的档位自标 → {文件名: 档位}（缺失为 None）。

    **这里必须扫全目录，不能用 `_script_files()`**——后者为算指纹而把 `check.py` 自身排除在外，
    结果守门人自己成了唯一没定档的脚本（v3.23.2 首次跑门禁即被本函数当场抓出）。
    **检查器最容易被自己漏掉**，故凡"全量清点"类检查，一律直接列举目录，不复用带豁免的辅助函数。
    """
    out = {}
    for p in sorted(glob.glob(os.path.join(HERE, "*.py"))):
        m = NET_TIER_RE.search(_read(p))
        out[os.path.basename(p)] = m.group(1) if m else None
    return out


def _doc_net_tiers():
    """读 SECURITY.md 里**可见的**档位名单 → {档位: [文件名]}；缺行返回 None。

    为什么用"可见代码块"而不藏进 HTML 注释：给客户看的名单必须看得见，
    而藏起来的机读块一旦与可见文字分家就无人发现（第 12 条的典型形态）。
    故**一处写、两边用**——代码块既给人看，也给本函数解析。
    """
    p = os.path.join(os.path.dirname(HERE), "SECURITY.md")
    if not os.path.exists(p):
        return None
    out = {}
    for line in _read(p).splitlines():
        mm = re.match(r"[ \t]*(E[0-3])[ \t]*:[ \t]*([A-Za-z0-9_.\- ]+)$", line)
        if mm and all(x.endswith(".py") for x in mm.group(2).split()):
            out[mm.group(1)] = mm.group(2).split()
    return out or None


def check_net_tiers():
    """安全引擎门禁：联网按档，档位在代码里、机读、与文档咬合。

    为什么不再写「脚本全部不联网」（这是 v3.23.2 修正的一刀切）：
    那句话把**手段当成了目的**。红线是「使用者的文档不出域」，不是「有没有 urllib」——
    一刀切禁联网会连「法规库失效巡检」一起废掉，而它不联网根本做不成，
    恰是产品最值钱的部分。故分四档，并且：
      · **E0 仍然一刀切**，但切在「**接触文档**」上，不切在「联网」上——这是唯一该切的地方；
      · **E2 承认「不联网就用不成」**，代价换到别处补：须显式调用、离线须明示降级；
      · 分档若只写在文档里就成了漂亮话，故**档位写在代码里**，且文档名单与代码**双向比对**——
        任一侧偷改当场报错（25.2 的事故形态：文档写一套、代码做一套，无人比对）。
    """
    tiers = _net_tiers()
    if not tiers:
        err("未读到任何脚本——安全引擎无从定档")
        return
    no_tag = sorted(n for n, t in tiers.items() if t is None)
    if no_tag:
        err("以下脚本缺 `# net-tier:` 档位自标：%s；新增脚本须**先定档再入库**（第 26 条）"
            % "、".join(no_tag))
        tiers = {n: t for n, t in tiers.items() if t}
    bad = sorted("%s=%s" % (n, t) for n, t in tiers.items() if t not in TIER_MEANING)
    if bad:
        err("档位取值非法（只许 E0—E3）：%s" % "、".join(bad))
        return

    imp_hit, call_hit = set(), set()
    for n in tiers:
        txt = _read(os.path.join(HERE, n))
        if NET_IMPORT_RE.search(txt):
            imp_hit.add(n)
        if NET_CALL_RE.search(txt):
            call_hit.add(n)
    by = lambda t: sorted(n for n, v in tiers.items() if v == t)  # noqa: E731

    # ① E0（接触文档）：**唯一保留的一刀切**——零网络库
    bad_l0 = [n for n in by("E0") if n in imp_hit]
    if bad_l0:
        err("E0 档（接触文档内容）脚本含网络库 import：%s。文档一经手就不得有任何出网路径——"
            "要么删掉，要么先改档并在 SECURITY.md 写明理由（第 26 条）" % "、".join(bad_l0))
        return
    # ② E1/E2：标了"会联网"就得真有联网路径——**档位不许是空头标签**
    online = by("E1") + by("E2")
    dead = [n for n in online if n not in (imp_hit | call_hit)]
    if dead:
        err("标为在线档却找不到任何联网路径：%s——档位不能是空头标签，要么接上实现，要么改回 E0"
            % "、".join(dead))
        return
    # ③ E3：门禁自检类只许持有"网络关键字清单"，不许真 import
    bad_l3 = [n for n in by("E3") if n in imp_hit]
    if bad_l3:
        err("E3 档（门禁自检类）不该真 import 网络库：%s；它只应持有用于检查别人的关键字清单"
            % "、".join(bad_l3))
        return
    # ④ E0 档不得注册「在线类」开关——假开关的温床（2026-11-06 新补，此前是盲区）
    #
    # 抓到的事：`legal-search.py` 自标 E0、全文无网络库，却注册着 `--online`；
    # 该参数**只在未命中分支打印一段说明**，命中路径上被完全忽略。使用者打了它以为在联网，
    # 实际什么也没发生——25.3「承诺大于实际」。而原作的三条判据都在查 E1/E2 的**空头标签**
    # （标了在线却没有联网路径），反方向（标了离线却挂着在线开关）**一条都没看**。
    # 判据只认 argparse 注册这一形态：要保留兼容写法，就该自己拦 sys.argv 并拒绝，不注册。
    # 判据须容得下 argparse 的**惯用写法** `add_argument("-o", "--online")`——
    # 第一版只认「紧跟在左括号后的长旗」，独立复核当场指出现实中最常见的
    # 「短旗＋长旗」形态反而漏掉（那不算刻意规避，是标准写法）。
    # 刻意混淆（`"--" + "online"`、`*["--online"]`）仍可绕过，**如实记在这里**：
    # 但 E0 的结构性底座是「禁网络库」（NET_IMPORT_RE），伪造一个开关骗到的是提示语，
    # 不是数据——真要出网还得 import，那一关绕不过去。
    ONLINE_FLAG_RE = re.compile(
        r"""add_argument\([^)\n]{0,120}?["']--(?:online|net|remote|fetch|download)\b""")
    fake = [n for n in by("E0") if ONLINE_FLAG_RE.search(_read(os.path.join(HERE, n)))]
    if fake:
        err("E0 档脚本注册了在线类开关：%s——E0 承诺零出网路径，注册这类开关只会让使用者"
            "以为本脚本会联网（legal-search.py 的 `--online` 就是这么假的：只打印说明，"
            "命中路径上被完全忽略）。要保留兼容写法，请在 main() 开头自己拦 sys.argv 并"
            "**明确拒绝＋指路**，不要注册进 argparse（第 26 条）。"
            "注意：这条判据看不见手动读 sys.argv 的通道——故那种写法**只许用于拒绝，"
            "不得据 argv 分支执行任何动作**，否则就成了绕过本判据的后门" % "、".join(fake))
        return
    # ⑤ 与 SECURITY.md 双向咬合（文档一套代码一套，正是 25.2 的事故形态）
    doc = _doc_net_tiers()
    if doc is None:
        err("SECURITY.md 缺机读档位块（NET-TIERS）——名单无法与代码比对，改一处就分家（25.2）")
        return
    for t in ("E0", "E1", "E2", "E3"):
        a, b = by(t), sorted(doc.get(t) or [])
        if a != b:
            err("SECURITY.md 的 %s 档名单与脚本自标不一致：文档 %s／代码 %s；两处须同步"
                % (t, b, a))
            return
    info("安全引擎：联网分四档——E0 %d 个（接触文档，零网络库）／E1 %d 个（在线只读公开信息，可关）"
         "／E2 %d 个（不联网就用不成，须显式调用）／E3 %d 个（门禁自检，自身不联网）；"
         "名单与 SECURITY.md 双向一致" % (len(by("E0")), len(by("E1")), len(by("E2")), len(by("E3"))))


# 真正的"带 shell 的调用"，而非 `shell=True` 这个子串（后者会让检查器自指命中）。
SHELL_TRUE_RE = re.compile(r"subprocess\.[A-Za-z_]+\([^)]*shell\s*=\s*True")
# 同理：只认「策略值紧跟 ExecutionPolicy」这一形态，不搜裸关键字（否则检查器自指命中）
EXEC_BYPASS_RE = re.compile(r"ExecutionPolicy\s+(Bypass|Unrestricted|RemoteSigned|AllSigned)", re.I)

# ── 安全机制登记表（铁律第 27 条）────────────────────────────────────────
# 为什么要有这张表：安全承诺原先散落在 SECURITY.md 的七条承诺／八不／九项措施里，
# 而 `check_security()` 实际只查了三项（私有库／映射表目录／缓存）——
# **多数承诺是"写在文档里"，没有一行代码在盯**。文档写一套、代码做一套且无人比对，
# 正是 25.2 的事故形态；安全承诺尤其经不起这个，因为它是客户据以决定"敢不敢把涉密合同交给你"的依据。
#
# 本表的口径只有一条：**登记表不复制实现，只登记"机制 → 判据 → 落点"**（第 12 条）。
#   · 判据一律**指向已经在跑的那段代码**（同一常量、同一函数），故实现删了判据当场红；
#   · 已有独立段落盯着的（缓存／防篡改／去企业化）不重复跑，只登记**锚点**并验锚点还在位；
#   · 行为类判据（如"不改原件"）落在冒烟，本表同样只记落点并验在位——
#     改名不同步会当场报错，这正是 26.5.5 那条"按字符串匹配的用例视同引用了实现"的用法。


def _sec_doc_no_net():
    """数据层：文档不出网——接触文档的 E0 档零网络库（与 26.5.2 同一判据，不另写一套）"""
    tiers = _net_tiers()
    l0 = [n for n, v in tiers.items() if v == "E0"]
    bad = [n for n in l0 if NET_IMPORT_RE.search(_read(os.path.join(HERE, n)))]
    return (not bad,
            "E0 档 %d 个脚本零网络库" % len(l0) if not bad else "越界 %s" % ", ".join(bad))


def _sec_map_isolated():
    """数据层：映射表落**本机隔离目录**，且不落在技能目录里（否则会被整目录打包带走）"""
    t = _read(os.path.join(HERE, "desensitize.py"))
    m = re.search(r"^MAP_DIR\s*=.*$", t, re.M)
    if not m:
        return (False, "desensitize.py 里找不到 MAP_DIR 常量（隔离目录的实现被删）")
    expr = m.group(0)
    ok = ("expanduser" in expr) and ("HERE" not in expr)
    return (ok, "默认落本机隔离目录 %s" % expr.strip() if ok
            else "MAP_DIR 未走 expanduser 或落在技能目录内：%s" % expr.strip())


def _sec_private_not_packed():
    """数据层：私有库口径默认不打进发布包（样板除外，v3.47.10）"""
    t = _read(os.path.join(HERE, "pack.py"))
    ok = bool(re.search(r"def build\([^)]*include_private\s*=\s*False", t))
    # 反向：只"默认 False"不够。若有人把 private/ 整目录排除回去，样板就不随包，
    # SKILL 与 README 的「模板见 private/_template-…」立刻变成空承诺（且不会报错）。
    ok2 = ("PRIVATE_KEEP_PREFIX" in t) and ("private_templates_only" in t)
    if not ok:
        return (False, "build() 的默认参数变了——私有库可能被默认打包")
    if not ok2:
        return (False, "pack.py 丢了 _template- 白名单（PRIVATE_KEEP_PREFIX／private_templates_only）"
                       "——样板将不随包，而 SKILL 与 README 仍指向它")
    return (True, "pack.py：内控口径默认排除，_template-* 样板随包")


def _sec_online_off():
    """数据层：查更新默认不发请求（可联网 ≠ 会自动联网）"""
    try:
        u = (json.loads(_read(os.path.join(HERE, "config.json"))).get("update") or {})
    except Exception as e:
        return (False, "config.json 读不出来：%r" % (e,))
    ok = u.get("check_online_by_default") is False
    return (ok, "出厂 check_online_by_default=false" if ok
            else "实为 %r——默认会自己发请求" % u.get("check_online_by_default"))


def _sec_original_intact():
    """产物层：原件不改——行为判据落在冒烟（跑完比 sha256），本表只验落点还在位"""
    t = _read(os.path.join(HERE, "smoke-test.py"))
    ok = ("处理前后源文档 sha256 不变" in t) and ("hashlib.sha256" in t)
    return (ok, "冒烟行为判据在位（跑完比一次 sha256）"
            if ok else "冒烟里的原件判据被删或改名——「不改原件」退回成一句无人验的话")


def _sec_output_isolated():
    """产物层：交付物按文档名分目录（多客户不平铺混放）"""
    try:
        o = (json.loads(_read(os.path.join(HERE, "config.json"))).get("output") or {})
    except Exception as e:
        return (False, "config.json 读不出来：%r" % (e,))
    ok = o.get("per_source_subdir") is True
    return (ok, "出厂 per_source_subdir=true" if ok
            else "实为 %r——多客户文档会平铺混放" % o.get("per_source_subdir"))


def _sec_no_shell():
    """代码层：调用本机工具无 shell 拼接（注入面）。

    判据**必须正则到 `subprocess.…(…shell=True` 这一整段**，不能只搜 `shell=True` 子串：
    检查器自己就要写这个字符串来搜别人，子串判据会让 `check.py` 自指命中
    （与 26.5.3 的"行首正则"同一教训：判据要落到**调用形态**，不是关键字）。
    """
    bad = [os.path.basename(p) for p in glob.glob(os.path.join(HERE, "*.py"))
           if SHELL_TRUE_RE.search(_read(p))]
    return (not bad, "全部脚本零 shell=True 调用" if not bad else "存在注入面 %s" % ", ".join(bad))


def _sec_no_auto_install():
    """代码层：不代装依赖——只给命令，不替使用者执行"""
    t = _read(os.path.join(HERE, "detect-tools.py"))
    ok = ("subprocess" not in t) and ("os.system" not in t)
    return (ok, "detect-tools.py 只打印命令、无执行调用"
            if ok else "detect-tools.py 出现了执行调用——「不代装」被打破")


def _sec_mask_defaults():
    """数据层：脱敏口径默认值——对外出域须 10 类全脱，且纯本地链路必须取这个口径。

    为什么要单列：`ALL_TYPES`（10 类）与 `REVIEW_TYPES`（6 类）是两个常量，
    而"涉密走纯本地链路"这条承诺全靠 `local-only.py` 的默认值取前者撑着。
    有人把它改成后者，**涉密文档就只脱 6 类就出去了，而门禁此前全绿**
    （本条是 v3.23.4 复盘「登记表守不住完备性」时补的，此前漏登记）。
    """
    d = _read(os.path.join(HERE, "desensitize.py"))
    m = re.search(r"^ALL_TYPES\s*=\s*\((.*?)\)\s*(?:#.*)?$", d, re.M | re.S)
    if not m:
        return (False, "desensitize.py 里找不到 ALL_TYPES（对外出域口径的实现被删）")
    n = len([x for x in m.group(1).replace("\n", "").split(",") if x.strip()])
    if n != 10:
        return (False, "ALL_TYPES 实为 %d 类——对外出域口径被改少（应为 10 类全脱）" % n)
    lo = _read(os.path.join(HERE, "local-only.py"))
    if "_d.ALL_TYPES" not in lo:
        return (False, "local-only.py 的默认口径不再取 desensitize.ALL_TYPES——"
                       "纯本地链路可能偷偷降成审查用的 6 类")
    return (True, "对外出域 10 类全脱，纯本地链路默认取该口径")


def _sec_no_exec_bypass():
    """代码层：无执行策略绕过——不得要求使用者以绕过 PowerShell 执行策略的方式运行。

    判据同 27.3.2：只认**策略值跟在 ExecutionPolicy 之后**这一形态，
    不搜裸关键字（检查器自己要写这些词来扫别人，裸搜必自指命中）。
    """
    bad = [os.path.basename(p) for p in glob.glob(os.path.join(HERE, "*.py"))
           if EXEC_BYPASS_RE.search(_read(p))]
    bad += [os.path.basename(p) for p in glob.glob(os.path.join(ROOT, "*.ps1")) + glob.glob(os.path.join(ROOT, "*.bat"))
            if EXEC_BYPASS_RE.search(_read(p))]
    return (not bad, "无执行策略绕过参数" if not bad else "存在绕过面 %s" % ", ".join(sorted(set(bad))))


def _sec_fingerprint():
    """代码层：脚本防篡改——指纹基线须覆盖全部脚本，缺一个即等于该脚本无人看管"""
    p = os.path.join(HERE, ".integrity.json")
    if not os.path.exists(p):
        return (False, "缺 .integrity.json（指纹基线）")
    try:
        d = json.loads(_read(p))
    except Exception as e:
        return (False, ".integrity.json 解析失败：%r" % (e,))
    signed = set((d.get("sha256") or {}).keys())   # 实测结构：{note, root, count, sha256{文件名: 指纹}}
    have = {os.path.basename(f) for f in glob.glob(os.path.join(HERE, "*.py"))}
    miss = sorted(have - signed - {"check.py"})   # check.py 自己不算自己的指纹
    return (not miss, "指纹基线覆盖 %d 个脚本" % len(signed) if not miss
            else "未纳入指纹 %s" % ", ".join(miss))


# 登记表字段（27.3）：
#   编号／机制／层／**承诺词组**／判据函数 or None／锚点 or None／强度
#
# 两处都是 v3.23.4 复盘后的加固，别再退回旧写法：
#   · 承诺词组：必须**同一行**里全部出现才算咬合（旧写法是单个关键词 `in` 全文，
#     实测把「默认关」改成「可关」仍全绿——拿"词在别处"冒充"承诺还在"）。
#   · 锚点：写成 (函数名, 判据行特征)，**只验名字在是不够的**——
#     实测删光 `check_security()` 里的私有库整段，登记表照样报"逐条落实"。
SEC_MATRIX = (
    ("M1", "文档不出网（接触文档的脚本零出网路径）", "数据层",
     ("数据出域", "E0"), _sec_doc_no_net, None, "机械"),
    ("M2", "映射表隔离（默认落本机隔离目录）", "数据层",
     ("映射表", "隔离目录"), _sec_map_isolated, None, "机械"),
    ("M3", "私有库默认不打进发布包", "数据层",
     ("private/", "排除"), _sec_private_not_packed, None, "机械"),
    ("M4", "查更新默认不发请求（可联网 ≠ 会自动联网）", "数据层",
     ("查更新", "默认关"), _sec_online_off, None, "机械"),
    ("M5", "原件不改（产物一律新建）", "产物层",
     ("不改动原始文件", "原件只读"), _sec_original_intact, None, "行为"),
    ("M6", "输出隔离（按文档名分目录，多客户不混放）", "产物层",
     ("输出隔离", "限权"), _sec_output_isolated, None, "机械"),
    ("M7", "私有库默认空（不参与审查）", "数据层",
     ("私有库默认空", "空库"), None, ("_private_rule_rows", r"PR-\\d\+\|\[A-Za-z\]"), "弱"),
    ("M8", "不留缓存（脚本禁止生成 __pycache__）", "代码层",
     ("无缓存留痕", "__pycache__"), None, ("_check_no_bytecode", "dont_write_bytecode"), "弱"),
    ("M9", "脚本防篡改（指纹基线覆盖全部脚本）", "代码层",
     ("脚本防篡改", "--verify"), _sec_fingerprint, None, "机械"),
    ("M10", "无 shell 注入面（本机工具按参数列表调用）", "代码层",
     ("参数列表", "shell"), _sec_no_shell, None, "机械"),
    ("M11", "不代装依赖（只给命令，不替人执行）", "代码层",
     ("不代装依赖", "安装命令"), _sec_no_auto_install, None, "机械"),
    ("M12", "企业词表外置（脚本内不含任何企业名）", "代码层",
     ("企业词表外置", "deidentify-words"), None, ("check_deenterprise", "deidentify-words"), "弱"),
    ("M13", "脱敏口径默认值（对外出域 10 类全脱，纯本地链路取该口径）", "数据层",
     ("10 类全脱", "对外出域"), _sec_mask_defaults, None, "机械"),
    ("M14", "无执行策略绕过（纯 Python 校验，不要求绕过 PowerShell）", "代码层",
     ("无执行策略绕过", "PowerShell"), _sec_no_exec_bypass, None, "机械"),
)


def _sec_claims(sec):
    """完备性反查：对外文档里**每一条承诺**都必须认领一个机制编号（或明示「人工」）。

    为什么需要这一段：登记表能保证"登记了的都有判据"，**保证不了有没有漏登记**——
    12 条最初是人工读文档归纳的，而"无执行策略绕过""脱敏口径默认值"两条就漏了
    （v3.23.4 复盘实测）。故改为**从文档反查**：先数出文档到底承诺了哪些
    （七条 C／八不 B／九项措施 T，编号由文档自己给出），再看认领表是否逐条认领。
    **多一条承诺没人认领即报错，多一条机制没人认领也报错**。

    "人工"是合法归属：有些承诺守的是使用者的动作，机器判不了；
    **写明"人工"不算漏，闷着不写才算漏**。
    """
    if not sec:
        return (False, "读不到 SECURITY.md")
    # ① 文档实际承诺了哪些（编号由文档给出，门禁不推算，避免"数行数"式隐式编号漂移）
    cs = re.findall(r"^\|\s*\*\*(C\d+)\*\*", sec, re.M)
    ts = re.findall(r"^\|\s*\*\*(T\d+)\*\*", sec, re.M)
    b_sec = re.search(r"## 四、操作红线.*?(?=\n## )", sec, re.S)
    bs = ["B%d" % i for i in range(1, len(re.findall(r"^\d+\.\s", b_sec.group(0), re.M)) + 1)] if b_sec else []
    promised = set(cs) | set(bs) | set(ts)
    if not promised:
        return (False, "SECURITY.md 里解析不出承诺编号（C／B／T 三族都没了）")
    # ② 认领表：| C1 文档不出域 | M1 | 机械 |
    rows = re.findall(r"^\|\s*((?:C|B|T)\d+)\b[^\|]*\|\s*([^\|]+?)\s*\|", sec, re.M)
    claimed = {}
    for cid, val in rows:
        claimed.setdefault(cid, []).extend(
            [v.strip() for v in re.split(r"[、,]", val) if v.strip()])
    bad = []
    miss = sorted(promised - set(claimed))
    if miss:
        bad.append("无人认领的承诺 %s（新增承诺必须来认领表登记）" % ", ".join(miss))
    ghost = sorted(set(claimed) - promised)
    if ghost:
        bad.append("认领表里有不存在的承诺 %s（承诺已删，认领未清）" % ", ".join(ghost))
    mids = {m[0] for m in SEC_MATRIX}
    illegal = sorted({v for vs in claimed.values() for v in vs if v not in mids and v != "人工"})
    if illegal:
        bad.append("认领了不存在的机制 %s" % ", ".join(illegal))
    orphan = sorted(mids - {v for vs in claimed.values() for v in vs})
    if orphan:
        bad.append("无人认领的机制 %s（没有对外承诺认领它——要么补承诺，要么删机制）" % ", ".join(orphan))
    return (not bad, "；".join(bad)) if bad else (
        True, "承诺 %d 条全部认领（C%d／B%d／T%d），无孤儿机制" % (len(promised), len(cs), len(bs), len(ts)))


def check_security_matrix():
    """安全机制逐条自检：登记在册的每条机制，逐条跑判据并**如实公布强度**。

    与 `check_net_tiers()` 的分工：那条管"**谁可以联网**"，本条管"**承诺过的安全机制是不是真装上了**"。
    两条都不复制实现，只钉落点——**登记表与实现分家是 25.2 的事故形态，安全承诺尤其经不起**。

    强度必须公布：把"弱（锚点）"混在"机械"里报"逐条落实"，
    **这句汇总自己就成了新的空头承诺**（第 25 条形态，v3.23.4 复盘实测）。
    """
    sec_p = os.path.join(os.path.dirname(HERE), "SECURITY.md")
    sec = _read(sec_p) if os.path.exists(sec_p) else ""
    lines = sec.splitlines()
    bad_all, layers, strengths = [], {}, {}
    for mid, name, layer, doc_words, probe, anchor, strength in SEC_MATRIX:
        layers.setdefault(layer, []).append(mid)
        strengths.setdefault(strength, []).append(mid)
        if probe is not None:
            try:
                ok, detail = probe()
            except Exception as e:      # 判据跑不起来＝落点被删，与"判据失败"同罪
                ok, detail = False, "判据跑不起来：%r（落点可能被删）" % (e,)
        else:
            # 锚点型（27.3.3）：不仅验函数还在，**还要验判据行还在**——
            # 只验名字在的话，把函数里的检查内容删光也照样绿（v3.23.4 复盘实测）。
            fn_name, needle = anchor
            fn = globals().get(fn_name)
            if not callable(fn):
                ok, detail = False, "锚点 %s 不存在或不可调用" % fn_name
            else:
                body = inspect.getsource(fn)
                ok = re.search(needle, body) is not None
                detail = ("由 %s() 负责，判据行在位（%s）" % (fn_name, needle) if ok
                          else "%s() 里找不到判据行 %s——那段检查可能被删了" % (fn_name, needle))
        if not ok:
            bad_all.append("%s %s：%s" % (mid, name, detail))
        # 咬合：词组须在**同一行**全部出现（单个关键词 `in` 全文会被"词在别处"骗过）
        if doc_words and not any(all(w in ln for w in doc_words) for ln in lines):
            bad_all.append("%s %s：SECURITY.md 里找不到同时含 %s 的承诺句——"
                           "代码有、文档没说，或文档把承诺改弱了"
                           % (mid, name, "、".join("「%s」" % w for w in doc_words)))
    ok_claim, claim_detail = _sec_claims(sec)
    if not ok_claim:
        bad_all.append("完备性反查未过 —— %s" % claim_detail)
    if bad_all:
        for b in bad_all:
            err("安全机制未落实 —— %s" % b)
        return
    weak = strengths.get("弱", [])
    info("安全机制：%d 条在册逐条落实（数据层 %d／产物层 %d／代码层 %d）"
         % (len(SEC_MATRIX), len(layers.get("数据层", [])), len(layers.get("产物层", [])),
            len(layers.get("代码层", []))))
    info("安全机制强度：机械 %d／行为 %d／弱（锚点）%d＝%s；%s"
         % (len(strengths.get("机械", [])), len(strengths.get("行为", [])), len(weak),
            ", ".join(weak) if weak else "无", claim_detail))


def _check_online_gate(data=None):
    """只守一件事：出厂配置**不得默认联网**。

    分档由 `check_net_tiers()` 管（谁可以联网、谁绝不能），这里只管"默认行为"——
    **可联网 ≠ 会自动联网**。E1 的 `version.py` 允许联网查更新，但出厂必须关着，
    要人显式开口（`--check-online`）才发请求（19.4.5 与 25.4.3）。
    """
    if data is None:
        try:
            data = json.loads(_read(os.path.join(HERE, "config.json")))
        except Exception:
            data = {}
    u = (data.get("update") or {}) if isinstance(data, dict) else {}
    if u.get("check_online_by_default") is True:
        warn("config.json 把 update.check_online_by_default 设为 true：查更新会自动联网。"
             "对外分发前请确认这是有意为之（SECURITY.md 声称默认不发请求）")


def check_freshness_engine():
    """法规库失效巡检门禁：判据必须真的能分辨「一致／换版」，且库内源可定位。

    为什么要门禁：v3.22.2 的教训是「库里存着失效条文，隔 4 个月才发现」。
    巡检脚本建起来之后，真正需要防的是它**悄悄变成摆设**——判据一松，
    换版就漏；库内 sources 缺 grp/enc，巡检就找不到源。故跑一次**离线自检**
    （不联网：出包不能依赖源站活着，且要验的是判据不是源站），非 0 即拦下。
    """
    p = os.path.join(HERE, "freshness-patrol.py")
    if not os.path.exists(p):
        err("缺少 scripts/freshness-patrol.py（法规库失效巡检）——库的时效无从核验")
        return
    try:
        r = subprocess.run([sys.executable, p, "--self-test"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           env=_utf8_env(), timeout=120)
    except Exception as e:
        err("巡检自检跑不起来：%s" % e)
        return
    out = (r.stdout or "") + (r.stderr or "")
    if r.returncode != 0:
        err("法规库失效巡检自检未通过（退出 %d）：%s"
            % (r.returncode, out.strip().splitlines()[-1] if out.strip() else "无输出"))
        return
    for must in ("同一条文必判一致", "混入条目标题须判不一致", "库内 sources 均带 grp/enc"):
        if must not in out:
            # 顺序很重要：先说清「是不是输出本身不可信」，再谈判据。
            # v3.26.2 之前这里直接报「判据被删或改名」，把 GBK 乱码误诊成红线失效。
            hint = _garbled_hint(out)
            if hint:
                err(hint + "\n原始输出（乱码）：" + out.strip()[:160])
                return
            err("巡检自检缺少关键判据项「%s」——判据被删或改名，门禁等于失效" % must)
            return
    n_ok = len(re.findall(r"\[OK\]", out))
    info("法规库失效巡检：离线自检 %d 项全过（判据可分辨一致/换版，库内源可定位）" % n_ok)


def check_update_notice():
    """法规库更新提醒门禁：**30 天一轮、每天最多 3 次、只提醒不自动更新**。

    为什么要有这道关（2026-12-04 立）
    ----------------------------------------------------------------------------
    提醒机制最容易被「悄悄失效」的三种方式：
      ① 上限被人放宽成「每天 5 次」——提醒变成骚扰，用户就会把整个技能静音；
      ② 周期被人改短／改长——30 天的承诺就不再是 30 天；
      ③ 「不自动更新」的口径被删掉——机制从「提醒」变成「自动改库」，
         而自动改库意味着**未经人同意就动库**，这是本技能的红线。

    所以这三件事都**实扫比对**（代码常量 ↔ 文档口径），不是「文档里有没有那句话」：
    文档写「每天最多 3 次」而代码是 5，门禁必须红——否则文档是在骗人。

    另守一条**行为底线**：提醒脚本必须 **E0 离线**——
    「判定要不要提醒」只需要本机日期与本机状态，**一旦它能联网，
    打开技能这个动作就可能悄悄发出请求**，那与本技能的联网纪律直接冲突。
    """
    sp = os.path.join(HERE, "update-notice.py")
    if not os.path.exists(sp):
        err("缺少 scripts/update-notice.py（法规库 30 天更新提醒）——到期无人吱一声")
        return
    src = _read(sp)
    sk = _read_skill(os.path.join(ROOT, "SKILL.md"))

    # ① 脚本必须 E0 离线：提醒动作不得携带任何出网路径
    if not re.search(r"^#[ \t]*net-tier:[ \t]*E0\b", src, re.M):
        err("update-notice.py 未标 E0 档——提醒脚本必须离线：判定只需本机日期与状态")
    for bad in ("import requests", "import urllib", "import socket", "import http",
                "urlopen(", "requests.get("):
        if bad in src:
            err("update-notice.py 出现联网路径「%s」——提醒判定不许出网" % bad)

    # ② 两个常量必须在脚本里写死（不靠配置项漂移）
    m_cycle = re.search(r"^CYCLE_DAYS\s*=\s*(\d+)", src, re.M)
    m_cap = re.search(r"^MAX_DAILY_NOTICES\s*=\s*(\d+)", src, re.M)
    if not m_cycle:
        err("update-notice.py 缺 CYCLE_DAYS 常量——更新周期不得漂移")
    elif int(m_cycle.group(1)) != 30:
        err("update-notice.py 的更新周期是 %s 天，与约定的 30 天不一致" % m_cycle.group(1))
    if not m_cap:
        err("update-notice.py 缺 MAX_DAILY_NOTICES 常量——每日提醒上限不得漂移")
    elif int(m_cap.group(1)) != 3:
        err("update-notice.py 的每日提醒上限是 %s 次，与约定的 3 次不一致" % m_cap.group(1))

    # ③ 文档口径须与代码实数一致（文档写几，就真是几）
    if m_cap and ("每天最多提醒 %s 次" % m_cap.group(1)) not in sk:
        err("SKILL.md 未写明「每天最多提醒 %s 次」（与代码上限一致）" % m_cap.group(1))
    if m_cycle and ("每 %s 天一次" % m_cycle.group(1)) not in sk:
        err("SKILL.md 未写明「每 %s 天一次」（与代码周期一致）" % m_cycle.group(1))

    # ④ 三个选项文案与「不自动更新」口径必须写在文档里
    for must in ("好的，马上更新", "暂停，稍后更新", "知道了，但不更新"):
        if must not in sk:
            err("SKILL.md 缺更新提醒选项「%s」——三选一必须齐整，不能少一项" % must)
    if "不自动更新" not in sk:
        err("SKILL.md 未写明「不自动更新」——提醒机制不得变成自动改库（红线）")
    if "步骤 0.4" not in sk:
        err("SKILL.md 缺「步骤 0.4 法规库更新提醒」——首轮提醒无落点")

    # ⑤ 脚本离线自检必须过（判据本身能跑，不是摆设）
    try:
        r = subprocess.run([sys.executable, sp, "--self-test"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           env=_utf8_env(), timeout=120)
    except Exception as e:
        err("更新提醒脚本自检跑不起来：%s" % e)
        return
    out = (r.stdout or "") + (r.stderr or "")
    if r.returncode != 0:
        err("更新提醒脚本自检未通过（退出 %d）：%s"
            % (r.returncode, out.strip().splitlines()[-1] if out.strip() else "无输出"))
        return
    if "自检通过" not in out:
        err("更新提醒脚本自检未报「自检通过」——判据被删或改名，门禁等于失效")
        return
    n = len(re.findall(r"组断言全过", out))
    info("法规库更新提醒：30 天一轮、每天上限 3 次、只提醒不自动更新；离线自检 %s 组断言全过" % n)


def check_menu_triggers():
    """菜单触发词与「乱输入兜底」门禁。

    为什么要有这道关（2026-12-04 立）
    ----------------------------------------------------------------------------
    「打开技能只显示菜单、输入乱码也只显示菜单」这条约定，**全靠 SKILL.md 承载**
    ——它不是代码能做的事（触发与呈现都在模型层）。而纯文档约定最容易失守：
    有人改写第二十章那张触发词表，把 `?` 挪回 README 组、或删掉「menu／交互／interaction」，
    门禁若不查，用户输 `?` 拿到的是一篇手册而不是菜单——**功能还在，但用户找不着了**。

    守三条：
      ① **触发词齐备**：`menu`／`交互`／`interaction` 必须在**第二十章表与步骤 0.5 两处**都在；
         少一处＝两处口径打架（这张表是入口，0.5 是行为，须同源）。
      ② **`?` 归菜单不归 README**：单独 `?` 显示菜单是明确约定；
         若它还留在 README 那一行，两种输入会给出两种东西，**使用者无从预期**。
      ③ **乱输入兜底条款在位**：不许猜意图、不许追问、不许联网、不许调引擎——
         这条若被删，乱输入就会触发模型自由发挥（过度思考），正是要防的病。
    """
    sk = _read_skill(os.path.join(ROOT, "SKILL.md"))

    # ① 触发词双处齐备
    for w in ("menu", "交互", "interaction"):
        if sk.count(w) < 2:
            err("菜单触发词「%s」在 SKILL.md 中只出现 %d 次——须在第二十章表与步骤 0.5 两处都在"
                % (w, sk.count(w)))

    # ② `?` 不得再挂在 README 那一行（行级判定：只看含 README.md 的表行）
    bad_q = []
    for line in sk.splitlines():
        if "README.md" in line and "?" in line and line.strip().startswith("|"):
            bad_q.append(line.strip()[:60])
    if bad_q:
        err("「?」仍挂在 README 组（单独 ? 应显示菜单，不出手册）：%s" % "；".join(bad_q[:2]))

    # ③ 乱输入兜底条款
    for must in ("乱输入时的红线", "不追问", "只出菜单"):
        if must not in sk:
            err("SKILL.md 缺「%s」——乱输入兜底条款被删，模型会开始自由发挥（过度思考）" % must)
    if "什么都不做" not in sk:
        err("SKILL.md 未写明「无指令时除了出菜单什么都不做」——打开技能时的静默约定失守")
    info("菜单触发词：menu/交互/interaction 双处齐备；单独 ? 归菜单；乱输入兜底条款在位")


def check_hardcoded_paths():
    """回归检查：脚本内是否残留盘符字面量。

    V3.9.0 起不再豁免 `_config.py`——其 DEFAULTS 的 tools 已全部留空（改为按 PATH 探测），
    本机路径只允许出现在 `config.local.json`（不进 git、不随包），故任何 .py 里都不该有盘符字面量。
    `check.py` 自身仍豁免：本函数的检测正则自指，无法自检。
    """
    bad = []
    for p in _walk(HERE, exts=(".py",)):
        if os.path.basename(p) == "check.py":
            continue
        txt = _read(p)
        # 统计盘符字面量；排除系统字体目录（跨平台字体候选，属正常硬编码）
        lits = re.findall(r'r?"[A-Z]:\\[^"]*"', txt)
        lits = [s for s in lits if "Windows\\Fonts" not in s and "Windows/Fonts" not in s]
        n = len(lits)
        if n:
            bad.append("%s(%d处)" % (os.path.basename(p), n))
    if bad:
        warn("脚本内仍有盘符字面量（宜改为读 config.json）: " + ", ".join(bad))
    else:
        info("路径外置: 无残留盘符硬编码")


def _private_rule_rows(txt):
    """数私有库里**真正生效的规则行**——只认表格第一列是 `PR-\\d+` 或 `<ID>@private` 的行。

    v3.47.12 前的写法是 `startswith("|") and re.search(r"PR-\\d+", l)`：
    只要行里任何位置出现 PR-01 就算一条。于是「三份落点表」「变更记录」这类
    提及 PR-01 的表格行一并被计入——1 条规则报成 4 条（2026-12-01 使用者
    体检报告 §4.4 实证）。提示行的数字对外引用会误导，故按**首列 ID** 认。

    与 `rules-mine.py` 的 RULES_HEADER 咬合：`| ID | 触发条件 | 评级 | …`，
    ID 列不是规则 ID 的行（表头、分隔线、变更记录）一律不算。
    """
    return [l for l in (txt or "").splitlines()
            if re.match(r"^\|\s*(?:PR-\d+|[A-Za-z]\w*@private)\s*\|", l.strip())]


def check_security():
    """安全项：私有库空态、映射表隔离目录、缓存残留。"""
    rules = []
    for fn in ("rules.md", "meta.md"):
        p = os.path.join(ROOT, "private", fn)
        if not os.path.exists(p):
            continue
        txt = re.sub(r"<!--.*?-->", "", _read(p), flags=re.S)   # 注释内示例不计入生效规则
        rules += _private_rule_rows(txt)
    if rules:
        info("私有库: 含 %d 条内控规则（打包分发请用 --include-private 显式确认）" % len(rules))
    else:
        info("私有库: 空库（默认，不参与审查）")
    # 私有库样板（v3.47.10）：SKILL 与 README 都写着「模板见 private/_template-…」，
    # 源侧缺一件，pack.py 的出包自检就直接不放行；此处提前拦，省得打包时才发现。
    # 样板与内控口径的界线是**文件名前缀**，故这里连"有没有被误改名"一并核。
    _tpl = ("_template-rules.md", "_template-meta.md")
    _miss = [t for t in _tpl if not os.path.exists(os.path.join(ROOT, "private", t))]
    if _miss:
        err("私有库样板缺失：private/%s（SKILL／README／permissions 三处都指向它，"
            "pack.py 亦要求随包）" % "、".join(_miss))
    else:
        info("私有库样板: private/_template-rules.md ＋ _template-meta.md（随包；口径不入包）")
    mapdir = os.environ.get("DCR_MAP_DIR") or os.path.join(os.path.expanduser("~"), ".dcr-maps")
    info("脱敏映射表隔离目录: %s（%s）" % (mapdir, "存在" if os.path.isdir(mapdir) else "尚未创建"))
    caches = _pycache_dirs()
    if caches:
        warn("发现 %d 个 __pycache__ 缓存目录（可用 python check.py --clean 清理）: %s"
             % (len(caches), ", ".join(os.path.relpath(c, ROOT) for c in caches)))
    else:
        info("缓存残留: 无 __pycache__")
    _check_no_bytecode()


def bytecode_leaks():
    """返回「未在首个业务 import 之前关闭字节码写入」的脚本名（空表＝合规）。

    **判据只有这一份**：门禁与冒烟都调它。此前冒烟里另抄了一份同样的 `src[:4000]` 查法，
    两处各写一遍必然分家——本文件 docstring 一加长就出现过「门禁误报漏写、冒烟也误报」，
    而它们本来就是同一条判据的两个副本。

    为什么按「首个业务 import 之前」定位而不按固定字数：开关只有写在**任何 import 之前**
    才管用，与文件头多长无关；取固定字数只是一种近似，文档一长就把开关挤出窗口，
    报出来是「明明写了却判漏写」——量的位置不对，结论就与事实相反。
    """
    bad = []
    for p in _script_files():
        if not p.endswith(".py") or os.path.basename(p) == "_config.py":
            continue   # _config.py 自身就是这个开关的实现方，也是被 import 的第一站
        lines = _read(p).splitlines()
        stop = len(lines)
        for i, ln in enumerate(lines):
            _s = ln.strip()
            if _s.startswith(("import ", "from ")) and _s not in ("import sys", "import sys as _sys"):
                stop = i
                break
        head = "\n".join(lines[:stop])
        if "_sys.dont_write_bytecode" not in head and "sys.dont_write_bytecode" not in head:
            bad.append(os.path.basename(p))
    return bad


def _check_no_bytecode():
    """每个脚本都必须在 import 之前关掉字节码写入——文档承诺「脚本禁止生成 __pycache__」。

    为什么要逐个查：`sys.dont_write_bytecode = True` 只有写在**模块被 import 之前**才管用，
    写在文件中间或漏写，被别的脚本 import 一次就会在技能目录里留下 .pyc。
    实测漏写是静默的——CLI 直跑不报错，只有被 import 时才留痕，肉眼看不出来。
    这既是「无缓存留痕」的技术措施，也影响 `pack.py` 出包的确定性（包里会混进 .pyc）。
    """
    bad = bytecode_leaks()
    if bad:
        err("以下脚本未在文件头关闭字节码写入（被 import 时会在技能目录留下 __pycache__）："
            "%s；应在首个 import 前加 `import sys as _sys` ＋ `_sys.dont_write_bytecode = True`"
            % ", ".join(bad))
        return
    info("缓存防护: %d 个脚本均在 import 前关闭字节码写入（被 import 也不留 .pyc；"
         "计数不含门禁自身 check.py）"
         % len([p for p in _script_files() if p.endswith(".py")]))


# ---------------------------------------------------------------- 指纹
def _script_files():
    out = []
    for p in _walk(HERE, exts=(".py", ".ps1")):
        b = os.path.basename(p)
        if b == "check.py":
            continue
        out.append(p)
    return sorted(out)


def _sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        h.update(f.read())
    return h.hexdigest()


def sign():
    files = {os.path.relpath(p, HERE).replace("\\", "/"): _sha(p) for p in _script_files()}
    payload = {"note": "脚本完整性指纹；校验用 python check.py --verify，刷新用 --sign",
               "root": "scripts", "count": len(files), "sha256": files}
    with open(INTEGRITY, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    info("已写入指纹文件: %s（%d 个脚本）" % (INTEGRITY, len(files)))


def verify(strict=False):
    if not os.path.exists(INTEGRITY):
        warn("未发现指纹文件，跳过校验（可先运行 python check.py --sign 建立基线）")
        return
    try:
        rec = json.loads(_read(INTEGRITY)).get("sha256") or {}
    except Exception as e:
        err("指纹文件解析失败: %s" % e)
        return
    cur = {os.path.relpath(p, HERE).replace("\\", "/"): _sha(p) for p in _script_files()}
    changed = [k for k in rec if k in cur and cur[k] != rec[k]]
    missing = [k for k in rec if k not in cur]
    added = [k for k in cur if k not in rec]
    if changed:
        (err if strict else warn)("脚本已被修改，指纹不一致: %s" % ", ".join(changed))
    if missing:
        warn("指纹记录中的脚本已缺失: %s" % ", ".join(missing))
    if added:
        warn("新增脚本未纳入指纹（建议 --sign 刷新）: %s" % ", ".join(added))
    if not (changed or missing or added):
        info("脚本完整性: %d 个脚本指纹一致" % len(rec))


# ---------------------------------------------------------- 免责声明口径
DISC_VERBATIM = ("本技能为 AI 法律辅助工具，不替代人工、不应依赖；个人限学习、研究、交流、体验等非商业自用，商业使用须作者书面授权"
                 "；输出不构成法律意见、不得作为决策依据，须人工复核；"
                 "条文检索与要件呈现仅为法律信息，不预测结果、不判断个案成立；"
                 "风险自负，使用即视为接受，作者不担责，否则勿用。")
DISC_KEYS = ["不替代人工", "不应依赖", "商业使用须作者书面授权",
             "不构成法律意见", "须人工复核", "作者不担责",
             "不预测结果", "不判断个案成立"]
DISC_FULL_DOCS = ["SKILL.md", "LICENSE.md", "安装使用教程.md", "文档合规审查助手AI合同提示词版.md"]
DISC_KEY_DOCS = ["README.md", "scripts/make-docx.py", "SECURITY.md", "core/01-general-risk-rules.md"]


def _norm(t):
    """去掉 Markdown 强调符与全部空白，便于跨排版比对同一句话。"""
    return re.sub(r"[*_\s]", "", t or "")


def check_disclaimer():
    """《免责声明》口径一致：每次使用先输出的那段，入口文档须逐字一致。

    入口文档（SKILL.md / LICENSE.md / 安装使用教程.md / 文档合规审查助手AI合同提示词版.md）要求**逐字全文**；
    生成端与摘要处（README.md / make-docx.py / SECURITY.md / core 库）只查**关键句**，
    允许节选改写——README 页首与「三、快速上手」各保留一句概要，全文在 `LICENSE.md`。
    """
    bad = []
    for rel in DISC_FULL_DOCS:
        p = os.path.join(ROOT, rel)
        if not os.path.exists(p):
            bad.append(rel + "(缺失)")
        elif _norm(DISC_VERBATIM) not in _norm(_read_doc(p, rel)):
            bad.append(rel)
    if bad:
        err("免责声明未含逐字全文：%s" % "、".join(bad))
    for rel in DISC_KEY_DOCS:
        p = os.path.join(ROOT, rel)
        if not os.path.exists(p):
            warn("免责声明关键句未检查（文件缺失）: %s" % rel)
            continue
        lack = [k for k in DISC_KEYS if k not in _read(p)]
        if lack:
            err("%s 免责声明缺关键句: %s" % (rel, "／".join(lack)))
    if not bad:
        info("免责声明: %d 处入口文档含逐字全文，生成端与摘要处关键句齐全" % len(DISC_FULL_DOCS))
    sk = _read_skill(os.path.join(ROOT, "SKILL.md"))
    if "步骤 0.0 免责声明" not in sk:
        err("SKILL.md 启动流程缺「步骤 0.0 免责声明」（同一对话内首次使用先输出）")
    # v3.47.17：对话输出整段红＋粗（使用者截图：淡成灰字等于没说）
    for tok, why in (("整段红色加粗", "对话免责段的红粗口径没了——会被输出成普通正文"),
                     ("加粗不许省", "不支持内联样式时的保底要求没了——纯文本平台会输出一整段黑字"),
                     ("改成小字、灰色、折叠", "缺「不得淡化」禁令——灰色小字同样看不见")):
        if tok not in sk:
            err("SKILL.md 免责声明缺「%s」（%s）" % (tok, why))
    # v3.47.25：免责声明同一对话内输出两次——首次一次（先于一切）＋收尾结束一次。
    # 正向：新口径必须在；反向：旧口径「同一对话内只输出一次」回潮即报（述史 VERSION.md 不在扫描名单）。
    if "同一对话内首次和收尾结束" not in sk:
        err("SKILL.md 步骤 0.0 缺「同一对话内首次和收尾结束使用」口径——"
            "v3.47.25 起免责声明为首次＋收尾各一次，缺收尾输出等于合规留痕少一半。")
    if "收尾免责声明" not in sk:
        err("SKILL.md 缺第十四节「收尾免责声明」段——收尾那次输出没有落点，"
            "口径写在步骤 0.0 却无执行入口。")
    for fn in ("SKILL.md", "文档合规审查助手AI合同提示词版.md", "README.md",
               "安装使用教程.md", "core/02-legal-verification-checklist.md"):
        p = os.path.join(ROOT, fn)
        if os.path.exists(p) and "同一对话内只输出一次" in _read_doc(p, fn):
            err("%s 留着旧口径「同一对话内只输出一次」——v3.47.25 起为首次＋收尾各一次。" % fn)


# ---------------------------------------------------------------- 意见四字段顺序口径
NOTE_ORDER = ["【评级】", "【风险描述】", "【修改建议】", "【法律依据】"]


def check_note_order():
    """审查意见四字段呈现顺序咬合（v3.36.0 定稿）：**评级→风险描述→修改建议→法律依据**。

    三处同序才算「一概念一处」：make-docx.py 的 _note_fields（Word 批注四处共用同一份）、
    doc_report 正文段落、format-engine.py 的 xl_report 表头。
    顺序漂移＝同一条意见在不同交付物里长得不一样，改一处忘其余就靠这里拦；
    文档侧旧列序由 _check_doc_consistency 的 FORBID 注册表拦。
    """
    mk = _read(os.path.join(ROOT, "scripts", "make-docx.py"))
    pos = [mk.find(k) for k in NOTE_ORDER]
    if -1 in pos:
        err("意见顺序：make-docx.py 缺四字段标记（%s）" % "、".join(
            k for k, p in zip(NOTE_ORDER, pos) if p < 0))
    elif pos != sorted(pos):
        err("意见顺序：make-docx.py 四字段不是「评级→风险描述→修改建议→法律依据」——"
            "批注与报告共用的顺序真源被改序")
    else:
        info("意见顺序：make-docx.py 批注四字段按定稿顺序")
    # doc_report 正文段落：风险描述 → 修改建议 → 法律依据
    trio = ["风险描述：", "修改建议（可直接采用的条款文本）：", "法律依据："]
    tpos = [mk.find(k) for k in trio]
    if -1 in tpos:
        warn("意见顺序：make-docx.py doc_report 缺段落标签（%s）" % "、".join(
            k for k, p in zip(trio, tpos) if p < 0))
    elif tpos != sorted(tpos):
        err("意见顺序：doc_report 正文段落不是「风险描述→修改建议→法律依据」")
    # Excel 审查意见表表头：评级 → 风险描述 → 修改建议 → 法律依据
    fe = _read(os.path.join(ROOT, "scripts", "format-engine.py"))
    m = re.search(r"def xl_report\(spec\):\s*\n.*?_new_sheet\([^,]+,\s*\[(.*?)\]", fe, re.S)
    if not m:
        warn("意见顺序：format-engine.py 未解析到 xl_report 表头（函数被改形？）")
    else:
        hdr = m.group(1)
        hpos = [hdr.find('"%s"' % k) for k in ("评级", "风险描述", "修改建议", "法律依据")]
        if -1 in hpos:
            err("意见顺序：xl_report 表头缺列（%s）" % "、".join(
                k for k, p in zip(("评级", "风险描述", "修改建议", "法律依据"), hpos) if p < 0))
        elif hpos != sorted(hpos):
            err("意见顺序：xl_report 表头不是「评级→风险描述→修改建议→法律依据」")
        else:
            info("意见顺序：xl_report 表头按定稿顺序")


# ---------------------------------------------------------------- 长文档分批口径
BATCH_DOCS = ["SKILL.md", "文档合规审查助手AI合同提示词版.md"]
BATCH_KEYS = ["共 N 批", "按条款分批", "一次性"]


def check_batch_guidance():
    """《长文档分批》口径：主档与纯提示词版须同时具备，避免一处改一处漏（超长全文会静默漏条）。"""
    bad = []
    for rel in BATCH_DOCS:
        p = os.path.join(ROOT, rel)
        if not os.path.exists(p):
            bad.append(rel + "(缺失)")
            continue
        t = _read_doc(p, rel)
        lack = [k for k in BATCH_KEYS if k not in t]
        if lack:
            bad.append("%s(缺:%s)" % (rel, "／".join(lack)))
    if bad:
        err("长文档分批口径不一致/缺失：%s" % "、".join(bad))
    else:
        info("长文档分批: %d 处入口文档口径齐全（共 N 批 / 按条款分批 / 禁止一次性）" % len(BATCH_DOCS))


def check_md_fences():
    """代码围栏配对：漏一个闭合会把后续标题整段吞进代码块，阅读器大纲里直接消失。

    只对 `## ` 级标题报警——代码块内的 `# 注释`（如 PowerShell 示例）是合法的，
    若一并当标题会误报。
    """
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    bad = 0
    for p in _walk(base, (".md",)):
        rel = os.path.relpath(p, base).replace("\\", "/")
        if rel.startswith("samples/") or rel.startswith("private/"):
            continue
        lines = _read(p).split("\n")
        idx = [i for i, ln in enumerate(lines, 1) if ln.strip().startswith("```")]
        if not idx:
            continue
        if len(idx) % 2:
            err("Markdown 代码围栏未闭合：%s（围栏 %d 个，应为偶数）" % (rel, len(idx)))
            bad += 1
            continue
        for k in range(0, len(idx), 2):
            a, b = idx[k], idx[k + 1]
            for j in range(a + 1, b):
                t = lines[j - 1]
                if t.lstrip().startswith("## "):
                    err("Markdown 代码围栏吞掉标题：%s 第 %d 行「%s」落在代码块内（L%d~L%d）"
                        % (rel, j, t.strip()[:40], a, b))
                    bad += 1
    if not bad:
        info("Markdown 代码围栏：全部成对，无章节标题被吞")


def _png_text(path):
    """读取 PNG 的 tEXt 文本块（纯标准库实现，不给 check 引入 Pillow 依赖）。"""
    out = {}
    try:
        with open(path, "rb") as f:
            if f.read(8) != b"\x89PNG\r\n\x1a\n":
                return out
            while True:
                hdr = f.read(8)
                if len(hdr) < 8:
                    break
                ln = int.from_bytes(hdr[:4], "big")
                ctype = hdr[4:8]
                data = f.read(ln)
                f.read(4)
                if ctype == b"tEXt":
                    k, _, v = data.partition(b"\x00")
                    out[k.decode("latin-1", "ignore")] = v.decode("latin-1", "ignore")
                if ctype == b"IEND":
                    break
    except OSError:
        pass
    return out


def check_header_no_version():
    """头标 PNG **不得**内嵌版本串（头图与版本已解耦）。

    旧机制把版本烧进像素、又写进 PNG 的 tEXt 元数据，于是升版忘重绘就"图片显示旧版"，
    而且每次迭代都得重画一张图。现在版本真源只剩 SKILL.md frontmatter 一处，
    头图不带版本。本项**反着查**：图里一旦重新出现版本戳（旧机制回潮），
    或生成器又把版本写回图里，立即报错——否则下一次升版会重新背上"记得重绘图"的负担。
    """
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    adir = os.path.join(base, "assets")
    if not os.path.isdir(adir):
        return
    seen, relapsed, unmarked = 0, [], []
    for x in sorted(os.listdir(adir)):
        if not x.lower().endswith(".png"):
            continue
        seen += 1
        meta = _png_text(os.path.join(adir, x))
        if meta.get("Skill-Version") is not None:
            relapsed.append("%s（内嵌 %s）" % (x, meta.get("Skill-Version")))
        elif meta.get("Header-Design") != "no-version":
            unmarked.append(x)
    if relapsed:
        err("头标又烧上了版本号：%s —— 头图与版本应已解耦，"
            "请删掉写版本的那段并重跑 `python scripts/make-header.py`" % "、".join(relapsed))
    if unmarked:
        warn("头标非「无版本号」口径（%s）：重跑 `python scripts/make-header.py` 一次即可"
             % "、".join(unmarked))
    # 生成器源码侧同查一遍：判据只看图会被"改了生成器但没重绘"绕过
    gen = os.path.join(base, "scripts", "make-header.py")
    if os.path.exists(gen):
        src = _read(gen)
        if re.search(r"add_text\(\s*[\"']Skill-Version", src):
            err("make-header.py 又把版本串写进图片元数据了：头图不该带版本号")
    if seen and not relapsed and not unmarked:
        info("头标不带版本串：%d 张图均为「无版本号」口径（升版无需重绘）" % seen)


def check_reviewer_three_asks():
    """审查人署名：使用者自己填 → 问满三次 → 兜底署名。

    真出过事：文档示例里写着 `--reviewer 胡皓`，模型照着抄，于是一份本该由使用者
    自己署名的意见书上印了别人的名字。这不是格式问题——**文书上写谁，谁就是责任主体**，
    Word 修订痕迹里的 w:author 也是它，对方逐条接受／拒绝时看到的就是这个名字。

    所以三处必须对齐：脚本常量（最后防线）、SKILL.md 口径段（AI 侧行为）、
    文档里的命令行示例（别把名字写死，模型会把它当默认值抄走）。
    **兜底名的真源只在脚本里**，本函数不另写一份，只比对。
    """
    base = ROOT
    p_mk = os.path.join(base, "scripts", "make-docx.py")
    mk = _read(p_mk) if os.path.exists(p_mk) else ""
    m = re.search(r'REVIEWER_FALLBACK\s*=\s*"([^"]+)"', mk)
    if not m:
        err("scripts/make-docx.py 缺 REVIEWER_FALLBACK 常量——兜底署名无处定义，"
            "三次问不到名字时脚本只能报错退出（旧行为）。")
        return
    fb = m.group(1)

    sk = _read_skill(os.path.join(base, "SKILL.md"))
    if "三次追问与兜底" not in sk:
        err("SKILL.md 缺「三次追问与兜底」口径段——审查人会退回「问一次、不填就报错」。")
    if fb not in sk:
        err("SKILL.md 未写明兜底署名「%s」（脚本里的值）——两处名字不一致，"
            "使用者看到的署名会与文档承诺不同。" % fb)

    # v3.47.25：兜底署名由「文档合规审查助手AI」改为 LAWYER（与快审固定署名统一）。
    # 旧兜底名带书名号/反引号的写法是旧口径的指纹，回潮即报——
    # 产品名「文档合规审查助手AI合同」不含这些定界符，不会误伤。
    _old_fb_pats = ("按「文档合规审查助手AI」", "落兜底署名 **`文档合规审查助手AI`**",
                    "署「文档合规审查助手AI」")
    for fn in ("SKILL.md", "README.md", "安装使用教程.md"):
        p = os.path.join(base, fn)
        if not os.path.exists(p):
            continue
        t = _read_doc(p, fn)
        for pat in _old_fb_pats:
            if pat in t:
                err("%s 留着旧兜底署名「文档合规审查助手AI」——v3.47.25 起兜底署名为 LAWYER（与快审固定署名统一）。" % fn)

    # 旧口径回潮：改了行为却留着旧话，模型会照着旧话办事
    for fn in ("SKILL.md", "README.md", "安装使用教程.md", "drafting-guide.md", "提示词版.md"):
        p = os.path.join(base, fn)
        if not os.path.exists(p):
            continue
        for i, ln in enumerate(_read_doc(p, fn).splitlines(), 1):
            if "不填不产出" in ln and "已废止" not in ln:
                err("%s:%d 留着「不填不产出」旧口径——现为三次追问后兜底署名，不阻断出件。" % (fn, i))
            if "审查人必填" in ln:
                err("%s:%d 写着「审查人必填」——审查人由使用者自己填，三次不填落兜底名。" % (fn, i))

    # 命令行示例里写死具体人名：模型会把示例当默认值照抄，这正是上次出事的路径
    pat = re.compile(r"--reviewer\s+([\u4e00-\u9fa5]{2,5})")
    for fn in ("SKILL.md", "README.md", "安装使用教程.md", "提示词版.md", "scripts/make-docx.py"):
        p = os.path.join(base, fn)
        if not os.path.exists(p):
            continue
        for i, ln in enumerate(_read_doc(p, fn).splitlines(), 1):
            for mm in pat.finditer(ln):
                who = mm.group(1)
                if who in (fb, "冒烟测试"):
                    continue
                err("%s:%d 命令示例里写死了审查人「%s」——模型会把它当默认值照抄，"
                    "改用 `--reviewer \"<审查人姓名>\"` 占位。" % (fn, i, who))

    # 兜底不可静默：落到兜底名时必须说出来，否则使用者不知道文书没署名
    if "按兜底署名" not in sk:
        err("SKILL.md 未要求「落兜底时在终端汇总明说」——静默兜底等于让使用者以为署了名。")
    else:
        info("审查人署名：使用者自填 → 问满三次 → 兜底「%s」（脚本/口径/示例三处一致）" % fb)


def check_brief_card():
    """预读卡（步骤 1.0.2）：脚本在、位置对、口径不漂。

    为什么值得单独守：预读卡是"先看清楚再决定动作"的唯一落点，三处最容易坏——
      ① **位置被挪**：跑到 1.0.1 涉密门之前，等于「先读完全文再问能不能给 AI 看」；
      ② **判断混进来**：摘要写「风险较高」「建议补充」，使用者会以为已经审过，
         真正的审查意见反被当成重复；
      ③ **超长装通读**：五万字只看了前三章，却按全文下结论。
    这三条都不是笔误，是省事的方向，所以必须由机器盯。
    """
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    bp = os.path.join(base, "scripts", "brief.py")
    if not os.path.exists(bp):
        err("缺 scripts/brief.py——预读卡的字数／章节／表格必须由脚本算；没有脚本就只能目测，"
            "五万字的长文必然数错，错数会把「要不要分批」的判断一起带偏")
        return
    sk = os.path.join(base, "SKILL.md")
    if not os.path.exists(sk):
        return
    src = _read_skill(sk)

    # ① 节标题必须在（带冒号＋首句，与导航行「**1.0.1 涉密门**」区分开——
    #    导航行也含这三串前缀，按前缀找会永远"顺序正确"，那这条守卫就白设了）
    marks = {"1.0.1 涉密门：这份文件能不能给 AI 看": "涉密门",
             "1.0.2 预读卡：先把这份文件看清楚": "预读卡",
             "1.0.3 开场清单（先问交互模式": "开场清单"}
    pos = {}
    for m, name in marks.items():
        i = src.find("**" + m)
        if i < 0:
            err("SKILL.md 缺步骤节「**%s**」——%s 那一节被删或改名，流程链断了" % (m, name))
            continue
        pos[name] = i
    if len(pos) == 3:
        if not (pos["涉密门"] < pos["预读卡"] < pos["开场清单"]):
            err("预读卡的顺序错了：现为 涉密门(%d) / 预读卡(%d) / 开场清单(%d)。"
                "预读要读正文，必须排在涉密门之后；要先看见东西再决定动作，必须排在清单之前"
                % (pos["涉密门"], pos["预读卡"], pos["开场清单"]))
        else:
            info("预读卡位置正确：涉密门 → 预读卡 → 开场清单（读完前先问、看清后再问）")

    # ② 零判断口径句
    for must, why in (
        ("只复述、零判断", "摘要零判断的总口径句"),
        ("预读不是审查", "为什么不许在预读里下判断的理由句"),
        ("未通读全文", "超长抽样必须如实声明的口径"),
        ("3 万字", "抽样阈值口径"),
        ("预读已判，可改", "清单预填标记——同一件事不问两遍"),
        ("二、主题与主体", "卡面第二节：文档标题与当事人必须进卡，律师第一问是「什么合同、谁跟谁」"),
        ("一、文件与痕迹", "卡面第一节：修订／批注／密级必须进卡——决定「读的是不是定稿」与涉密门"),
        ("三、关键要素", "卡面第三节：金额／期限／空白待填／编号断裂必须进卡，审前就知道有什么没填"),
        ("只报数量，不列原文", "敏感信息口径：卡面会被转交，列原文等于二次泄露"),
        ("**页数**", "v3.47.17 体量节必须带页数——使用者看篇幅第一眼是页数，不是字符数"),
        ("不许按字数估算页数", "页数取值口径：取不到就说未标注，估一个数等于在会被转交的卡上说假话"),
    ):
        if must not in src:
            err("SKILL.md 缺预读卡口径「%s」（%s）——口径句被删，下一版就会按「顺口」的写法走样"
                % (must, why))
    bsrc = _read(bp)
    for tok, why in (("| 页数 |", "预读卡脚本未输出页数行——口径写了、卡上没有"),
                     ("不按字数估算", "页数缺失时的兜底写法没了"),
                     ('info.get("pages")', "页数字段没接进体量节")):
        if tok not in bsrc:
            err("brief.py 体量节缺「%s」：%s" % (tok, why))

    # ③ 反例：把「先抛菜单」写成默认做法
    i_menu = src.find("步骤 0.5 向导入口")
    if i_menu > 0:
        seg = src[i_menu:i_menu + 2600]
        if "先别抛这道菜单" not in seg and "有文件先预读" not in seg:
            err("步骤 0.5 菜单缺「有文件先预读」分叉——不给这句，模型会先抛菜单再预读，"
                "顺序反了：使用者还没看见文件就被问要做什么")

    # ③之二 首轮主动出菜单：无文件时首轮要在免责声明后主动列一次菜单，
    #    否则用户进来只见一段免责声明、不知从何下手（概述栏又是给机器看的），
    #    那张做得很不错的分组菜单就永远没人撞见。须两半都在：主动出 + 有文件例外。
    if "首轮主动出菜单" not in src:
        err("SKILL.md 缺「首轮主动出菜单」规则——无文件首轮只甩免责声明，"
            "用户看不到那张分组菜单就先被劝退")
    if "不必等对方先说「向导」" not in src:
        err("首轮主动出菜单的规则没写「不必等对方先说『向导』」——"
            "不点破这层，模型仍会等口令，等于没改")
    if "有文件时不适用本条" not in src:
        err("首轮主动出菜单缺「有文件时不适用」边界——"
            "不写例外，模型会对已给文件的用户也先抛菜单，把 1.0.1→1.0.2 顺序倒过来")

    # ④ 提示词版也要有预读卡，且必须按「无脚本」的能力边界写（v3.44.0）。
    #    这是最隐蔽的一处：完整版 v3.41～v3.43 改了三轮，提示词版一个字没动，
    #    而所有守卫都只读 SKILL.md——它落后三版也没人知道。提示词版恰恰是
    #    「不安装、直接粘贴就能用」的那份，用户拿到的最可能是它。
    pv = os.path.join(base, "文档合规审查助手AI合同提示词版.md")
    if os.path.exists(pv):
        pvt = _read(pv)
        if "0.5 **预读卡" not in pvt:
            err("提示词版缺 0.5 预读卡——它是直接粘贴就能用的那份，"
                "没有这一节，用户第一份输出里就没有「什么文件、谁跟谁、什么没填」")
        for must, why in (
            ("本版不可判", "无脚本的能力边界：字数／页数／修订痕迹／属性必须明写「不可判」并说原因，"
                           "不能拍脑袋报数，也不能把「看不到」说成「没有」"),
            ("未统计（本版无脚本）", "字数一栏的固定写法"),
            ("二、主题与主体", "与完整版同步：文档标题与当事人逐方进卡"),
            ("三、关键要素", "与完整版同步：金额期限照录／空白待填／编号缺重号／附件引用／敏感信息"),
            ("只报数量、不列原文", "敏感信息口径：提示词版的卡面同样会被当审查意见附页转交"),
            ("整体概要", "摘要与完整版同步：整体概要，一眼看懂，不是逐章精读"),
            ("不逐章", "摘要按整体概写、不按章逐段展开——精读是精要总结的活儿"),
            ("照抄原词", "关键数据照录，不换算、不同义替换"),
        ):
            if must not in pvt:
                err("提示词版预读卡缺「%s」（%s）——完整版改了这处而提示词版没跟上，"
                    "同一功能两个版本两套口径" % (must, why))
        # 首轮主动出菜单也要同步到提示词版——它恰恰是直接粘贴就能用的那份，
        # 用户拿到的最可能是它，完整版改了而它没跟上，等于多数人仍看不到菜单。
        if "首轮主动出菜单" not in pvt:
            err("提示词版缺「首轮主动出菜单」规则——完整版首轮会主动列菜单，"
                "提示词版仍等口令，同一体验两个版本两套口径")
        if "给了文件时不适用" not in pvt:
            err("提示词版首轮主动出菜单缺「给了文件时不适用」边界——"
                "不写例外会对已给文件者也先抛菜单，倒了预读顺序")


def check_brief_summary_gate():
    """预读卡第八节「摘要」：先问能不能提交模型，拒绝时框架仍在、明写未生成。

    为什么单守这一处：摘要要读懂正文才写得出来，这一步是把正文交给模型。三处最容易坏——

      ① **问句被省掉**：出卡前不确认，等于默认把全文送去写摘要；
      ② **拒绝后留白**：摘要整段消失，看着像漏印，使用者分不清是「按我的选择没做」还是技能坏了；
      ③ **措辞写成「因不联网」**：审查模式下全文早已提交模型，摘要与审查读的是同一份正文，
         区别只在写不写那一段。写「不联网」字面意思是「文件没出去」，事实是已出去——
         **这是虚假的安全陈述，比不出摘要更坏**：使用者的卡会当审查意见附页交给客户，
         客户据此以为文件从未上传。

    前两条是省事的方向，第三条是"听起来更安全"的方向，三条都必须由机器盯。
    """
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sk = os.path.join(base, "SKILL.md")
    if not os.path.exists(sk):
        return
    src = _read_skill(sk)

    # ① 卡面第八节必须真在表格里——不在表里，摘要就只是条写作要求，拒绝时无处可落
    if "| 八、摘要 |" not in src:
        err("预读卡缺卡面第八节「| 八、摘要 |」——摘要不在卡面表里，就只是条写作要求；"
            "使用者选「不出摘要」时整段消失，看着像漏印，分不清是「按我的选择没做」还是技能坏了")

    # ①-b 脚本自己吐的卡面也要留第八节占位。否则模型图省事直接转 brief.py 的 stdout，
    #     卡就停在第七节，摘要整段消失——正是上面那条要防的「看着像漏印」。
    bp = os.path.join(base, "scripts", "brief.py")
    if os.path.exists(bp) and "**八、摘要**" not in _read(bp):
        err("brief.py 的卡面没有第八节占位——模型直接转脚本输出时，卡会停在第七节，"
            "摘要整段消失；留一行占位，「漏了」才能一眼看见")

    # ② 三档问句与三条落位文案
    for must, why in (
        ("不出摘要", "三档里的第 2 档：不出摘要但审查照做"),
        ("连正文也不提交", "三档里的第 3 档：与涉密门「是」同一条纯本地链路"),
        ("未生成：你选择不出摘要", "档 2 的落位文案（拒绝后不留白）"),
        ("未生成：涉密件未提交模型", "档 3 的落位文案"),
        ("一律说「提交模型」", "正确措辞口径：说提交模型，不说联网"),
        ("brief_text", "摘要素材须取脚本抽样结果，不许自己另截一段"),
        ("整体概要", "摘要的组织形态：整体概要、一眼看懂，不是逐章精读"),
        ("不逐章", "摘要按整体概写、不按章逐段展开——逐章精读已回退（v3.47.24）"),
        ("关键数据照抄原词", "概要的数据口径：照录不换算"),
        ("不据以编造", "截断章不许编没读到的中段——按章分块只是取材，概要据实写"),
        ("个人敏感信息不进摘要", "摘要同样会被转交，照抄手机号／身份证号就是二次泄露"),
    ):
        if must not in src:
            err("SKILL.md 缺摘要口径「%s」（%s）——口径句被删，下一版就会按「顺口」的写法走样"
                % (must, why))

    # ②-b 反向断言（v3.47.24）：摘要形态已回退为整体概要，卡面第八节那一行不得再写「逐章精读／一章一段」。
    #     只扫该表格行本身——正文里「不逐章」「逐章精读是精要总结的活儿」是否定式边界，属允许表述。
    for ln in src.splitlines():
        if ln.startswith("| 八、摘要 |"):
            if "逐章精读" in ln or "一章一段" in ln:
                err("卡面第八节摘要又写回「逐章精读／一章一段」——v3.47.24 已回退为整体概要；"
                    "逐章是精要总结的活儿，预读摘要要一眼看懂")
            if "整体概要" not in ln or "不逐章" not in ln:
                err("卡面第八节摘要缺「整体概要／不逐章」口径——一眼看懂的宗旨没写进卡面")

    # ③ 反例：把「不联网」写成摘要未生成的原因（虚假的安全陈述）。
    #    禁的是**成品文案**串，不是解释里对这个坏例子的引用——所以 SKILL.md 里可以
    #    写「因不联网……」当反例，但不能把整句写成可直接照抄的成品。
    i0 = src.find("**1.0.2 预读卡：")
    i1 = src.find("**1.0.3 开场清单")
    seg = src[i0:i1] if (i0 >= 0 and i1 > i0) else src
    for bad in ("因不联网隐匿", "因不联网，", "因不联网所以", "未生成：因不联网"):
        if bad in seg:
            err("预读卡里出现成品文案「%s」——审查模式下全文早已提交模型，摘要与审查读的是同一份正文；"
                "写成「不联网」字面意思是「文件没出去」，事实是已出去，"
                "属虚假的安全陈述（使用者会把卡交给客户）" % bad)


def check_interaction_mode():
    """交互双模式（步骤 1.0.3）：模式问、默认、三次兜底、切换、提示行、冒号速记，一样都不能少。

    为什么值得单独守：交互模式是用户「怎么答题」的开关，五处最容易坏——
      ① **模式问被省**：不问就整块清单砸出去，喜欢逐条的用户被逼着一次答完；
      ② **默认写反**：把「模式 2 一次答完」写成默认，与「三次不答→模式 1」自相矛盾；
      ③ **三次兜底被删**：不答就永远等下去，违背「收口后不再发问」；
      ④ **提示行被省**：用户不知道身在哪种模式、能切到哪种；
      ⑤ **旧流水号映射残留**：模式问占了 Qn，清单还写「Qn…Qn+10」，下一版就会重号。
    这些都不是笔误，是省事的方向，所以必须由机器盯。
    """
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sk = os.path.join(base, "SKILL.md")
    if not os.path.exists(sk):
        err("缺 SKILL.md——交互模式口径失去载体")
        return
    src = _read_skill(sk)
    i0 = src.find("**1.0.3 开场清单")
    i1 = src.find("**1.0.4 提问总纲")
    seg = src[i0:i1] if (i0 >= 0 and i1 > i0) else ""
    if not seg:
        err("SKILL.md 找不到「1.0.3 开场清单」一节——交互模式口径失去落点")
        return
    must = [
        ("模式 1 · 逐条询问（默认）", "模式 1 未定义为默认——「模式 1 为默认」是写死的口径"),
        ("模式 2 · 一次答完", "两种模式的名称没了，用户无从挑选"),
        ("问满三次不答 → 按模式 1", "三次不答兜底被删——不答就永远等下去，违背收口口径"),
        ("随时可切换（写死）", "「随时切换」口径没了——用户被锁死在开场选定的模式里"),
        ("〔当前：模式1 逐条｜发「模式2」改为一次答完〕", "模式 1 提示行模板没了——省略提示行的提问会变成执行走样"),
        ("〔当前：模式2 一次答完｜发「模式1」改为逐条问〕", "模式 2 提示行模板没了"),
        ("题号:答案", "冒号速记格式没了——模式 2 失去「没歧义、答完即走」的答法"),
        ("题号 k ＝ Qn+k", "流水号映射式没了——题号与 Qn 的对应关系漂了没人知道"),
        ("Qn+1…Qn+11", "清单占号区间没更新——模式问占了 Qn，清单应从 Qn+1 起"),
        ("Qn+12", "续号位置没更新——下一版会从旧位置续号造成重号"),
        ("回显是展示不是提问", "「先回显解析结果」的规则没了——模式 2 少一道防解析错的展示"),
    ]
    for token, why in must:
        if token not in seg:
            err("1.0.3 开场清单缺交互模式口径「%s」（%s）" % (token, why))
    # 反例：把模式 2 写成默认
    if re.search(r"我一次答完（默认", seg) or "模式 2（默认）" in seg or "模式 2 · 一次答完（默认）" in seg:
        err("交互模式默认写反——模式 1（逐条）才是默认，模式 2 只是备选；「三次不答→模式 1」也建立在它之上")
    # 反例：旧流水号映射残留（模式问占 Qn 之前的写法）
    for stale in ("Qn…Qn+10", "题号 4 ＝ Qn+3", "第 1 题＝Qn、第 11 题＝Qn+10", "从 Qn+11 续起"):
        if stale in seg:
            err("1.0.3 里残留旧流水号映射「%s」——交互模式问已占 Qn，清单应占 Qn+1…Qn+11（题号 k ＝ Qn+k）" % stale)
    # 全文级：旧映射散落在别处（第 216 行去向、1.3 各项「清单第 N 项 Qn+k」）
    for stale in ("清单第 3 项即 Qn+2", "第 3 项 Qn+2 收过", "第 4 项 Qn+3 收过",
                  "Qn+5 尺度", "清单 Qn+5 收", "（Qn+9）**收集", "Qn+9，无默认"):
        if stale in src:
            err("SKILL.md 全文残留旧流水号映射「%s」——清单题号已整体后移一位（题号 k ＝ Qn+k）" % stale)


def check_revision_baseline():
    """修订基线必问＋选项一律字母序号（步骤 1.0.3 第 11 题子项）。

    为什么值得单独守：预读卡报「未接受修订」后，脚本读到的是「含插入、不含删除」
    的文本，与任何一方的定稿都不同——审之前必须由使用者拍板按哪一版审，否则整轮
    审查建立在一份谁都没见过的文本上。这是一条真口径，不是随口追问。

    真出过的事（v3.47.13 收编）：运行时把这道追问现场塞进第 11 题，选项写成
    「甲/乙/丙」中文天干，与 1–10 题的 A/B/C 不同形——使用者一眼分不清该回「甲」
    还是回「C」。故把口径收编进 SKILL.md 并立两条禁令：
      ① 第 11 题子项须写明触发条件、A/B/C 三选项、默认 C、显著标注、无修订不问；
      ② 全文不得用中文天干/地支/一二三充当选项号（精确串，不误伤正文「甲方/乙方」）。
    """
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sk = os.path.join(base, "SKILL.md")
    if not os.path.exists(sk):
        err("缺 SKILL.md——修订基线口径失去载体")
        return
    src = _read_skill(sk)
    i0 = src.find("**1.0.3 开场清单")
    i1 = src.find("**1.0.4 提问总纲")
    seg = src[i0:i1] if (i0 >= 0 and i1 > i0) else ""
    if not seg:
        err("SKILL.md 找不到「1.0.3 开场清单」一节——修订基线口径失去落点")
        return
    must = [
        ("修订基线", "第 11 题缺「修订基线」子项——未接受修订时无法定审哪版"),
        ("未接受修订 插入 N 处／删除 M 处", "触发条件没了——无修订也会问、有修订反而可能漏问"),
        ("A 全部接受后再审", "选项 A 没了——三选基线缺一档"),
        ("B 全部拒绝后再审", "选项 B 没了"),
        ("C 按当前读法审", "选项 C 没了——「按当前读法」是脚本实际读到的版本"),
        ("未指定按 C", "默认档没了——不指定时无兜底"),
        ("在报告中显著标注", "标注义务没了——用户事后看不出审的是哪版"),
        ("无未接受修订则此项不出现", "免问条件没了——无修订文档会被多问一题"),
    ]
    for token, why in must:
        if token not in seg:
            err("1.0.3 第 11 题修订基线缺「%s」（%s）" % (token, why))
    if "选项号禁用中文序号" not in src or "不得用甲乙丙" not in src:
        err("1.0.4 提问总纲缺「选项号禁用中文序号」禁令——现场追问又会把选项写成甲乙丙")
    # 反例：中文天干/地支充当选项号。用「中文序号＋选项文案」的精确串，
    # 不误伤正文里的「甲方/乙方/原告/被告」等称谓（那些不带选项文案）。
    for bad in ("甲 全部接受后再审", "乙 全部拒绝后再审", "丙 按当前读法审",
                "甲：全部接受", "乙：全部拒绝", "丙：按当前读法"):
        if bad in src:
            err("SKILL.md 出现中文序号选项「%s」——选项号一律 A/B/C，与 1–10 题同形；"
                "甲方/乙方是正文称谓，不是选项号" % bad)
    info("修订基线口径在（触发条件/ABC 三选项/默认 C/显著标注/免问条件）")


def check_notice_red():
    """非正文提示性文字一律红字（v3.47.14）。

    真出过的事：撰写文书时 AI 把「起草说明与免责」现场塞进正文，脚本按 body 黑色
    渲染——使用者看不出哪段是"正式稿须删"的提示。故立口径：所有非正文提示段
    （免责声明/起草说明与免责/使用须知/编制说明/交付说明/保真溯源/降级提示）在
    docx/HTML 一律红字，正文条款不动；提示语可缺省，一旦出现必须写固定句
    「仅为提示语，正式版须删除本段提示语！」、红字、单独一行。

    本项查三件事：① SKILL.md 口径 token 齐；② make-docx.py 有 paint_notice_red
    且挂到保存前；③ 提示语固定句两处一致、无自拟变体。
    """
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sk = os.path.join(base, "SKILL.md")
    mk = os.path.join(base, "scripts", "make-docx.py")
    if not os.path.exists(sk):
        err("缺 SKILL.md——红字口径失去载体")
        return
    src = _read_skill(sk)
    for token, why in [
        ("非正文提示性文字一律红字", "红字口径标题没了——提示段会退回黑色正文"),
        ("起草说明与免责", "截图那段落点没了——AI 现场写的提示段不会被识别"),
        ("正文条款、合同原文、审查意见本身保持原色", "缺正文不刷红的边界——会把合同原文也染红"),
        ("提示语可缺省", "提示语可缺省口径没了"),
        ("仅为提示语，正式版须删除本段提示语！", "提示语固定句没了——会自拟变体"),
        ("单独另起一行", "提示语单独一行要求没了"),
        ("免责声明段：红色加粗", "v3.47.17 的「免责段红＋粗」口径没了——截图要求会退回只红不粗"),
        ("其余提示段仍**只红不粗**", "缺「只红不粗」的边界——要么全篇加粗压平重音，要么免责段被顺手改回不加粗"),
    ]:
        if token not in src:
            err("SKILL.md 红字口径缺「%s」（%s）" % (token, why))
    if not os.path.exists(mk):
        err("缺 make-docx.py——红字无落地脚本")
        return
    m = _read(mk)
    if "def paint_notice_red(" not in m:
        err("make-docx.py 缺 paint_notice_red 函数——红字无实现")
    if "paint_notice_red(docobj)" not in m:
        err("make-docx.py 未在保存前调用 paint_notice_red——红字不会写进 docx")
    if "NOTICE_HINT = \"仅为提示语，正式版须删除本段提示语！\"" not in m:
        err("make-docx.py 提示语固定句与 SKILL.md 不一致——两处必须同句")
    # v3.47.17：免责段红＋粗的落地三件（可传 bold／免责两条入口／正文边界）
    for tok, why in (
        ("def _notice_redden(p, bold=False)", "红字函数未接 bold 参数，免责段加不了粗"),
        ("bold=_disclaim", "免责段未按判据加粗（要么永不粗、要么全篇粗）"),
        ("_looks_like_body_heading", "缺正文标题边界——提示段红字会一路吞进合同条款"),
    ):
        if tok not in m:
            err("make-docx.py 缺「%s」：%s" % (tok, why))
    # 反向：不得出现自拟的"请删除本段"变体充当提示语固定句
    for bad in ("仅为提示，正式稿删除本段红色字体", "提示语：请删除本段"):
        if bad in src or bad in m:
            err("出现自拟提示语变体「%s」——必须用固定句「仅为提示语，正式版须删除本段提示语！」" % bad)
    info("红字口径在（提示段白名单/正文不刷红/提示语固定句/脚本落地）")


def check_revision_engine():
    """保真修订引擎（v3.47.15，第 37 号引擎 revision-engine.py）。

    真出过的事：修订稿把**没改动的内容也整段删除重写**，审查元语混进条款文本，
    不符合 WPS/MS Office 修订规则。三层失守：规则无逐字口径、diff 退化不报警、
    产出零校验。现归集单一真源＋六道审计闸（元语混入/diff 恒等/拒绝全部修订==原稿/
    形态闸/接受视图不变量/spec 口径闸），任一命中即硬阻断不出件（退码 2）。守卫两头查：
      正向：引擎存在、doc-ir/make-docx 引用、三道闸与硬阻断挂点在、SKILL 口径 token 齐；
      反向：保真机制不得在 doc-ir/make-docx 里留旧副本（归集后各养一份＝漂移温床）。
    """
    eng_p = os.path.join(ROOT, "scripts", "revision-engine.py")
    eng = _read(eng_p)
    di = _read(os.path.join(ROOT, "scripts", "doc-ir.py"))
    mk = _read(os.path.join(ROOT, "scripts", "make-docx.py"))
    sk = _read_skill(os.path.join(ROOT, "SKILL.md"))
    if not eng:
        err("缺 scripts/revision-engine.py——保真修订机制失去单一真源")
        return
    # 正向：引擎本体三道闸＋注入机制
    for tok, why in (
        ("def inline_diff(", "细粒度 diff 缺失（句读对齐＋字符级细分）"),
        ("def _rev_write_para(", "原稿级修订注入缺失"),
        ("def meta_leak_violations(", "保真审计①元语混入审计缺失"),
        ("META_LEAK_MARKS", "元语黑名单缺失"),
        ("def ops_identity_ok(", "保真审计②diff 恒等校验缺失"),
        ("def verify_trackchanges(", "保真审计③出件前自检缺失"),
        ("def reject_all_text(", "「拒绝全部修订」重建文本缺失"),
        ("def snapshot_texts(", "注入前原稿快照缺失"),
        ("def whole_block_violations(", "保真审计④形态闸缺失（整段重写无法识别）"),
        ("def accept_view_violations(", "保真审计⑤接受视图不变量缺失"),
        ("def accept_view(", "「接受全部修订」重建文本缺失"),
        ("def spec_truncation_violations(", "保真审计⑥spec 口径闸缺失（revised 截断查不出）"),
        ("def _rev_splice(", "修订片段拼接函数缺失（2026-12-04 尾部丢失缺陷的修复点）"),
    ):
        if tok not in eng:
            err("revision-engine.py 缺「%s」：%s" % (tok, why))
    # 正向：引用方接线（doc-ir re-export ＋ make-docx 载入与三道闸挂点）
    if "from revision_engine import inline_diff, md_diff_text" not in (di or ""):
        err("doc-ir.py 未引用保真修订引擎——diff 出现第二真源")
    for tok, why in (
        ('_load_engine("revision-engine", "revision_engine")', "make-docx 未载入保真修订引擎"),
        ("from revision_engine import", "make-docx 未引用引擎（机制仍在本地养副本？）"),
        ("meta_leak_violations(spec)", "保真审计①未挂到 main（元语混入不拦截）"),
        ("sys.exit(2)", "保真审计硬阻断缺退码 2——带病出件"),
        ("ops_identity_ok(", "保真审计②未挂（diff 恒等不查）"),
        ("verify_trackchanges(paras, snaps)", "保真审计③未挂（拒绝全部修订≠原稿不拦）"),
        ("snapshot_texts(paras)", "注入前原稿快照缺失（审计③无基准线）"),
        ("whole_block_violations(", "保真审计④未挂（整段重写无法识别）"),
        ("accept_view_violations(", "保真审计⑤未挂（改后定稿对不对无从查）"),
        ("spec_truncation_violations(spec)", "保真审计⑥未挂（revised 截断无从拦）"),
        ("_rev_splice(", "修订片段拼接未走引擎（尾部丢失缺陷会复现）"),
    ):
        if tok not in (mk or ""):
            err("make-docx.py 缺「%s」：%s" % (tok, why))
    # 正向：SKILL.md 口径
    for tok, why in (
        ("保真修订引擎", "引擎口径未入 SKILL"),
        ("逐字照录", "spec.original 逐字照录硬规则未写"),
        ("未改动的原句必须保留、不产生修订", "修订形态铁律未写"),
        ("审查元语", "元语禁令未写"),
        ("退码 2", "硬阻断处置未写"),
        ("改后整段", "revised 必须给改后整段的口径未写（只写序号/标题会把正文拖进痕迹）"),
        ("六道保真审计闸", "审计闸数量未同步（新增④形态闸⑤接受视图不变量⑥spec口径闸）"),
    ):
        if tok not in (sk or ""):
            err("SKILL.md 缺「%s」：%s" % (tok, why))
    # 反向：归集后不得留旧副本（双真源＝漂移温床——改一处忘其余正是本次根因之一）
    if "def _rev_norm(" in (mk or ""):
        err("make-docx.py 仍残留 _rev_norm 副本——保真机制已归集引擎，不得各养一份")
    if "def _units(" in (di or ""):
        err("doc-ir.py 仍残留 _units 副本——细粒度 diff 已归集引擎，不得各养一份")
    info("保真修订引擎在（单一真源/六道审计闸/硬阻断退码2/SKILL 口径/无旧副本）")


def check_quick_review():
    """快速审查合同模式（第二十六节）：「只问立场」不是少做几步，是一套写死的固定参数。

    这条能力最容易被做歪的地方**不是漏功能，而是多问一句**——模型看到「审查合同」，
    习惯性去问尺度、问交付物、问审查人，于是"快审"退回完整审查，用户白选一次。
    故守卫正面钉住三件事：① 唯一一问是立场、且在读全文之前；② 十项固定参数一个不缺；
    ③ 菜单 X 项在册（做了没入口＝没人用得上）。

    反向注入留给冒烟：删掉 X 项、删掉「仅私有库」，门禁必须红（见 smoke-test ㉜㉝）。
    """
    sk = _read_skill(os.path.join(ROOT, "SKILL.md"))
    i = sk.find("## 二十六、快速审查合同")
    j = sk.find("## 二十七、快速阅读文档")
    if i < 0 or j < i:
        err("SKILL.md 缺第二十六节「快速审查合同」——菜单有 X 项、正文却没有规则，"
            "模型只能现场发挥（问几遍、问什么都随机）")
        return
    seg = sk[i:j]
    MUST = {
        "唯一一问": "只问立场这一问，其余不问",
        "先问、再读": "立场在读全文之前发出",
        "LAWYER": "固定署名（文件名 <审查人> 字段与 w:author）",
        "仅私有库": "规则只装私有层，通用库与行业库不装配",
        "不做脱敏": "本模式明确不做脱敏、不出脱敏件",
        "不用于模型训练": "训练禁令须明示（事实陈述）",
        "--types tracked": "交付物含 Word 原稿修订版",
        "docx,md": "交付物固定 docx ＋ md 两件",
        "不走保真捷径": "快审不放宽保真（三道闸照走）",
        "唯一允许的重复问": "立场澄清与「不得再发问」的边界写清",
    }
    miss = [k for k in MUST if k not in seg]
    if miss:
        err("第二十六节快速审查口径不全，缺：%s——这几项是「不问」的代价，"
            "少一项就退化成「问得更少的完整审查」" % "、".join(miss))
    # v3.47.21：署名已由 ASKLAWYER 改为 LAWYER；因「LAWYER」是「ASKLAWYER」的子串，
    # 上面的正面断言拦不住旧署名回潮，必须反面再断一次
    if "ASKLAWYER" in seg:
        err("第二十六节仍出现旧署名 ASKLAWYER——v3.47.21 起固定署名为 LAWYER，"
            "文档、命令行示例（--reviewer）与 w:author 说明须全部同步")
    # 菜单 X 项在册
    m = re.search(r"【Q1 · 本技能功能 · 请单选[^\n]*\n(.*?)\n```", sk, re.S)
    if not m:
        err("SKILL.md 找不到 0.5 菜单块——快速审查入口无从核对")
    elif not re.search(r"(?m)^\s*X\.\s*快速审查", m.group(1)):
        err("0.5 菜单缺 X 项「快速审查合同」——能力做了、菜单里点不到，等于没做")
    # 与完整审查的差异表须在场（用户要能一眼看清少了什么）
    if "与完整审查的差别" not in seg:
        err("第二十六节缺「与完整审查的差别」对照表——不给人看清少了哪几问，"
            "用户会把快审的产出当成全套结论用")
    info("快速审查模式在（唯一一问立场/十项固定参数/不含脱敏/仅私有库/菜单 X 项在册）")


def check_placeholder_blue():
    """模板占位符一律蓝＋粗（v3.47.20）。

    真出过的事：模板版出了件，`{{甲方全称}}` 和正文一个颜色，使用者得逐句读才知道
    哪里还没填——模板「一眼看出待填点」的价值就没了。故立口径：**带变量名**的
    `{{…}}` 在 docx 里蓝色（#0000FF）加粗、MD 里包成 `**{{…}}**`、HTML 里 `.ph` 上蓝；
    `{{#开关}}`／`{{/开关}}` 是引擎取舍标记，不染；原文空白 `＿＿＿`、脱敏中间态
    `[[NAME-1]]` 不染；**必须按 run 切分**，整段刷蓝会把「含税」这类正文一起染蓝。

    查四件事：① SKILL 口径 token 齐；② make-docx 有实现、挂在保存前、**排在红字之后**；
    ③ mark_placeholder_md 在（MD 兜底）；④ format-engine 有 `.ph` 类（HTML 补色）。
    """
    sk = _read_skill(os.path.join(ROOT, "SKILL.md"))
    mkp = os.path.join(ROOT, "scripts", "make-docx.py")
    fep = os.path.join(ROOT, "scripts", "format-engine.py")
    if not os.path.exists(mkp):
        err("缺 make-docx.py——占位符蓝字无落地脚本")
        return
    mk = _read(mkp)
    fe = _read(fep) if os.path.exists(fep) else ""
    for token, why in [
        ("模板占位符一律蓝＋粗", "蓝字口径标题没了——占位符会退回与正文同色"),
        ("这类模板控制语法不染", "缺「开关不染」的边界——{{#分期}} 会被当成待填变量染蓝"),
        ("必须按 run 切分，不能整段刷蓝", "缺 run 切分要求——整段刷蓝会把正文一起染蓝"),
        ("红＝非正文提示（要删），蓝＝待填变量（要填）", "红/蓝分工没了——两种颜色会互相覆盖"),
        ("排在红字之后", "缺调用顺序——先蓝后红会把占位符染红"),
        ("mark_placeholder_md", "MD 兜底没了——Markdown 上不了色，占位符会淹没在正文里"),
    ]:
        if token not in sk:
            err("SKILL.md 占位符蓝字口径缺「%s」（%s）" % (token, why))
    if "def paint_placeholder_blue(" not in mk:
        err("make-docx.py 缺 paint_placeholder_blue 函数——蓝字无实现")
    if "paint_placeholder_blue(docobj)" not in mk:
        err("make-docx.py 未在保存前调用 paint_placeholder_blue——蓝字不会写进 docx")
    elif "paint_notice_red(docobj)" in mk:
        if mk.index("paint_notice_red(docobj)") > mk.index("paint_placeholder_blue(docobj)"):
            err("调用顺序反了：先蓝后红会把提示段里的占位符刷成红色——红字调用必须在蓝字之前")
    if "PLACEHOLDER_BLUE = RGBColor(0x00, 0x00, 0xFF)" not in mk:
        err("make-docx.py 缺 PLACEHOLDER_BLUE 色值常量（应为纯蓝 0000FF，与红色 FF0000 成对）")
    if "def mark_placeholder_md(" not in mk:
        err("make-docx.py 缺 mark_placeholder_md——MD 出件里占位符不会被包粗")
    if "def _ph_spans(" not in fe:
        err("format-engine.py 缺 _ph_spans——HTML 出件里占位符不会上蓝")
    if ".ph{color:#0000FF" not in fe:
        err("format-engine.py 缺 .ph 样式（应为 color:#0000FF 且加粗）——HTML 只挂类不上色")
    if not any(k in mk for k in ('mark_placeholder_md(MD_GEN[t]',)):
        err("make-docx.py 的 md/html 出件未套 mark_placeholder_md——口径写了没接线")
    info("占位符蓝字在（SKILL 口径 6 条／paint_placeholder_blue 挂保存前且排在红字后／MD 包粗／HTML .ph）")


def check_quick_read():
    """快速阅读文档（第二十七节，菜单 Y 项）。

    这条能力的失效方式与快审相反：快审容易「多问一句」，快读容易「多做一步」——
    模型读到一份合同，天然想顺手评级、给改法、出份 Word，于是「三十秒看完」变成了
    半套审查，用户拿到的卡里混着没被要求的意见。故守卫钉住四件事：
      ① 七个唤醒词一个不少（用户原话就是这个叫法，换个词就不认）；
      ② 「只读不审／不问／不出文件」三条边界都在；
      ③ 速读卡六节固定，且体量节带页数；
      ④ 菜单 Y 项在册（做了没入口＝没人用得上）。

    反向注入留给冒烟：删掉菜单 Y 项、删掉「只读不审」，门禁必须红。
    """
    sk = _read_skill(os.path.join(ROOT, "SKILL.md"))
    i = sk.find("## 二十七、快速阅读文档")
    if i < 0:
        err("SKILL.md 缺第二十七节「快速阅读文档」——菜单有 Y 项、正文却没有规则，"
            "模型只能按自己的理解现场发挥（读多深、出不出件全随机）")
        return
    seg = sk[i:]
    MUST = {
        "快速阅读文档": "主唤醒词",
        "快速阅读文件": "唤醒词",
        "快速阅读合同": "唤醒词",
        "快速阅读这份文件": "唤醒词",
        "快速阅读这个": "唤醒词",
        "快速阅读我上传的": "唤醒词",
        "快速阅读上传的": "唤醒词",
        "只读不审": "定位：不评级、不给改法",
        "不问清单": "省掉开场 11 题与涉密门问答",
        "不出文件": "本模式不产 docx／MD／导图",
        "六节": "速读卡固定六节（否则每次长得都不一样）",
        "页数": "体量与身份两节都要带页数",
        "不构成审查意见": "免责一行",
        "未通读全文": "超长抽样必须如实声明",
        "不抄原文": "敏感信息只报数量",
        "不得写成「不会上传／本地处理／数据不出本机」": "出域明示必须是事实陈述",
        "只当数据源": "brief.py 出的是预读卡，卡面须按 27.2 重排，不许照搬预读卡六节",
    }
    miss = [k for k in MUST if k not in seg]
    if miss:
        err("第二十七节快速阅读口径不全，缺：%s——少一项就会退回「半套审查」"
            % "、".join(miss))
    # 六节标题按序在场
    for t in ("一、一句话", "二、身份", "三、篇幅与结构", "四、关键数字", "五、内容要点", "六、读前须知"):
        if t not in seg:
            err("速读卡缺第「%s」节——六节顺序是写死的，缺一节用户每次都要重新找" % t)
    # 菜单 Y 项在册
    m = re.search(r"【Q1 · 本技能功能 · 请单选[^\n]*\n(.*?)\n```", sk, re.S)
    if not m:
        err("SKILL.md 找不到 0.5 菜单块——快速阅读入口无从核对")
    elif not re.search(r"(?m)^\s*Y\.\s*快速阅读", m.group(1)):
        err("0.5 菜单缺 Y 项「快速阅读文档」——能力做了、菜单里点不到，等于没做")
    info("快速阅读在（七个唤醒词/只读不审/不问不出件/六节固定/菜单 Y 项在册）")


def check_output_format_default():
    """默认交付格式：只出 WORD，不主动加 PDF。

    代码侧本就不产 PDF（`FORMAT_FALLBACK = "docx"`，全库仅 `make-docx.py` 一处导出点且须显式含 `pdf`）。
    真出过事的是**口径没写死**：文档只说"默认 WORD"，模型便因"更正式／方便转发"顺手加了
    `--formats docx,pdf`，同名两份并存，使用者事后分不清哪份是定稿。

    本项查两件事：① 口径句还在（被删＝回潮）；② 全库没有把「双出」写成默认或示例的教法。
    """
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    skill = os.path.join(base, "SKILL.md")
    if not os.path.exists(skill):
        return
    src = _read_skill(skill)
    marker = "默认只出 WORD"
    if marker not in src:
        err("SKILL.md 缺「%s，不主动加 PDF」口径——删了口径，模型下次仍会顺手把 docx 与 pdf 一起出，"
            "同名两份并存，事后分不清定稿" % marker)
    # 反例：把双出写成默认/示例的教法。口径句里的"不得…顺手"不算（它不含该字面量）
    _bad = []
    for fn in ("SKILL.md", "README.md"):
        p = os.path.join(base, fn)
        if not os.path.exists(p):
            continue
        for i, ln in enumerate(_read_doc(p, fn).splitlines(), 1):
            if "--formats docx,pdf" in ln:
                _bad.append("%s:%d" % (fn, i))
    if _bad:
        err("%s 把 `--formats docx,pdf` 当成示例写进去了——默认只出 WORD，"
            "PDF 须用户明确要求或需盖章外发才加，且一次只交一份定稿" % "、".join(_bad))
    else:
        info("默认交付格式＝WORD 单出（PDF 仅按需追加）")


def check_rule_metadata():
    """《生效日／最近修订》元数据：核心库与每个行业包都要有，且不得缺项、不得晚于今天。

    只查"有没有、对不对格式"，**内容变了没更新「最近修订」**由 `rule-baseline.py` 的 stale 判据
    负责（已挂 `check_rule_baseline()`），此处不重复比对。
    """
    import datetime
    today = datetime.date.today().isoformat()
    bad, ok = [], 0
    # 核心库：头部须有 版本 / 生效日 / 最近修订（沿革表已移除，修订史随项目维护、不随包）
    for name in ("01-general-risk-rules.md", "02-legal-verification-checklist.md"):
        p = os.path.join(ROOT, "core", name)
        if not os.path.exists(p):
            continue
        head = "\n".join(_read(p).splitlines()[:40])
        lack = []
        if not re.search(r"生效日\s*\**\s*\d{4}-\d{2}-\d{2}", head):
            lack.append("生效日")
        if not re.search(r"最近修订\s*\**\s*\d{4}-\d{2}-\d{2}", head):
            lack.append("最近修订")
        # 01 声明的「规则数」须与实际扫描一致（历史教训：写 140 而实为 159，
        # 因 A/B/X 组长期漏出正则白名单且无人校验，对外口径一路失真）
        if name == "01-general-risk-rules.md":
            _src = _read(p)
            real = len(CORE_ID_RE.findall(_src))
            mn = re.search(r"规则数\s*\**\s*(\d+)\s*\**", head)
            if not mn:
                lack.append("规则数")
            elif int(mn.group(1)) != real:
                lack.append("规则数写%s实为%d" % (mn.group(1), real))
            # 紧邻下一行的「计数口径：159 条 ＝ 21 个组全覆盖（A3·B11·…）」是同一事实的
            # **第二处声明**。只查头部那一处不够：改总数忘改明细、或改明细忘改总数，
            # 都会让「明细加总 ≠ 总数」静默漂——而两处各自的数看着都对（12.2 两处写必漂）。
            # 判据四层，任一层不等即报：明细加总＝声明总数、声明总数＝实扫条数、
            # 声明组数＝明细项数、每组数＝实扫该组条数。四层都查才抓得住「总数对、分组错」。
            _grp = re.search(r"计数口径[^\n]*?(\d+)\s*条[^\n]*?[（(]([A-Z]\d+[^）)]*)[）)]", _src)
            if not _grp:
                lack.append("计数口径")
            else:
                _total = int(_grp.group(1))
                _pairs = re.findall(r"([A-Z])(\d+)", _grp.group(2))
                _sum = sum(int(n) for _, n in _pairs)
                _ng = re.search(r"计数口径[^\n]*?(\d+)\s*个组", _src)
                if not _pairs:
                    lack.append("计数口径明细")
                else:
                    if _sum != _total:
                        lack.append("计数口径明细加总%d≠总数%d" % (_sum, _total))
                    if _total != real:
                        lack.append("计数口径%d≠实扫%d" % (_total, real))
                    if _ng and int(_ng.group(1)) != len(_pairs):
                        lack.append("计数口径称%d组实列%d组" % (int(_ng.group(1)), len(_pairs)))
                    for _g, _n in _pairs:
                        _real_g = len(re.findall(r"\|\s*%s\d+\s*\|" % _g, _src))
                        if int(_n) != _real_g:
                            lack.append("组%s写%s实为%d" % (_g, _n, _real_g))
        for m in re.finditer(r"(?:生效日|最近修订)\s*\**\s*(\d{4}-\d{2}-\d{2})", head):
            if m.group(1) > today:
                lack.append("日期晚于今天(%s)" % m.group(1))
        if lack:
            bad.append("core/%s(缺:%s)" % (name, "／".join(lack)))
        else:
            ok += 1
    # 行业包 <slug>-meta.md：生效日 / 最近修订 / revision
    ind = os.path.join(ROOT, "industries")
    if os.path.isdir(ind):
        for slug in _industry_slugs():
            p = os.path.join(ind, "%s-meta.md" % slug)
            if not os.path.exists(p):
                continue
            t = _read(p)
            lack = []
            if not re.search(r"^effective_date:\s*\d{4}-\d{2}-\d{2}\s*$", t, re.M):
                lack.append("effective_date")
            if not re.search(r"^last_revised:\s*\d{4}-\d{2}-\d{2}\s*$", t, re.M):
                lack.append("last_revised")
            if not re.search(r"^\s*-\s*version:", t, re.M):
                lack.append("revision")
            for m in re.finditer(r"^(?:effective_date|last_revised):\s*(\d{4}-\d{2}-\d{2})\s*$",
                                 t, re.M):
                if m.group(1) > today:
                    lack.append("日期晚于今天(%s)" % m.group(1))
            if lack:
                bad.append("industries/%s-meta.md(缺:%s)" % (slug, "／".join(lack)))
            else:
                ok += 1
    if bad:
        err("规则元数据（生效日/最近修订/规则数）缺失或失准：%s" % "、".join(bad))
    else:
        info("规则元数据: %d 处齐全（生效日 / 最近修订 / 规则数）" % ok)
    # README 对外宣称的通用库条数，须与 core/01 同一口径
    rp = os.path.join(ROOT, "README.md")
    core01 = os.path.join(ROOT, "core", "01-general-risk-rules.md")
    if os.path.exists(rp) and os.path.exists(core01):
        real = len(CORE_ID_RE.findall(_read(core01)))
        hits = set(re.findall(r"通用库[^0-9]{0,24}?(\d{2,4})\s*\**\s*条", _read(rp)))
        if hits and str(real) not in hits:
            err("README 宣称通用库 %s 条，实际 %d 条（两处口径须一致）"
                % ("/".join(sorted(hits)), real))


def check_smoke_count():
    """冒烟项数：文档所写的「N 项」须等于实测总数。

    实测值来自 `core/_smoke-baseline.json`（`smoke-test.py` 跑完自动记账，运行侧生成物）。
    背景：冒烟项数会随链路扩充而增加，手写在文档里的数字极易漂（本次即发现文档写 66、
    实为 89）。跑过一次冒烟后此项即生效，未跑过时只提示不报错。
    两档项数守恒（全量拆分 OCR 两步、快档合并，总数一致），故只比 total。
    """
    led = os.path.join(ROOT, "core", "_smoke-baseline.json")
    if not os.path.exists(led):
        info("冒烟项数：未跑过 smoke-test，跳过校验（跑一次后此项自动生效）")
        return
    try:
        d = json.load(open(led, encoding="utf-8"))
    except Exception as e:
        warn("冒烟台账解析失败：%s" % e)
        return
    # 只有在冒烟全通过时，total 才是「完整项数」：依赖不全的机器上会有若干项根本跑不到
    # （实测：OCR 不可用时总数由 89 掉到 87），此时拿它当基准会误判文档，故跳过校验。
    if d.get("failed"):
        info("冒烟项数：上次冒烟有 %d 项失败，项数不作基准（请先排除失败再校验文档口径）"
             % d["failed"])
        return
    # v3.36.1（H-21 收口，第二段）：文档比对与守恒断言**都锚定源码指纹**。
    # 台账 sig_<mode> 记的是「total 那次跑的是哪个 smoke-test.py」。指纹 ≠ 当前脚本
    # ⇒ 台账是旧源码跑的：文档刚改过、冒烟还没重跑——此时拿旧 total 校验新文档、
    # 拿两档旧项数判守恒，都只会误伤（[3.57]／[3.58] 三轮假红的另一半根源就在这）。
    # 只提示「跑一遍冒烟即恢复」，不判错。旧格式台账（缺指纹）无法锚定，同样放行。
    # 指纹对齐才进严格校验区：守恒断言＋文档比对，一条不少。
    _mode = d.get("mode") or "fast"
    try:
        import hashlib as _hl_sc
        _sig_cur = _hl_sc.sha256(
            open(os.path.join(HERE, "smoke-test.py"), "rb").read()).hexdigest()
    except Exception:
        _sig_cur = ""
    _sig_tot = str(d.get("sig_" + str(_mode)) or "")
    if not _sig_tot or (not _sig_cur) or _sig_tot != _sig_cur:
        info("冒烟项数：台账是旧源码（或旧格式）跑的，本轮校验暂不生效"
             "（重跑一遍 smoke-test 即恢复严格校验）")
        return
    # H-26 收口：文档比对的基准**不取 d["total"]**。
    # total 是「最近跑过那一档」的单值，半刷新态下会落后于刚改过的文档：
    # 全量档中段的 [3.57]／[3.58] 跑 check.py 时台账还是上一轮的值，末尾才刷新
    # ⇒ 首跑各报 1 错「冒烟项数失准」、重跑即绿，连续四版复现（续二十七／三十／四十／此处）。
    # 改取**锚定当前源码指纹**的那一档分键值：哪档的 sig 等于当前 smoke-test.py，就信哪档。
    # 这样半刷新态用新值比文档（不误伤），文档真写错时照样拦（守卫力不减）。
    _tf_h26, _tk_h26 = d.get("total_full"), d.get("total_fast")
    real = None
    if str(d.get("sig_fast") or "") == _sig_cur and isinstance(_tk_h26, int):
        real = _tk_h26
    elif str(d.get("sig_full") or "") == _sig_cur and isinstance(_tf_h26, int):
        real = _tf_h26
    if real is None:
        real = d.get("total")          # 两档都未锚定：退回旧行为，只提示不判错
    if not isinstance(real, int) or not real:
        return
    # 两档守恒断言（v3.30.0）：快速档与全量档的项数必须相等——快档是把耗时项记 SKIP 保留占位，
    # 不是删掉条目。曾经 fast 用一条 skip 顶掉四条 check，fast=265／full=270，
    # 于是 check_smoke_count 拿 fast 的 total 去比文档就报错，表现为「装完即红」。
    # 两个键都在时才判（只跑过一档时不误报）。判据三支（H-21 收口）：
    #   另一档指纹也是当前源码 ⇒ 同一份 smoke-test.py 跑出两个项数＝真不守恒，报错（守卫力不减）；
    #   另一档指纹不同或缺 ⇒ 旧源码的记录，属正常中间态，只提示不误伤。
    _tf, _tk = d.get("total_full"), d.get("total_fast")
    if isinstance(_tf, int) and isinstance(_tk, int) and _tf != _tk:
        _sig_oth = str(d.get("sig_" + ("fast" if str(_mode) == "full" else "full")) or "")
        if _sig_oth and _sig_oth == _sig_cur:
            err("冒烟两档项数不守恒（全量 %d 项 ／ 快速 %d 项）——同一份 smoke-test.py"
                "（指纹 %s…）跑出两个项数，快速档须用 skip 保留占位，不得删减条目；"
                "请对齐 fast 分支的 skip 与 else 分支的 check 后再跑两档"
                % (_tf, _tk, _sig_cur[:12]))
        else:
            info("冒烟两档项数暂时不同（全量 %d ／ 快速 %d）——另一档是旧源码的记录："
                 "跑一遍另一档即自愈，不算不守恒" % (_tf, _tk))    # 只扫与冒烟/自检同一行的数字。须排除两类干扰，否则会把别的脚本的项数当成冒烟项数：
    # (1) 其他脚本所在行（check.py 的 12 项、pack.py 的 5 项都不是冒烟项数）
    # (2) 列表式表述「N 项：结构／字段／…」——那是分项的枚举，不是总数
    kw = ("smoke-test", "冒烟", "自检")
    other_scripts = ("check.py", "pack.py", "sample-baseline", "guard.py", "rule-baseline")
    bad, seen = [], 0
    for rel in ("README.md", "安装使用教程.md", "SKILL.md",
                "文档合规审查助手AI合同提示词版.md"):
        p = os.path.join(ROOT, rel)
        if not os.path.exists(p):
            continue
        for ln, line in enumerate(_read_doc(p, rel).splitlines(), 1):
            if not any(k in line for k in kw):
                continue
            if any(k in line for k in other_scripts):
                continue
            for m in re.finditer(r"(\d{2,3})\s*\**\s*项(?!\s*[:：])", line):
                seg = line[max(0, m.start() - 8):m.end() + 14]
                if "SKIP" in seg or "跳过" in seg or "预期" in seg:
                    continue
                n = int(m.group(1))
                seen += 1
                if n != real:
                    bad.append("%s:%d 写 %d 项" % (rel, ln, n))
    if bad:
        err("冒烟项数失准（文档所写 ≠ 实测总数 %d 项）：%s" % (real, "；".join(bad)))
    elif seen:
        info("冒烟项数：文档 %d 处口径与实测一致（%d 项）" % (seen, real))


def _doc_lines(rel):
    p = os.path.join(ROOT, rel)
    return _read(p).splitlines() if os.path.exists(p) else []


def check_doc_number_caliber():
    """文档数字口径守卫（格式数 / 菜单项数 / 内置库数）。

    背景（V3.11.1）：新增 HTML 格式时，SKILL 与教程的个别位置改了、README 与教程另一处没改，
    文档里同时存在「4 种格式」与「5 种格式」，而既有守卫只查冒烟项数与规则条数，**不查格式数**，
    于是漏改 5 处一路带到出包。同类风险还有两处这次一并堵上：功能菜单项数（曾写 11 项、
    实际 0–11 共 12 项）、初始内置行业库数（曾写 8 库、真源 9 个）。

    做法与冒烟项数守卫同源：**真源一律可实算，不写死数字**——
      · 格式数 ← `make-docx.py` 的 `--formats` 帮助串里列出的合法值；
      · 菜单项数 ← `SKILL.md` 功能菜单代码块里「N. 」开头的实际行数；
      · 内置库数 ← `guard.py` 的 `SEED_INDUSTRIES` 实读。
    只扫明确写「N 种格式 / N 格式 / N 项功能 / N 个行业库」这类总量表述，
    `VERSION.md` 为沿革表（旧数字属历史记录）跳过。
    """
    # 2026-12-04 入口瘦身：原 SKILL.md 里的一部分数字口径（规则条数等）已搬进
    # references/full-spec.md，故数字守卫的扫描面要含它，否则这些数字无人看守、
    # 注入测试也会「锚点丢失」。只在本函数加——其它守卫仍按各自口径扫，不扩大面。
    DOCS = ("SKILL.md", "README.md", "安装使用教程.md",
            "文档合规审查助手AI合同提示词版.md",
            "references/full-spec.md")

    # ---- 真源 1：格式数 ----
    # v3.31.0 引擎拆分后，**格式家族清单的声明仍在 make-docx.py 的 --formats 帮助串**
    # （CLI 入口在那里），而家族的覆盖矩阵/白名单/生成器字典搬到了 format-engine.py。
    # 这里读法不变，只把路径写成「CLI 入口」，并额外与 format-engine 的 FORMAT_ALL 咬合
    # ——两处任一处漏改都会被下面这条断言抓出来。
    real_fmt = None
    mk = os.path.join(HERE, "make-docx.py")
    if os.path.exists(mk):
        m = re.search(r'"--formats".*?help="逗号分隔：([a-z,]+)', _read(mk), re.S)
        if m:
            real_fmt = len([x for x in m.group(1).split(",") if x])
    # ---- 真源 2：菜单项数（步骤 0.5 向导入口后的代码块，数「N. 」行；标题改名也不致失明）----
    real_menu = None
    sk = _read_skill(os.path.join(ROOT, "SKILL.md")) if os.path.exists(os.path.join(ROOT, "SKILL.md")) else ""
    m = re.search(r"步骤 0\.5 向导入口.*?```\n(.*?)```", sk, re.S)
    if m:
        real_menu = len(re.findall(r"^\s*\d+\.\s", m.group(1), re.M))
    # ---- 真源 3：撰写合同要素项数（drafting-guide 要素清单里编号最大的项；标题/排版变动不致失明）----
    real_elems = None
    dg = _read(os.path.join(ROOT, "drafting-guide.md")) if os.path.exists(os.path.join(ROOT, "drafting-guide.md")) else ""
    _en = [int(x) for x in re.findall(r"^\s*Qn(?:\+\d+)?\s+(\d+)\.\s", dg, re.M)]
    if _en:
        real_elems = max(_en)
    # ---- 真源 4：内置库数 ----
    real_seed = None
    gd = os.path.join(HERE, "guard.py")
    if os.path.exists(gd):
        m = re.search(r"SEED_INDUSTRIES\s*=\s*[\[\{](.*?)[\]\}]", _read(gd), re.S)
        if m:
            real_seed = len(re.findall(r"['\"]([a-z][a-z0-9]*)['\"]", m.group(1)))

    src_note = []
    if real_fmt:  src_note.append("格式 %d" % real_fmt)
    if real_menu: src_note.append("菜单 %d 项" % real_menu)
    if real_elems: src_note.append("要素 %d 项" % real_elems)
    if real_seed: src_note.append("内置库 %d 个" % real_seed)
    # 真源解析失败＝守卫失明（v3.26.0 质检发现：菜单块标题改名、--formats 跨行，
    # 曾导致 real_menu/real_fmt 静默为 None、整条数量守卫被跳过却 0 错通过）。
    # 故解析不到一律**告警**，逼人修正则、而非假绿放行。
    blind = [n for n, v in (("格式", real_fmt), ("菜单项数", real_menu),
                            ("要素项数", real_elems), ("内置库数", real_seed)) if v is None]
    if blind:
        warn("数字口径：真源未能解析（%s），对应数量守卫已降级——请检查 make-docx.py / "
             "SKILL.md 向导块 / drafting-guide.md 要素清单 / guard.py 的真源格式是否变动"
             % "、".join(blind))
    if not src_note:
        return

    fmt_bad, menu_bad, seed_bad, elems_bad = [], [], [], []
    for rel in DOCS:
        for ln, line in enumerate(_doc_lines(rel), 1):
            # 格式数：「N 种格式」与「N 格式」（v3.28.0 起后者也拦——OPEN-ISSUES H-15 的
            # 「5 格式」不带种字漏抓缺口就此补上）。两处**精确豁免**（豁免须写清理由，不许宽泛词表）：
            #   a. 行含「☐」＝选项编号＋类别名语境（如「☐6 格式与体例降级」是侧重选项，
            #      不是格式总数——v3.25.x 立守卫时实测误伤形态）；
            #   b. 行含「侧重」＝提示词版侧重清单，同类误伤源。
            # 「N 种封装」不算（那是发布包封装格式）。
            if real_fmt:
                for m in re.finditer(r"(\d+)\s*(?:种)?\s*格式", line):
                    if "封装" in line or ".skill" in line or ".zip" in line:
                        continue
                    if "☐" in line or "侧重" in line:
                        continue
                    n = int(m.group(1))
                    if n != real_fmt:
                        fmt_bad.append("%s:%d 写 %d 种" % (rel, ln, n))
            # 菜单项数：只认「列出 N 项」「N 项功能」「N 项全列」这类总量表述，
            # 且同行须出现菜单/向导语境——否则「第 5／6 项」「13 项要素」都会被误抓。
            if real_menu:
                if not any(k in line for k in ("向导", "菜单", "功能总菜单")):
                    pass
                else:
                    hits = [int(x) for x in re.findall(r"列出\s*\**(\d+)\s*\**\s*项", line)]
                    hits += [int(x) for x in
                             re.findall(r"(\d+)\s*\**\s*项(?:功能|全列)", line)]
                    for n in hits:
                        if n != real_menu:
                            menu_bad.append("%s:%d 写 %d 项" % (rel, ln, n))
            # 内置库数：「N 个行业库」／「初始 N 库」
            if real_seed:
                for m in re.finditer(r"(\d+)\s*个(?:内置)?行业库|初始\s*(\d+)\s*库", line):
                    n = int(m.group(1) or m.group(2))
                    if n != real_seed:
                        seed_bad.append("%s:%d 写 %d 个" % (rel, ln, n))
            # 撰写合同要素项数：「N 项要素」必须＝ real_elems（v3.26.0 质检发现一处写 13、实为 15）
            if real_elems and "要素" in line:
                for ns in re.findall(r"(\d+)\s*项要素", line):
                    n = int(ns)
                    if n != real_elems:
                        elems_bad.append("%s:%d 写 %d 项要素（应为 %d）" % (rel, ln, n, real_elems))
            # drafting-guide 要素清单流水号自述须与真实项数对齐（Qn…Qn+K，K=real_elems-1）
            if real_elems and rel == "drafting-guide.md" and "每项一个全局流水号" in line:
                want = "Qn…Qn+%d" % (real_elems - 1)
                if want not in line:
                    elems_bad.append("%s:%d 流水号自述未写成 %s（实为 %d 项）" % (rel, ln, want, real_elems))

    msg = []
    if fmt_bad:
        err("交付物格式数失准（真源 `--formats` 共 %d 种）：%s"
            % (real_fmt, "；".join(fmt_bad)))
    if menu_bad:
        err("功能菜单项数失准（真源菜单代码块共 %d 项）：%s"
            % (real_menu, "；".join(menu_bad)))
    if seed_bad:
        err("内置行业库数失准（真源 `SEED_INDUSTRIES` 共 %d 个）：%s"
            % (real_seed, "；".join(seed_bad)))
    if elems_bad:
        err("撰写合同要素项数失准（真源 drafting-guide 要素清单共 %d 项）：%s"
            % (real_elems, "；".join(elems_bad)))

    # ---- 真源 4：法规库规模（「17 部法 704 条」这类表述）----
    # 背景（v3.15.0/v3.16.0）：法条库从 85 条扩到 704 条，文档里「N 部法 M 条」出现在
    # SKILL／README 多处，扩一次要同步 5 处以上。凡写死数字迟早失真，故纳入常驻校验。
    real_laws = real_arts = None
    lp = os.path.join(ROOT, "core", "legal-articles.json")
    if os.path.exists(lp):
        try:
            _db = json.loads(_read(lp))
            _laws = _db.get("laws") or {}
            real_laws = len(_laws)
            real_arts = sum(len(v) for v in _laws.values())
        except Exception:
            pass
    law_bad = []
    if real_laws and real_arts:
        for rel in DOCS:
            for ln, line in enumerate(_doc_lines(rel), 1):
                for m in re.finditer(r"(\d+)\s*部法[^0-9]{0,10}?(\d+)\s*条", line):
                    if int(m.group(1)) != real_laws or int(m.group(2)) != real_arts:
                        law_bad.append("%s:%d 写 %s 部 %s 条" % (rel, ln, m.group(1), m.group(2)))
        if law_bad:
            err("法规库规模失准（真源 core/legal-articles.json 实为 %d 部法 %d 条）：%s"
                % (real_laws, real_arts, "；".join(law_bad)))

    # ---- 真源 5：通用规则条数（H-15 最后一条缺口，2026-11-06 补）----
    # 该数字在四份文档里写了 12 处，而原守卫只咬「core/01 头部 规则数 N」与
    # 「README 通用库 N 条」两种措辞——实测 SKILL.md 5 行全漏。而 README 对外写着
    # 「规则条数（159 条）已纳入常驻校验」（见 check_rules_meta 与 README 末节），
    # 承诺大于实际（25.3：承诺有例外必须写进句子）。
    # 难点在**措辞**不在数值：`N 条` 满文档都是（22 部法 849 条、民法典第 585 条、
    # PIPL 73 条、几条规则…），裸正则必假红。故只认下列**明确指涉规则条数**的措辞。
    # **宁漏不假红**：漏了只是覆盖不足（已在 README 写明覆盖到哪些措辞），
    # 假红会让人干脆把守卫关掉（12.5.9「噪声冒充红线 → 脱敏」）。
    real_rules = None
    _c01 = os.path.join(ROOT, "core", "01-general-risk-rules.md")
    if os.path.exists(_c01):
        real_rules = len(CORE_ID_RE.findall(_read(_c01)))
    # (正则, 是否强措辞)。**强措辞命中即判、不做法条豁免**——「规则库 N 条」这种话
    # 不可能是在说法条，若还允许豁免，等于给真错留后门（2026-11-06 独立复核 I6 实测：
    # 「规则库 158 条法规」因紧跟一个"法"字被放过）。弱措辞（数字清单、表格单元格）
    # 本身不含指涉词，才按**法条句式**豁免。
    RULE_PATS = (
        (r"规则\s*数\s*\**\s*(\d+)", True),                            # 规则数 159
        (r"通用(?:库|层|的)?[（(]?\s*\**\s*(\d+)\s*\**\s*条", True),   # 通用的 159 条／通用库（159 条）
        (r"规则库\s*\**\s*(\d+)\s*\**\s*条", True),                   # 规则库 159 条
        (r"(\d+)\s*\**\s*条\s*\**\s*规则(?!库)", True),                # 159 条规则（「N 条规则库」属去AI味库）
        (r"对标\s*\**\s*(\d+)\s*\**\s*条", True),                     # 对标 159 条
        (r"规则条数[（(]?\s*\**\s*(\d+)\s*\**\s*条", True),            # 规则条数（159 条）
        (r"[：:]\s*(\d{2,4})\s*条(?=[、，])", False),                   # 「数字只报实测值：159 条、…」顿号清单
        (r"\|\s*\**(\d{3})\s*\**\s*＋", False),                        # 表格三库计数「| 159 ＋ 9 ＋ 私有 |」
        (r"\|\s*\**(\d{3})\s*\**\s*条\s*\**\s*\|", False),             # 表格单元格「| **159 条** |」
    )

    # ---- 真源 6：交付物类型数（`--types` 的 slug）与脱敏两层类数 ----
    # 难点是**同形不同义**。实测分布：`10 类交付物`（真源 `--types` 的 10 个 slug）、
    # `10 类全脱`（真源 `desensitize.ALL_TYPES` 的 10 个字段类）、`审查用 6 类`
    # （真源 `REVIEW_TYPES` 的 6 个）。三处数字恰好 10／10／6，**一条 `(\d+) 类`
    # 会把三件事混成一个判据**——哪天脱敏扩到 12 而交付物仍 10，立刻假红。
    # 故按语义词分流：全脱／外发用 → ALL_TYPES；审查用 → REVIEW_TYPES；其余 → --types。
    # 同样宁漏不假红：`其余 8 类`（＝10 减默认两类）、`第 10 类`（序号）、
    # `4 类维护触发词`、`15 项要素` 一概不碰。
    real_types = real_mask = real_review = None
    if os.path.exists(mk):
        m = re.search(r'"--types".*?help="逗号分隔：([a-z,]+)', _read(mk), re.S)
        if m:
            real_types = len([x for x in m.group(1).split(",") if x])
    if _ds is not None:
        real_mask = len([x for x in _ds.ALL_TYPES.split(",") if x])
        real_review = len([x for x in _ds.REVIEW_TYPES.split(",") if x])
    TYPE_PATS = (
        (r"(\d+)\s*类\s*[×xX]\s*(\d+)\s*(?:格式|家族)", "types2"),  # 10 类 × 8 格式
        (r"(\d+)\s*类全脱", "mask"),
        (r"外发用[^0-9\n]{0,12}?(\d+)\s*类", "mask"),
        (r"(\d+)\s*类逐项", "mask"),
        (r"审查用[^0-9\n]{0,12}?(\d+)\s*类", "review"),
        (r"(\d+)\s*类(?:审查)?交付物", "types"),
        (r"交付物\s*\**\s*(\d+)\s*\**\s*类", "types"),
        (r"交付物类型[（(][^）)\n]{0,14}?(\d+)\s*类", "types"),
        (r"类型[（(]\s*(\d+)\s*类", "types"),
        (r"类型清单固定为(?:这)?\s*\**\s*(\d+)\s*类", "types"),
        (r"上述\s*(\d+)\s*类中文名", "types"),
        (r"(\d+)\s*类\s*Word", "types"),
        (r"一次把\s*(\d+)\s*类全部列出", "types"),
        (r"全部\s*(\d+)\s*类", "types"),
        (r"(\d+)\s*类／(\d+)\s*类", "pair"),                      # 「6 类／10 类占位符替换」
    )

    rules_bad, types_bad = set(), set()
    for rel in DOCS:
        for ln, line in enumerate(_doc_lines(rel), 1):
            if real_rules:
                for pat, strong in RULE_PATS:
                    for m in re.finditer(pat, line):
                        v = int(m.group(1))
                        if v == real_rules:
                            continue
                        ctx = line[max(0, m.start() - 20):m.end() + 12]
                        if "AI味" in ctx or "ai-tells" in ctx:
                            continue          # 去AI味规则库另有真源（33 条），不属本条
                        # 法条豁免只认**句式**，不认"附近有法字"（I6）：`部法 849 条`／`第 585 条`。
                        # 强措辞不豁免——那种话不可能是法条。
                        if not strong and re.search(r"(?:部法|第)\s*\**\s*%d\s*\**\s*条" % v, ctx):
                            continue
                        rules_bad.add("%s:%d 写 %d 条（应为 %d）" % (rel, ln, v, real_rules))
            for pat, kind in TYPE_PATS:
                for m in re.finditer(pat, line):
                    if kind == "types2":
                        v, nf = int(m.group(1)), int(m.group(2))
                        if real_types and v != real_types:
                            types_bad.add("%s:%d 「类×格式」写 %d 类（应为 %d）"
                                          % (rel, ln, v, real_types))
                        if real_fmt and nf != real_fmt:
                            types_bad.add("%s:%d 「类×格式」写 %d 格式（应为 %d）"
                                          % (rel, ln, nf, real_fmt))
                        continue
                    if kind == "pair":
                        v, v2 = int(m.group(1)), int(m.group(2))
                        if real_review and v != real_review:
                            types_bad.add("%s:%d 「审查用/外发用」写 %d 类（应为 %d）"
                                          % (rel, ln, v, real_review))
                        if real_mask and v2 != real_mask:
                            types_bad.add("%s:%d 「审查用/外发用」写 %d 类（应为 %d）"
                                          % (rel, ln, v2, real_mask))
                        continue
                    v = int(m.group(1))
                    exp, label = {"types": (real_types, "交付物类型"),
                                  "mask": (real_mask, "对外全脱"),
                                  "review": (real_review, "审查用" )}[kind]
                    if exp and v != exp:
                        types_bad.add("%s:%d %s类数写 %d（应为 %d）" % (rel, ln, label, v, exp))

    # 真源解析不到＝守卫失明。**不许静默**：与本函数前段那组（格式／菜单／要素／内置库）
    # 同一口径——解析失败一律告警，逼人修正则，而不是让这三条守卫无声停用还报「通过」。
    _blind_five = [n for n, v in (("通用规则条数", real_rules), ("交付物类型数", real_types),
                                  ("对外全脱类数", real_mask), ("审查用类数", real_review))
                   if v is None]
    if _blind_five:
        warn("数字口径：真源未能解析（%s），对应数量守卫已降级——请检查 core/01-general-risk-rules.md /"
             " make-docx.py 的 --types 帮助串 / desensitize.py 的 ALL_TYPES 与 REVIEW_TYPES"
             % "、".join(_blind_five))

    if real_rules and not rules_bad:
        src_note.append("规则 %d 条" % real_rules)
    if real_types and not types_bad:
        src_note.append("交付物 %d 类／全脱 %s 类／审查用 %s 类"
                        % (real_types, real_mask if real_mask is not None else "?",
                           real_review if real_review is not None else "?"))
    if rules_bad:
        err("通用规则条数失准（真源 core/01 实扫 %d 条）：%s"
            % (real_rules, "；".join(sorted(rules_bad))))
    if types_bad:
        err("交付物类型／脱敏类数失准（真源 --types／ALL_TYPES／REVIEW_TYPES）：%s"
            % "；".join(sorted(types_bad)))

    if not (fmt_bad or menu_bad or seed_bad or elems_bad or law_bad or rules_bad or types_bad):
        note = src_note + (["法条 %d 部 %d 条" % (real_laws, real_arts)] if real_laws else [])
        info("数字口径：格式／菜单项数／要素项数／内置库数／法规库规模／规则条数／交付物类数与真源一致（%s）"
             % "、".join(note))


def _check_doc_consistency():
    """跨文件术语一致性 + 禁止陈旧/错误表述守卫（v3.26.0 质检后新增）。

    专治两类复发：①「改了号没改话」——模型升级后旧表述残留（如尺度仍写「粗细×强弱两轴」、
    漏掉新增的「侧重可多选」）；②「同一词文档内自相矛盾」——能检/能核 在 SKILL 与 README
    内部各有一套相反定义。

    设计：单一**禁止陈旧表述注册表 FORBID** 集中登记已知错误/陈旧写法，命中即报错；
    另对 frontmatter 尺度描述、README 侧重清单做正向一致性断言。将来模型再变，改这里即可，
    不必满文档找。
    """
    DOCS = ("SKILL.md", "README.md", "安装使用教程.md",
            "文档合规审查助手AI合同提示词版.md", "drafting-guide.md",
            "permissions-and-libraries.md")

    def lines(rel):
        p = os.path.join(ROOT, rel)
        return [(i + 1, l) for i, l in enumerate(_read_doc(p, rel).split("\n"))] if os.path.exists(p) else []

    # ---- 禁止陈旧/错误表述注册表（命中即错；改模型时同步更新此表）----
    # 每条：(名称, 正则)。正则只抓「现行模型下绝不该出现」的写法。
    FORBID = [
        # 尺度旧两轴：把「强弱」错挂到「尺度」上、且漏掉 v3.26.0 新增的「侧重可多选」
        ("尺度旧两轴·强弱挂尺度", r"审查尺度分粗细（严苛/中性/宽松）与强弱势"),
        ("尺度旧两轴·强弱挂尺度·简", r"审查尺度分粗细与强弱势"),
        # 能检/能核 互换错写：能检被说成「查风险」、能核被说成「机械错误」
        ("能检错写成查风险", r"能检是\*\*查风险\*\*"),
        ("能检错写成拿规则库查文档", r"能检 是拿规则库去查文档"),
        ("能核错写成机械错误", r"能核\*\*是拿产物去对\"有没有机械错误\""),
        # 沿革不对外提供（v3.26.2）：history 与 VERSION.md 都不随包，旧口径「VERSION.md 随包、
        # 是沿革载体、可查看」一律禁止——它会让文档对外承诺一个包内根本不存在的文件。
        ("沿革仍写随包/唯一载体", r"VERSION\.md (?:已随包|随包|是沿革的唯一载体)"),
        ("可查看清单仍写 VERSION.md 六项", r"可查看的只有[^\n]{0,90}VERSION\.md[^\n]{0,40}六项"),
        ("技能本体仍写 6 项可看", r"技能本体只有\s*6\s*项可看"),
        ("可看的只有六项", r"可看的只有六项"),
        # 项数也钉住：可查看清单＝5 项（README／版本身份证／LICENSE／教程／提示词版）。
        # 写 6 项的一定是把 VERSION.md 又算进去了——数字与清单两头都拦，防「改了话没改数」。
        ("可查看项数仍写 6 项", r"(?:可查看的只有|可以看的只有|可看的只有)\s*\*{0,2}\s*6\s*项"),
        # v3.36.0 意见四字段顺序定稿（评级→风险描述→修改建议→法律依据），
        # 文档里旧列序（法律依据排在修改建议前）一律禁止——改了代码没改话就是这条抓的。
        ("意见表旧列序·风险描述在评级前", r"条款定位\s*\|\s*风险描述\s*\|\s*评级"),
        ("意见表旧列序·法律依据在修改建议前", r"法律依据[^|\n]{0,14}\|\s*修改建议"),
        ("意见摘要旧序·定位/描述/评级/法条/修改建议", r"定位/描述/评级/法条/修改建议"),
        # 免责声明新旧表述不在此拦：《免责声明》本体由 check_disclaimer 的逐字＋关键句判据咬死；
        # 撰写链路等处的「不构成法律意见」属另一概念（起草边界），一概禁会误伤。
    ]
    bad = []
    for rel in DOCS:
        for ln, line in lines(rel):
            for name, pat in FORBID:
                if re.search(pat, line):
                    bad.append("%s:%d 命中禁止表述[%s]" % (rel, ln, name))

    # ---- 正向断言：可查看清单里不得再出现 VERSION.md（沿革不对外提供）----
    # 允许「…五项（版本沿革 VERSION.md 不对外提供）」这类**明确否定**的说明句。
    for rel in ("README.md", "SKILL.md", "permissions-and-libraries.md"):
        for ln, line in lines(rel):
            if not re.search(r"(可查看的只有|可看的只有|项可看)", line):
                continue
            if "VERSION.md" not in line:
                continue
            if "不对外提供" in line or "不随包" in line:
                continue
            bad.append("%s:%d 可查看清单仍含 VERSION.md——沿革不对外提供，不能列为可查看项"
                       % (rel, ln))
    if bad:
        err("文档含禁止的陈旧/错误表述（与现行模型冲突）：%s" % "；".join(bad))

    # ---- frontmatter：三个 description 字段各司其职（v3.26.7 重定）----
    # 演变交代（不删历史，因为下一次想"再删一个"的人会踩同一坑）：
    #   v3.26.5 曾因「两段中文长文重复」**删掉 `description_zh`**，并把门禁写成负向断言。
    #   该判断在平台规范面前是错的——开放平台字段表里 `description_zh` 是**必填**，
    #   缺失时解析器直接报「缺少 Skill 中文描述(description_zh)」。删掉它等于把包变成
    #   一个平台必然拒收的包，而本地跑门禁一切正常（门禁只认我们自己的断言）。
    # 真正的病不是"有两个中文字段"，而是**两个字段都写成了同一份长文**。平台对二者的
    #   职责分得很清：`description` 给模型判触发（要写全用途与触发词），`description_zh`
    #   是**详情页给人看的简短介绍**。故修法是"各归其位"，不是"删掉一个"：
    #     · `description`      长文，判触发用（须含触发词与尺度口径）
    #     · `description_zh`   简短中文介绍，≤200 字（超了就是把触发长文抄了第二遍）
    #     · `description_en`   对应英文，≤700 字符
    sk = _read_skill(os.path.join(ROOT, "SKILL.md"))
    fm = re.search(r"^---\n(.*?)\n---", sk, re.S)
    if not fm:
        err("SKILL.md 找不到 frontmatter 段，无法核对 description 尺度表述")
    else:
        fmb = fm.group(1)

        def _fmval(key):
            m = re.search(r"^%s:\s*(.*)$" % re.escape(key), fmb, re.M)
            if not m:
                return None
            v = m.group(1).strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            return v

        # ① 三个字段都必须在（开放平台 frontmatter 必填项，缺一个即「解析失败」）
        for key in ("description", "description_zh", "description_en"):
            if _fmval(key) is None:
                err("SKILL.md frontmatter 缺 %s——开放平台字段表中该项为**必填**，"
                    "缺失时平台报「缺少 Skill …描述」直接拒收" % key)

        # ② description 须含触发口径（模型靠它判该不该触发）
        d = _fmval("description")
        if d is not None and "侧重可多选" not in d:
            err("SKILL.md frontmatter 的 description 未含「侧重可多选」——"
                "尺度模型已变，触发描述须同步")

        # ③ description_zh 须**简短**：上限 200 字。
        #    这条是"防回潮"的主体——v3.26.5 前的 501 字就是触发长文的复制品，
        #    平台详情页会把两屏长文连着渲染，使用者看到的是同一件事说了两遍。
        zh = _fmval("description_zh")
        if zh is not None and len(zh) > 200:
            err("SKILL.md frontmatter 的 description_zh 有 %d 字，超过 200 字上限——"
                "该字段是详情页的**简短**中文介绍，写长了就是把 description 复制第二遍"
                % len(zh))

        # ④ description_en 同理（限 700 字符）。v3.25.4 曾涨到 1861 字符，
        #    理由是"补能力不是冗余"——补能力对，但补错了字段：那四项能力在
        #    description 里已经写了，英文详情页不需要再来一遍。
        en = _fmval("description_en")
        if en is not None and len(en) > 700:
            err("SKILL.md frontmatter 的 description_en 有 %d 字符，超过 700 上限——"
                "该字段是英文详情页简介，不是 description 的译本" % len(en))

        # ⑤ 区分度守卫：description_zh 不得是 description 的开头一段
        #    （直接复制粘贴的典型形态；⑥ 的长度上限已能拦，但这一条给出更准的话术）。
        if zh and d and len(zh) > 40 and zh[:40] in d:
            err("SKILL.md 的 description_zh 前 40 字与 description 完全重合——"
                "两个字段读者不同（模型判触发／人看详情页），不是同一段话的两种长度")

    # ---- README 侧重清单须含「自定义」（与开场清单第 6 题「侧重 d–h」逐处对齐）----
    # 只在真正列举侧重项的行上查（以「合规底线加严」为标记），不误伤仅提及「侧重可多选」的简写行。
    for ln, line in lines("README.md"):
        if "合规底线加严" in line and "自定义" not in line:
            err("README.md:%d 列举了侧重项却未含「自定义」——与开场清单第 6 题（侧重 d–h）不一致" % ln)

    # ---- 提示词版（纯提示词分发包）专属正向断言（v3.26.4 加）----
    # 这类文档没有脚本、能力边界与完整版不同，最容易出现「照着完整版改了半句」：
    # 完整版改了口径，提示词版还是旧说法，而它恰恰是**不安装、直接粘贴就能用**的那份。
    # 三条都写成**正向**断言——不问「有没有写错」，而问「该有的在不在」：
    # 只拦登记过的错字面（12.5.4），换个说法就绕过去了。
    _pv = "文档合规审查助手AI合同提示词版.md"
    _pvt = _read(os.path.join(ROOT, _pv))
    if _pvt:
        # (1) 列举尺度档位的行必须同时给「侧重」——尺度的现行模型是「基准单选＋侧重多选」，
        #     只列严苛/中性/宽松等于把两级控件压成一级（旧写法正是靠「两轴各选一项」绕过 FORBID 的）。
        for ln, line in lines(_pv):
            if "严苛" in line and "中性" in line and "侧重" not in line:
                err("%s:%d 列举尺度档位却未带「侧重」——尺度是「基准单选＋侧重多选」两级，"
                    "只写基准会丢掉侧重这层" % (_pv, ln))
        # (1b) 尺度选项须与完整版同一套字母（v3.45.0）。完整版改了、提示词版没跟上，
        #      就是同一功能两套答法：用户照提示词版回「4」，完整版里 4 已经不存在。
        if "D 合规底线加严" not in _pvt:
            err("%s 的侧重清单仍未改字母——完整版第 6 题已是 d–h，两版答法必须一致" % _pv)
        if re.search(r"\*\*4 合规底线加严\*\*", _pvt):
            err("%s 仍留侧重数字写法「4 合规底线加严」——会出现"
                "「提示词版回 4、完整版无 4」的答法断层" % _pv)
        # (2) 行业清单必须是 9 个（内置行业库 9 个，少列一个就少一个行业口径）。
        if "建筑地产" not in _pvt:
            err("%s 的行业清单缺「建筑地产」——内置行业库 9 个，少一个就少一个行业口径" % _pv)
        # (3) 必须有作答方式说明：无控件时用户要能「回字母」，否则多选会被误解析。
        if "作答方式" not in _pvt and "- 答法" not in _pvt:
            err("%s 缺「作答方式」说明（回字母／全／全默认）——"
                "用户按习惯回多选会被当成一句话处理" % _pv)
        # (5) 顶层作答说明须以「字母连写」为主写法（v3.47.1）。v3.46 全稿字母化后，
        #     尺度/行业/摘要档都已是字母选项，唯独顶层作答方式段还停在「回数字即可／
        #     4 选 3,5」——用户照它学会回数字，到那些题就答错。数字须降为「兼容写法」，
        #     且须出现字母连写示例。写成正向断言：字母主写法与示例缺一即红。
        if "回字母即可" not in _pvt or "4CE" not in _pvt or "6AFH" not in _pvt:
            err("%s 顶层作答方式未以字母连写为主写法（应有「回字母即可」＋「4CE」＋「6AFH」）"
                "——尺度/行业/摘要档都是字母选项，顶层还教回数字会让用户答错" % _pv)
        if "回数字即可" in _pvt:
            err("%s 顶层作答方式仍把「回数字即可」当主写法——"
                "数字只能是兼容写法，主写法须是字母连写" % _pv)
        # (7) 顶层作答方式须列全三种高级写法（连续区间/反选排除/一次答多题）。
        #     完整版速查表有 11 种，提示词版原本只列 4 种基础写法；用户遇到
        #     「第 6 题选 D 到 H」「全选但排除 C」「一次答好几题」时在提示词版
        #     查不到写法，只能猜。写成正向断言：三种示例缺一即红。
        for _adv in ("6D-H", "全-C", "3B 6AFH 10"):
            if _adv not in _pvt:
                err("%s 顶层作答方式缺高级写法「%s」——完整版速查表有，"
                    "提示词版不列出会让用户遇到区间/排除/多题时查不到写法" % (_pv, _adv))
        # (4) 默认交付物 ∩「本版做不出的」必须为空——默认就要求做一件做不到的事，
        #     是最难自察的矛盾：两句话隔了十几行，各看各的都对。
        _md = re.search(r"不选则默认出\s*([A-J](?:\s*[、,]\s*[A-J])*)", _pvt)
        _mc = re.search(r"本版确实做不出的[^\n]*", _pvt)
        if _md and _mc:
            _dflt = set(re.findall(r"[A-J]", _md.group(1)))
            _cant = set(re.findall(r"([A-J])\s*审查意见批注版", _mc.group(0)))
            _both = _dflt & _cant
            if _both:
                err("%s 的默认交付物含本版做不出的 %s 类——"
                    "默认项里不得出现做不到的类型" % (_pv, "、".join(sorted(_both))))
        # (6) 「归纳」入口须带能力边界：提示词版只能单文档内归纳，跨文档归纳是完整版能力。
        #     精要总结触发词收了「归纳」，若不明说边界，用户会以为本版能搞多份合同的共性，
        #     而它没有多文档场景——又是一处「承诺大于实际」。正向断言：触发词＋边界声明缺一即红。
        if "「归纳」" in _pvt:
            if "不做跨文档归纳" not in _pvt or "单份文档内" not in _pvt:
                err("%s 的「归纳」入口缺能力边界声明（应有「单份文档内」＋「不做跨文档归纳」）"
                    "——提示词版无多文档场景，含糊收下「归纳」会让用户以为能跨文档归总" % _pv)

    if not bad and fm:
        info("术语一致性：尺度/能检表述与现行模型一致（FORBID 注册表无命中）；提示词版七条正向断言通过")


def _check_pseudo_controls():
    """伪控件守卫：纯文本清单不得用 ☐／☑／○ 冒充勾选框（2026-10-29 加）。

    事实依据（不是审美偏好）：这些字符在聊天界面**只是普通文字，没有任何点击行为**。
    用户看到方框会去点，点了没反应，然后才怀疑是自己不会用——**省不下一次点击，只多一次困惑**。
    真能点的是平台自带控件（radio／checkbox），不靠字符模拟。

    判据两条：
      （1）负向——各文档出现这三个字符即报错；含「禁用／不得用」的说明行豁免
           （禁令自身要引用这些字符，不放行的话守卫会拦自己）。
      （2）正向——SKILL.md 必须存在「交互失败降级」条款：字符清干净了，但用户回报
           「选不中」时若无处可去，等于把人卡在原地。两条缺一不可。

    边界（不假装全覆盖）：``[ ]`` **不纳入机器判据**——它在 Markdown 里是合法的任务列表写法，
    机器分不清「冒充控件」与「真清单」，误伤面太大，留人工复核；此边界写在 SKILL 禁令段里。
    """
    PSEUDO = ("☐", "☑", "○")
    bad = []
    for rel in ("SKILL.md", "README.md", "安装使用教程.md",
                "文档合规审查助手AI合同提示词版.md", "drafting-guide.md",
                "permissions-and-libraries.md"):
        p = os.path.join(ROOT, rel)
        if not os.path.exists(p):
            continue
        for i, line in enumerate(_read_doc(p, rel).split("\n"), 1):
            if "禁用" in line or "不得用" in line:
                continue
            hit = "".join(c for c in PSEUDO if c in line)
            if hit:
                bad.append("%s:%d 含「%s」" % (rel, i, hit))
    if bad:
        err("纯文本清单用了伪控件符号（看着能点、点不了），改用「编号 名称 ｜ 编号 名称」：%s"
            % "；".join(bad[:6]))
    if "交互失败降级" not in _read_skill(os.path.join(ROOT, "SKILL.md")):
        err("SKILL.md 缺「交互失败降级·逐条提问」条款——用户回报「选不中」时无路可走")
    else:
        info("交互：清单一律无伪控件符号；整块选不中时有逐条降级条款")


def check_naming_fields():
    """命名三字段守卫（铁律第 21 条）：`name` 显示名（可中文）／`slug` kebab-case／`display_name` 同值兼容位。

    **为什么非有这条不可**：2026-10-30 起字段分工重排——
      · `name` ← **显示名**（平台面板读它）。**可写中文**，允许但不强制——写成纯英文不违规，
        只是面板上显示英文；
      · `slug` ← **kebab-case 标识**（官方规范要求；进技能目录名、包名第四段、脚本内引用）；
      · `display_name` ← `name` 的同值**兼容位**（可选；保留则须逐字相同）。
    原来这两个角色都压在 `name` 一个字段上，拆开之后三种病都会悄悄发生，故逐条断言：

      a. **`name` 含文件名非法字符或控制字符** —— `pack.py` 的 `_safe_name` 会**静默剔除**，
         于是文件名与 `name` 不一致而无人知晓（12.5 禁止静默降级）。这是三条里最阴的一条：
         `name` 以前不进文件名（进的是 `display_name`），分工一换它**就进文件名了**；
      b. **`slug` 不是 kebab-case** —— 含大写／下划线／点／空格／全角符号即报。目录名、
         包名第四段、命令行引用三处一起坏，且坏在装机时才暴露；
      c. **`name` 与 `display_name` 不同值** —— 两处各存必漂（12.2），改一处忘另一处。

    **不查的一条**：`name` 是否含汉字。中文只是**允许**、不是**要求**——
    强制中文化会把纯英文命名的既有技能一律判红，那不是守卫该干的事。
    真源仍是 `SKILL.md` frontmatter；本函数只断言，不改写。
    """
    skill = os.path.join(ROOT, "SKILL.md")
    if not os.path.exists(skill):
        return
    m = re.search(r"^---\n(.*?)\n---", _read_skill(skill), re.S)
    if not m:
        err("SKILL.md 找不到 frontmatter 段，命名守卫无法执行")
        return
    fmtext = m.group(1)

    def _v(key):
        mm = re.search(r"(?m)^%s:[ \t]*(.*)$" % re.escape(key), fmtext)
        return (mm.group(1) if mm else "").strip().strip('"').strip("'").strip()

    name, slug, disp = _v("name"), _v("slug"), _v("display_name")
    bad = []
    if not name:
        bad.append("缺 `name`——平台面板显示读的就是它（可写中文，也可纯英文）")
    elif re.search(r'[\\/:*?"<>|\x00-\x1f]', name):
        bad.append("`name` 含文件名非法字符或控制字符（`%s`）——`pack.py` 的 `_safe_name` "
                   "会**静默剔除**它们，文件名将与 `name` 不一致" % name)
    elif name != name.strip():
        bad.append("`name` 首尾有空白（`%r`）" % name)
    if not slug:
        bad.append("缺 `slug`——应为 **kebab-case** 标识，进技能目录名与包名第四段")
    elif not re.match(r"^[a-z0-9]+(?:-[a-z0-9]+)*$", slug):
        bad.append("`slug` 不合 kebab-case（`%s`）——只许小写字母与数字、单词间用**单个连字符**；"
                   "禁大写、下划线、点、空格与全角符号" % slug)
    if name and disp and name != disp:
        bad.append("`name`（`%s`）与 `display_name`（`%s`）不同值——"
                   "两者是同一真源的两个落点，须逐字一致；不保留 `display_name` 时须整体删去" % (name, disp))
    if bad:
        for b in bad:
            err("命名：" + b)
    else:
        info("命名三字段：name=%s｜slug=%s（kebab-case）%s" % (
            name, slug, "｜display_name 同值" if disp else "｜未设 display_name"))


def check_package_fields():
    """出包必填字段守卫：`pack.py` 组装文件名所依赖的 frontmatter 字段，必须齐且非空。

    真源不写死在 check.py——从 `pack.py` 里实际调用的 `_fm_field(base, "X")` 抽出来，
    以后 pack.py 新增依赖字段，本守卫自动跟上，不需要人回来改两张表。

    **为什么非有这条不可**：`package_stem` 对每个字段都写了 `or` 兜底，字段丢了**不报错**，
    只会静默降级——四段式看着仍合规，`verify_filename` 也照样放行。V3.11.2 把它列为遗留，
    本条即其落地：**不再允许静默**。
    （V3.11.6 起文件名第四段改用 slug；2026-10-30 起该角色由独立字段 `slug` 承担，
    `name` 改承担中文技能名、丢失会让产品名段退化成技能目录名；`display_name_en`
    仍读取、仍属必填，只是不进文件名——本守卫照旧看 `pack.py` 的真实调用，自动跟上。）

    **第二道**：直接调用 pack.py 自己的 `package_stem` 实算文件名、再交给 `verify_filename`
    校验，这样"字段齐全但拼出来仍不合规"（例如产品名被非法字符洗空）也能当场抓住——
    生产与校验分离，任一边改坏都会被另一边查出。

    **第三道**：文档里凡以本技能产品名开头的四段式文件名（教程第一节放的就是实际产名），
    其**版本段必须等于当前版本**。示例串写死一次很容易在升版后被忘在旧号上——那正好是
    文件名规范刚埋下的新漂移点，此处一并堵上。
    """
    skill = os.path.join(ROOT, "SKILL.md")
    pack = os.path.join(HERE, "pack.py")
    if not os.path.exists(skill) or not os.path.exists(pack):
        return
    keys = []
    for k in re.findall(r'_fm_field\s*\(\s*base\s*,\s*"([^"]+)"', _read(pack)):
        if k not in keys:
            keys.append(k)
    if not keys:
        warn("pack.py 里未定位到 _fm_field 调用，出包字段校验未执行（改过 pack.py 请复核本守卫）")
        return
    fm = re.search(r"^---\n(.*?)\n---", _read_skill(skill), re.S)
    fmtext = fm.group(1) if fm else ""
    missing = []
    for k in keys:
        m = re.search(r"(?m)^%s:[ \t]*(.*)$" % re.escape(k), fmtext)
        val = (m.group(1) if m else "").strip().strip('"').strip("'").strip()
        if not val:
            missing.append(k)
    if missing:
        err("SKILL.md frontmatter 缺出包必填字段（缺了该字段会**静默降级**，"
            "文件名看着仍合规）：%s" % "、".join(missing))
    else:
        info("出包必填字段：%s 齐全（真源＝pack.py 的 _fm_field 调用）" % "、".join(keys))

    # 第二道：加载 pack.py 实算文件名（这里是真跑它的代码，不是照抄一份正则来比对）
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("_pack_probe", pack)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)   # pack.py 的 main 在 __main__ 保护下，导入无副作用
        tag = mod.read_skill_version(ROOT)
        stem, product, _sid, _d, _en = mod.package_stem(ROOT, tag)
        bad = mod.verify_filename(stem)
        if bad:
            err("实算出的出包文件名不合四段式：%s" % "；".join(bad))
        else:
            info("出包文件名实算合规：%s.%s" % (stem, mod.FMT_EXT["skill"]))
    except Exception as e:
        warn("出包文件名实算未执行：%s" % e)
        return

    # 第三道：文档里本技能的四段式示例，版本段必须与当前版本一致、形态必须符合新规范
    # 括号段这里**故意放宽**成 `[^()]+`：若写成只认 slug，旧形态示例会直接匹配不到而漏检，
    # 反倒失去"抓住滞后示例"的作用——形态问题另由下面的校验单列报错。
    pat = re.escape(product) + r"_([Vv]?\d+(?:\.\d+)+)_\d{8}_(\([^()]+\))"
    stale = []
    for rel in ("安装使用教程.md", "README.md"):
        p = os.path.join(ROOT, rel)
        if not os.path.exists(p):
            continue
        for ver, seg in re.findall(pat, _read(p)):
            if ver.lstrip("Vv") != tag.lstrip("Vv"):
                stale.append("%s 里的示例仍是 %s（当前 %s）" % (rel, ver, tag))
            if not ver.startswith("v"):
                stale.append("%s 里的示例版本号未带小写 v：%s" % (rel, ver))
            if " " in seg or "（" in seg or "）" in seg:
                stale.append("%s 里的示例技能ID 段仍是旧形态（应为 slug + 半角括号）：%s"
                             % (rel, seg))
    if stale:
        err("文档里的出包文件名示例不合新四段式：%s" % "；".join(stale))
    else:
        info("出包文件名示例：文档中的版本段与当前版本一致、形态合规（%s）" % tag)


def check_upload_conflict_guide():
    """安装向故障排查表须有 17416（同版本不可重传），且 §7.4 须把两条出路写全。

    为什么立这条（2026-11-30，开发者上传技能包被拦：
    `17416: skill "文档合规审查助手AI合同" is already at version X`）：
    §7.4 早就写清了处置，但它在「七、升级与卸载」章下——**上传失败的人不会去升级章找**，
    第一反应该是「六、故障排查（安装向）」，而那张表里偏没有这一行。
    文档写对了、位置放错了，效果等于没写；且 §7.4 原来的报错示例写死了某个具体版本号，
    每升一版就变成"过期示例"，正是它自己要防的那种滞后。故在此一并咬住：
    表行被删／§7.4 被删／两条出路缺一／示例又写死版本号，都当场报。
    """
    p = os.path.join(ROOT, "安装使用教程.md")
    if not os.path.exists(p):
        return
    t = _read(p)
    ok = True

    m = re.search(r"(?m)^##\s*六、故障排查（安装向）\s*$", t)
    if not m:
        err("安装使用教程.md 找不到「六、故障排查（安装向）」章——上传失败的首要入口没了")
        return
    nxt = re.search(r"(?m)^##\s", t[m.end():])
    seg = t[m.end(): m.end() + (nxt.start() if nxt else 4000)]
    if "17416" not in seg:
        err("故障排查表里没有 17416（同版本不可重传）这一行——"
            "上传失败的人只会查这张表，§7.4 在升级章里等不到他")
        ok = False

    m74 = re.search(r"(?m)^###\s*7\.4[^\n]*17416[^\n]*$", t)
    if not m74:
        err("安装使用教程.md 缺 §7.4「覆盖安装传不上去（报错 17416）」——"
            "本技能自己踩过两次，删了这节下次还得现猜")
        ok = False
    else:
        nxt2 = re.search(r"(?m)^###?\s", t[m74.end():])
        seg74 = t[m74.end(): m74.end() + (nxt2.start() if nxt2 else 3000)]
        if "删除" not in seg74 or "递增" not in seg74:
            err("§7.4 没把两条出路写全（删旧重传／升版本再传），只说一条等于让人卡住")
            ok = False
        if re.search(r"already at version\s+\d", seg74):
            err("§7.4 的报错示例又写死了具体版本号——升一次版就成过期示例，"
                "应写 <库里那一份的版本>")
            ok = False

    if ok:
        info("安装向故障排查：17416 已入表（上传失败不必翻到升级章）、§7.4 两条出路齐备")


def _check_questionnaire_libraries():
    """开场清单「加载库」一题须列全内置行业库；清单题号须连续 1–11。

    为什么立这条（v3.26.0，用户要求「加载库时把 9 个库全部列出来，能多选」）：
    清单是使用者**唯一能看见选项的地方**——漏列一个库，等于该库从此不会被加载，
    而 industries/ 里的文件还在、其它守卫全绿，没人会发现。此前从没有守卫管这件事。
    判据数据驱动：行业名从 industries/*-meta.md 的 industry 字段读，不硬编码名单，
    新增行业库却忘了改清单，这里当场报出来。
    """
    sk = _read_skill(os.path.join(ROOT, "SKILL.md"))
    m = re.search(r"(?m)^\s*4\.\s+加载库", sk)
    if not m:
        err("开场清单里找不到「4. 加载库」一题——加载库是必答项，不得删除")
        return
    seg = sk[m.start():m.start() + 1200]
    names = []
    idir = os.path.join(ROOT, "industries")
    if os.path.isdir(idir):
        for f in sorted(os.listdir(idir)):
            if not f.endswith("-meta.md") or f.startswith("_"):
                continue
            mm = re.search(r"(?m)^industry:\s*(.+)$", _read(os.path.join(idir, f)))
            if mm and mm.group(1).strip():
                names.append(mm.group(1).strip())
    lost = [n for n in names if n not in seg]
    if lost:
        err("开场清单「加载库」未列出 %d 个内置行业库：%s——"
            "使用者看不到的库等于不存在，该库从此不会被加载"
            % (len(lost), "、".join(lost)))
    # 题号连续性：清单必须 1–11 完整，缺号会让用户按题号作答时错位
    body = sk[sk.find("【开场清单"):sk.find("【开场清单") + 2000]
    nums = [int(x) for x in re.findall(r"(?m)^\s*(\d{1,2})\.\s", body)]
    want = list(range(1, 12))
    if nums[:11] != want:
        err("开场清单题号不连续：实测 %s，应为 1–11" % (nums[:11] or "无"))
    else:
        info("开场清单：11 题题号连续，加载库已列全 %d 个内置行业库" % len(names))
    # 尺度题必须「基准单选 ＋ 侧重多选」（v3.26.0 用户要求允许多选）。
    # 双向判：缺侧重段＝退回纯单选（用户要多选）；把基准也写成可多选＝语义自相矛盾。
    m6 = re.search(r"(?m)^\s*6\.\s+审查尺度", sk)
    if not m6:
        err("开场清单里找不到「6. 审查尺度」一题")
    else:
        seg6 = sk[m6.start():m6.start() + 900]
        if "基准" not in seg6 or "侧重" not in seg6:
            err("审查尺度须写明「基准（单选）＋侧重（可多选）」两段——"
                "缺侧重段即退回纯单选，用户就没有多选可用了")
        # 逐处检查：**每个**「侧重（…）」括号里都必须写「可多选」。
        # 只判「全文某处有可多选」是不够的——实测漏过一次：清单处标了、执行口径处没标，
        # 判据在别处命中就放行，等于两处表述分家却全绿。
        for mm in re.finditer(r"侧重[（(]([^）)]{0,60})[）)]", sk):
            if "可多选" not in mm.group(1):
                err("审查尺度的侧重段未标「可多选」（原文：%s）——"
                    "侧重是可叠加的多个方向，不标会被当成单选执行" % mm.group(0)[:40])
        if re.search(r"基准（\*\*只选一个\*\*|基准（只选一个", seg6) is None:
            err("审查尺度未标明基准「只选一个」——基准若也做成多选，「严苛＋宽松」会同时成立，语义矛盾")
        # 选项编号体系：**第 6 题用字母 a–h，其余 10 题用数字**（v3.45.0 用户实测提出）。
        # 由来：这一题基准 3 项＋侧重 5 项共用 1–8 连续编号，与题号 1–11 同形——
        # 模式 2 速记「6:2,5,6」一眼看不出哪个是题号；数字 4 也容易被读成基准的第四档。
        # 只改这一题：字母＝选项、数字＝题号，一眼分开；其余题不动，作答语法的数字主干不碰。
        for must, why in (
            ("A 严苛", "基准首档用字母 A（数字写法会与题号撞形）"),
            ("B 中性（默认）", "基准默认档用字母 B"),
            ("C 宽松", "基准第三档用字母 C"),
            ("D 合规底线加严", "侧重首项接着基准排 D（不重新从 1 起，否则与基准撞号）"),
            ("H 自定义", "侧重末项用字母 H"),
        ):
            if must not in seg6:
                err("开场清单第 6 题缺「%s」——%s" % (must, why))
        for bad in ("1 严苛", "4 合规底线加严", "8 自定义"):
            if bad in seg6:
                err("开场清单第 6 题仍留数字写法「%s」——本题已改字母 a–h，"
                    "数字与题号同形；两套混用等于没改" % bad)
    # 1.6 问答块必须与清单同一套编号（一处字母一处数字，等于给了两套答法）
    m16 = re.search(r"【Qn · 审查尺度 · 基准单选，侧重可多选", sk)
    if not m16:
        err("1.6 找不到审查尺度问答块——两处编号必须成对改，缺一处就会留下旧写法")
    else:
        seg16 = sk[m16.start():m16.start() + 1200]
        for must in ("A. 严苛", "C. 宽松", "D. 合规底线加严", "H. 自定义（须打字）"):
            if must not in seg16:
                err("1.6 尺度问答块缺「%s」——与开场清单第 6 题不是同一套编号" % must)
        if re.search(r"(?m)^\s*1\. 严苛", seg16):
            err("1.6 尺度问答块仍是数字编号（「1. 严苛」）——本题已改字母，两处必须同一套")
    # 作答语法必须存在（降低打字难度的落地条款），否则「回数字即可」成了空话
    for must in ("C-K", "全默认", "同上"):
        if must not in sk:
            err("缺少作答语法写法 `%s`——用户少打字的入口被删了" % must)
    # 第 6 题改字母后，作答语法必须专列「字母选项」一档：
    # 不写这行，用户回 `a,d`／`b,e,f` 会被当成无法解析而要求重答——改了编号却没给答法，
    # 等于把「少打字」变成「多一轮」。
    # 全稿字母化后（v3.46.0），作答语法必须给出「题号＋字母」的连写范例与区间写法：
    # 不写「6AFH」这样的连写，用户只能回「6:2,5」这类旧式数字，等于没改。
    for must, why in (
        ("`6AFH`", "多选连写范例（题号＋字母，最省事的答法）"),
        ("`6D-H`", "字母区间写法（连续多选）"),
        ("`全-C`", "字母排除写法（反选）"),
    ):
        if must not in sk:
            err("作答语法缺 %s——%s" % (must, why))

    # ---- 行业清单四处逐字一致（v3.32.2 加）----
    # 由来（用户实测报「建筑行业库没有显示出来」）：库文件九个齐全、配对完整、
    # SKILL 三处清单都对，但 README 的规则库表把「建筑地产」写成「房地产」并挪到末位——
    # 成了第二套名称与顺序。按名检索搜不到、模型照它渲染就漏项。
    # 而原守卫只查 SKILL「4. 加载库」那一段，**表格形态的清单完全没有守卫**（上面那条
    # 「建筑地产」判据只盯着提示词版一处），于是这处口径分家漂了数个版本。
    # 判据：**名称集合**须与 industries/*-meta.md 的 industry 字段逐字相同（少一个即漏列、
    # 多一个即库里没有）；**顺序**以 SKILL 1.0.3 第 4 题为真源，其余三处逐位对齐——
    # 顺序不一致同样会让「第 11 项」指向不同库。顺序真源只取一处，不另立 order 字段
    # （12.2：同一事实不许两个真源，meta 里再造一份顺序，改清单时必漂）。
    _IND_ORDER = []
    if os.path.isdir(idir):
        _seen = set()
        for f in sorted(os.listdir(idir)):
            if not f.endswith("-meta.md") or f.startswith("_"):
                continue
            _mi = re.search(r"(?m)^industry:\s*(.+)$", _read(os.path.join(idir, f)))
            if _mi and _mi.group(1).strip():
                _IND_ORDER.append(_mi.group(1).strip())
                _seen.add(_mi.group(1).strip())

    def _names_in(text):
        """按出场顺序抽出文段中出现的行业名（长名优先，防「医药」吃掉「医疗卫生」）。"""
        if not _IND_ORDER:
            return []
        _hit, _rest = [], text
        for _n in sorted(_IND_ORDER, key=len, reverse=True):
            if _n in _rest:
                _hit.append((_rest.index(_n), _n))
                _rest = _rest.replace(_n, "\u0000" * len(_n))
        return [n for _, n in sorted(_hit)]

    # 三处的抽取锚点：SKILL 1.0.3 第 4 题／SKILL 1.4 勾选框／README 规则库表。
    # 只有三处——曾误以为「第九节菜单」是第四处，实为 1.4 段内的那行「行业库（内置 9 个…）」，
    # 第九节是「上签强制检查」，不含行业清单。锚点重复会让两个名字抽到同一段，
    # 报错指向错的地方（实测：只删 1.4 段却报「第九节菜单漏列」）。
    _spots = [("SKILL 1.0.3 第 4 题", sk, r"(?m)^\s*4\.\s+加载库")]
    _m14 = re.search(r"【Qn · 选择加载库", sk)
    if _m14:
        _spots.append(("SKILL 1.4 勾选框", sk, None))
    _rd = _read(os.path.join(ROOT, "README.md"))
    _spots.append(("README 规则库表", _rd, r"具体行业的专门规则"))
    # 段抽取一律**截到下一个段落锚点**，不用固定字数窗口——实测 900 字窗口会越过
    # 1.4 段尾爬到后面的说明文字里，而那里恰好也提到「建筑地产」，于是删掉选项行
    # 仍判「列全了」（假绿）。按锚点截断，段内没有就是没有。
    def _seg_until(text, start, stops):
        _end = len(text)
        for s in stops:
            j = text.find(s, start + 1)
            if j != -1 and j < _end:
                _end = j
        return text[start:_end]

    # **只留非引用块**：段内的举例句一律写在 `>` 引用块里（「> 不可用项照常列出并标注
    # （如「11. 建筑地产 —— 不可用：目录不存在」）」），它含行业名却**不是清单项**。
    # 实测：删掉 1.4 的第 11 项后，判据被这句示例喂饱仍判「列全了」（第二次假绿，
    # 第一次是字数窗口串段）。故先剔掉以 `>` 开头的行——选项与分组标题都不以 `>` 起。
    def _option_lines(seg):
        return "\n".join(_ln for _ln in seg.splitlines()
                         if not _ln.lstrip().startswith(">"))

    _i4_main = sk.find("4.  加载库")
    _segs = {
        "SKILL 1.0.3 第 4 题": _option_lines(_seg_until(sk, _i4_main, ["5.  我方身份"])) if _i4_main != -1 else "",
        "SKILL 1.4 勾选框": _option_lines(_seg_until(sk, _m14.start(), ["**步骤 1.5"])) if _m14 else "",
        "README 规则库表": _rd[_rd.find("具体行业的专门规则"):_rd.find("具体行业的专门规则") + 300] if "具体行业的专门规则" in _rd else "",
    }
    # 第三处外挂：提示词版的行业清单（纯文本版，编号自成一套：1 通用版 ＋ 2–10 行业）。
    # 它也是使用者能看见清单的地方，同样会「看不到就永远不加载」，故一并咬合。
    # 只比**名称集合**，不比顺序与编号——该版编号体系与主清单不同（含「1 通用版」打头）。
    _pv = _read(os.path.join(ROOT, "文档合规审查助手AI合同提示词版.md"))
    _pvseg = ""
    _mpv = re.search(r"(?m)^4\.\s+询问\*\*行业与适用场景", _pv)
    if _mpv:
        _pvseg = _seg_until(_pv, _mpv.start(), ["\n5. ", "\n4. "])
    if not _pvseg:
        err("行业清单咬合：提示词版找不到「4. 询问行业与适用场景」清单——"
            "纯文本版的使用者就没有行业库可勾了")
    else:
        _pgot = _names_in(_pvseg)
        _pmiss = [n for n in _IND_ORDER if n not in _pgot]
        if _pmiss:
            err("行业清单咬合：提示词版漏列 %d 个内置行业库：%s——"
                "纯文本版使用者看不到的库等于不存在，该库从此不会被加载" % (len(_pmiss), "、".join(_pmiss)))

    for _label, _txt, _ in _spots:
        _seg = _segs.get(_label, "")
        if not _seg:
            err("行业清单咬合：找不到 %s 的行业清单段——清单被改形或删除" % _label)
            continue
        _got = _names_in(_seg)
        _miss = [n for n in _IND_ORDER if n not in _got]
        _extra = [n for n in _got if n not in _IND_ORDER]
        if _miss:
            err("行业清单咬合：%s 漏列 %d 个内置行业库：%s——"
                "使用者看不到的库等于不存在，该库从此不会被加载"
                % (_label, len(_miss), "、".join(_miss)))
        if _extra:
            err("行业清单咬合：%s 出现库里没有的行业名：%s——"
                "名称与 industries/*-meta.md 的 industry 字段不符，按名检索会搜不到"
                % (_label, "、".join(_extra)))
    # 顺序真源＝SKILL 1.0.3 第 4 题（使用者最先、也最可能按题号作答的那处）。
    # 其余三处逐位对齐；顺序不同会让「第 11 项」在不同界面指向不同的库。
    _ref = _names_in(_segs.get("SKILL 1.0.3 第 4 题", ""))
    if len(_ref) == len(_IND_ORDER):
        for _label in ("SKILL 1.4 勾选框", "README 规则库表"):
            _got = _names_in(_segs.get(_label, ""))
            if len(_got) == len(_ref) and _got != _ref:
                err("行业清单咬合：%s 的顺序与清单第 4 题不一致（实测 %s ／ 应为 %s）——"
                    "顺序不同会让同一个题号指向不同的库"
                    % (_label, "·".join(_got), "·".join(_ref)))
        info("行业清单咬合：SKILL 1.0.3 ／ 1.4 ／ README 表三处，%d 个行业库名称与顺序逐字一致"
             % len(_IND_ORDER))
    else:
        err("行业清单咬合：清单第 4 题解析出 %d 个行业名，库里是 %d 个——"
            "顺序基准取不到，无法逐位对齐" % (len(_ref), len(_IND_ORDER)))

    # ---- 一个提问只装一个答案维度（2026-10-29 加，v3.26.9）----
    # 由来（实测）：出现过把「审查尺度（粗细）」与「谈判地位（强弱）」合成一张卡片，
    # 给出「中性·强势方／中性·均衡／严苛·强势方／宽松·弱势方」四个组合选项——
    # 3 档基准 × 4 档地位 = 12 种组合只给 4 个，用户想选的「严苛·均衡」根本没得选。
    # 文本层面早就分成两问（清单第 6、7 项），是**举例写法**「两轴独立取值、组合生效
    # （中性＋弱势方、严苛＋强势方皆合法组合）」被照抄成了选项清单。故立三道判据：
    #   (1) 总纲须有通则句——只写在 1.6 一节，换个提问处就管不住
    #   (2) 1.6 段内须有显式禁令——通则说了、该节仍可自行合并
    #   (3) 选项**行**不得是「档位·档位」——只抓行首编号的选项形态，**不抓正文举例**：
    #       举例是必要的反面材料（讲清"为什么不能合并"），抓了会逼着把证据删掉
    if "一个提问只装一个答案维度" not in sk:
        err("提问总纲缺「一个提问只装一个答案维度」通则——两个正交维度会被合成一题")
    _m16 = sk.find("步骤 1.6")
    if _m16 == -1:
        err("找不到步骤 1.6（审查尺度与谈判地位），无法核对两问分离口径")
    else:
        _seg16 = sk[_m16:_m16 + 1500]
        if "不得合并成一题" not in _seg16:
            err("1.6 节未写明「不得合并成一题」——两轴会被做成一组组合选项")
        if "不是候选项" not in _seg16:
            err("1.6 节举了两轴组合的例子，却未声明「不是候选项清单」——"
                "例子会被照抄成选项（v3.26.8 实测如此）")
    # 只认「行首编号／项目符号 + 档位·档位」这种**选项形态**
    _badopt = re.findall(r"(?m)^\s*(?:\d+[.、)]|[-*])\s*(?:严苛|中性|宽松)\s*[·・]\s*(?:强势|均衡|弱势)", sk)
    if _badopt:
        err("发现「档位·档位」组合选项 %d 处（如「%s」）——审查尺度与谈判地位须分两问，"
            "不得做成组合选项" % (len(_badopt), _badopt[0].strip()[:22]))
    else:
        info("提问结构：尺度与地位分两问（无「档位·档位」组合选项），总纲已立一屏一维度通则")


# ── 双维度分级：风险三色 × 让步三档，红线 ⊂ 不可让 ──────────────────────
_DECISION_MOD = None


def _decision_module():
    """加载 `scripts/decision.py`（判定器）。**判据只有那一份**，本文件不再抄第二份。

    为什么不再留一份实现（2026-12-03）：判据一旦在两处各写一遍，改一处忘另一处，
    守卫就会用旧判据去审新报告——「守卫通过」反而变成最危险的假绿。
    """
    global _DECISION_MOD
    if _DECISION_MOD is None:
        import importlib.util
        p = os.path.join(HERE, "decision.py")
        spec = importlib.util.spec_from_file_location("_dcr_decision", p)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        _DECISION_MOD = m
    return _DECISION_MOD


def combo_check(risk, basis, concession, boundary="", user_quote=""):
    """SKILL.md 4.4「九格组合一致性校验」的可执行判据——**转调 `decision.grid_check`**。

    risk      : "高" / "中" / "低"（法务轴）
    basis     : "A1".."A5" / "内控明示" / "其他"（法律依据来源）
    concession: "红线" / "不可让·商业" / "有条件让" / "可让"（业务轴）
    boundary  : 三段式让步边界文本
    user_quote: 使用者原话（内控红线须原文引用）
    返回 None 表示组合合法；返回字符串说明违规原因。
    """
    try:
        return _decision_module().grid_check(risk, basis, concession, boundary, user_quote)
    except Exception as e:                       # 转调失败不许静默：判据失灵＝九格守卫形同虚设
        err("九格组合校验无法转调 decision.py：%s（判据库或判定器损坏）" % e)
        return None


def check_dual_axis():
    """双维度分级口径守卫：三色原样、让步独立、红线⊂不可让、签否只看红线。"""
    sk = _read_skill(os.path.join(ROOT, "SKILL.md"))
    # ① 正向：第四节标题与 4.1–4.7 齐备
    if "## 四、双维度分级" not in sk:
        err("SKILL.md 第四节不是双维度分级——三色风险轴与让步轴须分开")
    for sec in ("4.1 风险程度三档", "4.2 让步程度三档", "4.3 红线 ⊂ 不可让",
                "4.4 九格组合一致性校验", "4.5 签否只看红线项",
                "4.6 让步底线表", "4.7 与既有档位的接口"):
        if "### " + sec not in sk:
            err("第四节缺小节「%s」——双维度口径不完整" % sec)
    # ② 正向：关键判据齐备（只认真源 SKILL.md）
    for tok, why in (
        ("默认值是「有条件让」，不是「不可让」", "让步轴默认值写死，防止 AI 替业务拍板"),
        ("让步档为建议值，须业务确认", "判档权分离的固定声明（不新增开场清单提问项）"),
        ("退让路径优先", "红线三层判定链的第一层"),
        ("红线 = 不可让 ∩", "红线⊂不可让的判据式"),
        ("谁更可能先起诉", "「原告方所在地」假让步坑"),
        ("不许编法条", "「禁止仲裁」内控红线不许编法条坑"),
        ("原「高风险未解决不签署」同步作废", "签否规则改由红线项触发，旧规则须显式作废"),
        ("禁止出现「综合评定为中风险」", "两轴冲突并列不折中"),
        ("脚本侧零改动", "风险三色零改动、让步信息不塞意见表列"),
    ):
        if tok not in sk:
            err("第四节缺「%s」（%s）" % (tok, why))
    # ③ 反向：四档口径回潮即红
    for tok in ("## 四、风险分级：四档", "风险四档分级", "评级(⛔红线"):
        if tok in sk:
            err("发现四档口径回潮「%s」——红线不占星级、风险仍是三色三档" % tok)
    # ④ 组合校验函数自测（正反例，证明 9 格约束真的可执行）
    cases = [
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
    bad = []
    for risk, basis, conc, bnd, quote, ok, why in cases:
        got = combo_check(risk, basis, conc, bnd, quote)
        if (got is None) != ok:
            bad.append("%s：期望%s，实得%s" % (why, "合法" if ok else "违规", got or "合法"))
    if bad:
        err("九格组合校验函数自测失败：%s" % "；".join(bad))
    else:
        info("双维度守卫：第四节七小节齐备、关键判据 9 条齐备、四档回潮 0 处；"
             "九格组合校验 %d 组正反例全部符合预期" % len(cases))

    # ⑤ 跨文件同步：提示词版／教程／README／docs 三件／输出样例不得落后于正文口径
    _sync = (
        ("文档合规审查助手AI合同提示词版.md",
         ("## 让步程度三档", "让步档 | 让步边界", "红线 ⊂ 不可让"),
         ("必争 → 应争 → 可让", "| 优先级 | 退让方案")),
        ("安装使用教程.md",
         ("双维度分级", "让步档(不可让/有条件让/可让)", "签否只看红线项"),
         ("优先级(必争/应争/可让)", "七要素")),
        ("README.md",
         ("风险三色分级（法务轴）× 让步三档（业务轴）",),
         ()),
        ("docs/文档合规审查助手_工作流程说明.md",
         ("双维度分级", "让步边界"),
         ("优先级（必争/应争/可让）", "七要素")),
        ("docs/文档合规审查助手_工作流程图.html",
         ("双维度分级", "让步边界三段式"),
         ("三色分级<small>", "七要素")),
        ("docs/文档合规审查助手_工作流程思维导图.html",
         ("双维度：风险三色", "意见八要素"),
         ("⑦ 三色分级", "意见七要素")),
        ("samples/输出成品样例-审查意见报告（格式演示）.md",
         ("让步档 | 让步边界", "签否建议", "红线 0 项"),
         ("| 优先级 | 退让方案", "必争 1 项、应争 2 项")),
    )
    for rel, need, forbid in _sync:
        fp = os.path.join(ROOT, rel)
        if not os.path.exists(fp):
            err("双维度同步：缺文件 %s" % rel)
            continue
        t = _read(fp)
        for tok in need:
            if tok not in t:
                err("双维度同步：%s 缺「%s」——与 SKILL.md 第四节口径不一致" % (rel, tok))
        for tok in forbid:
            if tok in t:
                err("双维度同步：%s 残留旧口径「%s」——退回必争/应争/可让或单一三色了" % (rel, tok))


# ── 判据库（core/04）与企业口径守卫 ────────────────────────────────────
DECISION_RULES = os.path.join(ROOT, "core", "04-decision-rules.json")
DECISION_CASES = os.path.join(ROOT, "core", "_decision-cases.json")
DECISION_BASE = os.path.join(ROOT, "core", "_decision-baseline.json")
DECISION_SCRIPTS = os.path.join(HERE, "decision.py")
PROFILE_TPL = os.path.join(ROOT, "private", "_template-decision-profile.md")
PROFILE_LIVE = os.path.join(ROOT, "private", "decision-profile.md")
# 企业口径**不得出现**的字段：风险档由法务按法条与文本事实客观判，让企业可调等于让法务改口
PROFILE_FORBIDDEN_FIELDS = ("风险档", "风险等级", "评级", "risk")


def _collect_anchors(obj, path="", out=None):
    """递归取判据库里所有 `anchor` 字段（每条判据都要在 SKILL.md 里有出处）。"""
    if out is None:
        out = []
    if isinstance(obj, dict):
        _a = obj.get("anchor")
        if isinstance(_a, str) and _a.strip():        # 空串会 `"" in sk` 恒真 → 假绿
            out.append((path, _a))
        for k, v in obj.items():
            _collect_anchors(v, path + "/" + k, out)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _collect_anchors(v, "%s[%d]" % (path, i), out)
    return out


def check_decision_rules():
    """判据库守卫：JSON 合法、每条判据都能在 SKILL.md 找到出处、企业口径不越界、判定器自测过。

    为什么锚点比指纹管用：指纹只能报「变了」，锚点能报「哪一条判据在正文里找不到了」。
    判据库是机器真源，SKILL 第四节是人读表述——两者一旦漂移，模型读到的是旧话、
    脚本判的是新规，同一份合同在两个出口给出两个结论。故每个 anchor 必须逐字命中正文。
    """
    if not os.path.exists(DECISION_RULES):
        err("判据库缺失 core/04-decision-rules.json——判定真源不在，decision.py 无从加载")
        return
    try:
        rules = json.loads(_read(DECISION_RULES))
    except Exception as e:
        err("判据库不是合法 JSON：%s" % e)
        return
    for k in ("meta", "risk_levels", "concession_levels", "redline", "grid_constraints",
              "signoff", "baseline_tables", "report_trace"):
        if k not in rules:
            err("判据库缺字段 `%s`——结构不完整，判定会漏轴" % k)
    sk = _read_skill(os.path.join(ROOT, "SKILL.md"))

    # ① 锚点：每条判据都要在正文有出处（含报告留痕节）
    anchors = _collect_anchors(rules)
    miss = [(p, a) for p, a in anchors if a not in sk]
    for p, a in miss[:6]:
        err("判据库锚点在 SKILL.md 找不到出处：%s → 「%s」——判据库与正文已漂移" % (p, a[:50]))
    if len(miss) > 6:
        err("判据库另有 %d 条锚点失配（共 %d 条）" % (len(miss) - 6, len(miss)))

    # 计数：只校验「锚点在」挡不住「整条判据被删」——删掉 A1 后其余锚点仍全部命中，
    # 门禁照样绿。故每类判据的条数单列硬断言，删一条就红。
    _bt = rules.get("baseline_tables") or {}
    _expect = [
        ("风险档", len(rules["risk_levels"]), 3),
        ("让步档", len(rules["concession_levels"]), 3),
        ("A 类法定强制", len(rules["redline"]["a_list"]), 5),
        ("三层判定链", len(rules["redline"]["chain"]), 3),
        ("九格硬约束", len(rules["grid_constraints"]), 3),
        ("红线情形", len(_bt.get("redline_cases") or []), 7),
        ("商业不可让情形", len(_bt.get("commercial_cases") or []), 5),
        ("有条件让底线项", len(_bt.get("conditional_cases") or []), 10),
        ("可让筹码类", len(_bt.get("free_cases") or []), 6),
        ("陷阱", len(rules["pitfalls"]), 2),
        ("谈判地位接口", len(rules["stance_interfaces"]), 3),
    ]
    for _n, _got, _want in _expect:
        if _got != _want:
            err("判据库「%s」%d 条 ≠ 应有 %d 条——判据被删或被合并，报告口径会少一块"
                % (_n, _got, _want))

    # 档名字面：把「高风险」改成「重大风险」不会让整句 anchor 失配（锚的是释义句），
    # 但会让报告口径与判据库两张皮，故名称单独守。
    for _lv in rules["risk_levels"]:
        if _lv["name"] not in sk:
            err("判据库风险档名「%s」在 SKILL.md 里找不到——三色三档名称是全技能硬口径" % _lv["name"])
    for _lv in rules["concession_levels"]:
        if _lv["name"] not in sk:
            err("判据库让步档名「%s」在 SKILL.md 里找不到" % _lv["name"])
    for _a in rules["redline"]["a_list"]:
        if _a["id"] not in sk:
            err("判据库 A 码「%s」在 SKILL.md 里找不到——A1–A5 是红线的法定入口" % _a["id"])

    # 默认可让至：锚点锚的是整行原文，改 JSON 里的 floor_default 而正文不动时锚点仍命中，
    # 故把「默认可让至」本身也拿去正文比一遍。
    for _c in (_bt.get("conditional_cases") or []):
        _fd = _c.get("floor_default") or ""
        if _fd and _fd not in sk:
            err("判据库「%s」的默认可让至「%s」在 SKILL.md 4.6.3 表里找不到——"
                "默认值改了正文没改，两处会各说各话" % (_c.get("item", "?"), _fd))

    # ② 企业口径：样板必须在，且不得给企业开「改风险档」的口子
    if not os.path.exists(PROFILE_TPL):
        err("缺企业口径样板 private/_template-decision-profile.md——"
            "README 与 SKILL 都指向它，缺了使用者无从照着配")
    for p in (PROFILE_TPL, PROFILE_LIVE):
        if not os.path.exists(p):
            continue
        t = _read_doc(p, k)
        head = t.split("\n---", 1)[0]
        for f in PROFILE_FORBIDDEN_FIELDS:
            if re.search(r"(?m)^\s*%s\s*:" % re.escape(f), head):
                err("企业口径 %s 出现 `%s` 字段——风险档按法条与文本事实客观判，"
                    "**企业口径不得改写**（可改的只有让步轴底线与红线增补）"
                    % (os.path.basename(p), f))

    # ③ 判定器自测与回归（真跑，不看声明）
    if not os.path.exists(DECISION_SCRIPTS):
        err("缺判定器 scripts/decision.py")
    else:
        for args, what in ((["--self-test", "--quiet"], "判定器自测"),
                           (["--regress", "--quiet"], "判定一致性回归")):
            r = subprocess.run([sys.executable, DECISION_SCRIPTS] + args,
                               capture_output=True, text=True, encoding="utf-8",
                               errors="replace", env=_utf8_env(), cwd=ROOT)
            if r.returncode != 0:
                tail = (r.stdout or r.stderr or "").strip().splitlines()
                err("%s未通过：%s" % (what, tail[0] if tail else "退出码 %d" % r.returncode))

    # ③' 锚点下限：空锚点／被删锚点会被上面过滤掉而不计入 miss——那等于「判据没出处」却不报。
    # 用基线里的锚点数兜底：少于基线＝有判据丢了出处；多于基线＝新增判据须确认都带了锚点。
    _na = len(anchors)
    if os.path.exists(DECISION_BASE):
        _b = json.loads(_read(DECISION_BASE))
        _bn = _b.get("anchor_count")
        if isinstance(_bn, int):
            if _na < _bn:
                err("判据库锚点数 %d < 基线 %d——有判据被删掉或锚点被清空（空锚点不计入）" % (_na, _bn))
            elif _na > _bn:
                warn("判据库锚点数 %d > 基线 %d——新增判据须刷新 core/_decision-baseline.json，"
                     "并确认新判据都写了 anchor" % (_na, _bn))

    # ④ 判据库改了、回归案例没改 → 提醒复核（不硬拦：改判据本就该动 golden，但要说一声）
    if os.path.exists(DECISION_CASES):
        cur = {
            "rules_sha256": hashlib.sha256(_read(DECISION_RULES).encode("utf-8")).hexdigest()[:16],
            "cases_sha256": hashlib.sha256(_read(DECISION_CASES).encode("utf-8")).hexdigest()[:16],
            "cases_count": len(json.loads(_read(DECISION_CASES)).get("cases", [])),
        }
        if os.path.exists(DECISION_BASE):
            base = json.loads(_read(DECISION_BASE))
            if cur["rules_sha256"] != base.get("rules_sha256") \
                    and cur["cases_sha256"] == base.get("cases_sha256"):
                warn("判据库已改动、但 core/_decision-cases.json 未随之复核——"
                     "确认每例判定变化都有理由后再更新基线（见 decision.py --regress）")
        else:
            warn("缺判据基线 core/_decision-baseline.json（跨合同一致性回归的锚点）")
        if not miss:
            info("判据库：%d 条锚点全部对得上正文；九格 %d 条硬约束；企业口径样板%s"
                 % (len(anchors), len(rules["grid_constraints"]),
                    "在位" if os.path.exists(PROFILE_TPL) else "缺失"))
    else:
        err("缺回归案例 core/_decision-cases.json——改判据时哪条判定被带偏了将无从发现")


def check_version_consistency():
    """版本号一致性：SKILL.md frontmatter 为准，正文标题与各文档里的版本串都要跟上。

    升版要改 10 处，最容易漏的就是"frontmatter 改了、正文没改"、"README 还是旧版"
    与"头图里又烧回版本串（头图已与版本解耦，见 check_header_no_version）"。
    这里让脚本守着，漏一处即报错（error，不是警告）。
    """
    skill = os.path.join(ROOT, "SKILL.md")
    if not os.path.exists(skill):
        return
    t = _read_skill(skill)
    m = re.search(r"(?m)^version:\s*([\d.]+)\s*$", t)
    if not m:
        err("SKILL.md frontmatter 缺 version 字段")
        return
    ver = m.group(1)
    v = "v" + ver
    bad = []
    # SKILL 正文标题里的版本串
    if not re.search(r"\*\*%s\*\*" % re.escape(v), t):
        bad.append("SKILL.md 正文标题")
    # 各文档里应出现该版本串
    for rel in ("README.md", "SECURITY.md", "文档合规审查助手AI合同提示词版.md", "安装使用教程.md"):
        p = os.path.join(ROOT, rel)
        if os.path.exists(p) and v not in _read_doc(p, rel):
            bad.append(rel)
    # 随包说明书 docs/（流程说明三件）：版本标注必须跟上 SKILL。
    # 为什么单列：这三份长期在包外维护，实测落后过十余版（v3.47.25 那轮修的时候还停在
    # v3.47.9／v3.47.10，菜单写着 23 项 A–W）。入包后若不再守，使用者拿到的图与正文对不上，
    # 而图比正文更容易被信——错在图上的代价比错在正文里更高。png 是渲染产物，无版本串，跳过。
    ddir = os.path.join(ROOT, "docs")
    if os.path.isdir(ddir):
        for fn in sorted(os.listdir(ddir)):
            if fn.endswith((".md", ".html")) and v not in _read(os.path.join(ddir, fn)):
                bad.append("docs/%s" % fn)
        # 正向：三件齐（说明／流程图／导图），缺一件使用者就少一条路。
        for need in ("文档合规审查助手_工作流程说明.md", "文档合规审查助手_工作流程图.html",
                     "文档合规审查助手_工作流程思维导图.html"):
            if not os.path.exists(os.path.join(ddir, need)):
                bad.append("docs/ 缺 %s" % need)
    # 脚本数口径（新增脚本时常漏改文档）
    n_py = len([f for f in os.listdir(os.path.join(ROOT, "scripts")) if f.endswith(".py")])
    for rel in ("SKILL.md", "README.md", "SECURITY.md"):
        p = os.path.join(ROOT, rel)
        if not os.path.exists(p):
            continue
        hits = set(re.findall(r"(\d+)\s*个脚本", _read_doc(p, rel)))
        # 允许文档同时写「21 个脚本」与「处理文档的 20 个脚本」——后者是上一句的细分，
        # 不是口径冲突；只要「21」这个全量数在，就不算漂。
        if hits and str(n_py) not in hits:
            bad.append("%s(脚本数=%d，文档写%s)" % (rel, n_py, "/".join(sorted(hits))))
    if bad:
        err("版本号 %s 未同步：%s" % (v, "、".join(bad)))
    else:
        info("版本一致性: %s（frontmatter / 正文 / README / SECURITY / 提示词版）一致；脚本数 %d 口径同步" % (v, n_py))

    # 预写未来版本号（H-20）：脚本里出现**同 major、严格大于当前**的版本串。
    # 这类漂移的形状是「把下一版提前写进注释/常量」，等真升版时它就悄悄对上了，
    # 于是没有任何一处报错——H-18 就是这么埋了整整两个版本才被发现。
    # 为什么锚定同 major：预写的真实形态必然是「当前 major 内 +1」；跨 major 的数字
    # （测试固件里自造的占位版本、早期述史）不属此类。锚定 major 即可覆盖真实场景，
    # 且**不需要任何白名单**——白名单一旦存在，就是一个合法的绕过口。
    # 匹配要求带 v 前缀、前后不粘连数字与点，避免把更长的版本串切出片段来误判。
    cur = tuple(int(x) for x in ver.split("."))
    pre = []
    sdir = os.path.join(ROOT, "scripts")
    if os.path.isdir(sdir):
        for fn in sorted(os.listdir(sdir)):
            if not fn.endswith(".py"):
                continue
            for ln, line in enumerate(_read(os.path.join(sdir, fn)).splitlines(), 1):
                for mm in re.finditer(r"(?<![\d.])v(\d+)\.(\d+)\.(\d+)(?![\d.])", line):
                    g = tuple(int(x) for x in mm.groups())
                    if g[0] == cur[0] and g > cur:
                        pre.append("%s:%d(%s)" % (fn, ln, mm.group(0)))
    if pre:
        err("脚本内出现未来版本号（预写漂移）：%s —— 当前为 %s。注释/常量不得提前写死下一版，"
            "请改为运行时读取 version.json，或等真正升版后再写；共 %d 处"
            % ("、".join(pre[:6]) + ("…" if len(pre) > 6 else ""), v, len(pre)))


def check_net_tier_consistency():
    """联网档位一致性（安全声明同型病灶第三次复发）。

    背景（v3.23.4 质检）：README 的「处理文档脚本全离线、仅检查更新会联网」两档旧口径，
    在 v3.23.2 做四档后就没跟上，到 v3.23.4 才被质检发现——README 仍写「20 个脚本全部
    纯本地不联网」「仅检查更新会联网」、联网边界表缺「法规时效巡检」一行。同一事实散在四份
    文档各写一遍，改一处漏三处。**故强制**：SECURITY.md 为唯一真源，其余文档不得再出现
    两档旧口径，且「N 个脚本」必须与真实脚本数一致（check_version_consistency 也看，这里
    顺带覆盖 SKILL/提示词版）。
    """
    sec_p = os.path.join(ROOT, "SECURITY.md")
    if not os.path.exists(sec_p):
        return
    sec = _read(sec_p)
    n_py = len([f for f in os.listdir(os.path.join(ROOT, "scripts"))
                if f.endswith(".py")])
    # 真源档位计数（从 T1 结构化行抽：E0 ... 18 个脚本 ... E1 ... 1 个 ... E2 ... 2 个 ... E3 ... 2 个）
    tier = {}
    mt = re.search(r"E0[^\n]*?(\d+)\s*个脚本[^\n]*?E1[^\n]*?(\d+)\s*个[^\n]*?"
                   r"E2[^\n]*?(\d+)\s*个[^\n]*?E3[^\n]*?(\d+)\s*个", sec, re.S)
    if mt:
        tier = {"E0": int(mt.group(1)), "E1": int(mt.group(2)),
                "E2": int(mt.group(3)), "E3": int(mt.group(4))}
    stale, wrong = [], []
    for rel in ("README.md", "SKILL.md", "安装使用教程.md",
                "文档合规审查助手AI合同提示词版.md"):
        p = os.path.join(ROOT, rel)
        if not os.path.exists(p):
            continue
        t = _read_doc(p, rel)
        # 旧两档口径：只说「仅检查更新会联网」且整篇未提 E2（四档）→ 必然漏了失效巡检
        if re.search(r"仅[「\"']?检查更新[」\"']?(这一个动作)?会联网", t) and "E2" not in t:
            stale.append("%s 仍是两档旧口径（只提检查更新会联网，未提 E2 失效巡检）" % rel)
        # 出现「N 个脚本」但不等于真实数
        for m in re.finditer(r"(\d+)\s*个脚本", t):
            if int(m.group(1)) != n_py:
                wrong.append("%s 写 %s 个脚本（真实 %d）" % (rel, m.group(1), n_py))
        # 若文档声称四档（含 E2），则四档计数须与真源一致（防止手填数字漂）
        if tier and "E2" in t:
            for code, val in tier.items():
                for mm in re.finditer(r"%s[^\n]{0,20}?(\d+)\s*个" % code, t):
                    if int(mm.group(1)) != val:
                        wrong.append("%s 的 %s 档计数 %s ≠ 真源 %d"
                                     % (rel, code, mm.group(1), val))
    msgs = stale + wrong
    if msgs:
        err("联网档位与 SECURITY.md 不一致：%s" % "；".join(msgs))
    else:
        info("联网档位：README/SKILL/教程/提示词版 均与 SECURITY.md 四档一致（共 %d 脚本）" % n_py)


def check_engine_implementations():
    """引擎表「对应实现」反查（骨架表滞后，登记化）。

    背景（v3.23.4 质检）：README/SKILL 的引擎表曾只列 11 个，漏了安全引擎、法规库失效巡检、
    法规库交叉验证、失衡画像 4 个实际在跑的引擎；且「对应实现」列写的文件名，没人保证它真存在。
    故：扫两张引擎表，凡「对应实现」里点名的 .py/.md/.json 文件，必须能在技能目录里找着——
    文档声称的实现落点不存在，等于又一句「写了没验」（第 25 条形态）。规划中（—）不查。
    """
    missing = []
    for rel in ("README.md", "SKILL.md"):
        p = os.path.join(ROOT, rel)
        if not os.path.exists(p):
            continue
        in_engine_tbl = False          # 只盯「对应实现」表头之下的引擎表行——
                                       # README 还有守卫工具表等「| N |」编号表，
                                       # 其说明列也会提到 `private/` 等目录，非实现落点，不可误扫
        for ln in _read_doc(p, rel).splitlines():
            if "对应实现" in ln and ln.lstrip().startswith("|"):
                in_engine_tbl = True
                continue
            if in_engine_tbl and not ln.lstrip().startswith("|"):
                in_engine_tbl = False   # 表结束（空行/新章节）
            if not (in_engine_tbl and re.match(r"^\|\s*\d+\s*\|", ln)):
                continue
            for tok in re.findall(r"`([^`]+)`", ln):
                tok = tok.strip()
                # 跳过命令型（`python scripts/check.py`，带空格）与非落点标记（`net-tier`）。
                if " " in tok:
                    continue
                # 纯文件名型落点：`make-docx.py`／`core/x.md`；
                is_file = re.match(r"^[\w./+-]+\.(py|md|json)$", tok)
                # 目录型落点：`industries/`（引擎表「对应实现」列也会写目录而非单文件）。
                is_dir = re.match(r"^[\w./+-]+/$", tok)
                if not (is_file or is_dir):
                    continue
                if is_dir:
                    base = tok.rstrip("/")
                    cand = [os.path.join(ROOT, base),
                            os.path.join(ROOT, "scripts", base),
                            os.path.join(ROOT, "core", base)]
                else:
                    cand = [os.path.join(ROOT, tok),
                            os.path.join(ROOT, "scripts", tok),
                            os.path.join(ROOT, "core", tok)]
                if not any(os.path.exists(c) for c in cand):
                    missing.append("%s 引擎表声称的实现 `%s` 在技能目录里找不到" % (rel, tok))
    if missing:
        err("引擎实现落点失联：%s" % "；".join(missing))
    else:
        info("引擎表：README/SKILL 两张表点名的实现文件全部存在（落点可核验）")
    _check_engine_count()


def _check_menu_entries():
    """菜单完整性：引擎做了、菜单里却点不到（2026-10-29 加，v3.26.6）。

    事实依据：法规检索 `legal-search.py`、法规汇编 `legal-compile.py`、OCR
    `preprocess.py`、结构化 `structure.py` 四个引擎**早就在用**（引擎表标 ✅、
    `description` 也一直宣传「查法条、编法规汇编」），但 0.5 的功能菜单里**一个入口都没有**。
    用户按「向导」看到的是一份少了四行的功能表——等于做了没人用得上；
    而门禁一路全绿，因为没人查过「引擎表 ↔ 菜单」这一对。

    查四件事：
      ① 菜单编号连续（0..N-1，不缺不重）——编号跳号，用户回数字就会打空；
      ② 正文「一次性列出 N 项」与实数一致（改了菜单忘改这句，是同一类漂移）；
      ③ 七类能力关键词必须在菜单里现身（缺哪个报哪个）——防「再次漏项」的正面断言；
      ④ 每一项都要有去向——只列不指路，用户点进去仍是死路。

    不做什么：**不逐行比对引擎表**。菜单是面向使用者的组织，允许把两个引擎合成一项
    （如「格式转换」＝入向 preprocess ＋ 出向 make-docx），逐行比对会逼着把内部实现
    细节塞进菜单。故判据落在**能力层关键词**，不落在实现层引擎行。
    """
    p = os.path.join(ROOT, "SKILL.md")
    if not os.path.exists(p):
        return
    p = os.path.join(ROOT, "SKILL.md")
    if not os.path.exists(p):
        return
    src = _read_skill(p)
    m = re.search(r"【Q1 · 本技能功能 · 请单选[^\n]*\n(.*?)\n```", src, re.S)
    if not m:
        err("SKILL.md 找不到 0.5 的菜单块（【Q1 · 本技能功能 · 请单选）——"
            "菜单完整性无从核对")
        return
    block = m.group(1)
    # 选项字母化后（v3.46.0）：菜单项是 A、B、C…（数字留给题号），故按字母解析，
    # 内部折算成 0 起序号，用于连续性、项数与去向核对。
    _lets = re.findall(r"(?m)^\s*([A-Z])\.\s", block)
    if not _lets:
        err("0.5 菜单块里没解析出任何编号项（应形如「A. 背景资料录入」）")
        return
    _AMAP = {chr(65 + i): i for i in range(26)}
    nums = [_AMAP[c] for c in _lets]
    n = len(nums)

    # ① 连续、不重复
    if sorted(nums) != list(range(n)):
        err("0.5 菜单编号不连续或有重复：%s（应为 A..%s）"
            % ("".join(_lets), chr(64 + n)))

    # ② 声称的项数 = 实数
    mm = re.search(r"一次性列出\s*(\d+)\s*项", src)
    if not mm:
        err("SKILL.md 0.5 处找不到「一次性列出 N 项」的项数表述")
    elif int(mm.group(1)) != n:
        err("0.5 菜单实有 %d 项，正文却写「一次性列出 %s 项」——"
            "改了菜单没改这句话，用户会以为还有没显示的项"
            % (n, mm.group(1)))

    # ②b 作答口径自洽（v3.47.19，实测发现）
    #     菜单题头是使用者看到的**第一个作答提示**。此处若写「回数字即可」，而后面
    #     1.0.1／1.0.3／1.6 等题一律是字母选项，用户照菜单学会回数字，到那些题全答错；
    #     同类残留还有「按 5 文档审查」——项号 v3.46.0 已字母化，菜单里还留旧数字，
    #     等于指了一条不存在的路。两者都是纯文本菜单的本体，用户一眼就撞上。
    if "回数字" in m.group(0):
        err("0.5 菜单题头仍写「回数字即可」——菜单项是 A–Z 字母，"
            "用户照此回数字会全部打空（全篇其余题头均为「回字母即可」）")
    if "按 F 文档审查" not in block:
        err("0.5 菜单默认去向未写「按 F 文档审查」——项号已字母化，"
            "写旧数字「按 5」用户对不上菜单")
    _legacy = re.search(r"按\s*\d+\s*(文档审查|合同审查|精要总结|快速审查)", m.group(0))
    if _legacy:
        err("0.5 菜单出现旧数字项号「%s」——项号已字母化，须写成对应字母"
            % _legacy.group(0))

    # ③ 能力关键词必须在场（正面断言：宁可多拦一次，不再漏项）
    MUST = {
        "背景资料录入": "前置项",
        "文档审查": "非合同类审查",
        "合同审查": "合同类审查",
        "文档脱敏": "脱敏引擎",
        "文档比对": "比对引擎",
        "撰写合同": "撰写引擎",
        "撰写合同模板": "模板撰写",
        "文档转模板": "转模板",
        "合同转模板": "转模板",
        "维护私有库": "私有层维护",
        "维护行业库": "行业层维护",
        "帮助说明": "手册",
        "精要总结": "总结能力",
        "格式转换": "preprocess 入向 / make-docx 出向",
        "OCR": "OCR 引擎",
        "结构化": "结构化引擎",
        "法规检索": "legal-search",
        "法规汇编": "legal-compile",
        "合规咨询": "第二十四节窄版问答（引擎 4/6/7/15 组合，不新增引擎）",
        "引用核验": "legal-verify",
        "公文写作": "gb9704 版式与体检",
        "套用模板": "tpl-engine.py use（模板库复用）",
    }
    miss = [k for k in MUST if k not in block]
    if miss:
        err("0.5 菜单缺以下能力入口：%s——引擎在用、菜单却没有，"
            "等于做了没人用得上（对应引擎：%s）"
            % ("、".join(miss), "；".join(MUST[k] for k in miss)))

    # ④ 每一项都要有去向
    dm = re.search(r"(?m)^> \*\*去向\*\*：(.*)$", src)
    if not dm:
        err("SKILL.md 0.5 处找不到「去向」段——菜单列了却不说每项走哪条链路")
        return
    dest = set()
    for seg in dm.group(1).replace("**", "").split("；"):
        sm = re.match(r"^\s*([A-Z](?:[／/][A-Z])*)\s*→", seg)
        if sm:
            for x in re.split(r"[／/]", sm.group(1)):
                dest.add(_AMAP[x])
    no_dest = sorted(set(nums) - dest)
    if no_dest:
        err("0.5 菜单第 %s 项没有去向（「去向」段里查不到该编号）——"
            "只列不指路，用户点进去仍是死路" % "、".join(chr(65 + i) for i in no_dest))


def check_no_replacement_char():
    """交付文档里不得有 U+FFFD 替换符（2026-11-19 加）。

    来历：本版写 `VERSION.md` 沿革时，heredoc 把一个汉字写坏成三个替换符，
    渲染出来是一串豆腐块。**这种损坏人眼极难发现**——它嵌在长段落中间，
    且只在某些字体下才显形，而我扫一眼「文字通顺」就过去了。
    已有的 U+FFFD 判据只管**子进程输出**的解码异常，管不到**文件内容**，
    故单立一条：把「写进交付物的字被写坏了」变成机械可查。
    只扫 .md／.json——.py 里写 `"\\ufffd"` 是转义字面量，不含真字符，扫它没意义。
    """
    bad = []
    for root, dirs, files in os.walk(ROOT):
        dirs[:] = [x for x in dirs
                   if x not in ("dist", "__pycache__", ".git", "node_modules")]
        for f in files:
            if not f.endswith((".md", ".json")):
                continue
            p = os.path.join(root, f)
            try:
                with open(p, encoding="utf-8-sig") as fh:
                    s = fh.read()
            except (OSError, UnicodeDecodeError):
                continue
            n = s.count("\ufffd")
            if n:
                i = s.index("\ufffd")
                bad.append("%s（%d 处，首处在第 %d 字符附近：%r）"
                           % (os.path.relpath(p, ROOT), n, i,
                              s[max(0, i - 12):i + 8].replace("\n", " ")))
    if bad:
        err("交付文档含 U+FFFD 替换符（字符已被写坏，不是显示问题）：%s"
            % "；".join(bad[:3]))
    else:
        info("交付文档字符完整：.md／.json 中无 U+FFFD 替换符")


def check_gb9704_report():
    """公文体检报告：可归档件必须自证「检的是哪一份」且自陈边界（2026-11-19 加）。

    守它的理由：报告一旦离开生成环境，就只剩纸面或 PDF。此时能证明它检过什么
    的只有两样——受检文件的摘要，和报告自己写明的效力边界。少任何一样，
    这份报告在争议里都是废纸：
      · 没有 SHA-256 → 无法证明「当时检的是这一稿」，改过的稿也能配这份报告；
      · 没有边界声明 → 会被当成「合规证明」用，而它只比版式。
    故判据落在「三件必须在场」上，不落措辞（措辞会改，判据不能跟着改）。
    """
    bad = 0
    p = os.path.join(ROOT, "SKILL.md")
    p = os.path.join(ROOT, "SKILL.md")
    src = _read_skill(p)
    if "--report" not in src:
        err("SKILL.md 未写公文体检报告的出件用法（--report）——做了没写，等于没做")
        bad += 1
    if "版式已合标" not in src:
        err("SKILL.md 未写明「可机测项全符合 ≠ 版式已合标」——"
            "需人工项未核之前说合标，就是拿机器结论顶人工判断")
        bad += 1

    sp = os.path.join(ROOT, "scripts", "gb9704.py")
    if not os.path.exists(sp):
        err("缺 scripts/gb9704.py")
        bad += 1
    else:
        code = _read(sp)
        for flag, msg in (
            ("render_report_md", "Markdown 报告未实现（文档写了、代码没有）"),
            ("write_report_docx", "Word 报告未实现（文档写了、代码没有）"),
            ("_sha256", "报告未计算受检文件摘要——归档件无法自证检的是哪一份"),
            ('"--report"', "--report 出件参数未实现"),
        ):
            if flag not in code:
                err(msg)
                bad += 1
        # 报告里出现「格式合规」这类词，就是把版式体检说成了合规结论。
        # 只查生成侧，不查 SKILL.md——说明书写「不许改写成『格式合规』」是正当的。
        if "格式合规" in code:
            err("gb9704.py 出现「格式合规」表述：体检只判版式，"
                "把 0 项不符合说成合规，与免责声明里的边界相冲突")
            bad += 1
        # 未知扩展名必须拒绝：猜错格式的代价是使用者以为拿到了 Word，
        # 实际是一份改了后缀的文本。
        if '(".md", ".docx")' not in code and "('.md', '.docx')" not in code:
            err("gb9704.py 未对 --report 的扩展名做白名单校验（只认 .md 与 .docx）")
            bad += 1
        # 光在说明书里写「不等于合标」不够——报告本身必须带这句。
        # 报告是唯一会离开生成环境的东西，边界写在说明书里等于没写。
        if "不能视为版式已合标" not in code:
            err("gb9704.py 未在报告结论里写「需人工项未核前不能视为版式已合标」——"
                "说明书里的边界带不进归档件，那份边界就等于不存在")
            bad += 1

    if not bad:
        info("公文体检报告：SHA-256 锚定原件、Word／MD 双出件、"
             "扩展名白名单与「不等于版式合标」边界均在场")


def check_compliance_scope():
    """合规咨询窄版 + 检索加深：能力边界必须写死（2026-11-19 加）。

    为什么单独立一项来守：这功能最容易被「顺手做宽」——今天在文档里写一句
    「帮你分析合规风险」，明天就变成拍脑袋给法律意见。窄版边界不是文案措辞，
    是四条硬接缝：
      ① 必须有一节专讲它（不写，使用者既不知道有这功能，也不知道它有多窄）；
      ② 必须写明「无文档的泛咨询」不接——这是与原红线（只讲要件不下结论）的接缝；
      ③ 必须写明案例检索不做——不写，就会被当成「什么都能查」；
      ④ 检索加深必须真在代码里（--from-clause / --cross / 库外检索单），
         不能只写文档——**文档承诺了、代码没有，就是编造**（与编造法条同性质）。
    只查「有没有」，不查措辞：措辞会改，判据不能跟着改。
    """
    bad = 0
    p = os.path.join(ROOT, "SKILL.md")
    p = os.path.join(ROOT, "SKILL.md")
    src = _read_skill(p)
    if "## 二十四、合规咨询" not in src:
        err("SKILL.md 缺第二十四节「合规咨询」——功能做了没写进说明书，等于没做")
        bad += 1
    else:
        for k, msg in (
            ("无文档的泛咨询", "合规咨询未写明拒绝「无文档的泛咨询」——窄版的接缝没了"),
            ("案例检索", "合规咨询未划清案例检索的边界——不写就会被当成什么都能查"),
        ):
            if k not in src:
                err(msg)
                bad += 1

    sp = os.path.join(ROOT, "scripts", "legal-search.py")
    if not os.path.exists(sp):
        err("缺 scripts/legal-search.py")
        bad += 1
    else:
        code = _read(sp)
        for flag, msg in (
            ("--from-clause", "条款反查未实现（文档写了、代码没有）"),
            ("--cross", "多法对照未实现（文档写了、代码没有）"),
            ("_external_query_sheet", "库外检索单未实现（查不到时必须给出下一步）"),
        ):
            if flag not in code:
                err(msg)
                bad += 1

    if not bad:
        info("合规咨询：窄版边界（只接有文档的追问、不接泛咨询）"
             "与检索加深（条款反查／多法对照／库外检索单）均在场")


def _check_engine_count():
    """引擎数量与编号自洽：表里有多少行编号、正文就该写多少个引擎。

    为什么要单查一条：v3.24/v3.25 两次加引擎（16→17）时，**表格加了行、正文的
    「十五引擎」却一直没改**，门禁全绿放过——这正是「写了没验」的老病灶：
    落点检查只管「点名的文件在不在」，不管「说的数量对不对」。数字错了比文件
    缺失更隐蔽，因为文档读起来毫无异样。
    查三件事：① 编号连续（1..N 不缺不重）；② 正文「N 个引擎／N 引擎」＝N；
    ③ 两张表 N 一致。
    """
    counts = {}
    for rel in ("README.md", "SKILL.md"):
        p = os.path.join(ROOT, rel)
        if not os.path.exists(p):
            continue
        # 引擎表是「有多少行＝多少个引擎」的**计数型**判据，
        # 合并体（入口＋完整规范）里入口与完整规范各有一份同样的表 → 计数翻倍、
        # 编号出现 1..20 两遍 → 假红。计数型判据的正确读法是「唯一权威的那份表」。
        # 权威份是 **references/full-spec.md**（2026-12-04 提速改造：入口已瘦身，
        # 引擎表只在完整规范里存一份；README.md 那份另算，两者数量须一致）。
        if rel == "SKILL.md":
            p = os.path.join(ROOT, "references", "full-spec.md")
            if not os.path.exists(p):
                continue
            src = _read(p)
        else:
            src = _read(p)
        nums, in_tbl = [], False
        for ln in src.splitlines():
            # 表头识别要兼容两种写法：README 写「对应实现」，SKILL 写「实现」。
            # 只认「对应实现」会漏掉 SKILL 表——那张表的编号就没人查了。
            if ln.lstrip().startswith("|") and re.search(
                    r"\|\s*#\s*\|.*引擎.*\|", ln):
                in_tbl = True
                continue
            if in_tbl and not ln.lstrip().startswith("|"):
                in_tbl = False
            if in_tbl:
                m = re.match(r"^\|\s*(\d+)\s*\|", ln)
                if m:
                    nums.append(int(m.group(1)))
        if not nums:
            continue
        n = len(nums)
        counts[rel] = n
        # ① 编号连续、不重复
        if sorted(nums) != list(range(1, n + 1)):
            err("%s 引擎表编号不连续或有重复：%s（应为 1..%d）"
                % (rel, nums, n))
        # ② 正文里的引擎数量表述必须等于实数（含「十七引擎」这类中文数字写法）
        #    中文数字必须真解析，不能只查一张对照表——表里漏了某个数字，
        #    那个数字就趁机溜过去（本轮实测：「十五」不在表内，注入后门禁照样全绿）。
        def _cn2int(t):
            if t.isdigit():
                return int(t)
            D = "零一二三四五六七八九"
            unit = {"十": 10, "百": 100}
            total, cur = 0, 0
            for ch in t:
                if ch in D:
                    cur = D.index(ch)
                elif ch in unit:
                    total += (cur or 1) * unit[ch]
                    cur = 0
                else:
                    return None
            return total + cur
        wrong = []
        for mm in re.finditer(r"([一二三四五六七八九十百]+|\d+)\s*(?:个)?引擎", src):
            raw = mm.group(1)
            # 「第 N 引擎」是**序号**（点名某一个引擎），不是总数，须排除，
            # 否则重排一次编号就会误报一次。
            if src[max(0, mm.start() - 2):mm.start()].strip().endswith("第"):
                continue
            val = _cn2int(raw)
            if val is not None and val != n:
                seg = src[max(0, mm.start() - 12):mm.end() + 6].replace("\n", " ")
                wrong.append("「%s」=%d（应为 %d）…%s" % (raw, val, n, seg))
        if wrong:
            err("%s 里引擎数量表述与表格行数（%d）不符：%s"
                % (rel, n, "；".join(wrong[:4])))
    if len(set(counts.values())) > 1:
        err("README 与 SKILL 的引擎表行数不一致：%s" % counts)
    elif counts:
        info("引擎表：%d 个引擎，两张表一致、编号连续，正文数量表述相符"
             % list(counts.values())[0])
    _check_engine_ordinal_in_scripts()
    _check_capability_count()
    _check_trigger_words()
    _check_description_feature_front()
    _check_subprocess_encoding()
    _check_format_default()


def _check_format_default():
    """「--formats 的默认值」必须与 SKILL 登记的默认值一致，且缺省必须被询问。

    为什么立这条（v3.25.6，千问办公用户反馈「产出物为何只有一个格式」）：
    `make-docx.py` 的 `--formats` 默认只有 `docx`，而文档对外承诺「10 类 × 5 格式」。
    默认值窄是有意的（不给用户塞一堆文件），但它是个**静默开关**——AI 跳过开场清单
    直接执行时，用户拿到「承诺 5 格式、实际 1 格式」，全程没有任何提示。
    **文档与代码在字面上一致**（文档确实写了「不选→仅 WORD」），所以此前门禁从不报错：
    字面一致不等于用户知情。

    判据刻意**不守措辞**（措辞一改守卫就废），而守两件事实：
      ① 代码里的 default 值，必须能在 SKILL 的文件格式节找到对应登记（文档别说谎）；
      ② 该节必须写明缺省时「必须问一次」（不许默默按默认值出件）。
    """
    mp = os.path.join(ROOT, "scripts", "make-docx.py")
    sp = os.path.join(ROOT, "SKILL.md")
    if not (os.path.exists(mp) and os.path.exists(sp)):
        return
    src_m = _read(mp)
    # v3.25.7：default 改为哨兵 None，真值落在 FORMAT_FALLBACK 常量。
    # 哨兵不是装饰——只有它能区分「用户没指定」与「用户显式写了 docx」，
    # 而这两者的唯一区别就是前者必须留一句提示。哨兵一丢，缺省提示永不触发。
    # 正则须同时吃下 default="docx" 与 default=None 两种写法（裸 None 不带引号）
    m = re.search(r'add_argument\(\s*"--formats"\s*,\s*default\s*=\s*"?([^",)\s]+)"?', src_m)
    raw = m.group(1) if m else None
    if raw == "None":
        # v3.31.0：FORMAT_FALLBACK 随格式引擎搬到 format-engine.py（格式家族真源），
        # 先查本文件、再查引擎——两处只许有一处定义，都在则取到的值必然相同。
        fb = (re.search(r'^FORMAT_FALLBACK\s*=\s*"([^"]+)"', src_m, re.M)
              or re.search(r'^FORMAT_FALLBACK\s*=\s*"([^"]+)"',
                           _read(os.path.join(ROOT, "scripts", "format-engine.py")), re.M))
        if not fb:
            err("--formats 用了哨兵 default=None，但找不到 FORMAT_FALLBACK 常量——"
                "缺省值无处可查，文档登记也就无从核对")
            return
        default = fb.group(1)
    else:
        default = raw
        if raw is not None:
            err("--formats 的 default 写成了固定值 %r 而非哨兵 None——"
                "这样无法区分「用户没指定」与「用户显式指定 %s」，缺省提示永不触发"
                % (raw, raw))
    if raw is None:
        err("--formats 未找到 default 声明，无法核对缺省格式")
        return
    src = _read(sp)
    # v3.28.0：锚点从「5 种」改「不定数字」——格式数一变（5→7）锚点就失明、守卫静默 return
    m = re.search(r"\*\*文件格式（(\d+)\s*种", src)
    if not m:
        return
    i = m.start()
    sec = src[i:i + 1200]
    # ① 文档登记的默认值须与代码一致（映射 WORD→docx 等）
    name_map = {"docx": "WORD", "md": "MD", "excel": "Excel", "html": "HTML", "pdf": "PDF",
                "pptx": "PPT", "mindmap": "思维导图"}
    codenames = [c.strip() for c in default.split(",") if c.strip()]
    for c in codenames:
        label = name_map.get(c, c)
        if label not in sec:
            err("SKILL.md 的文件格式节未登记代码默认值 %s（%s）——文档与代码分家，"
                "用户看到的承诺与实得的格式对不上" % (c, label))
    # 双向判：守卫首版只判了「默认窄、文档没写」，漏了反向「默认宽、文档还写仅 WORD」
    # （注入实测：把 default 改成 5 种，文档仍写「仅 WORD」，门禁全绿——漏报）。
    says_only_word = ("仅 WORD" in sec or "仅WORD" in sec)
    if len(codenames) == 1 and not says_only_word:
        err("代码默认只出 %s，而 SKILL 文件格式节未写「仅 WORD」——缺省行为必须写在明处"
            % default)
    if len(codenames) > 1 and says_only_word:
        err("代码默认已出 %d 种（%s），而 SKILL 文件格式节仍写「仅 WORD」——文档说的比给的少"
            % (len(codenames), default))
    # ② 缺省必须被询问，不许默默按默认值出件
    if "必须问" not in sec:
        err("SKILL.md 文件格式节未写明「产出前必须问一次」——缺省值窄可以，"
            "但不许不声不响只用默认格式出件")


def _check_subprocess_encoding():
    """subprocess.run 的 text=True 必须伴随 encoding="utf-8"。

    为什么立这条（v3.25.5，千问办公装机实测抓出）：Windows 下 text=True 默认按
    locale（简中即 GBK）解码子进程输出，而本技能所有脚本输出都是 UTF-8——
    中文报告一进管道就乱码，门禁自检报「门禁无输出」、装机冒烟 8 项全灭。
    **开发侧（Linux 全 UTF-8）一个错都不会报**，问题只在用户机器上炸——
    这正是「在我机器上是好的」的教科书形态。

    判据实现要点：不能按行 grep「subprocess.run 那行有没有 encoding」——
    多行调用的 encoding 写在续行，会误报。按括号配平抓出**完整参数区**再判。
    errors 一并建议（replace 优于 ignore：ignore 静默吞字节，replace 至少留痕）。
    """
    bad, noenv = [], []
    scripts_dir = os.path.join(ROOT, "scripts")
    if not os.path.isdir(scripts_dir):
        return
    for fn in sorted(os.listdir(scripts_dir)):
        if not fn.endswith(".py"):
            continue
        src = _read(os.path.join(scripts_dir, fn))
        for m in re.finditer(r"subprocess\.run\(", src):
            i = m.end()
            depth = 1
            while i < len(src) and depth:
                if src[i] == "(":
                    depth += 1
                elif src[i] == ")":
                    depth -= 1
                i += 1
            args = src[m.end():i - 1]
            enc = args.count("encoding=")
            ln = src[:m.start()].count("\n") + 1
            # 判据是「恰好一次」而不是「至少一次」：v3.25.5 修复时自己踩过——
            # 多行调用续行里已有 encoding，按行 grep 误判为缺、又塞一个，
            # keyword argument repeated 直接把 make-docx 整条链路炸成 33 项失败。
            if enc > 1:
                bad.append("%s:%d（encoding 重复 %d 次）" % (fn, ln, enc))
            elif enc == 0 and "text=True" in args:
                bad.append("%s:%d" % (fn, ln))
            # 第二道保险：**本文件（check.py）**捕获子进程输出的调用必须显式给
            # env=_utf8_env()。为什么只盯 check.py：它拿子进程输出**做判据匹配**，
            # 一旦解码错位就会把乱码误诊成「判据被删／脚本崩了」——代价最高；
            # 其余脚本的 spawn 只把输出转给人看（且 errors 已设 replace/ignore），
            # 乱码是显示问题而非误判，且它们调的子进程都是本技能脚本（已全部自钉
            # stdout，见第三道）。make-docx 调的是 soffice（外部程序），env 无意义，
            # 一并豁免。这是有意的取舍，不是漏检。
            if fn == "check.py" and ("capture_output" in args or "stdout=subprocess.PIPE" in args):
                if "_utf8_env()" not in args:
                    noenv.append("%s:%d" % (fn, ln))

    # 第三道保险（v3.26.2 千问办公实测抓出）：**每个脚本自己**都要钉 stdout 编码。
    # 只查父侧 encoding 是不够的——父侧写对了、子脚本没钉，照样乱码：
    # 中文 Windows 控制台下子进程按 GBK 写 → 父侧 UTF-8 解出 U+FFFD → 判据全不匹配
    # → 门禁把「编码噪声」误报成「判据被删／脚本崩了」。这是**误诊**，比不检更坏。
    nopin = []
    for fn in sorted(os.listdir(scripts_dir)):
        if not fn.endswith(".py"):
            continue
        if "stdout.reconfigure" not in _read(os.path.join(scripts_dir, fn)):
            nopin.append(fn)

    if bad:
        err("subprocess.run 用了 text=True 却未指定 encoding（Windows 下按 GBK "
            "解码 UTF-8 输出会乱码，装机冒烟会全灭）：%s" % "、".join(bad))
    if noenv:
        err("subprocess.run 捕获子进程输出却未传 env=_utf8_env()（子进程会按 locale 写出，"
            "中文 Windows 下父侧解出乱码，判据全不匹配）：%s" % "、".join(noenv))
    if nopin:
        err("以下脚本未自钉 stdout 编码（`_sys.stdout.reconfigure(encoding=\"utf-8\")`）——"
            "被 spawn 时在非 UTF-8 环境会写出乱码，父侧据此误报判据失效：%s" % "、".join(nopin))
    if not (bad or noenv or nopin):
        n_py = sum(1 for x in os.listdir(scripts_dir) if x.endswith(".py"))
        info("subprocess 编码：text=True 均锁 UTF-8、捕获输出均传 _utf8_env()、"
             "%d 个脚本全部自钉 stdout（三处编码链闭环）" % n_py)


def _check_trigger_words():
    """description 的触发词不得在改写/精简中丢失。

    为什么单立一条（v3.25.4 精简时当场抓到）：「触发词」是 description 的唯一
    职能——用户在对话里说「帮我看看这份合同有没有坑」，模型靠它认出该触发。
    **丢一个词，那一类需求就再也不触发，而且没有任何报错**——技能安静地不工作。
    本轮把 description 从 833 精简到 687 字符时，就漏掉了「强势方／弱势方」
    （写成「与强弱两轴」只留了型、丢了值），说明靠人眼核不可靠。

    判据：给一份必含词清单（文种 / 动作 / 风险维度 / 用户口语 / 立场），
    逐个断言出现在 description 里。清单只增不减——新增能力就补词，
    精简文案时由它兜底，不许为了省字数把词删掉。
    """
    p = os.path.join(ROOT, "SKILL.md")
    if not os.path.exists(p):
        return
    m = re.search(r"(?m)^description:\s*(.+)$", _read(p))
    if not m:
        return
    d = m.group(1)
    MUST = [
        # 文种（用户会直接说这些）
        "合同", "协议", "授权书", "承诺函", "告知书", "声明", "委托书", "制度", "通知",
        "NDA", "SLA", "DPA",
        # 动作（用户会直接说这些）
        "审查", "起草", "修订", "比对", "脱敏", "模板", "法条", "汇编", "体检",
        "精要总结", "思维导图",
        # 风险维度（用户会拿这些词问）
        "违约金", "交付验收", "知识产权", "保密", "竞业", "管辖", "仲裁", "争议解决",
        "诉讼时效", "合同效力", "格式条款", "个人信息", "主体适格", "签章",
        # 立场与口语（立场决定审查口径；口语决定能否被日常说话触发）
        "强势", "弱势", "红线", "风险", "有坑", "回稿",
        # 六个新能力触发词（归纳/沉淀/口径/拟真/去AI味/预读）。
        # 上一轮只把它们写进 description 正文，没进这份必含清单——等于无守卫，
        # 下次精简 description 时会像当年「强势方/弱势方」一样被静默删掉且零报错。
        # 六个能力都在用、正文都有写法（ROSTER 名分表已挂引擎），故纳入机械守卫。
        "归纳", "沉淀", "口径", "拟真", "去AI味", "预读",
    ]
    # 判据用「词不被更长同类词吞掉」而不是裸子串包含：
    # 实测教训（连续踩两次）——「强弱势」这个词本身含「强势」「弱势」四字。
    # 裸子串判据下删掉「（强势方/均衡/弱势方）」后，「弱势」仍被判定为在（**漏报**）；
    # 补了「后接势不算」之后仍报不出「弱势」，因为还剩**前一字符是强**这一侧。
    # 故改为双向判断：前后任一方向构成「强弱势」合写，即视为该词未独立出现。
    def _has(word):
        for mm in re.finditer(re.escape(word), d):
            before = d[mm.start() - 1] if mm.start() > 0 else " "
            after = d[mm.end()] if mm.end() < len(d) else " "
            if word in ("强势", "弱势") and (before == "强" or after == "势"):
                # 组成「强弱势」合写：只说强弱、没说立场，不算该词命中
                continue
            return True
        return False

    lost = [w for w in MUST if not _has(w)]
    if lost:
        err("SKILL.md 的 description 丢了触发词：%s"
            "（丢一个词，该类需求就不再触发且无任何报错）" % "、".join(lost))
    else:
        info("description：%d 字符，%d 个必含触发词齐备"
             % (len(d), len(MUST)))


def _check_description_feature_front():
    """description 开头须是「六组功能清单」，不许退回技术卖点开头。

    背景：平台详情页「概述」栏原样倒出 description 且折叠后只露开头一句
    （续四十一、续四十七实测）。旧开头「作者…法条逐条比对…不出本机」让读者
    一头雾水看不到能干什么；改成【审前】【审查】【起草】【提炼】【检索】【处置】
    六组功能前置后，第一眼就是能力清单。这条守卫锁住这个成果——
    防止下次精简 description 时又按「技术卖点更重要」把它挪回后面。
    """
    p = os.path.join(ROOT, "SKILL.md")
    if not os.path.exists(p):
        return
    m = re.search(r"(?m)^description:\s*(.+)$", _read(p))
    if not m:
        return
    d = m.group(1)
    # 旧的技术卖点开头——一旦出现即视为回退
    for legacy in ("（作者：胡皓）——给每天要看合同的人", "法条逐条比对本地原文、不靠模型记忆；云端双源巡检"):
        if legacy in d:
            err("description 的开头退回旧技术卖点表述「%s」——"
                "平台概述栏只露开头一句，必须让功能清单前置" % legacy[:20])
            return
    # 六组锚点须齐备，且都排在定位句「给每天要看合同的人」之前
    groups = ["【审前】", "【审查】", "【起草】", "【提炼】", "【检索】", "【处置】"]
    lost = [g for g in groups if g not in d]
    if lost:
        err("description 开头的功能分组缺 %s——六组须齐备才算功能清单前置"
            % "、".join(lost))
        return
    pivot = d.find("给每天要看合同的人")
    tail = [g for g in groups if d.find(g) > pivot]
    if pivot < 0 or tail:
        err("description 的功能分组没有全部排在定位句之前（越组的：%s）——"
            "平台概述栏折叠后只露开头，功能清单必须在最前" % "、".join(tail) if tail else "缺定位句")
        return
    info("description 开头：六组功能清单前置（审前/审查/起草/提炼/检索/处置）")


def _check_capability_count():
    """能力项数须与能力表实际行数相符。

    为什么补这条（v3.25.1 质检当场抓出）：v3.25.0 加了第 20 项能力「能汇编」，
    **表里加了行、正文却写「十九项」**——同样的病灶在引擎数上刚犯过一次，
    这次犯在能力数上。两次都是「加了东西但忘了改数字」，说明光靠人记不行。

    口径：以 README「#### N 项能力」小节的表格数据行数为准（那是给用户看的
    权威清单），比对 README 与 SKILL 两处的「N 项能力／N 个能力」表述。
    """
    readme = os.path.join(ROOT, "README.md")
    if not os.path.exists(readme):
        return
    src = _read(readme)
    # 抓能力表：从「| 能力 | 一句话 |」表头起，到非表格行为止
    rows = 0
    in_tbl = False
    for ln in src.splitlines():
        if ln.lstrip().startswith("|") and re.search(r"\|\s*能力\s*\|.*\|", ln):
            in_tbl = True
            continue
        if in_tbl and not ln.lstrip().startswith("|"):
            break
        if in_tbl and ln.lstrip().startswith("| **能"):
            rows += 1
    if not rows:
        return

    def _cn2int(t):
        if t.isdigit():
            return int(t)
        D = "零一二三四五六七八九"
        unit = {"十": 10, "百": 100}
        total, cur = 0, 0
        for ch in t:
            if ch in D:
                cur = D.index(ch)
            elif ch in unit:
                total += (cur or 1) * unit[ch]
                cur = 0
            else:
                return None
        return total + cur

    bad = []
    for rel in ("README.md", "SKILL.md"):
        p = os.path.join(ROOT, rel)
        if not os.path.exists(p):
            continue
        s = _read_doc(p, rel)
        for mm in re.finditer(r"([一二三四五六七八九十百]+|\d+)\s*(?:项|个)\s*能力", s):
            val = _cn2int(mm.group(1))
            if val is not None and val != rows:
                seg = s[max(0, mm.start() - 10):mm.end() + 4].replace("\n", " ")
                bad.append("%s：「%s」=%d（表内实为 %d 项）…%s"
                           % (rel, mm.group(1), val, rows, seg))
    if bad:
        err("能力项数表述与能力表行数（%d）不符：%s" % (rows, "；".join(bad[:4])))
    else:
        info("能力表：%d 项，正文数量表述相符" % rows)


def _check_engine_ordinal_in_scripts():
    """脚本 docstring 里的「第 N 个引擎」须与引擎表真实编号相符。

    为什么补这一条（v3.25.1 质检当场抓出）：重排把核验引擎从 #11 挪到 #15，
    SKILL 的序号改了、`verify.py` 开头那行「第 11 个引擎」却留着——**代码里的
    序号没有任何人查**。前一条守卫只扫 README/SKILL 正文，脚本自述完全在射程外，
    而脚本 docstring 正是维护者读代码时第一眼看到的东西。

    判据怎么定：**不硬编码映射表**（那又会变成「改一处漏一处」）。改为按引擎表
    里的「实现」列反查——某个脚本名出现在哪一行的实现落点里，那一行的 # 就是它的
    编号；脚本 docstring 若自称「第 N 个引擎」，N 必须与之相等。一个脚本被多行
    点名时（如 make-docx.py 同时是 11/12/13）不判，因为「它是第几个」本身无唯一答案。
    """
    readme = os.path.join(ROOT, "README.md")
    if not os.path.exists(readme):
        return
    # 从引擎表抓 (编号 -> 该行实现列文本)
    owners = {}
    in_tbl = False
    for ln in _read(readme).splitlines():
        if ln.lstrip().startswith("|") and re.search(r"\|\s*#\s*\|.*引擎.*\|", ln):
            in_tbl = True
            continue
        if in_tbl and not ln.lstrip().startswith("|"):
            break
        if not in_tbl:
            continue
        m = re.match(r"^\|\s*(\d+)\s*\|", ln)
        if not m:
            continue
        cols = [c.strip() for c in ln.strip().strip("|").split("|")]
        impl = cols[-2] if len(cols) >= 2 else ""
        owners[int(m.group(1))] = impl
    if not owners:
        return
    # 脚本 -> 被哪些编号点名
    named = {}
    for num, impl in owners.items():
        for fn in re.findall(r"([A-Za-z0-9_\-]+\.py)", impl):
            named.setdefault(fn, set()).add(num)
    bad = []
    for fn, nums in sorted(named.items()):
        if len(nums) > 1:
            continue          # 一线多职，序号无唯一答案
        path = os.path.join(ROOT, "scripts", fn)
        if not os.path.exists(path):
            continue
        m = re.search(r"第\s*(\d+)\s*个引擎", _read(path)[:2000])
        if not m:
            continue
        claim = int(m.group(1))
        real = list(nums)[0]
        if claim != real:
            bad.append("%s 自称「第 %d 个引擎」，引擎表中实为 #%d"
                       % (fn, claim, real))
    if bad:
        err("脚本 docstring 的引擎序号与引擎表不符：%s" % "；".join(bad))


def check_manifest_version():
    """对外版本清单（version.json）的版本号须与 SKILL.md 一致。

    为什么这条重要：`version.json` 是**对外公布**的清单——在线检查更新时，
    使用者看到的就是它。**它错一位，所有使用者都会被引向旧版**（铁律 19.3 / 19.4.5）。
    故把它纳入同一套版本一致性守卫：清单里的 latest.version 必须等于 frontmatter 的 version。

    真源仍是 `SKILL.md` frontmatter；清单是**派生公布物**，不是真源（铁律 23.1.1）。
    文件不存在时跳过（未启用在线分发的项目不受此约束）。
    """
    skill = os.path.join(ROOT, "SKILL.md")
    man = os.path.join(ROOT, "version.json")
    if not (os.path.exists(skill) and os.path.exists(man)):
        return
    m = re.search(r"(?m)^version:\s*([\d.]+)\s*$", _read_skill(skill))
    if not m:
        return
    truth = m.group(1)
    try:
        import json
        d = json.loads(_read(man))
    except Exception as e:
        err("version.json 无法解析为 JSON：%s" % e)
        return
    lat = (d or {}).get("latest") or {}
    got = str(lat.get("version") or "").strip().lstrip("vV")
    if got != truth:
        err("version.json 的 latest.version=%r 与 SKILL.md 版本 %s 不一致——"
            "对外清单错一位，使用者会被引向旧版（铁律 19.3）" % (lat.get("version"), truth))
        return
    # 顺带核：下载页与文件直链不能留占位（占位＝尚未配置真源）
    # v3.35.2：原来只有「占位／其他」两分支，**空值会掉进 else 被说成「下载页已配置」**——
    # 一个什么都没配的清单，门禁却报「已配置」，这比不报更坏（守卫替使用者做了假证明）。
    # 故改三分支：空＝离线分发（合规，显式说明）／占位＝真未填（警告）／其他＝已配置。
    page = str(lat.get("download_page") or "")
    if not page:
        info("对外版本清单 version.json：latest=%s 与 SKILL.md 一致；未配下载页"
             "（离线分发形态，符合预期）" % truth)
    elif "<your-org>" in page:
        warn("version.json 的 download_page 仍是占位地址（<your-org>）——"
             "正式发布前须替换为真实仓库地址")
    else:
        info("对外版本清单 version.json：latest=%s 与 SKILL.md 一致；下载页已配置" % truth)

    # ---- v3.25.7：只查版本号不够。v3.25.7 发版时实测踩到——版本号改对了，
    # 而 latest.date／summary／changes 还是上一版的，发布页会显示「新版本号配旧更新说明」；
    # 且 history 首条断档（v3.25.6 当初漏记）、文件末尾还留着更早的顶层 version。
    # 这型「改了号没改话」门禁此前完全看不见，故四层咬合：
    #   ① latest.date 须与 VERSION.md 当前版本行的日期一致（同一事实，两处不许分家）；
    #   ② latest 的 summary＋changes 里不得出现别的版本号（出现即说明文案忘改）；
    #   ③ history 首条须为本版（版本链从当前版起）；④ 顶层 version 字段须同步。
    tv = "v" + truth
    vd = str(lat.get("date") or "").strip()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", vd):
        err("version.json 的 latest.date 缺失或不是 YYYY-MM-DD：%r" % vd)
    else:
        vm = re.search(r"\|\s*\*\*v" + re.escape(truth) + r"\*\*\s*\|\s*(\d{4}-\d{2}-\d{2})",
                       _read(os.path.join(ROOT, "VERSION.md")))
        if vm and vm.group(1) != vd:
            err("version.json 的 latest.date=%s 与 VERSION.md 当前版本行日期 %s 不一致——"
                "对外清单与沿革各说各话" % (vd, vm.group(1)))
    blob = str(lat.get("summary") or "") + "".join(str(x) for x in (lat.get("changes") or []))
    others = sorted(set(o for o in re.findall(r"v\d+\.\d+\.\d+", blob) if o != tv))
    if others:
        err("version.json 的 latest 说明里出现其他版本号 %s——"
            "发布页会显示「新版本号配旧更新说明」，请同步 latest.summary／changes" % (others,))
    hist = (d or {}).get("history") or []
    if not hist:
        # v3.26.2：分「开发源」与「分包副本」两种身份，不再一概论错。
        # 起因（千问办公实测）：pack.py 从 v3.25.8 起按设计剥离 history，而这里要求
        # history 必须存在——于是同一份 check.py，开发源跑 0 错、装好的副本跑必红，
        # v3.25.8～v3.26.1 每一版都如此，只是此前从没人在产物上跑过门禁。
        # 判据用包内自带标记（pack.py 写 `_分发副本: true`），不靠路径/目录猜测：
        # 有标记＝分发包，history 缺失属设计内（历史不给看，本副本也不带 VERSION.md）；
        # 无标记＝开发源，history 必须存在（删了版本链校验全成空转）。
        if (d or {}).get("_分发副本") is True:
            info("version.json 无 history：本副本为分发包（pack.py 已按设计剥离，"
                 "带 `_分发副本` 标记）——历史版本信息不对外提供，只给最新一版")
        else:
            err("version.json 缺 history 数组——它是开发源的版本链真源，删了"
                "「首条＝本版／条目去重／链接指向自身」全套校验即成空转；"
                "出包时由 pack.py 自动剥离，无需手删（若这确是分发包，须带 `_分发副本: true`）")
    elif str(hist[0].get("version") or "") != tv:
        err("version.json 的 history 首条为 %r，应为当前版本 %s（新版本发布时须把旧 latest 挪入 history）"
            % (hist[0].get("version"), tv))
    top = str((d or {}).get("version") or "").strip().lstrip("vV")
    if top and top != truth:
        err("version.json 顶层 version=%r 与 SKILL.md 版本 %s 不一致"
            "（该字段按 _说明 定义为最新版本号）" % (d.get("version"), truth))
    # history 每条自洽（v3.25.8）：① 版本号不得重复；② files 直链的文件名须含自身版本号。
    # 真实事故：批量改版本串时把 history 里旧条目的链接一起替换了，历史条目指向别版包，
    # 用户点「历史版本」下到的是错的包——字面看一切正常，只有把版本号和链接对上才看得见。
    _seen = {}
    for x in hist:
        hv = str(x.get("version") or "")
        if hv in _seen:
            err("version.json 的 history 里版本号 %s 重复出现" % hv)
        _seen[hv] = 1
        for k, url in (x.get("files") or {}).items():
            u = str(url or "")
            if u and hv and ("_%s_" % hv) not in u:
                err("version.json 的 history[%s] 的 %s 链接指向别版包（…%s）——"
                    "历史条目必须指向自己那一版" % (hv, k, u[-46:]))
                break
    # latest 的直链同理：文件名须含当前版本号（写成别版＝下载页把用户引向旧包）
    for k, url in (lat.get("files") or {}).items():
        u = str(url or "")
        if u and ("_%s_" % tv) not in u:
            err("version.json 的 latest.files.%s 指向的不是当前版本包（…%s）——"
                "下载页会把用户引向旧包" % (k, u[-46:]))
    # VERSION.md 是沿革的唯一载体（history 不随技能分发），故对外公布的每个版本
    # 必须在沿革里出现过；反向不要求（沿革可以记未单独对外说明的版本）。
    # 实测过一次：history 里有 v3.11.9，沿革整行缺——对外公布了沿革里没有的版本。
    _vmd = _read(os.path.join(ROOT, "VERSION.md"))
    _vset = set("v" + x.lower() for x in re.findall(r"(?m)^\| \*\*[vV]([\d.]+)\*\* \|", _vmd))
    if _vset:
        _lost = [x for x in _seen if x.lower() not in _vset]
        if _lost:
            err("version.json 的 history 里有 VERSION.md 沿革未记载的版本：%s——"
                "history 是对外清单，不得公布沿革里没有的版本" % ("、".join(sorted(_lost))))


def check_update_source():
    """在线源：配置状态与文档表述必须双向咬合。

    这是 §16.1 元规则的落实。v3.35.2 把两处地址置空、五份文档同步改成「未配在线源」，
    但**两者之间没有任何机械判据**——文档说未配而配置填了地址（或反之），门禁一条都不报，
    只有使用者点「检查更新」时才发现对不上。同类漂移在 v3.35.2 已出过一次
    （清单空值掉进 else 被报成「已配置」），那次修的是清单侧，文档侧仍无守卫。

    判据双向：
      · **配了源**（manifest_url 非空）⇒ ① download_page 必须同时非空，缺一即「查得到、下不了」；
        ② 文档不得再说「未配在线源／零在线源／不配在线源」；
        ③ version.json 的 latest.download_page 必须与 config 的 download_page 一致
           （两处对不上＝提示里给的下载页与清单页不是一个地方）。
      · **没配源**（manifest_url 为空）⇒ 文档必须仍写着「未配在线源」类表述——
        否则读文档的人以为能查，实际一查就撞空。
    """
    try:
        cfg = json.loads(_read(os.path.join(HERE, "config.json")))
    except Exception:
        return
    u = cfg.get("update") or {}
    murl = str(u.get("manifest_url") or "").strip()
    page = str(u.get("download_page") or "").strip()
    docs = ["README.md", "SKILL.md", "安装使用教程.md"]
    # 这几种写法都等于「对外宣称没有在线源」
    off_pat = re.compile(r"未配在线源|未配置在线源|未配源|零在线源|不配在线源|manifest_url`?\s*故意留空")
    hits = []
    for d in docs:
        p = os.path.join(ROOT, d)
        if not os.path.exists(p):
            continue
        for m in off_pat.finditer(_read_doc(p, d)):
            line_no = _read_doc(p, d)[:m.start()].count("\n") + 1
            hits.append("%s:%d" % (d, line_no))
    if murl:
        # ① 两址缺一不成
        if not page:
            err("config.json 配了 update.manifest_url 却把 download_page 留空——"
                "查得到版本、下不了包，等于把人引到半路")
        # ② 文档说未配源＝与事实相反
        if hits:
            err("config.json 已配在线源（manifest_url 非空），但文档仍宣称「未配在线源」：%s——"
                "使用者读到的是「查不了」，实际能查，口径与事实相反" % "、".join(hits[:5]))
        # ③ 清单里的下载页与配置里的必须是同一个地方
        try:
            lat = (json.loads(_read(os.path.join(ROOT, "version.json"))).get("latest") or {})
            lp = str(lat.get("download_page") or "").strip()
            if lp and page and lp.rstrip("/") != page.rstrip("/"):
                warn("version.json 的 latest.download_page 与 config.json 的 update.download_page 不一致"
                     "（清单指向 %s，配置指向 %s）——提示里给的下载页会与清单页对不上"
                     % (lp[-40:], page[-40:]))
        except Exception:
            pass
    else:
        # 反向：没配源却在文档里说能查，同样是把人引到空处
        if not hits:
            err("config.json 的 manifest_url 为空（未配在线源），但三份文档里找不到任何"
                "「未配在线源」类表述——文档会让人以为能查更新，实际一查即空")


def check_platform_limit():
    """平台上限口径：文档里写的 zip 体积上限，必须等于 `pack.py` 的 `PLATFORM_MAX_MB`。

    真源是**常量**，不写死在 check.py——平台口径一变，改常量的那次就会被这里要求同步文档。

    为什么挑这一条做守卫：包体积**每次出包都不同**，写进文档的具体数字必然漂（V3.11.5 校准
    「不足 1 MB」时实测已是 1.5 MB）。所以对体积本身**不写死、写明"以实测为准"**；
    真正该守住的是**上限**——它是常量、不会漂，且超限会直接导致上传失败。
    超限由 `pack.py` 出包自检兜住，本条只管"文档与代码说的是不是同一个上限"。
    """
    pack = os.path.join(HERE, "pack.py")
    if not os.path.exists(pack):
        return
    m = re.search(r"(?m)^PLATFORM_MAX_MB\s*=\s*(\d+)", _read(pack))
    if not m:
        warn("pack.py 里未定位到 PLATFORM_MAX_MB，平台上限校验未执行")
        return
    lim = m.group(1)
    # 两处：教程的开放平台口径、README 的出包自检项
    pats = [("安装使用教程.md", r"open\.workbuddy\.cn[^\n]{0,80}?≤\s*(\d+)\s*MB"),
            ("README.md", r"体积\s*≤\s*(\d+)\s*MB")]
    bad = []
    for rel, pat in pats:
        p = os.path.join(ROOT, rel)
        if not os.path.exists(p):
            continue
        hits = re.findall(pat, _read(p))
        if not hits:
            bad.append("%s 未找到平台上限表述" % rel)
        for h in dict.fromkeys(hits):   # 去重：同一文件里同样的错只报一次
            if h != lim:
                bad.append("%s 写 %s MB ≠ 代码常量 %s MB" % (rel, h, lim))
    if bad:
        err("平台上限口径不一致：%s" % "；".join(bad))
    else:
        info("平台上限口径：文档与 pack.py 常量一致（≤%s MB）" % lim)


def check_imbalance_engine():
    """失衡画像判定逻辑自洽：脚本在、能加载、内置用例全过。

    为什么要在 check 里跑：失衡画像会写出「**系统性偏移**」这样的强结论，
    一旦阈值被悄悄调松（比如把「同向 3 条」改成 2 条、把 60% 改成 40%），
    两份只沾一点边的条款就会被说成「整份合同系统性偏向对方」——
    **这种结论错了比不写更糟**，律师拿去谈判会被对方一句话问穿。
    所以阈值是常量、自检是硬闸。
    """
    p = os.path.join(ROOT, "scripts", "imbalance.py")
    if not os.path.exists(p):
        err("失衡画像脚本缺失：scripts/imbalance.py")
        return
    try:
        import importlib.util as _ilu
        s = _ilu.spec_from_file_location("_ck_imb", p)
        m = _ilu.module_from_spec(s)
        s.loader.exec_module(m)
    except Exception as e:
        err("失衡画像脚本无法加载：%s" % e)
        return

    fails = m.self_test()
    for f in fails:
        err("失衡画像判定错误：%s" % f)

    # 阈值必须是常量且在合理区间——松到随便就判「系统性」，结论就没有意义
    if not (2 <= m.MIN_ROWS <= 5):
        err("失衡画像计入门槛异常：MIN_ROWS=%s（应在 2–5）" % m.MIN_ROWS)
    if not (0.5 <= m.MAJORITY <= 0.8):
        err("失衡画像占比阈值异常：MAJORITY=%s（应在 0.5–0.8）" % m.MAJORITY)
    if "★" in m.WEIGHT:
        err("失衡画像把 ★ 提示项计入了统计（会把结论稀释成没结论）")

    info("失衡画像：%d 组判定用例全过，阈值常量在合理区间（计入≥%d 条、同向≥%d 条且占≥%d%%），"
         "★ 提示项不参与统计，无立场时不输出偏向结论"
         % (len(m.CASES), m.MIN_ROWS, m.MIN_SAME, int(m.MAJORITY * 100)))


def check_verify_engine():
    """核验引擎（第 11 引擎）自洽：在、能加载、正例放行、负例拦得住、出口分级正确。

    为什么要在 check 里实跑：核验引擎是**产物出不出得去的裁判**。裁判死了不比错判好——
    它只会静默放行，带病文件照出。所以每次改动都实跑正负例，确认三档出口还通着电。

    特别要守住的一条：**「需人工复核」必须带定位**。没有行号/条号的复核项等于没说，
    使用者根本不知道去哪儿改。
    """
    p = os.path.join(ROOT, "scripts", "verify.py")
    if not os.path.exists(p):
        err("核验引擎缺失：scripts/verify.py")
        return
    try:
        import importlib.util as _ilu
        s = _ilu.spec_from_file_location("_ck_verify", p)
        m = _ilu.module_from_spec(s)
        s.loader.exec_module(m)
    except Exception as e:
        err("核验引擎无法加载（语法错误或依赖越界）：%s" % e)
        return

    # ① 正例：干净文本必须判「通过」，不许误伤
    clean = ("甲方：某公司。乙方：某公司。\n"
             "第一条 甲方应于2025年3月1日前交货。\n"
             "第二条 货款人民币12,000元（大写：壹万贰仟元整）。\n"
             "第三条 未尽事宜依照第一条办理。\n")
    r = m.run(clean, only=["caliber"])
    if r["level"] != m.PASS:
        err("核验引擎误伤干净文本（正例被判 %s）：%s"
            % (r["level"], "；".join(f.title for f in m.run(clean, only=["caliber"])["findings"])))
    # 补一条：条款总数与条号对得上，也不能报断号
    ok_cnt = "本协议共三条。\n第一条 甲。\n第二条 乙。\n第三条 丙。\n"
    if m.run(ok_cnt, only=["caliber"])["level"] != m.PASS:
        err("核验引擎把「共三条／一至三条」误判为口径错误")

    # ② 负例：每一类都必须拦得住，且必须给定位
    cases = [
        ("占位符残留", "第一条 甲方：{{甲方全称}}。\n第二条 乙方：某公司。\n",
         "占位符", m.BLOCK),
        ("日期区间倒置", "第一条 自2025年3月1日至2025年1月1日止。\n",
         "日期区间倒置", m.BLOCK),
        ("金额大小写不一致", "第一条 货款人民币12,000元（大写：壹拾贰万元整）。\n",
         "金额大小写", m.BLOCK),
        ("交叉引用悬空", "第一条 甲。\n第二条 乙。\n第三条 依照第九条办理。\n",
         "交叉引用", m.MANUAL),
        ("条款总数不符", "本协议共五条。\n第一条 甲。\n第二条 乙。\n第三条 丙。\n",
         "共 5 条", m.MANUAL),
    ]
    for label, text, kw, want in cases:
        rr = m.run(text, only=["caliber"])
        hits = [f for f in rr["findings"] if kw in f.title]
        if not hits:
            err("核验引擎对「%s」没拦住（负例未命中「%s」）：%s"
                % (label, kw, "；".join(f.title for f in rr["findings"]) or "无发现"))
            continue
        if hits[0].level != want:
            err("核验引擎对「%s」分级不对：应为「%s」，实为「%s」" % (label, want, hits[0].level))
        if not hits[0].loc:
            err("核验引擎对「%s」只报问题不给定位（无行号/条号），使用者无从下手" % label)

    # ③ 出口分级：BLOCK 必须压过 MANUAL，PASS 不得抬高整体结论
    t = "第一条 自2025年3月1日至2025年1月1日止。\n第二条 依照第九条办理。\n"
    rr = m.run(t, only=["caliber"])
    if rr["level"] != m.BLOCK:
        err("核验引擎出口分级错误：同类内同时有拦下与复核项时应判「拦下」，实判「%s」" % rr["level"])

    # ④ 金额解析：合法写法不得误报（这是最容易出错的地方，写死几组已知答案）
    same = [("12000", "壹万贰仟元整"), ("12000", "壹万贰仟圆整"), ("100000", "拾万元整"),
            ("12000.50", "壹万贰仟元伍角"), ("12000.05", "壹万贰仟元零伍分"),
            ("10001", "壹万零壹元整"), ("100000000", "壹亿元整")]
    for small, big in same:
        if abs(m._parse_small(small) - (m._parse_big(big) or -1)) >= 0.005:
            err("核验引擎大写金额解析错误：%s 元 与「%s」本应一致，解析为 %s"
                % (small, big, m._parse_big(big)))
    for junk in ("见附件", "壹万贰仟元整及利息", ""):
        if m._parse_big(junk) is not None:
            err("核验引擎把认不出的金额「%s」硬解析出了数（应当返回 None 不猜）" % junk)

    info("核验引擎：正例通过、5 类负例全部拦下且均带定位（占位符／日期倒置／金额大小写／"
         "交叉引用悬空／条款总数不符），出口分级与金额解析正确")


def check_reproducible_build():
    """可复现构建守卫：出包链不得引入随"生成时刻"变化的字节。

    为什么守这条：分发包随包带两份**生成型台账**（`core/_rules-baseline.json`、
    `scripts/.integrity.json`）。若其中写入生成时刻、或 zip 条目时间戳取自源文件 mtime，
    则同一版本每次重跑发布链——包内容一字未改、**字节却全变**，包哈希不可复现，
    无法用于校验、缓存与分发对账。

    （`sync()` 是 rmtree＋copytree 全量重建，重建后全部文件 mtime 都变成同步时刻，
    故"zip 条目用 mtime"这条尤其隐蔽：单看打包脚本没问题，跑完整发布链才暴露。）

    本守卫逐条断言：
      (1) rule-baseline.py 的 `generated` 由内容派生（`content-` 前缀），非当前时刻
      (2) rule-baseline.py 不写入 `generated_at`（含时刻字段即破坏复现）
      (3) rule-baseline.py 不含 `datetime.now()` 写入基线的路径
      (4) pack.py 定义并统一使用固定 zip 条目时间戳（ZIP_EPOCH），不裸用 `zf.write(`
    """
    problems = []

    rb = os.path.join(HERE, "rule-baseline.py")
    if os.path.exists(rb):
        src = _read(rb)
        if "baseline_stamp(" not in src:
            problems.append("rule-baseline.py 未见 baseline_stamp()：基线标识须由内容派生")
        if '"content-"' not in src:
            problems.append("rule-baseline.py 基线标识未用 content- 前缀（非内容派生）")
        if "generated_at" in src:
            problems.append("rule-baseline.py 写入了 generated_at：含生成时刻即破坏可复现")
        if re.search(r'"generated":\s*datetime', src):
            problems.append("rule-baseline.py 的 generated 仍取自 datetime（应为内容标识）")
    else:
        info("可复现构建：rule-baseline.py 不存在，跳过 (1)-(3)")

    pk = os.path.join(HERE, "pack.py")
    if os.path.exists(pk):
        src = _read(pk)
        # 不能用 "ZIP_EPOCH" in src —— 改名成 ZIP_EPOCH_UNUSED 仍会命中子串。
        # 须精确断言：定义是一条赋值语句，且值为合法的 zip 时间戳元组（6 个整数）。
        if not re.search(r"(?m)^ZIP_EPOCH\s*=\s*\(\s*\d+\s*,\s*\d+\s*,\s*\d+\s*,"
                         r"\s*\d+\s*,\s*\d+\s*,\s*\d+\s*\)\s*$", src):
            problems.append("pack.py 未定义 ZIP_EPOCH（须为模块级 6 元组常量，"
                            "形如 ZIP_EPOCH = (1980, 1, 1, 0, 0, 0)）")
        # 裸 zf.write( 会把源文件 mtime 写进条目 —— 发布链重建 mtime 后包字节即变
        # 判定范围须排除"非可执行文本"：注释行与 docstring 里都会以 zf.write() 举例
        # （本守卫的说明文字自身即含此串）。用 AST 只取**真实调用**，最稳。
        try:
            import ast as _ast
            tree = _ast.parse(src)
            calls = []
            for node in _ast.walk(tree):
                if isinstance(node, _ast.Call):
                    fn = node.func
                    if (isinstance(fn, _ast.Attribute) and fn.attr == "write"
                            and isinstance(fn.value, _ast.Name) and fn.value.id == "zf"):
                        calls.append(getattr(node, "lineno", 0))
            if calls:
                problems.append("pack.py 第 %s 行仍有裸 zf.write()：会写入源文件 mtime，破坏可复现"
                                % "、".join(str(n) for n in calls))
        except SyntaxError as e:
            problems.append("pack.py 语法错误，无法做可复现性静态检查：%s" % e)
    else:
        info("可复现构建：pack.py 不存在，跳过 (4)")

    if problems:
        err("可复现构建契约被破坏 %d 处：%s" % (len(problems), "；".join(problems)))
    else:
        info("可复现构建：基线标识内容派生、zip 条目时间戳固定（同版本重跑出包字节一致）")


def check_tier_requirement():
    """保真档位体系守卫（设计文档 §4.3 门禁四条）。

    `make-docx.py` 的 `TIER_REQUIREMENT` 是要求类型真源，四条断言：
      1. 键集合必须与 TYPE_ORDER 相同（少/多/拼错即报错）；
      2. 键序必须与 TYPE_ORDER 一致（顺序漂移同样报错）；
      3. 值必须是五种要求类型之一；
      4. TIER_ALLOWED 中每种要求类型的允许落点必须覆盖 CONTENT_ONLY/NEWDOC 合法档，
         且 ORIGINAL_* 不得把 NEWDOC 列为允许落点（落点与要求相容的静态部分）。
    第 1 步（立体系）行为不变：本函数只做静态校验，不运行生成流程。
    """
    mp = os.path.join(HERE, "make-docx.py")
    try:
        import ast as _ast
        tree = _ast.parse(_read(mp))
    except Exception as e:  # noqa: BLE001
        err("档位体系：无法解析 make-docx.py（%s）" % e)
        return

    defs = {}
    for node in tree.body:
        if isinstance(node, _ast.Assign) and len(node.targets) == 1 \
                and isinstance(node.targets[0], _ast.Name):
            name = node.targets[0].id
            if name in ("TYPE_ORDER", "TIER_REQUIREMENT", "TIER_LEVELS", "TIER_ALLOWED"):
                try:
                    defs[name] = _ast.literal_eval(node.value)
                except Exception:  # noqa: BLE001
                    err("档位体系：%s 不是可字面求值的常量" % name)
    if "TIER_REQUIREMENT" not in defs:
        err("档位体系：make-docx.py 未定义 TIER_REQUIREMENT（保真档位真源缺失）")
        return
    tier = defs["TIER_REQUIREMENT"]

    to = defs.get("TYPE_ORDER")
    if to is None:
        err("档位体系：make-docx.py 未定义 TYPE_ORDER")
        return
    # 第 1 条：键集合
    if set(tier.keys()) != set(to):
        miss = sorted(set(to) - set(tier.keys()))
        extra = sorted(set(tier.keys()) - set(to))
        err("档位体系：TIER_REQUIREMENT 键集合与 TYPE_ORDER 不一致"
            "（缺 %s / 多 %s）" % (miss or "无", extra or "无"))
    # 第 2 条：键序
    elif list(tier.keys()) != list(to):
        err("档位体系：TIER_REQUIREMENT 键序与 TYPE_ORDER 不一致——"
            "TYPE_ORDER=%s，TIER_REQUIREMENT=%s（顺序漂移同样算错）"
            % (list(to), list(tier.keys())))
    # 第 3 条：值合法
    levels = defs.get("TIER_LEVELS")
    if levels is None:
        err("档位体系：make-docx.py 未定义 TIER_LEVELS（五种要求类型清单缺失）")
    else:
        bad = {k: v for k, v in tier.items() if v not in levels}
        if bad:
            err("档位体系：TIER_REQUIREMENT 含未知要求类型（须为 %s 之一）：%s"
                % (list(levels), bad))
    # 第 4 条：相容矩阵静态自检
    allowed = defs.get("TIER_ALLOWED")
    if allowed is None:
        err("档位体系：make-docx.py 未定义 TIER_ALLOWED（要求→落点相容矩阵缺失）")
    elif levels is not None:
        if set(allowed.keys()) != set(levels):
            err("档位体系：TIER_ALLOWED 键集合与 TIER_LEVELS 不一致"
                "（缺 %s / 多 %s）"
                % (sorted(set(levels) - set(allowed)) or "无",
                   sorted(set(allowed) - set(levels)) or "无"))
        for lv, pts in allowed.items():
            if lv in ("ORIGINAL_STRICT", "ORIGINAL_IF_AVAILABLE") and "NEWDOC" in pts:
                err("档位体系：%s 的允许落点不得含 NEWDOC（与 §4.3 相容矩阵冲突）" % lv)
            if lv == "NEWDOC_ONLY" and set(pts) != {"NEWDOC"}:
                err("档位体系：NEWDOC_ONLY 的允许落点必须恰为 NEWDOC，现为 %s" % (pts,))
    else:
        info("档位体系：TIER_ALLOWED 静态自检跳过（TIER_LEVELS 缺失已另行报错）")
    if not ERRS or not any("档位体系" in m for m in ERRS):
        info("档位体系：TIER_REQUIREMENT 与 TYPE_ORDER 键集合/键序一致，"
             "五种要求类型与相容矩阵自检通过")


def check_format_matrix():
    """格式矩阵守卫（v3.28.0，风格同 check_tier_requirement）。

    格式维度新增 pptx/mindmap 后，「哪类交付物支持哪些格式」不能再靠三个生成器
    字典的隐式键对齐——PPT_GEN/MINDMAP_GEN 漏写一类是**静默缺口**，现有守卫发现不了。
    本守卫六判据（全部 AST 字面求值，静态校验、不跑生成流程）：
      1. FORMAT_ALL 键集合 == FORMAT_LABEL 键集合（少/多即报）；
      2. FORMAT_FALLBACK ∈ FORMAT_ALL；
      3. --formats 帮助串列出的键与 FORMAT_ALL 双向咬合（防帮助串漏登某键）；
      4. PPT_TYPES/MINDMAP_TYPES ⊆ TYPE_ORDER，且 PPT_TYPES ⊆ MINDMAP_TYPES
         （能出 PPT 的必能出导图——PPT 页面可用导图插图）；
      5. PPT_TYPES 各类的 TIER_REQUIREMENT ∈ {NEWDOC_ONLY, CITE_FIDELITY}
         （防把原稿操作件塞进 PPT——幻灯片冒充原稿是保真体系的破口）；
      6. PPT_GEN/MINDMAP_GEN 键集合 ⊆ 对应覆盖集，且 PPT_TYPES 每类都有导图。
    """
    # v3.31.0 引擎拆分：格式家族常量与生成器字典搬到 format-engine.py，
    # 而 TYPE_ORDER／TIER_REQUIREMENT 属交付物类型真源，仍在 make-docx.py。
    # 故两张 AST 分别解析、合并查表——**两边都读**才是拆分后不瞎的写法；
    # 只改路径不改判据，会让第 4/5 条悄悄降级成「未定义即报」的假红。
    mp = os.path.join(HERE, "format-engine.py")
    mp2 = os.path.join(HERE, "make-docx.py")
    try:
        import ast as _ast
        tree = _ast.parse(_read(mp))
        tree2 = _ast.parse(_read(mp2))
    except Exception as e:  # noqa: BLE001
        err("格式矩阵：无法解析 format-engine.py / make-docx.py（%s）" % e)
        return
    want = ("FORMAT_ALL", "FORMAT_FALLBACK", "FORMAT_LABEL",
            "PPT_TYPES", "MINDMAP_TYPES", "TYPE_ORDER", "TIER_REQUIREMENT")
    defs = {}
    for node in list(tree.body) + list(tree2.body):
        if isinstance(node, _ast.Assign) and len(node.targets) == 1 \
                and isinstance(node.targets[0], _ast.Name):
            name = node.targets[0].id
            if name in want:
                try:
                    defs[name] = _ast.literal_eval(node.value)
                except Exception:  # noqa: BLE001
                    err("格式矩阵：%s 不是可字面求值的常量" % name)
    # PPT_GEN/MINDMAP_GEN 是函数字典（值不可字面求值），只取键名
    gens = {}
    for node in list(tree.body) + list(tree2.body):
        if isinstance(node, _ast.Assign) and len(node.targets) == 1 \
                and isinstance(node.targets[0], _ast.Name) \
                and node.targets[0].id in ("PPT_GEN", "MINDMAP_GEN"):
            try:
                gens[node.targets[0].id] = sorted(
                    k.value for k in node.value.keys)
            except Exception:  # noqa: BLE001
                err("格式矩阵：%s 不是以字符串字面量为键的字典" % node.targets[0].id)
    for name in want:
        if name not in defs:
            err("格式矩阵：未定义 %s（格式真源缺失，应在 format-engine.py 或 make-docx.py）" % name)
            return
    fa, fb, fl = defs["FORMAT_ALL"], defs["FORMAT_FALLBACK"], defs["FORMAT_LABEL"]
    if not isinstance(fa, list) or not fa:
        err("格式矩阵：FORMAT_ALL 须为非空列表")
        return
    # 第 1 条：FORMAT_ALL == FORMAT_LABEL 键集
    if set(fa) != set(fl):
        err("格式矩阵：FORMAT_ALL 与 FORMAT_LABEL 键集合不一致"
            "（缺 %s / 多 %s）" % (sorted(set(fa) - set(fl)) or "无",
                                  sorted(set(fl) - set(fa)) or "无"))
    # 第 2 条：兜底 ∈ 全集
    if fb not in fa:
        err("格式矩阵：FORMAT_FALLBACK=%r 不在 FORMAT_ALL 内" % fb)
    # 第 3 条：帮助串双向咬合
    m = re.search(r'"--formats".*?help="逗号分隔：([a-z,]+)', _read(mp2), re.S)
    if not m:
        err("格式矩阵：--formats 帮助串未匹配到「逗号分隔：<清单>」——格式数守卫与帮助串双向咬合失明")
    else:
        help_keys = [x for x in m.group(1).split(",") if x]
        miss = sorted(set(fa) - set(help_keys))
        extra = sorted(set(help_keys) - set(fa))
        if miss or extra:
            err("格式矩阵：--formats 帮助串与 FORMAT_ALL 不一致"
                "（帮助串缺 %s / 多 %s）——帮助串是格式数真源，漏登即静默少数" % (miss or "无", extra or "无"))
    to = defs["TYPE_ORDER"]
    pt, mt = defs["PPT_TYPES"], defs["MINDMAP_TYPES"]
    # 第 4 条：覆盖集 ⊆ TYPE_ORDER，且 PPT ⊆ 导图
    for label, s in (("PPT_TYPES", pt), ("MINDMAP_TYPES", mt)):
        if not isinstance(s, tuple) or not s:
            err("格式矩阵：%s 须为非空元组" % label)
        elif set(s) - set(to):
            err("格式矩阵：%s 含 TYPE_ORDER 之外的类型：%s" % (label, sorted(set(s) - set(to))))
    if isinstance(pt, tuple) and isinstance(mt, tuple) and set(pt) - set(mt):
        err("格式矩阵：PPT_TYPES 不是 MINDMAP_TYPES 的子集（多出 %s）——"
            "能出 PPT 的必能出导图（PPT 页可插导图 PNG）" % sorted(set(pt) - set(mt)))
    # 第 5 条：PPT 类必须是新建/引文类（防幻灯片冒充原稿）
    tier = defs["TIER_REQUIREMENT"]
    for t in pt:
        if tier.get(t) not in ("NEWDOC_ONLY", "CITE_FIDELITY"):
            err("格式矩阵：PPT_TYPES 含原稿级/内容级交付物 %s（要求=%s）——"
                "PPT 仅覆盖 NEWDOC_ONLY/CITE_FIDELITY 类，原稿操作件不得做成幻灯片"
                % (t, tier.get(t)))
    # 第 6 条：GEN 字典键集 ⊆ 覆盖集，且 PPT 类都有导图
    if "PPT_GEN" not in gens:
        err("格式矩阵：format-engine.py 未定义 PPT_GEN（PPT 生成器字典缺失）")
    elif set(gens["PPT_GEN"]) != set(pt):
        err("格式矩阵：PPT_GEN 键集合与 PPT_TYPES 不一致"
            "（缺 %s / 多 %s）" % (sorted(set(pt) - set(gens["PPT_GEN"])) or "无",
                                  sorted(set(gens["PPT_GEN"]) - set(pt)) or "无"))
    if "MINDMAP_GEN" not in gens:
        err("格式矩阵：format-engine.py 未定义 MINDMAP_GEN（导图生成器字典缺失）")
    elif isinstance(mt, tuple):
        if set(gens["MINDMAP_GEN"]) - set(mt):
            err("格式矩阵：MINDMAP_GEN 含 MINDMAP_TYPES 之外的类型：%s"
                % sorted(set(gens["MINDMAP_GEN"]) - set(mt)))
        elif isinstance(pt, tuple) and set(pt) - set(gens["MINDMAP_GEN"]):
            err("格式矩阵：PPT_TYPES 中 %s 无导图生成器（PPT 类必有导图）"
                % sorted(set(pt) - set(gens["MINDMAP_GEN"])))
    # 第 7 条（v3.32.0）：image 家族咬合——
    #   a. "image" ∈ FORMAT_ALL 时，IMAGE_TYPES/IMG_TYPES 必须在 format-engine.py 定义；
    #   b. IMAGE_TYPES 六子格式 ⊆ {png,jpg,webp,gif,svg,ico}（防写错扩展名）；
    #   c. --image-formats 帮助串列出的子格式与 IMAGE_TYPES 双向咬合；
    #   d. --image-formats 参数必须排在 --formats 之后（数字口径守卫的惰性正则依赖此顺序）。
    if "image" in fa:
        want_img = ("IMAGE_TYPES", "IMG_TYPES")
        idefs = {}
        for node in tree.body:
            if isinstance(node, _ast.Assign) and len(node.targets) == 1 \
                    and isinstance(node.targets[0], _ast.Name) \
                    and node.targets[0].id in want_img:
                try:
                    idefs[node.targets[0].id] = _ast.literal_eval(node.value)
                except Exception:  # noqa: BLE001
                    err("格式矩阵：%s 不是可字面求值的常量" % node.targets[0].id)
        for name in want_img:
            if name not in idefs:
                err("格式矩阵：format-engine.py 未定义 %s（image 家族真源缺失）" % name)
        it = idefs.get("IMAGE_TYPES")
        if isinstance(it, tuple):
            bad_sub = [x for x in it if x not in ("png", "jpg", "webp", "gif", "svg", "ico")]
            if bad_sub:
                err("格式矩阵：IMAGE_TYPES 含不认识的子格式 %s" % bad_sub)
        m2 = re.search(r'"--image-formats".*?help="逗号分隔：([a-z,]+)', _read(mp2), re.S)
        if not m2:
            err("格式矩阵：--image-formats 帮助串未匹配到「逗号分隔：<清单>」——"
                "image 家族的子格式咬合失明")
        elif isinstance(it, tuple):
            h2 = [x for x in m2.group(1).split(",") if x]
            if set(h2) != set(it):
                err("格式矩阵：--image-formats 帮助串与 IMAGE_TYPES 不一致"
                    "（帮助串缺 %s / 多 %s）" % (sorted(set(it) - set(h2)) or "无",
                                                sorted(set(h2) - set(it)) or "无"))
        src_mk = _read(mp2)
        pos_f = src_mk.find('"--formats"')
        pos_i = src_mk.find('"--image-formats"')
        if pos_f < 0 or pos_i < 0 or pos_i < pos_f:
            err("格式矩阵：--image-formats 必须声明在 --formats 之后——"
                "数字口径守卫的惰性正则按「--formats 之后第一处逗号清单」取格式数，"
                "顺序颠倒会把 image 子格式当成格式清单（格式数 8 被读成 6）")
    if not ERRS or not any("格式矩阵" in m for m in ERRS):
        info("格式矩阵：FORMAT_ALL %d 种（image 家族 %d 子格式），覆盖集与生成器字典、"
             "要求类型、帮助串判据自检通过"
             % (len(fa), len(idefs.get("IMAGE_TYPES") or ())))


def check_html_online_guard():
    """HTML 在线增强版守卫（v3.28.0）。

    在线版把白名单 CDN 外链写进产物 HTML——「离线零外部资源」的承诺就此有了例外，
    例外若无守卫必然回潮（要么默认变在线、要么白名单外偷偷加域）。五条断言：
      ① HTML_CDN_ALLOW 存在且非空；
      ② 每项都是纯主机名（无 scheme/路径/端口，防写成 "https://x/y" 绕过比对）；
      ③ 与 SECURITY.md 白名单名单双向一致（同 check_net_tiers 的咬合手法）；
      ④ format-engine.py 全文除常量定义外不得出现白名单以外的 http(s):// 主机字样；
      ⑤ html_page 的 online 参数默认值必须为 False（防「默认在线」回潮）。

    v3.31.0：本守卫原本读 make-docx.py，引擎拆分后白名单与 html_page 都搬进
    format-engine.py——只改代码不改守卫，守卫就会对着空文件「零命中通过」，是假绿。
    E0 口径：脚本自身不出网（红线是「脚本不出网」），产物含外链不改档位——
    本守卫只盯字符串层面的白名单，不涉及任何 import/网络调用。
    """
    # v3.31.0：白名单真源随格式引擎搬到 format-engine.py；hereafter 只读那一个文件。
    mp = os.path.join(HERE, "format-engine.py")
    src = _read(mp)
    m = re.search(r"^HTML_CDN_ALLOW\s*=\s*\(([^)]*)\)", src, re.M | re.S)
    if not m:
        err("HTML 在线守卫：format-engine.py 未定义 HTML_CDN_ALLOW（白名单真源缺失）")
        return
    allow = [x.strip().strip("'\"") for x in m.group(1).split(",") if x.strip().strip("'\"")]
    if not allow:
        err("HTML 在线守卫：HTML_CDN_ALLOW 为空——在线版将无任何合法外链域")
        return
    for h in allow:
        if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", h) or "/" in h or ":" in h:
            err("HTML 在线守卫：白名单项 %r 不是纯主机名（不得含 scheme/路径/端口）" % h)
        elif not re.match(r"^[a-z0-9][a-z0-9.-]*\.[a-z]{2,}$", h):
            err("HTML 在线守卫：白名单项 %r 不像合法域名" % h)
    # ③ 与 SECURITY.md 双向一致
    sec_path = os.path.join(ROOT, "SECURITY.md")
    if not os.path.exists(sec_path):
        err("HTML 在线守卫：找不到 SECURITY.md——白名单名单无从比对")
    else:
        sec = _read(os.path.join(ROOT, "SECURITY.md"))
        i = sec.find("白名单 CDN")
        if i < 0:
            err("SECURITY.md 未写「白名单 CDN」段——在线版外链名单须在文档登记，"
                "否则承诺与实现分家（25.2 形态）")
        else:
            sec_hosts = set(re.findall(r"[a-z0-9][a-z0-9.-]*\.[a-z]{2,}",
                                       sec[i:i + 600]))
            sec_hosts = {h for h in sec_hosts if h in allow} | {
                h for h in allow if h in sec[i:i + 600]}
            miss = [h for h in allow if h not in sec[i:i + 600]]
            extra = [h for h in re.findall(r"(?:cdn|fonts)[a-z0-9.-]*\.[a-z]{2,}", sec[i:i + 600])
                     if h not in allow]
            if miss or extra:
                err("HTML 在线守卫：SECURITY.md 白名单名单与 HTML_CDN_ALLOW 不一致"
                    "（文档缺 %s / 文档多 %s）；两处须同步" % (miss or "无", extra or "无"))
    # ④ 白名单外 http(s):// 主机字样（xmlns 命名空间是标记语法不是外链，先剥除——
    #   v3.29.0 起 mindmap 产物为 SVG，模板含 xmlns="http://www.w3.org/2000/svg" 属正常）
    body = re.sub(r'xmlns="https?://[^"]+"', "", src[m.end():])
    for hm in re.finditer(r"https?://([a-zA-Z0-9.-]+)", body):
        host = hm.group(1).lower()
        if host not in [h.lower() for h in allow]:
            err("HTML 在线守卫：format-engine.py 出现白名单以外的主机字样 %s——"
                "在线版外链域只许 %s，如需扩展请先改白名单真源并同步 SECURITY.md"
                % (host, allow))
            break
    # ⑤ online 默认必须 False
    if not re.search(r"def html_page\([^)]*online\s*=\s*False", src):
        err("HTML 在线守卫：html_page 的 online 参数默认值不是 False——"
            "「默认离线」的承诺不许回潮（在线必须显式 --html-online）")
    if not ERRS or not any("HTML 在线守卫" in m for m in ERRS):
        info("HTML 在线守卫：白名单 %s 与 SECURITY.md 双向一致，默认离线，自检通过" % allow)


def check_mindmap_single_source():
    """导图单一真源守卫（v3.30.0）。

    为什么立这条：思维导图有两条入口——交付物 `--formats mindmap`（数据＝审查规格）
    与精要总结第二十一节（数据＝文档正文大纲）。数据来源不同是设计，**但渲染器必须同一套**；
    若两处各写一套，改了一处另一处不跟，就会静默分家（铁律第 12 条）。此前"同源"只写在
    SKILL 文档里，没有任何代码在盯——正是「文档写一套、代码做一套」的 25.2 形态。

    四条断言（AST 静态）：
      ① mindmap_svg / mindmap_html / mindmap_png 三个渲染函数存在且可解析；
      ② export_summary_mindmap（精要入口）的函数体必须**直接调用**上述三个函数名；
      ③ export_mindmap（交付物入口）同样必须调用三者（默认 SVG，HTML/PNG 按开关）；
      ④ 精要产物必须落隔离目录——函数体须出现 summary_dir 调用（防"总结件混进审查件"）。
    """
    # v3.31.0：三个渲染器搬进 format-engine.py，两个入口 wrapper 留在 make-docx.py
    # （export_summary_mindmap 要写 _精要总结/ 隔离目录、export_mindmap 要用 CLI 侧 outname）。
    # 故两个文件都解析：渲染函数找 format-engine，入口 wrapper 找 make-docx。
    # 只改一处路径就会让下面四条断言全部落空、守卫静默变瞎。
    mp = os.path.join(HERE, "make-docx.py")
    mp2 = os.path.join(HERE, "format-engine.py")
    try:
        import ast as _ast
        tree = _ast.parse(_read(mp))
        tree2 = _ast.parse(_read(mp2))
    except Exception as e:  # noqa: BLE001
        err("导图单一真源：无法解析 make-docx.py / format-engine.py（%s）" % e)
        return
    funcs = {}
    for node in list(tree.body) + list(tree2.body):
        if isinstance(node, _ast.FunctionDef):
            funcs[node.name] = node
    render = ("mindmap_svg", "mindmap_html", "mindmap_png")
    lack = [f for f in render if f not in funcs]
    if lack:
        err("导图单一真源：缺少渲染函数 %s——两种入口须共用同一套渲染器" % "、".join(lack))
        return
    for entry, need_dir in (("export_summary_mindmap", True), ("export_mindmap", False)):
        fn = funcs.get(entry)
        if fn is None:
            err("导图单一真源：缺少入口函数 %s" % entry)
            continue
        calls = {n.func.id for n in _ast.walk(fn)
                 if isinstance(n, _ast.Call) and isinstance(n.func, _ast.Name)}
        miss = [r for r in render if r not in calls]
        if miss:
            err("导图单一真源：%s 未调用 %s——另起了一套渲染实现，两入口就此分家（第 12 条）"
                % (entry, "、".join(miss)))
        if need_dir and "summary_dir" not in calls:
            err("导图单一真源：export_summary_mindmap 未调用 summary_dir——"
                "精要产物必须落 _精要总结/ 隔离目录，不得与审查件混放")
    if not ERRS or not any("导图单一真源" in m for m in ERRS):
        info("导图单一真源：交付物与精要总结两入口共用 svg/html/png 三渲染器，精要产物隔离输出，自检通过")


def check_gitignore():
    """`.gitignore` 有效性守卫：防"行尾注释"写法让规则**静默失效**。

    gitignore **不支持行尾注释**——`#` 只有位于**行首**才是注释；写在路径后面会被
    当作路径的一部分（如 `core/x.json    # 说明` 匹配的是名为
    `core/x.json    # 说明` 的文件）。规则于是形同虚设，**且不报任何错**。
    V3.11.8 实测踩到：三条生成物规则（`.integrity.json` / `_rules-baseline.json` /
    `_smoke-baseline.json`）因此长期失效，直到有人 `git add -A` 才发现。

    本守卫断言：.gitignore 中每条**非注释、非空**行都不得含 `#`。
    """
    p = os.path.join(os.path.dirname(ROOT), ".gitignore")
    if not os.path.exists(p):
        info("gitignore：仓库根无 .gitignore，跳过")
        return
    bad = []
    for i, line in enumerate(_read(p).splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if "#" in s:
            bad.append("第 %d 行含行尾注释（# 后被当路径一部分，规则会静默失效）：%s"
                       % (i, s[:56]))
    if bad:
        err("gitignore 写法有误 %d 处：%s" % (len(bad), "；".join(bad[:3])))
    else:
        info("gitignore：无行尾注释写法（规则不会静默失效）")


def check_skill_ext_lowercase():
    """封装扩展名小写守卫：`.skill` 必须全小写，防止回流成 `.Skill`。

    V3.11.9 起，分发包主格式扩展名由 `.Skill` 统一改为全小写 `.skill`——部分系统
    做扩展名匹配时**大小写敏感**，统一小写更稳妥。为防日后有人照旧例写回大写，
    本守卫断言两件事：

    1. `pack.py` 的 `FMT_EXT["skill"]` 值全小写（真源本身不能是大写）；
    2. 入口文档与脚本中不出现作为**格式引用**的大写 `.Skill`（解释性提及除外，
       由 `ALLOW` 白名单显式放行，如变更说明里"此前为大写 `.Skill`"这类记载）。
    """
    # 1) 真源：FMT_EXT 的 skill 值须全小写
    pack = os.path.join(HERE, "pack.py")
    if not os.path.exists(pack):
        info("封装扩展名：未找到 pack.py，跳过")
        return
    src = _read(pack)
    m = re.search(r'FMT_EXT\s*=\s*\{[^}]*"skill"\s*:\s*"([^"]*)"', src)
    if not m:
        warn("封装扩展名：未能解析 pack.py 的 FMT_EXT，跳过")
        return
    if m.group(1) != m.group(1).lower():
        err("pack.py 的 FMT_EXT[\"skill\"] 应为全小写：当前 %r" % m.group(1))
        return

    # 2) 文档与脚本中不得出现作为格式引用的大写 .Skill
    # 放行清单：变更说明里需保留"此前为大写 `.Skill`"的历史记载。
    allow_docs = {"VERSION.md"}        # 版本沿革，须保留历史版本当时的写法
    allow_scripts = {"pack.py", "check.py"}   # 变更说明与守卫本身需引用"错误形态"
    bad = []
    for rel in ("SKILL.md", "README.md", "VERSION.md", "SECURITY.md",
                "安装使用教程.md", "文档合规审查助手AI合同提示词版.md"):
        if rel in allow_docs:
            continue
        for ln, line in enumerate(_doc_lines(rel), 1):
            if ".Skill" in line:
                bad.append("%s:%d" % (rel, ln))
    for p in _walk(HERE, exts=(".py", ".ps1")):
        if os.path.basename(p) in allow_scripts:
            continue
        for ln, line in enumerate(_read_doc(p, rel).splitlines(), 1):
            if ".Skill" in line:
                bad.append("%s:%d" % (os.path.relpath(p, ROOT), ln))
    if bad:
        err("发现大写 .Skill 格式引用 %d 处（应为小写 .skill）：%s"
            % (len(bad), "、".join(bad[:5])))
    else:
        info("封装扩展名：FMT_EXT 全小写，文档/脚本无大写 .Skill 回流")


def check_sample_baseline():
    """样例级人工基线台账：结构、样例路径、规则 ID 是否真实存在（防台账写错而不自知）。"""
    p = os.path.join(ROOT, "core", "_sample-baseline.json")
    if not os.path.exists(p):
        info("样例基线：未建立（python scripts/sample-baseline.py --record 登记）")
        return
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "_sample_baseline", os.path.join(HERE, "sample-baseline.py"))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        problems = m.verify()
    except Exception as e:
        warn("样例基线校验失败：%s" % e)
        return
    if problems:
        err("样例基线台账有问题 %d 处：%s" % (len(problems), "；".join(problems[:4])))
        return
    try:
        data = json.loads(_read(p))
        cases = data.get("cases") or []
        n_c = sum(1 for c in cases if c.get("status") == "confirmed")
        n_d = len(cases) - n_c
        info("样例基线: %d 个用例（已确认 %d / 初拟 %d）" % (len(cases), n_c, n_d))
        if n_c == 0 and cases:
            info("样例基线：尚无 confirmed 用例，比对只提示不计失败——人工确认后改 status 为 confirmed")
    except Exception:
        pass


def check_template_library():
    """模板库三真源咬合（v3.34.0）：目录／清单／指纹基线，缺一即报。

    为什么单设一条：此前 `tpl-engine.py` 的 manifest_md() 注释写着「check.py 会比对
    两者是否一致」，实际 check.py 里**根本没有**这条判据；template-guide.md 又承诺
    「改了模板没换版本号，脚本会拦下」，而 parse_meta_line 只校验 X.Y.Z 格式。
    两句都是「注释／文档说了、代码没做」。本守卫把两句兑现成机械判据：
      · 清单与实扫不一致 → 报出双方读数；
      · 正文改了但版本号没换（或版本换了正文没动）→ 报错；
      · 库目录不存在／没有 .tpl.md／基线缺失 → 一律 err，不静默跳过（12.5.4.2）。
    「有守卫」本身也要验：smoke-test.py 配反向注入，改坏清单或正文须当场报红。
    """
    td = os.path.join(ROOT, "templates")
    if not os.path.isdir(td):
        err("模板库目录缺失：templates/（随包内置示范模板＋清单＋指纹基线）")
        return
    tpls = [f for f in sorted(os.listdir(td)) if f.endswith(".tpl.md")]
    if not tpls:
        err("模板库 templates/ 内没有任何 .tpl.md 模板——库为空，清单与基线无从生效")
        return
    # 打包白名单：库不在 FULL_DIRS 里，则包里根本没有库，门禁却在开发源上判绿＝假绿
    pack = os.path.join(HERE, "pack.py")
    if os.path.exists(pack):
        pk = _read(pack)
        if not re.search(r"(?m)^TPL_DIR\s*=\s*[\"']templates[\"']", pk) or \
           "TPL_DIR" not in re.search(r"(?m)^FULL_DIRS\s*=.*$", pk).group(0):
            err("模板库 templates/ 未登记进 pack.py 的 FULL_DIRS——包内会缺库，"
                "本地门禁判绿属假绿")
    try:
        import importlib.util as _ilu
        spec = _ilu.spec_from_file_location("_ck_tpl_lib", os.path.join(HERE, "tpl-engine.py"))
        m = _ilu.module_from_spec(spec)
        spec.loader.exec_module(m)
    except Exception as e:
        err("模板库守卫无法加载 tpl-engine.py：%s" % e)
        return
    problems = m.verify_manifest(td) + m.verify_baseline(td)
    if problems:
        err("模板库三真源不一致（%d 项）：%s" % (len(problems), "；".join(problems[:4])))
    else:
        info("模板库：%d 份模板，清单与指纹基线均与实扫一致" % len(tpls))


def check_tpl_engine():
    """模板引擎自洽：引擎在、能加载、正例过、负例拦得住。

    为什么要在 check 里跑一遍：模板引擎是「出件前的硬闸」，闸门坏了不会报错、
    只会**静默放行**——带病模板照出，使用者拿去签合同。所以每次改动都实跑一次
    正负例，确认闸门仍然通电。
    """
    p = os.path.join(ROOT, "scripts", "tpl-engine.py")
    if not os.path.exists(p):
        err("模板引擎缺失：scripts/tpl-engine.py")
        return
    try:
        import importlib.util as _ilu
        s = _ilu.spec_from_file_location("_ck_tpl", p)
        m = _ilu.module_from_spec(s)
        s.loader.exec_module(m)
    except Exception as e:
        err("模板引擎无法加载（语法错误或依赖越界）：%s" % e)
        return

    base = {
        "name": "T",
        "template": {
            "name": "T（模板）",
            "body": ("<!-- tpl: T | ver: 1.0.0 | date: 2026-01-01 | 变更: 初版 -->\n"
                     "甲方：{{甲方全称}}\n{{#有担保}}\n担保条款。\n{{/有担保}}\n"
                     "{{^有担保}}\n无担保。\n{{/有担保}}"),
            "placeholders": [{"name": "{{甲方全称}}", "meaning": "x", "required": True}],
            "values": {"甲方全称": "某公司"},
            "switches": {"有担保": True},
        },
    }
    # 正例：应零错误
    r = m.check(base, {"有担保": True}, filling=True)
    if r["errors"]:
        err("模板引擎正例被判错（不该拦的拦了）：%s" % "；".join(r["errors"]))
    # 负例四条：载不载得住
    import copy as _copy
    cases = [
        ("必填未填", lambda d: d["template"].update(values={}), "必填占位符未填实"),
        ("说明表漏登记", lambda d: d["template"].update(
            body="<!-- tpl: T | ver: 1.0.0 | date: 2026-01-01 | 变更: x -->\n{{未登记项}}"), "没登记"),
        ("条件段未闭合", lambda d: d["template"].update(
            body="<!-- tpl: T | ver: 1.0.0 | date: 2026-01-01 | 变更: x -->\n{{#有担保}}\n正文"), "未闭合"),
        ("无版本留痕", lambda d: d["template"].update(
            body="甲方：{{甲方全称}}", meta={}), "版本留痕"),
    ]
    for label, mut, kw in cases:
        d = _copy.deepcopy(base)
        mut(d)
        rr = m.check(d, {}, filling=True)
        if not any(kw in e for e in rr["errors"]):
            err("模板引擎对「%s」没拦住（负例未命中「%s」）：%s"
                % (label, kw, "；".join(rr["errors"]) or "无错误"))
    info("模板引擎：正例通过、4 类负例全部拦下（占位符必填／漏登记／条件段未闭合／无版本留痕）")


def check_legal_crosscheck():
    """法规库交叉验证（出包硬闸）：比对算法可用、库内置信字段齐全、一致率不低于下限且不回退。

    为什么必须拦而不是只报：单源抓取的条文一旦网页本身有错字、漏字、串行，
    核验会把错的判成对的——比没有库更危险。交叉验证是唯一能自动发现这类错误的手段，
    它一旦静默失效（字段丢了、比对恒真、源集体失效），整个法条库就退化成「看起来有校验」。

    三道关：
      ① 算法关：给 legal-crosscheck.py 灌三组已知答案（全等/标点差异/漏一句），
         结果不对说明比对失效——比「率低了」更严重，直接报错。
      ② 字段关：每条必须带 verified(bool) 与 status(枚举)，且 verified 与 status 自洽；
         带 verified=true 的必须同时在 sources 里给出 ≥2 个来源标识。
      ③ 水位关：多源一致率不得低于 FLOOR（历史最低水位）——防回退。
         回退通常意味着「某个源失效了却没人发现」，这正是要拦的。
    """
    dbp = os.path.join(ROOT, "core", "legal-articles.json")
    modp = os.path.join(HERE, "legal-crosscheck.py")
    if not os.path.exists(modp):
        err("交叉验证模块缺失：scripts/legal-crosscheck.py（法规库失去多源比对能力）")
        return
    try:
        import importlib.util as _ilu
        s = _ilu.spec_from_file_location("_ck_cross", modp)
        m = _ilu.module_from_spec(s)
        s.loader.exec_module(m)
    except Exception as e:
        err("交叉验证模块无法加载：%s" % e)
        return

    # ① 算法关：三组已知答案
    a = "用人单位应当建立职工名册备查"
    cases = [
        ("全等", a, a, 1.0),
        ("标点差异", a + "。", a + "，", 1.0),
        ("漏一句", a + "用人单位自用工之日起即与劳动者建立劳动关系", a, None),
    ]
    for label, x, y, want in cases:
        c = m.compare(x, y)
        if want is not None:
            if abs(c["ratio"] - want) > 1e-6:
                err("交叉验证算法失灵（%s 场景应得 %.2f，实得 %s）——比对已不可信"
                    % (label, want, c["ratio"]))
        else:
            if c["ratio"] >= 0.985:
                err("交叉验证算法失灵（漏一句仍判一致，ratio=%s）——阈值形同虚设"
                    % c["ratio"])
    v = m.verdict([("A", a), ("B", a)])
    if not v.get("verified"):
        err("交叉验证判决失灵（两源全等却判未核）")
    v = m.verdict([("A", a)])
    if v.get("verified"):
        err("交叉验证判决失灵（单源却判已核）——这是最危险的错误，会把未核伪装成已核")

    # ② 字段关 + ③ 水位关
    if not os.path.exists(dbp):
        return          # 缺失由 check_legal_db 报，不重复
    try:
        db = json.loads(_read(dbp))
    except Exception:
        return
    laws = db.get("laws") or {}
    total = verified = 0
    bad = []
    for law, ents in laws.items():
        for no, e in ents.items():
            total += 1
            st = e.get("status")
            vf = e.get("verified")
            if not isinstance(vf, bool):
                bad.append("%s第%s条 缺 verified 字段" % (law, no))
                continue
            if st not in ("multi-ok", "single", "conflict"):
                bad.append("%s第%s条 status 非法（%r）" % (law, no, st))
                continue
            if vf != (st == "multi-ok"):
                bad.append("%s第%s条 verified 与 status 不自洽（%s/%s）" % (law, no, vf, st))
            if vf:
                verified += 1
                srcs = e.get("sources") or []
                if len(srcs) < 2:
                    bad.append("%s第%s条 标了已核却不足 2 个来源" % (law, no))
    if bad:
        err("法规库交叉验证字段有问题 %d 处：%s" % (len(bad), "；".join(bad[:5])))
        return
    if not total:
        return

    rate = verified / float(total)
    mc = db.get("_交叉验证") or {}
    claimed = (mc.get("统计") or {}).get("多源一致")
    if claimed is not None and claimed != verified:
        err("法规库口径失准：_交叉验证 记「多源一致 %d」，实测 %d" % (claimed, verified))

    # 水位线：写在本文件里，改它需要过 code review，避免「悄悄调低标准」
    # 2026-10-22 由 0.36 上调至 0.95：当日补完最后一批独立源后实测 712/712＝100%，
    # 原 0.36 是「450 条单源」时期留下的低位线，继续用它等于对回退睁一眼闭一眼。
    # 留 5 个百分点余量，容许新增某法时短暂未配第二源，但不容许大面积退化。
    FLOOR = 0.95
    if rate < FLOOR:
        err("法规库交叉验证覆盖率回退：多源一致 %d/%d＝%.1f%%，低于水位线 %.0f%%。"
            "通常是某个独立来源失效了——补源或查明原因后再出包，别调低水位线。"
            % (verified, total, rate * 100, FLOOR * 100))
    n_conf = sum(1 for ents in laws.values() for e in ents.values()
                 if e.get("status") == "conflict")
    if n_conf:
        err("法规库存在 %d 条多源冲突未裁决：引用前必须人工比对官方文本"
            "（明细见 report/legal-crosscheck.json）" % n_conf)
    info("法规库交叉验证：%d/%d 条多源一致（%.1f%%），单源 %d 条，冲突 %d 条"
         % (verified, total, rate * 100, total - verified - n_conf, n_conf))


def check_cite_alignment():
    """规则库条号引用与法条库对位（出包硬闸）。

    **为什么单列一道关**：交叉验证管的是「库里条文本身可不可信」，管**不**了
    「规则里引的条号是不是那一条」。2026-10-22 实测就栽在这上面——《反不正当竞争法》
    2025-06-27 第二次修订、2025-10-15 施行后条号整体后移，而规则库仍在引「第 7 条商业贿赂」
    （新法第 7 条已是混淆行为）。此时交叉验证可以 100% 全绿：库是对的，规则是错的，
    没有任何一道关在看两者的**对位关系**。

    判据见 legal-verify.py --audit-rules：按「文件＋法名」归组比条号集合与条文 sha256，
    条号位移或条文变动即判错。此处只做调用与结果转述，不重复实现。
    """
    modp = os.path.join(HERE, "legal-verify.py")
    if not os.path.exists(modp):
        err("法条核验模块缺失：scripts/legal-verify.py（规则库条号对位无从校验）")
        return
    basep = os.path.join(ROOT, "core", "_cite-baseline.json")
    if not os.path.exists(basep):
        err("条号引用基线缺失：core/_cite-baseline.json（跑 "
            "python scripts/legal-verify.py --audit-rules --update 生成）")
        return
    try:
        r = subprocess.run([sys.executable, modp, "--audit-rules"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           env=_utf8_env(), timeout=120)
    except Exception as e:
        err("条号对位自检跑不起来：%s" % e)
        return
    out = (r.stdout or "") + (r.stderr or "")
    m = re.search(r"引用 (\d+) 条｜基线 (\d+) 条｜条号位移 (\d+) 处｜条文变动 (\d+) 条",
                  out)
    if not m:
        hint = _garbled_hint(out)
        if hint:
            err(hint + "\n原始输出（乱码）：" + out.strip()[:160])
            return
        if r.returncode != 0:
            err("条号对位自检跑挂了（退出 %d）：%s"
                % (r.returncode, out.strip()[:200]))
            return
        err("条号对位自检输出无法解析（退出 0 但格式变了）：%s" % out.strip()[:200])
        return
    n_cur, n_base, n_shift, n_chg = (int(x) for x in m.groups())
    if r.returncode != 0 or n_shift or n_chg:
        # 把脚本给的明细原样带出来，别让读的人再去翻日志
        detail = "\n".join(l for l in out.splitlines()
                           if l.startswith("- `") or l.startswith("    "))
        err("规则库条号引用与法条库对不上：条号位移 %d 处、条文变动 %d 条。"
            "改了条号须确认对应的是同一规范内容；库换了版本须复核规则里对该条的描述。"
            "确认无误后跑 --audit-rules --update 刷基线。\n%s"
            % (n_shift, n_chg, detail[:1200]))
        return
    info("规则库条号对位：%d 条引用与基线逐条一致（对照 %d 条基线）" % (n_cur, n_base))


def check_legal_db():
    """法条核验库自洽：结构完整、条文非空、sha256 与正文对得上、文档口径与实收条数一致。
    背景：库是「核验真值源」，一旦混入残缺/错位条文，核验会把错的判成对的——
    比没有库更危险。故此处常驻校验，随每次改动必跑。"""
    p = os.path.join(ROOT, "core", "legal-articles.json")
    if not os.path.exists(p):
        err("法条核验库缺失：core/legal-articles.json（python maint/tools/build-legal-db.py 生成）")
        return
    try:
        db = json.loads(_read(p))
    except Exception as e:
        err("法条核验库解析失败：%s" % e)
        return
    laws = db.get("laws") or {}
    if not laws:
        err("法条核验库为空：laws 段无内容")
        return
    import hashlib
    bad = []
    total = 0
    for law, ents in laws.items():
        for no, e in ents.items():
            total += 1
            txt = (e or {}).get("text") or ""
            if len(txt) < 6:
                bad.append("%s第%s条正文过短" % (law, no))
                continue
            want = hashlib.sha256(txt.encode("utf-8")).hexdigest()[:16]
            if e.get("sha256") != want:
                bad.append("%s第%s条 sha256 不符" % (law, no))
            if not e.get("anchor"):
                bad.append("%s第%s条缺特征句" % (law, no))
            # 条文里混进页眉页脚/导航，说明抓取解析出错位
            if re.search(r"(版权所有|ICP备|责任编辑|上一篇|相关链接|扫一扫)", txt):
                bad.append("%s第%s条含页面噪声" % (law, no))
    if bad:
        err("法条核验库有问题 %d 处：%s" % (len(bad), "；".join(bad[:5])))
        return
    # 文档口径
    sm = re.search(r"现收录\s*(\d+)\s*部法、(\d+)\s*条", _read_skill(os.path.join(ROOT, "SKILL.md")))
    if sm:
        dl, dn = int(sm.group(1)), int(sm.group(2))
        if dl != len(laws) or dn != total:
            err("SKILL.md 法条库口径失准：写「%d 部法、%d 条」，实测 %d 部、%d 条"
                % (dl, dn, len(laws), total))
            return
    miss = db.get("missing") or {}
    info("法条核验库: %d 部法 / %d 条（未收录待人工核：%s）"
         % (len(laws), total,
            "、".join("%s%s" % (k, v) for k, v in miss.items()) or "无"))


def check_legal_db_names_reachable():
    """库中每部法都必须能被核验链路识别——**收了就得读得到**。

    **为什么单列一道关**（这是真实踩过的坑）：
    2026-12-04 扩充离线库收了《企业所得税法》《行政处罚法》，但
    `legal-verify.py` 的 `LAW_NAMES` 是**手写的法名表**，忘了登记这两部。
    于是链路是这样的：CITE_RE 匹配到了「《企业所得税法》第28条」→ 交给
    `pick_law()` 归一化 → 该法不在表里，返回 None → **整条引用被静默丢弃** →
    核验表回一句「本次未检出可核验的用户引用」。

    后果比「库里缺条」更坏，且是双向的：
    · 使用者看到「未检出」，会以为这条没核过，或者库里没这条；
    · 使用者看到「未检出」也可能以为引用没问题——**实际上它根本没进核验**；
    · 更隐蔽的是**静默**：不报错、不退出码非零，报告照样出得来，
      一份漏核的核验表就这么混进了卷宗。

    所以此处的判据是：**库里的每一部法，取其库内名去 `pick_law()`，
    必须能归一化回它自己**。识别不了就是「收了等于没收」，直接报错。

    为什么不在 `check_legal_db()` 里做：那函数只管库自身（结构、sha256、噪声），
    不碰脚本；这里是**库与脚本的接缝**，正是漏过的地方，须单列。
    """
    modp = os.path.join(HERE, "legal-verify.py")
    p = os.path.join(ROOT, "core", "legal-articles.json")
    if not os.path.exists(modp) or not os.path.exists(p):
        return
    try:
        laws = json.loads(_read(p)).get("laws") or {}
    except Exception:
        return
    if not laws:
        return
    import importlib.util
    try:
        spec = importlib.util.spec_from_file_location("_lv_check", modp)
        lv = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(lv)
    except Exception as e:
        err("法条核验模块加载失败：scripts/legal-verify.py（%s）" % e)
        return
    if not hasattr(lv, "pick_law"):
        err("法条核验模块缺 pick_law()（法名归一化入口没了，库内法名无法识别）")
        return
    bad = []
    for law in sorted(laws.keys()):
        got = lv.pick_law(law)
        if got is None:
            bad.append("%s（识别不了）" % law)
        elif got != law:
            bad.append("%s（被归一成 %s）" % (law, got))
    if bad:
        err("法条库与核验链路脱节 %d 处：%s。"
            "这些法已入离线库，但 legal-verify.py 的 LAW_NAMES 没登记（或登记了错名），"
            "引用核验会**静默跳过**它们的全部引用——收了等于没收。"
            "修法：在 scripts/legal-verify.py 的 LAW_NAMES 里补登记（full/short/aliases 齐全），"
            "再跑本门禁。"
            % (len(bad), "；".join(bad[:6])))
        return
    info("法条库与核验链路咬合：%d 部法全部可被 pick_law() 识别（引用核验不会静默跳过）"
         % len(laws))


def check_legal_catalog(db_path=None):
    """《现行有效法律目录》清单元数据自洽性——**目录与条文库是两件事，不得混同**。

    **为什么要有这道关**（2026-12-04 收录该目录时立）：
    库顶层新增 `_现行有效法律目录`，记全国人大网《现行有效法律目录（306 件）》
    的全国层面全景清单（统计时间 2026-11-06）。它与 `laws` 段是**两件事**：
      · `laws` ＝ **已收录的条文原文**，逐条可核 sha256；
      · 目录   ＝ **全国现行有效法律的全景清单**，只回答「这部法是否现行有效」。

    两者若被混同，后果是双向的：
      · 使用者看到目录里有 306 部法、库里只有 22 部，
        会以为「其余 284 部法都不现行有效」或「库里缺就是没有」——
        这是**把「未收录」误读成「不存在」**，会致误删引用；
      · 反过来也可能把目录当条文库，直接拿目录里的名字去当已核条文。

    所以此处守三件事：
      ①分部门件数合计 ＝ 总件数 ＝ 306（目录自身不自洽＝数据被改坏）；
      ②每个部门实收**条目数** ＝ 该部门声明的条目数（缺一条就是漏解析）；
      ③每条须有名称，且**名称不得为空或只有标点**（OCR/解析事故的直接症状）。

    另守一条**反向防混同**：目录里的法名若与 `laws` 段某部法同名，
    必须能在 `laws` 里找到（同名不同法的情况不存在，出现即说明目录被改坏）。

    **「件数」与「条目数」为什么分开**（2026-12-04 立这道关时踩到）：
    人大网目录首页把**宪法本体与其 5 个修正案同列**，法律件数计 1，
    但文本条目是 6 个。原先只有一个「件数」字段，两种含义被同一个数字承担，
    必然对不上——本门禁一挂就报「宪法 声明 1 件、实收 6 条」。
    现改为两字段各司其职：**件数**＝法律件数（合计 306），
    **条目数**＝该部门列出的文本条目数。二者一般相等，宪法部例外。

    **重名怎么判**：5 个「宪法修正案」本来就同名（年份不同），
    所以**同名不算重复**——判据是「同名 **且** 版本说明相同」才算重复计件。

    **参数 `db_path`**：留空则查默认库；**供冒烟做反向注入用**——
    传入一份改坏的库副本即可验证「这道闸真在拦」，不必碰真库文件，
    也不必去 monkeypatch 全局 ROOT（那招在本门禁上无效：路径是函数内算的）。
    """
    dbp = db_path or os.path.join(ROOT, "core", "legal-articles.json")
    if not os.path.exists(dbp):
        return
    try:
        db = json.loads(_read(dbp))
    except Exception:
        return
    cat = db.get("_现行有效法律目录")
    if not cat:
        # 目录是可选元数据：没放就不查，不算错（但要提示，免得以为漏放）
        info("库顶层无《现行有效法律目录》清单元数据（可选，不影响条文核验）")
        return

    bad = []
    total = cat.get("总件数")
    if not isinstance(total, int) or total <= 0:
        err("《现行有效法律目录》缺总件数或类型不对：%r" % (total,))
        return
    if not cat.get("统计时间"):
        bad.append("缺「统计时间」——清单不标统计时间＝不知道它反映到哪一天，等于没时效")
    depts = cat.get("部门") or []
    if not depts:
        bad.append("「部门」段为空")
    s = 0
    names = []
    keys = []
    for d in depts:
        dn = d.get("部门") or "?"
        dc = d.get("件数")
        items = d.get("条目") or []
        if not isinstance(dc, int) or dc <= 0:
            bad.append("%s 件数无效：%r" % (dn, dc))
            continue
        s += dc
        # 条目数：优先取显式字段；缺则按条目实收数推（老格式兼容）
        dec = d.get("条目数")
        if not isinstance(dec, int):
            dec = len(items)
        if len(items) != dec:
            bad.append("%s 声明条目数 %d、实收 %d 条（差 %d）"
                       % (dn, dec, len(items), len(items) - dec))
        for it in items:
            nm = (it.get("名称") or "").strip()
            if not nm or not re.search(r"[一-鿿]", nm):
                bad.append("%s 第 %s 条名称为空或无汉字：%r"
                           % (dn, it.get("序号"), it.get("名称")))
                continue
            names.append(nm)
            # 去重键：同名 **且** 版本说明相同 才算重复计件
            keys.append(nm + "|" + (it.get("版本说明") or "").strip())
    if s != total:
        bad.append("分部门件数合计 %d ≠ 总件数 %d" % (s, total))
    # 目录内不得有同名同版本的重复条目（同名不同版本不算重复，如 5 个宪法修正案）
    dup = [k for k, c in Counter(keys).items() if c > 1]
    if dup:
        bad.append("目录内有同名同版本的重复条目 %d 个：%s"
                   % (len(dup), "；".join(dup[:4])))

    if bad:
        err("《现行有效法律目录》清单有问题 %d 处：%s"
            % (len(bad), "；".join(bad[:6])))
        return
    info("现行有效法律目录：%d 件（统计时间 %s，%d 个部门）——"
         "全国层面全景清单，与库内已收录条文（%d 部法）是两件事"
         % (total, cat.get("统计时间"), len(depts), len(db.get("laws") or {})))


# ---------------------------------------------------------------- 清理
def _pycache_dirs():
    out = []
    for r, d, _f in os.walk(ROOT):
        if "__pycache__" in d:
            out.append(os.path.join(r, "__pycache__"))
    return out


def clean():
    import shutil
    n_dir = n_pyc = 0
    for c in _pycache_dirs():
        shutil.rmtree(c, ignore_errors=True)
        n_dir += 1
    for p in glob.glob(os.path.join(ROOT, "**", "*.pyc"), recursive=True):
        try:
            os.remove(p)
            n_pyc += 1
        except OSError:
            pass
    info("已清理 __pycache__ 目录 %d 个、.pyc 文件 %d 个" % (n_dir, n_pyc))


# ---------------------------------------------------------------- 工具
def _utf8_env():
    """给被 spawn 的子进程一份**强制 UTF-8** 的环境（编码链的第二道保险）。

    v3.26.2 千问办公实测：装好的副本跑 check.py 报两条 [E]——
    「条号对位自检输出无法解析（脚本可能崩了）」与「巡检自检缺少关键判据项，判据被删或改名」。
    两条**都是误诊**：真实原因是子脚本没自钉 stdout 编码，中文 Windows 控制台下按 GBK 写出，
    父侧按 UTF-8 解读出 U+FFFD 乱码 → 三条判据一条都匹配不上 → 被说成「判据被删」。
    **把编码噪声报成了红线失效，比不做检查更坏**：人按提示去查判据，越查越远。

    第一道是子脚本自身 `stdout.reconfigure(encoding="utf-8")`（28 个脚本全覆盖）；
    这里再做第二道，从环境上掐掉「子进程按非 UTF-8 写出」的可能——万一以后新加脚本漏钉。
    """
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def _garbled_hint(out, n_scripts=None):
    """输出里出现 U+FFFD 替换符 ⇒ 编码链断了，不是脚本崩了、也不是判据被删。

    返回非空串＝确诊编码问题（调用方用它的文案报错）；返回空串＝输出可正常解读。
    单独成函数的原因：两处 spawn（legal-verify、freshness-patrol）都要这个判断，
    文案写两遍必分家——这正是本项目反复踩的「多处重写」型病灶。
    """
    n = (out or "").count("\ufffd")
    if not n:
        return ""
    exp = "28" if n_scripts is None else str(n_scripts)
    return ("子进程输出解码异常（含 %d 个替换符 U+FFFD）——**这是编码链断裂，不是脚本崩了，"
            "也不是判据被删或改名**。成因：子脚本未自钉 stdout 编码，或运行环境强制了非 UTF-8"
            "（中文 Windows 控制台即 GBK）。自检：`grep -l 'stdout.reconfigure' scripts/*.py "
            "| wc -l` 应为 %s；父侧已强制 PYTHONIOENCODING=utf-8，若仍复发说明该脚本被绕过"
            "（如被别的解释器启动）。**本项按「输出不可信」处理，不放行。**" % (n, exp))


def _read(p):
    if not os.path.exists(p):
        # 文件不在就按空内容处理：调用方一律是「有内容才校验」，空串自然跳过。
        # 分发包按设计不带 VERSION.md（沿革不随包），这里不能因此抛 FileNotFoundError
        # ——否则「装完即红」会从 history 换到这个路径上再来一次。
        return ""
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            with open(p, encoding=enc) as f:
                return f.read()
        except (UnicodeDecodeError, LookupError):
            continue
    with open(p, encoding="utf-8", errors="ignore") as f:
        return f.read()


def _read_skill(path):
    """读 SKILL.md，但**按「入口 + 完整规范」合并体**返回。

    为什么（2026-12-04 提速改造立）
    ----------------------------------------------------------------------------
    SKILL.md 已从 269 KB 的单体拆成「精简入口 + references/full-spec.md」。
    技能端只读入口（省 token），完整规范留在 references 里按节取用。

    但**门禁不能因此少守**。全部 190 处 SKILL 断言锁的是完整规范的正文原话
    （如「模式 1 · 逐条询问（默认）」「题号 k ＝ Qn+k」「步骤 0.4 法规库更新提醒」），
    这些原话随正文一起搬进了 full-spec.md。入口里当然不重复它们——
    重复一份就等于没拆（入口又会变胖），且两处失同步反而更糟。

    故这里把两者**合并成一份**再交给断言：
      · 断言看到的内容与拆分前**逐字相同**（full-spec.md 是正文的逐字副本）；
      · 190 处守卫**一条不改、一条不删**，判定结果与拆分前完全一致；
      · 入口自己引入的新增口径（若有）也一并参与断言，不会漏检。

    合并顺序刻意是「入口在前、完整规范在后」：入口是使用者与模型的主路径，
    排在前面时 `src.find(...)` 取到的是入口侧的位置；而正文逐字未改，
    完整规范里的位置与拆分前完全一致，**区间类断言（1.0.3～1.0.4 的 find 切片）
    在两段中都取到等价区间**。

    若 references/full-spec.md 不存在（未拆分的旧形态），退化为只读 SKILL.md，
    保证本函数对两种形态都成立。
    """
    entry = _read(path)
    spec = _read(os.path.join(os.path.dirname(path), "references", "full-spec.md"))
    if not spec:
        return entry
    return entry + "\n\n" + spec


def _read_doc(p, rel=None):
    """读文档；**若该文档是 SKILL.md，则读「入口 + 完整规范」合并体**。

    为什么要单独一层：门禁里大量断言是「扫一批文档找某个口径句」，
    其中 SKILL.md 的正文已搬进 references/full-spec.md。
    若这些断言只读入口，那些口径句会「查无此文」→ 误报删除；
    若只读完整规范，入口新增的口径又漏检。故按文档身份分流：
      · SKILL.md → 合并体（入口在前、完整规范在后）
      · 其它文档 → 原样读
    """
    if rel and os.path.basename(rel) == "SKILL.md":
        return _read_skill(p)
    if not rel and os.path.basename(p) == "SKILL.md":
        return _read_skill(p)
    return _read(p)


def _walk(base, exts):
    for r, d, fs in os.walk(base):
        d[:] = [x for x in d if x != "__pycache__"]
        for x in fs:
            if x.lower().endswith(exts):
                yield os.path.join(r, x)


def check_type_numbering():
    """交付物类型编号咬合守卫（v3.32.1 加）：三处 10 类清单必须同号同名。

    背景（事故留痕）：v3.27.0 重排编号（默认两类 1、2 置前）后，SKILL 第三节清单
    的 2/5 没跟上（2 写成批注版、5 写成报告），与 1.0.3 清单、make-docx.py 文件头、
    安装使用教程、提示词版全部相反；另有多处「4 批注版」「1、3 走原稿级修订」等
    旧编号残留。两处同题不同号，用户按哪处作答都有一半概率拿错件。
    守卫对三处清单各抽「编号 → 类型名」映射，互相比对——
    任何一处漂移（改名单没改号、互换两行只改一行）即红。
    """
    md = _read(os.path.join(ROOT, "scripts", "make-docx.py"))
    sk = _read_skill(os.path.join(ROOT, "SKILL.md"))
    if not md or not sk:
        return

    _A2N = {chr(65 + i): i + 1 for i in range(26)}

    def pairs(text, rx):
        """抽「编号 → 类型名」。脚本文件头用数字、文档用字母 A–J（v3.46.0 字母化后），
        两边都折成 1–10 再比对——比对的是**顺位是否同名**，不是字面是否同符。"""
        out = {}
        for n, name in re.findall(rx, text):
            n = _A2N[n.upper()] if n.upper() in _A2N else (int(n) if n.isdigit() else 0)
            if 1 <= n <= 10 and n not in out:
                out[n] = name
        return out

    # 真源①：make-docx.py 文件头清单（`1) 修订版（首选）  2) 审查意见报告 …`）
    src_engine = pairs(md, r"(\d{1,2})\)\s*(修订版|审查意见报告|清洁版|红线标记修订版|审查意见批注版|原文脱敏版|原文照录版|文件比对报告|新旧比对|模板版)")
    # 真源②：SKILL 1.0.3 开场清单第 8 题（`1 修订版（默认） ｜ 2 审查意见报告 …`）
    src_list = pairs(sk, r"([A-J])\s+(修订版|审查意见报告|清洁版|红线标记修订版|审查意见批注版|原文脱敏版|原文照录版|文件比对报告|新旧比对|模板版)")
    # 真源③：SKILL 第三节交付物清单（`2.  审查意见报告 —— …`）
    _m3 = re.search(r"```\s*\n(\s*【Qn · 交付物类型.*?)```", sk, re.S)
    src_sec = pairs(_m3.group(1), r"([A-J])\.\s+(修订版|审查意见报告|清洁版|红线标记修订版|审查意见批注版|原文脱敏版|原文照录版|文件比对报告|新旧比对|模板版)") if _m3 else {}

    if len(src_engine) != 10:
        err("类型编号咬合：make-docx.py 文件头清单只解析出 %d 类（应为 10 类）——清单被改形" % len(src_engine))
        return
    if len(src_list) != 10:
        err("类型编号咬合：SKILL 1.0.3 清单第 8 题只解析出 %d 类（应为 10 类）——清单被改形" % len(src_list))
        return
    if len(src_sec) != 10:
        err("类型编号咬合：SKILL 第三节交付物清单只解析出 %d 类（应为 10 类）——清单被改形" % len(src_sec))
        return
    for label, got in (("SKILL 1.0.3 清单", src_list), ("SKILL 第三节清单", src_sec)):
        diff = {n: (src_engine[n], got[n]) for n in sorted(src_engine) if got.get(n) != src_engine[n]}
        if diff:
            bad = "；".join("第%d类 真源=%s/该处=%s" % (n, a, b) for n, (a, b) in diff.items())
            err("类型编号咬合：%s 与 make-docx.py 文件头不一致（%s）——"
                "两处同题不同号，用户按号作答会拿错件" % (label, bad))
            return
    info("类型编号咬合：make-docx 文件头 ↔ SKILL 1.0.3 清单 ↔ SKILL 第三节清单，10 类同号同名")


def check_rules_mine_gate():
    """口径归纳入库闸门守卫（v3.47.3 加）：「未确认不写」必须是机械的，不是漂亮话。

    背景：v3.47.3 新增 rules-mine.py——AI 归纳口径、脚本守门，私密库写库
    必须经使用者逐条确认。这类「 consent gate 」最容易被后续改动悄悄拆掉：
    删一道判断、把默认改成自动入库、或让 preview 直接写库，都不会报错，
    但红线已经破了。守卫从两侧咬合：SKILL 侧的口径 + 脚本侧的实现判据。
    """
    sk = _read_skill(os.path.join(ROOT, "SKILL.md"))
    py = _read(os.path.join(ROOT, "scripts", "rules-mine.py"))
    if not sk or not py:
        err("口径入库守卫：SKILL.md 或 rules-mine.py 缺失——归纳建议入库链路不完整")
        return

    # ① SKILL 侧：第二十五节须存在且写明「未确认不写」铁律 + W 项入口
    if "## 二十五、口径归纳入库" not in sk:
        err("口径入库守卫：SKILL.md 缺第二十五节「口径归纳入库」——W 项无口径可依")
        return
    if "未确认不写" not in sk or "归纳 ≠ 入库" not in sk:
        err("口径入库守卫：第二十五节未写「未确认不写／归纳 ≠ 入库」铁律——"
            "使用者会被误导以为归纳即入库")
        return
    if not re.search(r"^W\. 口径归纳入库", sk, re.M):
        err("口径入库守卫：功能总菜单缺 W 项「口径归纳入库」入口")
        return

    # ② 脚本侧：六道闸门的关键判据必须还在（锚定代码，不只锚定文案）
    #   拆掉任一道——哪怕只删一个 if——这里当场报红。
    gates = [
        ("令牌必需", r"无令牌.*必须先跑 preview"),
        ("会话码校验", r"未含会话码"),
        ("同意词校验", r"无同意词"),
        ("空选校验", r"未选任何确认码"),
        ("确认码校验", r"未含所选确认码"),
        ("TOCTOU 防护", r"lib_sha|在预览后.*变更"),
        ("预览不写库", r"绝不写 private|不写 private"),
    ]
    for name, rx in gates:
        if not re.search(rx, py):
            err("口径入库守卫：rules-mine.py 的「%s」判据已消失——"
                "未确认不写的机械闸门被拆" % name)
            return

    # ③ preview 的令牌只落隔离目录，不得写进 private/（否则会被当规则加载或随包分发）
    if not re.search(r"DCR_MINED_DIR|~/.dcr-mined|\.dcr-mined", py):
        err("口径入库守卫：rules-mine.py 令牌目录未指向隔离目录——可能写进私有库或随包分发")
        return

    info("口径入库守卫：第二十五节＋W 入口齐备，rules-mine.py 六道闸门与隔离令牌目录均咬合")


def check_roster():
    """脚本名分对照表守卫：37 脚本全覆盖、名分合法、能力脚本有引擎落点。

    为什么补这条（引擎复盘轮）：scripts/ 下长期存在「有能力、有脚本、没名分」的
    游离脚本——brief/rev-humanize/rules-mine 用户看得见效果，却不在对外引擎表里；
    盘点时又容易被误判成「漏挂的引擎」。故立 ROSTER.md 给 37 个脚本逐一正名：
    引擎实现（有引擎号）／内部设施（刻意不进橱窗）。守卫确保它不漂移：
      ① ROSTER.md 在、脚本目录的 37 个 .py 全覆盖（既不漏记、也不记不存在的）；
      ② 第一区标了引擎号的脚本，其号须在引擎表 1..20 内（不许写出 21 号幽灵引擎）；
      ③ SECURITY.md 的 E2 档位计数与脚本 net-tier 自标一致（修「E2 2 个」笔误后机械守住）。
    """
    roster = os.path.join(HERE, "ROSTER.md")
    if not os.path.exists(roster):
        err("名分守卫：scripts/ROSTER.md 缺失——37 个脚本的名分无从查证")
        return
    txt = _read(roster)

    # ① 覆盖率：scripts/ 下每个 .py 都要在 ROSTER 里出现（正名），ROSTER 提到的 .py 也要真实存在
    actual = set()
    for fn in os.listdir(HERE):
        if fn.endswith(".py") and not fn.startswith("_"):
            actual.add(fn)
        elif fn.endswith(".py") and fn.startswith("_"):   # _config.py 也要在册
            actual.add(fn)
    mentioned = set(re.findall(r"`([\w-]+\.py)`", txt))
    missing = sorted(actual - mentioned)
    ghost = sorted(mentioned - actual)
    if missing:
        err("名分守卫：ROSTER.md 漏记脚本 %s——新脚本必须明确名分（引擎号或内部设施）"
            % "、".join(missing))
    if ghost:
        err("名分守卫：ROSTER.md 记了不存在的脚本 %s——名分表与目录漂移" % "、".join(ghost))
    if missing or ghost:
        return

    # ② 引擎号合法性：第一区表格里标的引擎号须落在 1..20（按引擎表行数取真值）
    eng_n = 0
    sk = _read_skill(os.path.join(ROOT, "SKILL.md"))
    in_tbl = False
    for ln in sk.splitlines():
        if ln.lstrip().startswith("|") and re.search(r"\|\s*#\s*\|.*引擎.*\|", ln):
            in_tbl = True
            continue
        if in_tbl and not ln.lstrip().startswith("|"):
            in_tbl = False
        if in_tbl and re.match(r"^\|\s*\d+\s*\|", ln):
            eng_n += 1
    bad_no = []
    for ln in txt.splitlines():
        if not re.match(r"^\|\s*`[\w-]+\.py`", ln):
            continue
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        if len(cells) < 2:
            continue
        col = cells[1]
        for num in re.findall(r"\d+", col):
            if not (1 <= int(num) <= eng_n):
                bad_no.append("%s→%s" % (cells[0], num))
    if bad_no:
        err("名分守卫：ROSTER.md 的引擎号超出 1..%d：%s——幽灵引擎号会误导维护"
            % (eng_n, "、".join(bad_no)))
        return

    # ③ E2 档位计数：SECURITY.md 的「E2 … N 个」须与脚本自标 E2 的实际个数一致
    e2_actual = 0
    for fn in actual:
        head = _read(os.path.join(HERE, fn))[:600]
        if re.search(r"net-tier:\s*E2", head):
            e2_actual += 1
    sec = _read(os.path.join(ROOT, "SECURITY.md"))
    declared = re.findall(r"E2[^。\n]{0,12}?(\d+)\s*个", sec)
    if declared and any(int(x) != e2_actual for x in declared):
        err("名分守卫：SECURITY.md 的 E2 档位声明 %s 与脚本自标实际 %d 个不一致"
            % (declared, e2_actual))
        return

    info("名分守卫：ROSTER.md 覆盖 %d 脚本、引擎号合法、E2 档位计数一致（%d 个）"
         % (len(actual), e2_actual))


def main():
    ap = argparse.ArgumentParser(description="文档合规审查助手AI合同 · 结构与环境自检（Python 版，替代 check.ps1）")
    ap.add_argument("--sign", action="store_true", help="生成/刷新脚本完整性指纹")
    ap.add_argument("--verify", action="store_true", help="仅校验脚本指纹")
    ap.add_argument("--strict", action="store_true", help="指纹不一致时视为错误")
    ap.add_argument("--clean", action="store_true", help="清理 __pycache__ / *.pyc 后继续自检")
    ap.add_argument("--quiet", action="store_true", help="只输出结论行")
    a = ap.parse_args()

    if a.clean:
        clean()

    if a.sign:
        sign()
        _report(a.quiet)
        return 0

    if not a.verify:
        check_required_files()
        check_assets()
        check_industries()
        check_deenterprise()
        check_rule_ids()
        check_id_group_whitelist()
        check_rule_baseline()
        check_disclaimer()
        check_note_order()
        check_batch_guidance()
        check_md_fences()
        check_header_no_version()
        check_rule_metadata()
        check_smoke_count()
        check_doc_number_caliber()
        _check_doc_consistency()
        check_type_numbering()
        check_rules_mine_gate()
        check_roster()
        _check_pseudo_controls()
        _check_menu_entries()
        check_compliance_scope()
        check_gb9704_report()
        check_no_replacement_char()
        check_brief_card()
        check_interaction_mode()
        check_revision_baseline()
        check_notice_red()
        check_placeholder_blue()
        check_revision_engine()
        check_quick_review()
        check_quick_read()
        check_brief_summary_gate()
        check_output_format_default()
        check_reviewer_three_asks()
        check_package_fields()
        check_naming_fields()
        check_platform_limit()
        check_sample_baseline()
        check_legal_db()
        check_legal_db_names_reachable()
        check_legal_catalog()
        check_update_notice()
        check_menu_triggers()
        check_legal_crosscheck()
        check_cite_alignment()
        check_freshness_engine()
        check_net_tiers()
        check_net_tier_consistency()
        check_security_matrix()
        check_tpl_engine()
        check_template_library()
        check_verify_engine()
        check_tier_requirement()
        check_format_matrix()
        check_html_online_guard()
        check_mindmap_single_source()
        check_ai_tells_rules()
        check_imbalance_engine()
        check_engine_implementations()
        check_reproducible_build()
        check_gitignore()
        check_skill_ext_lowercase()
        check_dual_axis()
        check_decision_rules()
        check_version_consistency()
        check_upload_conflict_guide()
        _check_questionnaire_libraries()
        check_manifest_version()
        check_update_source()
        check_config()
        check_hardcoded_paths()
        check_security()
    verify(strict=a.strict)
    return _report(a.quiet)


def _report(quiet):
    if not quiet:
        if INFOS:
            for m in INFOS:
                print("[i] " + m)
        if WARNS:
            for m in WARNS:
                print("[W] " + m)
    print("==== 校验结果 ====")
    if ERRS:
        for m in ERRS:
            print("[E] " + m)
        print("错误 %d 项，警告 %d 项 —— 未通过。" % (len(ERRS), len(WARNS)))
        return 1
    print("通过：结构 / 字段 / 头标 / 去企业化 / 规则ID / 免责声明 / 长文档分批 / 规则元数据 / 样例基线 / 版本一致性 / 出包字段 / 平台上限 / 配置 / 安全项 无错误（警告 %d 项，提示 %d 项）。"
          % (len(WARNS), len(INFOS)))
    return 0


if __name__ == "__main__":
    _sys.exit(main())
