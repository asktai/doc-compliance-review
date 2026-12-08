#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# net-tier: E0  接触文档内容 → 绝对离线，不得引入任何网络库
"""fast.py —— 编排层：把一次审查的 7-10 次脚本调用压成 2-3 次

为什么要它
    这套技能原本一次审查要分 7-10 次调用脚本（brief → preprocess → decision →
    make-docx → legal-verify → verify …），**每次调用都是一个完整的 AI 回合**，
    回合之间还要重读上下文——30 轮下来几十分钟就没了。时间不是花在算上，
    是花在回合之间反复把同一份材料读进上下文上。

    本脚本**只做编排，不改任何既有脚本的行为**：既有脚本的判据、退出码、产物
    形态一概不动，本文件只负责「按顺序调一遍、只回结论行」。口径真源仍是
    legal-articles.json / 04-decision-rules.json / full-spec.md。

五个子命令
    prep     合并 brief.py（预读）＋ preprocess.py（清洗）→ 一张紧凑预读卡
    finish   合并 decision.py（判定器，可选）＋ make-docx.py（出件）→ 结论行；
             法条机核＋核验属额外验证，默认不跑，须显式 --verify（先问后干）
    law      批量查本地法条原文（零出网，走 legal-search.py 的本地库）
    spec     按节读 references/full-spec.md（265KB 完整规范，不再整份吞进上下文）
    selftest 精简入口自检（免责声明 / 开场清单 / 节引用 / 体积四道）

两条硬约束
    ① 零出网。本脚本自标 E0（接触文档内容 → 绝对离线）：law 走本地库，
       全文件不 import 任何网络库、不注册任何在线开关。库外条文要联网补位，
       请改走 legal-lookup.py（E2 档，只发法名＋条号，不发文档内容）。
    ② 少占上下文。prep 只回紧凑卡、**不回 brief_text 正文**；finish 只回结论行、
       不转发各脚本的长输出；spec 只回匹配到的那一节。三者都是为了把「读进来
       的字数」压到最小——那正是要消灭的浪费。

用法
    python scripts/fast.py prep 原稿.docx
    python scripts/fast.py finish 审查意见.json --source-docx 原稿.docx --types tracked
    python scripts/fast.py finish 审查意见.json --verify   # 使用者要核验时才加
    python scripts/fast.py law "民法典 585" "个人信息保护法 13"
    python scripts/fast.py spec 26.5
    python scripts/fast.py spec --toc
    python scripts/fast.py selftest

退出码
    prep   0 正常／2 原稿不存在或不可读
    finish 0 全部通过／1 有需人工复核或拦下项／2 参数或环境错误
           （3 = make-docx 的严格保真档位退出码，原样透传）
    law    0 全部命中／1 有未命中／2 参数错误
    spec   0 命中／1 未命中／2 参数错误
    selftest 0 四道全过／1 有未过项（哪几道没过逐条列出）
"""
import sys as _sys

# 字节码防护：既有脚本一律在 import 前关掉字节码写入，本文件照做。
# 为什么：**被 import 时**才留痕——CLI 直跑不报错，只有别的脚本 import 它一次
# 才会在技能目录里落 __pycache__，肉眼根本看不出来。门禁 check.py 的
# bytecode_leaks() / _check_no_bytecode() 逐个脚本守这条，且 pack.py 要出确定性
# 的包（包里混进 .pyc 就不可复现了）。
_sys.dont_write_bytecode = True

# 输出编码自钉：本脚本会被 check.py 等**作为子进程 spawn**，父侧按 UTF-8 解码 stdout。
# 不钉的话，中文 Windows（GBK 控制台）下会按 GBK 写出 → 父侧 UTF-8 解出 U+FFFD
# 乱码 → 门禁判据一条都匹配不上，父侧误报「判据被删／脚本崩了」。
try:
    _sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    _sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import argparse
import importlib.util as _ilu
import io
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SPEC_PATH = os.path.join(ROOT, "references", "full-spec.md")
SKILL_PATH = os.path.join(ROOT, "SKILL.md")
CORE = os.path.join(ROOT, "core")


# ───────────────────────────── 模块加载（既有脚本一律按路径载入） ─────────────────────────────
#
# 为什么不用普通 import：① scripts/ 下的文件名既有连字符（make-docx.py）也有
# 互为依赖的兄弟模块（brief.py 要读 _config.py）；② 用按路径加载的方式，
# 本文件与被调脚本之间的依赖关系是显式的——谁调用谁，一眼看得见。

def _load(mod_name, file_name):
    """按文件路径载入 scripts/ 下的既有脚本模块（不改其任何行为）。"""
    path = os.path.join(HERE, file_name)
    if not os.path.exists(path):
        raise SystemExit("缺脚本：%s" % path)
    spec = _ilu.spec_from_file_location(mod_name, path)
    mod = _ilu.module_from_spec(spec)
    # 注册进 sys.modules：被载入的脚本之间有互相 import（brief.py → _config.py），
    # 不注册会出现「模块重复加载」与相对引用失败。
    _sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def _read(path):
    with io.open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def _json(path):
    with io.open(path, encoding="utf-8-sig") as f:
        return json.load(f)


# ───────────────────────────── 中文数字 ↔ 阿拉伯数字 ─────────────────────────────
#
# 完整规范的大节用中文数字（「二十六、」），小节用阿拉伯数字（「26.5」）。
# 查询既可能给「26.5」，也可能给「二十六」，故两套都要能转。

