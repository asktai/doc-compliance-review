#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# net-tier: E0  开发侧同步工具，只读本机脚本目录与文档，不发起任何网络请求
"""同步「脚本计数与名单」——把新增脚本后必改的散点收敛成一条命令。

为什么要有这个（2026-12-04 提速改造立）
----------------------------------------------------------------------------
开发端「太慢、太耗 token」的根因之一是**每加一个脚本要改 4 处**：
  ① scripts/ROSTER.md  —— 脚本名分对照表（名分登记）
  ② SECURITY.md       —— E0/E1/E2/E3 联网档位名单 ＋「共 N 个脚本」表述
  ③ README.md         —— 「共 N 个脚本」表述
  ④ SKILL.md          —— 「共 N 个脚本」表述 ＋ 引擎表实现列
外加 ⑤ scripts/.integrity.json —— 指纹基线重签。

这四处是**机械同步**：数字与名单从代码就能算出来，不该靠人肉数。
本脚本从 scripts/ 目录实算，按需改写文档里的对应表述，并可重签指纹。

为什么不是「守卫报错让人手动改」
----------------------------------------------------------------------------
守卫**已经**在报这些不一致（这是它的本职）。但守卫只能告诉你「不对」，
不能替你改——于是每加一个脚本都要停下来做一遍手工同步，这正是耗时的一环。
本脚本把「报」补成「改」：一条命令跑完，守卫随即转绿。

用法
----------------------------------------------------------------------------
    python3 scripts/sync-counts.py            # 只报告差异（不改文件）
    python3 scripts/sync-counts.py --write    # 按实算结果改写文档
    python3 scripts/sync-counts.py --write --sign   # 改写后重签 .integrity.json

设计原则
----------------------------------------------------------------------------
  · **实算优先**：数字与名单一律从 scripts/ 目录实算，不从文档里抄。
  · **只改该改的**：用精确匹配改写，改不到就报告，不猜、不硬写。
  · **不改语义**：只动「N 个脚本」「E0: a.py b.py」这类**清单型**表述，
    不动任何叙述性正文——叙述归人，脚本不替人改文章。
  · **幂等**：连跑两次，第二次应无任何改动。
"""

import sys as _sys

# 字节码防护：被 import 时不得在技能目录留下 __pycache__——
# 留着会被门禁的「缓存防护」判红，且污染分发副本。
# 位置要求：**首个非 sys 的 import 之前**——写在文件中间无效，
# 因为到 import 那行时字节码早已开始写。
_sys.dont_write_bytecode = True

import os
import re
import json
import hashlib
import argparse

# stdout 编码自钉：被 spawn 时若不显式钉住，中文 Windows 控制台（GBK）
# 下会写出乱码，父侧据此误报「判据失效」。
try:
    _sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# 联网档位自标的注释标记——每个脚本在文件头用「# net-tier: E0」标注自己的档位。
# **必须与门禁 check.py 的 NET_TIER_RE 同源同形**（行首「# net-tier:」＋空格＋档位）：
# 两处各写一套正则，迟早分家——分家那天，名单会静默错一个脚本。
# 教训同源：判定档位的唯一依据是这条自标，故读取它的正则也只能有一条。
TIER_RE = re.compile(r"^#[ \t]*net-tier:[ \t]*(E[0-3])\b", re.M)

# 不参与「用户可见脚本计数」的脚本——门禁自身与元冒烟是质检工具，
# 但它们**计入** scripts/ 目录里的 .py 总数（文档里的「共 N 个脚本」指的就是这个总数）。
# 故这里不排除任何 .py，只在 ROSTER 登记时区分名分。

# ROSTER.md 里「内部设施」段落：新增脚本若无用户可见能力，应登记在此处。
ROSTER_REL = os.path.join("scripts", "ROSTER.md")


def script_files():
    """列出 scripts/ 下全部 .py（按名排序）。"""
    out = []
    for fn in sorted(os.listdir(HERE)):
        if fn.endswith(".py"):
            out.append(fn)
    return out


def read(path):
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            with open(path, encoding=enc) as f:
                return f.read()
        except (UnicodeDecodeError, LookupError):
            continue
    with open(path, encoding="utf-8", errors="ignore") as f:
        return f.read()


def write(path, text):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def self_tier(fn):
    """取脚本自标的联网档位；没标返回 None。"""
    try:
        txt = read(os.path.join(HERE, fn))
    except OSError:
        return None
    m = TIER_RE.search(txt)
    return m.group(1) if m else None