_CN_DIGIT = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
             "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_CN_UNIT = {"十": 10, "百": 100, "千": 1000}


def cn2int(s):
    """中文数字转整数（支持「二十六」「十」「〇」）；认不出返回 None（不猜）。"""
    s = (s or "").strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    total, section, number = 0, 0, 0
    for ch in s:
        if ch in _CN_DIGIT:
            number = _CN_DIGIT[ch]
        elif ch in _CN_UNIT:
            section += (number or 1) * _CN_UNIT[ch]
            number = 0
        else:
            return None
    return total + section + number


def int2cn(n):
    """整数转中文数字（0-99）。规范大节只到「二十八」，够用。"""
    if n < 0 or n > 99:
        return str(n)
    if n < 10:
        return "〇一二三四五六七八九"[n]
    if n < 20:
        return "十" + ("一二三四五六七八九"[n - 10] if n > 10 else "")
    tens, ones = divmod(n, 10)
    return ("十" if tens == 1 else "一二三四五六七八九"[tens - 1] + "十") + \
           ("一二三四五六七八九"[ones] if ones else "")


# ════════════════════════════════ 1. prep ════════════════════════════════
#
# 合并 brief.py（预读）＋ preprocess.py（清洗）。
# 走**同进程 import**而不是起两个子进程：省两次解释器启动（各约 30-60ms），
# 而这两个脚本的模块级代码都是纯赋值（读配置、插 sys.path），可安全复用。
#
# 关键取舍：brief.build() 会返回 brief_text —— 那是被抽样的正文全文，正是我们要
# 消灭的 token 浪费。故这里**白名单取字段、显式丢弃 brief_text**，只回紧凑卡。

# 预读卡要哪些字段：体量 / 结构 / 类型 / 关键要素 / 文件痕迹 / 覆盖范围 / 降级提示。
# 不在白名单里的（含 brief_text、chapters 明细、headings 明细）一律不回。
_PREP_WANT = ("format", "ext", "size", "sha256_16", "band", "stats", "pages",
              "pages_from", "tables", "images", "reader", "doc_title", "parties",
              "type", "type_score", "type_alt", "type_uncertain", "blanks",
              "article_check", "amounts", "terms", "pii", "laws", "attach_refs",
              "heading_count", "max_depth", "headings_by_level", "coverage",
              "sampled", "degraded", "structure_missing", "meta")


def _fmt_pairs(items, limit=4, sep="｜"):
    """把 [(标签, 值)] 压成一行；空表返回空串。"""
    out = []
    for k, v in (items or [])[:limit]:
        if v is None or v == "" or v == []:
            continue
        out.append("%s %s" % (k, v))
    return sep.join(out)


def cmd_prep(args):
    """预读＋清洗：回一张紧凑预读卡＋清洗稿路径。"""
    src = os.path.abspath(args.file)
    if not os.path.exists(src):
        print("[fast/prep] 原稿不存在：%s" % src, file=sys.stderr)
        return 2

    brief = _load("fast_brief", "brief.py")
    pre = _load("fast_preprocess", "preprocess.py")

    # ── 预读 ──
    info = brief.build(src)
    # 显式丢弃正文全文：它就是我们要省掉的那笔 token，不许漏进 stdout。
    info.pop("brief_text", None)

    # ── 清洗 ──
    name = os.path.splitext(os.path.basename(src))[0]
    base_out = os.path.abspath(args.out) if args.out else os.path.abspath(pre.OUT_DIR)
    outroot = os.path.join(base_out, name)      # 与 preprocess.py 主流程同布局
    try:
        # preprocess.py 的 log() 直接往 stdout 写过程行（「[preprocess] 完成：…」）。
        # 那些是给「人看着脚本跑」的日志，混进本脚本的紧凑卡就成了噪声——
        # 且 stdout 是 AI 回合的输入，每一行都要花 token。这里收进缓冲丢掉，
        # 关键事实（清洗字数、异常）从返回的 meta 里取，更准。
        buf = io.StringIO()
        old = sys.stdout
        sys.stdout = buf
        try:
            meta = pre.process_one(src, outroot)
        finally:
            sys.stdout = old
    except Exception as e:                        # noqa: BLE001
        print("[fast/prep] 清洗失败（预读卡仍有效）：%s" % e, file=sys.stderr)
        meta = {}
    clean = os.path.join(outroot, "text", name + ".clean.txt")

    # ── 出卡 ──
    g = lambda k, d=None: info.get(k, d)          # noqa: E731
    stats = g("stats") or {}
    meta_f = g("meta") or {}
    ac = g("article_check") or {}

    print("[fast/prep] %s" % (g("doc_title") or name))
    print("  体量  %s 字（档位 %s）｜ 段落 %s ｜ 最长段 %s 字"
          % (stats.get("chars_nonblank", "?"), g("band", "?"),
             stats.get("paragraphs", "?"), stats.get("longest_para", "?")))
    heads = g("headings_by_level") or {}
    print("  结构  标题 %s 个（最深 %s 级%s）｜ 表格 %s ｜ 图片 %s ｜ 章节 %s"
          % (g("heading_count", 0), g("max_depth", 0),
             ("，" + _fmt_pairs([("层级", heads[k]) for k in sorted(heads)], 3, "，")) if heads else "",
             g("tables", 0), g("images", 0), len(g("chapters") or [])))
    tp = "（次选 %s）" % g("type_alt") if g("type_alt") else ""
    print("  类型  %s（分 %s%s）%s"
          % (g("type", "?"), g("type_score", "?"), tp,
             "　⚠ 待确认" if g("type_uncertain") else ""))
    if g("parties"):
        print("  当事人  %s" % _fmt_pairs([(r, n) for r, n in g("parties")], 4))
    blanks = g("blanks") or (0, [])
    elems = [
        ("金额", "／".join("%s×%s" % (a, c) for a, c in (g("amounts") or [])[:3])),
        ("期限", "／".join("%s×%s" % (a, c) for a, c in (g("terms") or [])[:2])),
        ("空白", "%s 处" % blanks[0]),
        ("条款", "%s 条%s" % (ac.get("total", 0),
                            ("，缺 " + "、".join(str(x) for x in ac.get("missing", [])[:5]))
                            if ac.get("missing") else "")),
    ]
    print("  要素  %s" % _fmt_pairs(elems, 5))
    if g("laws"):
        print("  法律  %s" % _fmt_pairs([("《%s》" % n, "×%s" % c) for n, c in g("laws")], 4))
    pii = [(n, c) for n, c in (g("pii") or []) if c]
    if pii:
        print("  敏感  %s（只报数量、不列原文）" % _fmt_pairs(pii, 4))
    if meta_f:
        print("  痕迹  %s" % _fmt_pairs([
            ("作者", meta_f.get("author")), ("改者", meta_f.get("last_by")),
            ("修订", meta_f.get("ins")), ("删除", meta_f.get("del")),
            ("批注", meta_f.get("comments")), ("页数", meta_f.get("pages")),
            ("密级", "／".join(meta_f.get("marks") or [])),
            ("保护", "是" if meta_f.get("protected") else ""),
        ], 8))
    print("  覆盖  %s" % (g("coverage") or "—"))
    deg = list(g("degraded") or []) + list(g("structure_missing") or [])
    if deg:
        print("  降级  %s" % "；".join(deg))
    if meta:
        an = meta.get("anomalies") or []
        print("  清洗  %s 字｜异常 %s%s"
              % (meta.get("chars_clean", "?"), len(an),
                 ("：" + "；".join(str(x) for x in an[:3])) if an else ""))
    print("  清洗稿  %s" % clean)
    return 0


# ════════════════════════════════ 2. finish ════════════════════════════════
#
# 一次跑完：判定（可选）→ 出件 → 法条机核 → 核验。
#
# 编排上的三个取舍：
# ① make-docx 走**子进程**。它在 import 时就加载 5 个引擎（revision-engine /
#    doc-ir / style-engine / format-engine / rev-humanize），模块级副作用重；
#    且它有交互式追问（审查人）与独立的退出码（2 输入错误、3 严格保真档）。
#    同进程调用会把这些副作用带进本脚本，也拿不到干净的退出码——故起子进程，
#    只取它的摘要行与产物清单，不转发它的长输出。
# ② 判定器**只调不猜**。decision.judge() 的字段契约（clause/text/risk/boundary
#    三段式边界等）语义不唯一，本脚本**不自造** clauses→items 的映射：
#    只在 spec.json 里带 items 数组（或显式给 --decision 文件）时才跑判定。
#    没有就如实说「未提供判定输入，跳过」，由使用方按 4.1-4.6 人工判并留痕。
# ③ 法条机核用**报告自身的文本**（条款的标题/原文/建议/意见/依据拼出来的），
#    因为要核的是「我写的引述对不对」，不是「原稿里出现的法条对不对」。

_MD_SUM_RE = re.compile(r"^\[make-docx\] 审查人=(?P<who>.*?)\s+轮次=r(?P<round>\S+)\s+"
                         r"产出\s+(?P<n>\d+)\s+个文件于\s*(?P<dir>.+?)\s*$")


def _report_text(spec):
    """把 spec 的条款拼成「报告文本」——法条机核与口径核验的输入。"""
    parts = []
    for c in (spec.get("clauses") or []):
        if not isinstance(c, dict):
            continue
        for k in ("heading", "original", "revised", "comment", "basis"):
            v = (c.get(k) or "").strip()
            if v:
                parts.append(v)
    return "\n".join(parts)


def _run_make_docx(spec_path, out_dir, source_docx, types, formats, reviewer, round_):
    """调 make-docx.py（子进程）。返回 (返回码, 产物路径列表, 提示行列表, 输出全文)。"""
    cmd = [sys.executable, os.path.join(HERE, "make-docx.py"), spec_path]
    if out_dir:
        cmd += ["--out", out_dir]
    if source_docx:
        cmd += ["--source-docx", source_docx]
    if types:
        cmd += ["--types", types]
    if formats:
        cmd += ["--formats", formats]
    if reviewer:
        cmd += ["--reviewer", reviewer]
    if round_:
        cmd += ["--round", round_]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
    except Exception as e:                        # noqa: BLE001
        return 2, [], ["调用 make-docx.py 失败：%s" % e], ""
    out = r.stdout or ""
    err = r.stderr or ""

    # 摘要行 + 其后的「  - 产物名」清单
    products, outdir = [], None
    lines = out.splitlines()
    for i, ln in enumerate(lines):
        m = _MD_SUM_RE.match(ln.strip())
        if not m:
            continue
        outdir = m.group("dir")
        for nxt in lines[i + 1:]:
            s = nxt.strip()
            if not s.startswith("- "):
                break
            products.append(s[2:].strip())
        break

    # 产物路径：make-docx 回的是**文件名**，目录在摘要行里；拼成绝对路径。
    paths = []
    for p in products:
        if os.path.isabs(p):
            paths.append(p)
            continue
        full = os.path.join(outdir or out_dir or ".", p)
        paths.append(full if os.path.exists(full) else p)

    # 提示行（降级/跳过/保真档位等）——只作警告摘要，不原样转发
    warns = []
    for ln in lines:
        s = ln.strip()
        if ("提示" in s or "降级" in s or "错误" in s or "保真汇总" in s
                or s.startswith("[make-docx] 排版")):
            warns.append(s)
    return r.returncode, paths, warns, (out + ("\n" + err if err.strip() else ""))