def tiers():
    """返回 {档位: [脚本名…]} 与未标档位的清单。"""
    out = {}
    unmarked = []
    for fn in script_files():
        t = self_tier(fn)
        if t is None:
            unmarked.append(fn)
        else:
            out.setdefault(t, []).append(fn)
    return out, unmarked


def count_phrases(txt, n):
    """找出文档里「N 个脚本」「N 个脚本」这类表述的位置。"""
    # 只认「数字 + 个脚本」与「N 个脚本」两种固定写法，避免误伤「40 项」「537 项」
    pat = re.compile(r"(\d+)\s*个脚本")
    return [(m.group(1), m.start(), m.end()) for m in pat.finditer(txt)]


def sync_count_phrase(txt, n, label, changes):
    """把文本里的「N 个脚本」统一改成实算数 n。**就地返回新文本**。

    注意：入参是**文本**而不是路径——多个同步项要作用在同一文件上，
    各自独立读盘再整份覆盖，后一个会把前一个的改动冲掉（曾经踩过：
    计数改了、档位数没改，两处都写回去时只剩最后一处生效）。
    故统一改成「读一次 → 依次施加 → 写一次」。
    """
    found = count_phrases(txt, n)
    if not found:
        return txt
    out = txt
    for old, s, e in reversed(found):
        if old == str(n):
            continue
        out = out[:s] + str(n) + out[e:]
    if out != txt:
        changes.append("%s：「%s 个脚本」→「%d 个脚本」（%d 处）"
                       % (label, "/".join(sorted({o for o, _, _ in found})), n,
                          sum(1 for o, _, _ in found if o != str(n))))
    return out


def sync_e0_list(txt, e0_list, changes):
    """把 SECURITY.md 的 E0: 名单同步为实算名单。**就地返回新文本**。"""
    m = re.search(r"(?m)^E0:\s*(.+)$", txt)
    if not m:
        changes.append("SECURITY.md：未找到 E0 名单行（跳过）")
        return txt
    cur = m.group(1).strip().split()
    want = sorted(e0_list)
    if cur == want:
        return txt
    out = txt[:m.start(1)] + " ".join(want) + txt[m.end(1):]
    added = [x for x in want if x not in cur]
    removed = [x for x in cur if x not in want]
    changes.append("SECURITY.md：E0 名单 增 %s／删 %s"
                   % ("、".join(added) or "无", "、".join(removed) or "无"))
    return out


# 档位计数的表述有多种写法，全部要认：
#   「E0 绝对离线 34 个」  「E0 档 34 个」  「接触文档的 34 个脚本零网络库」
#   「E1 **1 个**」  「E2 **3 个**」  「E3 **2 个**」
# 判据：档位字母 ＋ 不超过 12 个非数字字符 ＋ 数字 ＋ （可选）个。
# 刻意**不匹配**「N 个脚本」——那是总数，已由 sync_count_phrase 单独处理；
# 两处若重叠会把档位数当成总数写回去。
TIER_COUNT_RES = [
    (re.compile(r"(E0)([^0-9\n]{0,12}?)(\d+)(\s*个)"), "E0"),
    (re.compile(r"(E1)([^0-9\n]{0,12}?)(\d+)(\s*个)"), "E1"),
    (re.compile(r"(E2)([^0-9\n]{0,12}?)(\d+)(\s*个)"), "E2"),
    (re.compile(r"(E3)([^0-9\n]{0,12}?)(\d+)(\s*个)"), "E3"),
]


def sync_tier_counts(txt, tmap, changes, label=""):
    """把文本里各档位的个数表述同步为实算值。**就地返回新文本**。

    只认「档位字母在前、数字紧跟」的写法（如「E0 绝对离线 34 个」）。
    数字在档位字母**之前**的写法（「34 个 E0 脚本」）不认——那是另一种句式，
    数量级表述与档位字母可能分属两个短语，机械改写容易改错位置。
    认不出就跳过并报告，不猜。
    """
    out = txt
    touched = []
    for rx, tier in TIER_COUNT_RES:
        want = len(tmap.get(tier, []))
        if not want:
            continue

        def _sub(m, want=want, tier=tier):
            if m.group(3) == str(want):
                return m.group(0)
            touched.append("%s %s→%s" % (tier, m.group(3), want))
            return m.group(1) + m.group(2) + str(want) + m.group(4)

        out = rx.sub(_sub, out)
    if out != txt:
        changes.append("%s：档位计数 %s" % (label, "，".join(touched)))
    return out