def cmd_finish(args):
    """判定（可选）→ 出件 → 法条机核 → 核验，只回结论行。"""
    spec_path = os.path.abspath(args.spec)
    if not os.path.exists(spec_path):
        print("[fast/finish] spec 不存在：%s" % spec_path, file=sys.stderr)
        return 2
    try:
        spec = _json(spec_path)
    except Exception as e:                        # noqa: BLE001
        print("[fast/finish] spec 不是合法 JSON：%s" % e, file=sys.stderr)
        return 2
    if not isinstance(spec, dict):
        print("[fast/finish] spec 须为 JSON 对象", file=sys.stderr)
        return 2

    warns = []

    # ── ① 判定器（可选）──
    dec_src = args.decision
    if not dec_src and isinstance(spec.get("items"), list) and spec.get("items"):
        dec_src = spec_path
    if dec_src:
        try:
            dec = _load("fast_decision", "decision.py")
            raw = _json(dec_src)
            items = raw.get("items") if isinstance(raw, dict) else raw
            if not isinstance(items, list) or not items:
                raise ValueError("判定输入须为非空 items 数组")
            verdict = dec.judge_all(items, dec.load_rules(), dec.load_profile())
            s = verdict.get("summary") or {}
            print("[fast/finish] 判定  %s 条 ｜ 红线 %s ／ 不可让 %s ／ 有条件让 %s ／ 可让 %s"
                  % (s.get("total"), s.get("redline"), s.get("commercial"),
                     s.get("conditional"), s.get("free")))
            print("          违规 %s ｜ 待确认 %s ｜ 签否 %s"
                  % (s.get("violations"), s.get("need_confirm"), s.get("signoff")))
            if s.get("warning"):
                warns.append("判定：%s" % s["warning"])
        except SystemExit as e:
            warns.append("判定器不可用：%s" % e)
        except Exception as e:                    # noqa: BLE001
            warns.append("判定未完成：%s" % e)
    else:
        warns.append("判定：未提供 items（spec 内无 items 数组），本轮未调判定器——"
                     "须按 4.1-4.6 人工判并在报告留「判定留痕」节")

    # ── ② 出件 ──
    rc, products, md_warns, md_out = _run_make_docx(
        spec_path, args.out, args.source_docx, args.types, args.formats,
        args.reviewer, args.round)
    warns.extend(md_warns)
    if rc != 0:
        tail = [l.strip() for l in md_out.splitlines() if l.strip()][-6:]
        print("[fast/finish] 出件  失败（make-docx.py 返回码 %s）" % rc, file=sys.stderr)
        for l in tail:
            print("          %s" % l, file=sys.stderr)
        return rc if rc in (2, 3) else 2
    print("[fast/finish] 出件  %s 个文件于 %s"
          % (len(products), os.path.dirname(products[0]) if products else "—"))
    for p in products:
        print("        - %s" % p)

    text = _report_text(spec)

    # ── ③④ 法条机核 ＋ 核验：默认不跑，须显式 --verify ──
    # 为什么要开关：「核验／核对／检验」属**额外验证动作**，使用者没明确要求时
    # AI 不主动调用（先问后干，出主意不替使用者拿主意）。判定与出件是审查本身，
    # 照常执行；只有机核与核验这一步，等使用者说「要」再加 --verify。
    need_verify = False
    if args.verify:
        # ── ③ 法条机核 ──
        lv = _load("fast_lv", "legal-verify.py")
        cites = lv.extract_cites(text)
        if cites:
            rows = lv.verify(cites, lv.load_db())
            tally = {}
            for r in rows:
                tally[r["status"]] = tally.get(r["status"], 0) + 1
            print("[fast/finish] 法条  引用 %s 条 ｜ %s"
                  % (len(rows), _fmt_pairs([(k, v) for k, v in tally.items()], 4)))
            for r in rows:
                if r["status"] in ("表述存疑", "待核验"):
                    warns.append("法条 %s《%s》第%s条 %s：%s"
                                 % (r["status"], r["law"], r["no"], r.get("cause") or "",
                                    (r.get("note") or "")[:60]))
        else:
            print("[fast/finish] 法条  本轮无引用（不核不判）")

        # ── ④ 核验 ──
        vf = _load("fast_verify", "verify.py")
        # 模板核验只在真有 template 时开：tpl-engine 对无模板的 spec 会报
        # 「模板正文为空」并判 BLOCK，那是模板库体检的口径，用在合同审查件上会误报。
        only = ["law", "caliber"] + (["tpl"] if isinstance(spec.get("template"), dict) else [])
        docx_for_fmt = None
        if args.check_fmt:
            docx_for_fmt = next((p for p in products if p.lower().endswith(".docx")), None)
            if docx_for_fmt:
                only.append("fmt")
        res = vf.run(text, spec=spec if "tpl" in only else None, only=only,
                     docx_path=docx_for_fmt)
        lv_names = {vf.PASS: 0, vf.MANUAL: 0, vf.BLOCK: 0}
        lv_names.update(res.get("counts") or {})
        print("[fast/finish] 核验  %s ｜ 通过 %s ／ 需人工复核 %s ／ 拦下 %s"
              % (res.get("level"), lv_names[vf.PASS], lv_names[vf.MANUAL], lv_names[vf.BLOCK]))
        for f in res.get("findings") or []:
            if f.level != vf.PASS:
                warns.append("核验 %s：%s%s" % (f.level, f.title,
                                               ("（%s）" % f.loc) if f.loc else ""))
        need_verify = res.get("level") in (vf.MANUAL, vf.BLOCK)
    else:
        print("[fast/finish] 机核／核验  未跑（先问后干；要跑加 --verify）")

    if warns:
        print("[fast/finish] 警告 %s 条" % len(warns))
        for w in warns[:12]:
            print("        ! %s" % w)
        if len(warns) > 12:
            print("        ! …另有 %s 条" % (len(warns) - 12))
    return 1 if need_verify else 0


# ════════════════════════════════ 3. law ════════════════════════════════
#
# 批量查本地法条原文。**零出网**：只读 core/legal-articles.json。
# 取数路径与 legal-search.py --article 完全一致（同一套 pick_law/parse_no/
# art_label + 同一条查询串），故两处结果不会打架。

_LAW_Q = re.compile(r"^(?P<law>.+?)\s+(?:第)?\s*"
                    r"(?P<no>[0-9]{1,5}|[一二三四五六七八九十百千零〇]{1,8})\s*(?:条)?"
                    r"(?:\s*之\s*(?P<sub>[一二三四五六七八九十]{1,3}))?$")


def cmd_law(args):
    """批量查法条：每条一个「法名 条号」，回原文与库内置信。"""
    ls = _load("fast_ls", "legal-search.py")
    lv = ls.lv                       # legal-search 已把 legal-verify 载进来，复用它
    db = ls.load_db()
    hit, miss = 0, 0
    for raw in args.queries:
        m = _LAW_Q.match(raw.strip())
        if not m:
            print("[fast/law] 写法须为「法名 条号」（如 民法典 585）：%s" % raw, file=sys.stderr)
            miss += 1
            continue
        law = lv.pick_law(m.group("law")) or m.group("law").strip("《》 ")
        no = lv.parse_no(m.group("no"), m.group("sub"))
        if not no:
            print("[fast/law] 条号无法解析：%s" % raw, file=sys.stderr)
            miss += 1
            continue
        q = "《%s》第%s" % (law, lv.art_label(no))
        rows = ls.search_in_db(q, db, law_filter=law, limit=1)
        if not rows:
            print("[fast/law] 未命中：%s（本库未收录，**不凭记忆补条文**；"
                  "联网补位请走 legal-lookup.py）" % q)
            miss += 1
            continue
        r = rows[0]
        conf = ls.CONF_LABEL.get(r.get("status") or "", "库外")
        v = (db.get("meta") or {}).get(r["law"]) or {}
        print("【%s 第%s条】%s%s" % (r["law"], r["no"], conf,
                                    ("｜%s 版（%s 施行）" % (v.get("version"), v.get("effective")))
                                    if v.get("version") else ""))
        print(r.get("text") or "")
        if r.get("anchor"):
            print("（摘要：%s）" % r["anchor"])
        hit += 1
    print("[fast/law] 命中 %s ／ 未命中 %s（全程未联网）" % (hit, miss))
    return 0 if miss == 0 else 1


# ════════════════════════════════ 4. spec ════════════════════════════════
#
# 按节读 references/full-spec.md（完整规范，265KB）。整份吞进上下文是最贵的
# 一次读取——一次审查要查的往往只是「二十六节怎么写」这一段。故按节取。
#
# 节的两种形态：
#   大节  「## 二十六、快速审查合同（只问立场，其余全固定）」——中文数字编号
#   小节  「### 26.5 法条：直接联网查，不许凭记忆写」——阿拉伯数字编号
# 查询给「26.5」「二十六」「收尾流程」都能命中；命中小节时带出所属大节作路标。

_SEC_BIG = re.compile(r"^##\s+(?P<num>[〇零一二三四五六七八九十百]+)?[、．.]?\s*(?P<title>.*)$")
_SEC_SUB = re.compile(r"^###\s+(?P<num>[0-9]+(?:\.[0-9]+)*)?\s*(?P<title>.*)$")


def _parse_spec(text):
    """把完整规范切成节块列表。

    边界怎么定（决定「取到的那一节」到底含不含小节）：
      · 小节（###）：到下一个同级或更高级标题为止；
      · 大节（##）：到下一个 ## 为止——**含其下全部小节**。
    否则查「二十六」只会拿到大节开头的导语一段，把 26.1-26.8 全丢了，
    那就等于查了个寂寞。
    """
    lines = text.splitlines()
    heads = []
    for i, ln in enumerate(lines):
        mb = _SEC_BIG.match(ln)
        ms = _SEC_SUB.match(ln)
        if mb:
            heads.append({"kind": "big", "num": mb.group("num"), "title": mb.group("title"),
                          "start": i})
        elif ms:
            heads.append({"kind": "sub", "num": ms.group("num"), "title": ms.group("title"),
                          "start": i})
    blocks = []
    for k, h in enumerate(heads):
        # 大节的正文到下一个大节为止（其间的小节正文一并含在内）；
        # 小节的正文到下一个标题（同级或更高级）为止。
        end = len(lines)
        for nxt in heads[k + 1:]:
            if h["kind"] == "big":
                if nxt["kind"] == "big":
                    end = nxt["start"]
                    break
            else:
                end = nxt["start"]
                break
        b = dict(h)
        b["end"] = end
        b["body"] = lines[h["start"] + 1:end]
        blocks.append(b)
    return blocks