def roster_missing(all_scripts, changes):
    """查 ROSTER.md 漏登记的脚本。"""
    txt = read(os.path.join(ROOT, ROSTER_REL))
    missing = [fn for fn in all_scripts if fn not in txt]
    if missing:
        changes.append("ROSTER.md：漏登记 %s" % "、".join(missing))
    return missing


def sign_integrity(changes):
    """重签 scripts/.integrity.json——**转调 `check.py --sign`，不自造指纹**。

    为什么转调而不自己算（2026-12-04 实测踩到）：
      · 门禁 `verify()` 读的是基线里的 `sha256` 子字典，而基线还有 `note`／`count`／`root`
        等元字段——自己拼一个哈希字典会把这几项弄丢；
      · 门禁对「哪些脚本算进指纹」有自己的清单（`_script_files()`），
        与本工具的 `script_files()` 未必一致（门禁把 `check.py` 自身算进去了）；
      · 指纹是**守门人自己的账本**，让守门人来记，才不会出现两本账。
    故此处只做编排：把签名交给权威实现，本工具只负责「什么时候该签」。
    """
    import subprocess
    cmd = [_sys.executable, os.path.join(HERE, "check.py"), "--sign"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=120)
    except Exception as e:
        changes.append("调用 check.py --sign 失败：%s" % e)
        return False
    if r.returncode != 0:
        changes.append("check.py --sign 返回 %d：%s"
                       % (r.returncode, (r.stdout or r.stderr or "").strip()[:120]))
        return False
    n = len(script_files())
    changes.append(".integrity.json：已转调 check.py --sign 重签（%d 个脚本）" % n)
    return True


def main():
    ap = argparse.ArgumentParser(
        description="同步脚本计数/名单/指纹基线——把新增脚本后的机械同步收敛成一条命令")
    ap.add_argument("--write", action="store_true", help="真的改写文档（默认只报告差异）")
    ap.add_argument("--sign", action="store_true", help="同时重签 .integrity.json 指纹基线")
    args = ap.parse_args()

    all_scripts = script_files()
    n = len(all_scripts)
    tmap, unmarked = tiers()

    changes = []
    print("实算：scripts/ 下 %d 个 .py" % n)
    for t in ("E0", "E1", "E2", "E3"):
        print("  %s: %d 个" % (t, len(tmap.get(t, []))))
    if unmarked:
        print("  未标档位: %s" % "、".join(unmarked))

    roster_missing(all_scripts, changes)

    # 文档同步：**读一次 → 依次施加 → 写一次**。
    # 不可拆成「每个同步项各读各写」——后写的会覆盖先写的，
    # 表现为「计数改了、档位数没改」这类半吊子状态，且工具报告却说全改好了。
    targets = [(os.path.join(ROOT, "SECURITY.md"), "SECURITY.md"),
               (os.path.join(ROOT, "README.md"), "README.md"),
               (os.path.join(ROOT, "SKILL.md"), "SKILL.md"),
               (os.path.join(ROOT, "安装使用教程.md"), "安装使用教程.md"),
               # 2026-12-04 提速改造：正则正文逐字搬进 full-spec.md，
               # 门禁读「入口＋完整规范」合并体——故合并体里的旧数字也必须同步，
               # 否则入口改对了、合并体仍是旧数，门禁照样红。
               (os.path.join(ROOT, "references", "full-spec.md"), "full-spec.md")]
    pending = {}
    for path, label in targets:
        if not os.path.exists(path):
            continue
        txt = read(path)
        orig = txt
        txt = sync_count_phrase(txt, n, label, changes)
        txt = sync_tier_counts(txt, tmap, changes, label)
        if label == "SECURITY.md":
            txt = sync_e0_list(txt, tmap.get("E0", []), changes)
        if txt != orig:
            pending[path] = txt

    if not changes:
        print("\n无差异：文档与实算一致。")
        # --sign 仍要执行：新增脚本后**文档数字可能本来就对**（上版刚同步过），
        # 但指纹基线还没纳入新脚本——此时「无差异」不等于「无须签」。
        if args.sign:
            sign_integrity(changes)
            for c in changes:
                print("  · " + c)
        return 0

    print("\n待同步：")
    for c in changes:
        print("  · " + c)

    if not args.write:
        print("\n（只报告未改写；加 --write 执行）")
        if args.sign:
            sign_integrity(changes)
            for c in changes:
                print("  · " + c)
        return 1

    for path, txt in pending.items():
        write(path, txt)
        print("已改写：%s" % os.path.relpath(path, ROOT))

    if args.sign:
        sign_integrity(changes)
        print("已重签：scripts/.integrity.json")

    return 0


if __name__ == "__main__":
    _sys.exit(main())