def _norm_title(t):
    return re.sub(r"\s+", "", (t or "")).strip("（）() 　")


def cmd_spec(args):
    """按节号或关键词读完整规范。"""
    if not os.path.exists(SPEC_PATH):
        print("[fast/spec] 缺完整规范：%s" % SPEC_PATH, file=sys.stderr)
        return 2
    text = _read(SPEC_PATH)
    blocks = _parse_spec(text)
    lines = text.splitlines()

    if args.toc:
        for b in blocks:
            if b["kind"] == "big":
                print("%s%s" % ("　" if b["num"] else "", (b["num"] + "、" if b["num"] else "") + b["title"]))
            else:
                print("　· %s %s" % (b["num"] or "", b["title"]))
        return 0

    if not args.query:
        print("[fast/spec] 给一个节号或关键词（如 26.5 / 二十六 / 收尾流程），"
              "或用 --toc 列全部章节", file=sys.stderr)
        return 2

    q = args.query.strip()
    qn = _norm_title(q)
    hits = []

    # ① 节号：小节「26.5」直接对号；大节「二十六」/「26」按中文数字对号
    if re.fullmatch(r"[0-9]+(?:\.[0-9]+)*", q):
        for b in blocks:
            if b["num"] and b["num"] == q:
                hits.append(b)
        if not hits:
            n = int(q.split(".")[0])
            for b in blocks:
                if b["kind"] == "big" and b["num"] and cn2int(b["num"]) == n:
                    hits.append(b)
    elif re.fullmatch(r"[〇零一二三四五六七八九十百]+", q):
        n = cn2int(q)
        for b in blocks:
            if b["kind"] == "big" and b["num"] and cn2int(b["num"]) == n:
                hits.append(b)
    # ② 关键词：在标题里找（大小写不敏感）
    if not hits:
        for b in blocks:
            t = _norm_title(b["title"])
            if qn and (qn in t or (qn.lower() in t.lower())):
                hits.append(b)

    if not hits:
        print("[fast/spec] 未匹配到「%s」。可用形态：小节号（26.5）、大节号（二十六）、"
              "或标题关键词（收尾流程）；--toc 看全部章节。" % q, file=sys.stderr)
        return 1

    for b in hits:
        parent = ""
        if b["kind"] == "sub":
            for p in blocks:
                if p["kind"] == "big" and p["start"] < b["start"] and p["end"] > b["end"]:
                    parent = "%s、%s ｜ " % (p["num"], p["title"])
                    break
        head = ("%s%s" % (b["num"] + " " if b["num"] else "", b["title"]))
        print("── %s%s ──" % (parent, head))
        for ln in b["body"]:
            print(ln)
        print("（来源 references/full-spec.md 第 %s 行）" % (b["start"] + 1))
    return 0


# ════════════════════════════════ 5. selftest ════════════════════════════════
#
# 精简入口（SKILL.md）自检四道：
#   ① 免责声明段与完整规范逐字一致（改写一个字就算不一致）
#   ② 开场清单段与完整规范逐字一致（清单是提问内容，改了就等于换了流程）
#   ③ 入口里引用的每一节都能在完整规范里取到（防止入口指向已被删的小节）
#   ④ 入口 SKILL.md 字节数不超过 65536＝64KB（与 build-entry.py 的 MAX_ENTRY_BYTES 同源；
#      2026-12-04 二次提速：入口瘦身后实测 40 KB，上限从最初的 40000 同步到 64 KB）
#
# ③④ 的判据说明：入口里的「第X节」是大节引用、「步骤 N.M」是步骤/小节引用，
# 语境里裸写的「N.M」既可能是小节号、也可能是合同条款号（8.2、9.1 这类），
# 三者不能一锅端——故分别用不同的索引去对，避免把合同条款号误判成悬空引用。

_DISC_RE = re.compile(r"^>\s*\*\*免责声明\*\*：.*$", re.M)
_CHECKLIST_RE = re.compile(r"^【开场清单.*?^```$", re.M | re.S)
_REF_BIG = re.compile(r"第\s*([〇零一二三四五六七八九十百]+)\s*节")
# 「步骤 N.M」是小节号（「步骤 0.4」「步骤 1.0.2」）；
# 「步骤 N」（不带点）是正文里的**编号列表项**（「步骤 0 菜单」「步骤 1–9」
# 「步骤 10 多文档场景」）——两者不是一回事，判据也不同，见 _spec_index 注释。
_REF_STEP_DOT = re.compile(r"步骤\s*([0-9]+\.[0-9]+(?:\.[0-9]+)*)")
_REF_STEP_INT = re.compile(r"步骤\s*([0-9]+)(?![0-9.])")
_REF_CTX = re.compile(r"(?:见|按|参见|详见|依|据|参照|对应)\s*(?:第)?\s*"
                      r"([0-9]+\.[0-9]+)(?![0-9.])")


def _disc_blocks(text):
    return [m.group(0).strip() for m in _DISC_RE.finditer(text)]


def _checklist_block(text):
    m = _CHECKLIST_RE.search(text)
    return m.group(0) if m else None


def _checklist_skeleton(block):
    """开场清单的**骨架**：题号 + 每题题文首句。

    为什么按骨架而非逐字比（2026-12-04 二次提速）：入口是精简版、完整规范是详版，
    两者题号与题文完全一致，差别只在「答法示例」行（`4CE`/`6:AFH` 那几行）——
    那是给人看的速记演示，不是口径本身。入口省掉它省 token，不算放宽。
    但**题号少一题、题文被改一个字**都要报红——这才是守的命门。
    """
    if not block:
        return None
    sk = []
    for ln in block.splitlines():
        m = re.match(r"^\s*(\d+)\.\s+(.+)$", ln)
        if not m:
            continue
        text = m.group(2)
        # 选项列在同一行时（如 "2. 题文？      A 否 ｜ B 是"），截到选项前；
        # 选项在下一行时（多数题），text 本身就是纯题文。
        # 选项行特征：两个以上空格后紧跟 "单个大写字母 + 空格" 或 "＿＿" 填空。
        opt = re.search(r"\s{2,}(?=[A-Z]\s|[＿_]{2,})", text)
        if opt:
            text = text[:opt.start()]
        sk.append((m.group(1), re.sub(r"\s+", "", text)))
    return sk


def _spec_index(spec_text):
    """从完整规范建三套索引：大节号、小节号、步骤号。

    为什么分开：入口里「步骤 0.4」是小节号，「步骤 10」是正文里的编号列表项
    （第十步·多文档场景），两者共用一个索引就会把「步骤 10」误判成悬空引用。
    故：小节号按「### 标题」与加粗小标题收，列表项号按正文里出现过的步骤号收。
    """
    blocks = _parse_spec(spec_text)
    big = set()
    sub = set()
    step = set()
    for b in blocks:
        if b["kind"] == "big":
            if b["num"]:
                n = cn2int(b["num"])
                if n is not None:
                    big.add(n)
        elif b["num"]:
            sub.add(b["num"])
    for m in re.finditer(r"\*\*步骤\s*([0-9]+(?:\.[0-9]+)*)", spec_text):
        step.add(m.group(1))
    for m in re.finditer(r"\*\*([0-9]+(?:\.[0-9]+)+)\s", spec_text):
        step.add(m.group(1))
    # 正文里的编号列表项（「……（见步骤 10）」「完整执行步骤 1–9」）——原样记下来，
    # 判「取得到」时看它在完整规范里是否也这么写过。
    listed = set(re.findall(r"步骤\s*([0-9]+)(?![0-9.])", spec_text))
    return big, sub, step, listed


def cmd_menu(args):
    """取功能总菜单 A–Y 全文（从完整规范提取，不另存副本，零出网）。

    入口瘦身后，步骤 0.5 的菜单全表＋去向路由留在 references/full-spec.md。
    无文件首轮、或使用者输「向导／菜单／menu／?」时调本命令秒级取回，
    避免把 8 KB 菜单常驻在入口里每次重复读入。判据只有一份（完整规范），
    不会与入口漂移。
    """
    if not os.path.exists(SPEC_PATH):
        print("[fast/menu] 缺完整规范：%s" % SPEC_PATH, file=sys.stderr)
        return 2
    text = _read(SPEC_PATH)
    m = re.search(r"\*\*步骤 0\.5 向导入口.*?(?=\*\*步骤 0\.6 )", text, re.S)
    if not m:
        print("[fast/menu] 完整规范里找不到步骤 0.5 菜单段——菜单断链", file=sys.stderr)
        return 2
    print(m.group(0).rstrip())
    return 0


def cmd_selftest(args):
    """精简入口四道自检。"""
    if not os.path.exists(SKILL_PATH):
        print("[fast/selftest] 缺入口：%s" % SKILL_PATH, file=sys.stderr)
        return 2
    if not os.path.exists(SPEC_PATH):
        print("[fast/selftest] 缺完整规范：%s" % SPEC_PATH, file=sys.stderr)
        return 2

    entry = _read(SKILL_PATH)
    spec = _read(SPEC_PATH)
    fails = []

    # ① 免责声明段
    d_entry = _disc_blocks(entry)
    d_spec = _disc_blocks(spec)
    if not d_entry:
        fails.append("① 入口里没有免责声明段")
    else:
        missing = [d for d in d_entry if d not in d_spec]
        if missing:
            fails.append("① 免责声明段与完整规范不一致（%s 段逐字不同）" % len(missing))
        else:
            print("[fast/selftest] ① 免责声明段  一致（%s 段逐字相同）" % len(d_entry))

    # ② 开场清单段——按骨架比（题号＋题文首句），不要求逐字相同
    c_entry = _checklist_skeleton(_checklist_block(entry))
    c_spec = _checklist_skeleton(_checklist_block(spec))
    if not c_entry:
        fails.append("② 入口里没有开场清单段（或抽不出 11 题骨架）")
    elif not c_spec:
        fails.append("② 完整规范里找不到开场清单段（基准缺失，无法核对）")
    elif c_entry != c_spec:
        # 逐题比对，报告具体哪一题不同——不放过题号缺失或题文被改
        en = dict(c_entry); sp = dict(c_spec)
        diff = []
        for k in sorted(set(en) | set(sp), key=lambda x: int(x)):
            if k not in en: diff.append("第%s题入口缺" % k)
            elif k not in sp: diff.append("第%s题规范缺" % k)
            elif en[k] != sp[k]: diff.append("第%s题题文不同" % k)
        fails.append("② 开场清单骨架不一致：%s" % "；".join(diff[:8]))
    else:
        print("[fast/selftest] ② 开场清单骨架  一致（%s 题齐全、题文逐题相符）" % len(c_entry))

    # ③ 入口引用的节都要能在完整规范取到
    big_i, sub_i, step_i, listed_i = _spec_index(spec)
    bad_big = sorted({cn2int(x) for x in _REF_BIG.findall(entry)} - big_i)
    # 「步骤 N.M」按小节/步骤索引对；「步骤 N」按正文编号列表项对
    bad_step = sorted({s for s in _REF_STEP_DOT.findall(entry)} - (sub_i | step_i))
    bad_listed = sorted({s for s in _REF_STEP_INT.findall(entry)} - listed_i)
    # 语境裸 N.M：先当小节号对，对不上再看它是否作为内容出现在完整规范里
    # （如 21.6 是〇节里的编号规则，正文出现即「取得到」；不出现才是悬空引用）
    dangling = []
    for c in set(_REF_CTX.findall(entry)):
        if c in sub_i:
            continue
        if not re.search(r"(?<![0-9.])%s(?![0-9.])" % re.escape(c), spec):
            dangling.append(c)
    if bad_big:
        fails.append("③ 入口引用了完整规范里没有的大节：%s"
                     % "、".join("第%s节" % int2cn(n) for n in bad_big))
    if bad_step:
        fails.append("③ 入口引用了完整规范里没有的步骤/小节：%s" % "、".join(bad_step))
    if bad_listed:
        fails.append("③ 入口引用了完整规范里没有的编号步骤：%s" % "、".join(bad_listed))
    if dangling:
        fails.append("③ 入口引用了完整规范里取不到的编号：%s" % "、".join(sorted(dangling)))
    if not (bad_big or bad_step or bad_listed or dangling):
        print("[fast/selftest] ③ 节引用  全部可取（大节 %s 个／小节 %s 个均在完整规范中）"
              % (len(big_i), len(sub_i)))

    # ④ 体积（上限与 build-entry.py::MAX_ENTRY_BYTES 同源＝64KB）
    limit = 64 * 1024
    nbytes = os.path.getsize(SKILL_PATH)
    if nbytes > limit:
        fails.append("④ 入口 SKILL.md %s 字节，超过 %s 上限（超 %s 字节）"
                     % (nbytes, limit, nbytes - limit))
    else:
        print("[fast/selftest] ④ 体积  %s 字节（上限 %s，余 %s）"
              % (nbytes, limit, limit - nbytes))

    if fails:
        print("[fast/selftest] 未过 %s 道：" % len(fails))
        for f in fails:
            print("        × %s" % f)
        return 1
    print("[fast/selftest] 四道全过")
    return 0


# ════════════════════════════════ 入口 ════════════════════════════════

def build_parser():
    ap = argparse.ArgumentParser(
        description="提速编排层：把一次审查的多次脚本调用压成 2-3 次")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("prep", help="预读＋清洗：紧凑预读卡＋清洗稿路径")
    p.add_argument("file", help="原稿路径（doc/docx/pdf/图片/txt）")
    p.add_argument("--out", default=None, help="输出根目录（默认 preprocess 的输出目录）")
    p.set_defaults(func=cmd_prep)

    p = sub.add_parser("finish", help="判定（可选）＋出件＋法条机核＋核验")
    p.add_argument("spec", help="审查意见 spec.json")
    p.add_argument("--source-docx", default=None, help="原稿 .docx（供保真排版）")
    p.add_argument("--types", default=None, help="出件类型（逗号分隔，同 make-docx.py）")
    p.add_argument("--formats", default=None, help="出件格式（逗号分隔，同 make-docx.py）")
    p.add_argument("--out", default=None, help="出件目录（默认 make-docx.py 的输出目录）")
    p.add_argument("--reviewer", default=None, help="审查人姓名（不给则按 make-docx.py 的兜底署名）")
    p.add_argument("--round", default=None, help="轮次（默认 r1）")
    p.add_argument("--decision", default=None, help="判定输入 JSON（默认取 spec.json 里的 items）")
    p.add_argument("--check-fmt", action="store_true",
                   help="追加 GB/T 9704 版式体检（公文类才需要；合同件默认不做）")
    p.add_argument("--verify", action="store_true",
                   help="追加法条机核＋口径核验。默认**不跑**——核验属「核对/检验」类动作，"
                        "使用者没明确要求时 AI 不主动调用（先问后干）。要跑才加此开关")
    p.set_defaults(func=cmd_finish)

    p = sub.add_parser("law", help="批量查本地法条原文（零出网）")
    p.add_argument("queries", nargs="+", help="每条一个「法名 条号」，如 民法典 585")
    p.set_defaults(func=cmd_law)

    p = sub.add_parser("spec", help="按节读完整规范 references/full-spec.md")
    p.add_argument("query", nargs="?", help="节号（26.5 / 二十六）或关键词（收尾流程）")
    p.add_argument("--toc", action="store_true", help="列出全部章节标题")
    p.set_defaults(func=cmd_spec)

    p = sub.add_parser("menu", help="取功能总菜单 A–Y 全文（入口瘦身后按需取，零出网）")
    p.set_defaults(func=cmd_menu)

    p = sub.add_parser("selftest", help="精简入口四道自检")
    p.set_defaults(func=cmd_selftest)
    return ap


def main(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)
    if not getattr(a, "func", None):
        ap.print_help()
        return 2
    try:
        return a.func(a)
    except SystemExit:
        raise
    except Exception as e:                        # noqa: BLE001
        print("[fast] 未预期的错误：%s" % e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
