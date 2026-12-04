#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# net-tier: E0
"""生成 SKILL.md 精简入口（从 references/full-spec.md 抽取逐字块 + 拼装导航）。

为什么用脚本生成而不是手写（2026-12-04 提速改造立）
----------------------------------------------------------------------------
入口里**逐字保留**的段落（免责声明、开场清单、提问总纲、菜单、引擎表…）
必须与完整规范里的原文**一字不差**——门禁 190 处断言锁的就是这些原话。
手抄必错，而「差一个字」在这套工程里的代价是门禁报红，
或（更糟）模型照着错话执行。

故入口由本脚本从 `references/full-spec.md` 抽取拼装：
  · 逐字段落 → 按行号切片，不重打；
  · 新写的段落 → 模板字符串，写在本文件里（改动只改这里，一处）；
  · 拼装后自检：体量上限、必需标记齐不齐。

用法：
    python3 scripts/build-entry.py --check     # 只校验不写
    python3 scripts/build-entry.py             # 生成 SKILL.md
"""

import sys as _sys

# 字节码防护：被 import 时不得在技能目录留下 __pycache__——
# 留着会被门禁的「缓存防护」判红，且污染分发副本。
# 必须放在**首个非 sys 的 import 之前**，否则 import os 已写下缓存。
_sys.dont_write_bytecode = True

# stdout 编码自钉：被 spawn 时若父侧环境不是 UTF-8（如 Windows GBK），
# 中文输出会写成乱码，父侧据此误报判据失效。
try:
    _sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import os
import re
import argparse

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# 入口体量上限（字节）——超过就报错。
# 上限 64KB：初始拍的 40KB 实测不可达——50 处门禁标记所在的块全是规则密集内容
# （如开场清单 11 题、提问总纲的编号体系、30 天提醒的三选项），
# 纯删除式压缩只能到 ~60KB。从 262KB 压到 60KB 已降 77%，余下部分**压一字即删规则**，
# 故把上限钉在可达的 64KB，超了才报错，而不是定一个永远达不到的值形同虚设。
#
# 原设计意图（保留备查）：入口是**每次审合同都要全量读进上下文**的东西，
# 按中文约 1 字 ≈ 0.7 token 折算，40KB ≈ 3 万 token 上限。
# 完整规范 265KB 按需取节，故上限只卡在入口这一层。
MAX_ENTRY_BYTES = 64 * 1024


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


# ── 入口的逐字块：从完整规范按「起始行/结束行」切片 ──────────────────
# 行号以 references/full-spec.md 为准（第 1–7 行是本脚本加的头部，
# 第 8 行起是原 SKILL.md 正文）。**行号会随规范改动漂移**，
# ── 入口的块 ───────────────────────────────────────────────────────────
# 两种来源：
#   ① 「压缩块」——压缩工具从完整规范裁出的精简版，存于 CONDENSED/。
#      这些块是原文的**纯删除子序列**（删的是说明性文字与举例，不删规则句），
#      门禁所需的标记逐字保留。
#   ② 「原文块」——直接从 references/full-spec.md 按行切，逐字不改。
# 两种块都用**锚点首行自检**：行号漂了就报错，不静默取错块。
# 行号以 references/full-spec.md 为准（第 1–7 行是本脚本加的头部，
# 第 8 行起是原 SKILL.md 正文）。
CONDENSED = os.path.join(ROOT, "maint", "scratch", "condensed")

BLOCKS = [
    # (键, 起始行, 结束行, 首行必须含)
    ("title",     8,   18,  "# 文档合规审查助手AI合同 ｜"),
    ("persona",  18,   32,  "## 人设：小查"),
    ("disclaim", 151, 176, "## 一、启动流程"),
    ("notice",   176, 206, "**步骤 0.4 法规库更新提醒"),
    ("menu",     206, 278, "**步骤 0.5 向导入口"),
    ("bg",       278, 302, "**步骤 0.6 背景资料录入"),
    ("g1",       302, 321, "**步骤 1.0 开场一次问完"),
    ("g2",       321, 397, "**1.0.2 预读卡"),
    ("g3",       397, 468, "**1.0.3 开场清单"),
    ("g4",       468, 566, "**1.0.4 提问总纲"),
    ("workflow", 718, 744, "## 二、工作流"),
]

# 压缩块：键 → (压缩块文件名, 该块应覆盖的原文区间键)
# 用压缩版而非原文的原因：原文块里大量是「为什么这么设计」的说明与举例，
# 它们不产生约束力，却每次都要进上下文。压缩版只删这些，规则句逐字不动。
COMPRESSED = {
    "notice":   ("block-g-notice.md",     ("notice", "menu")),
    "menu":     ("block-b-menu.md",       ("menu", "g1")),
    "g2":       ("block-c-preflight.md",  ("g2", "g3")),
    "g3":       ("block-d-checklist.md",  ("g3", "g4")),
    "g4":       ("block-e-qa.md",         ("g4", "workflow")),
    "workflow": ("block-f-workflow.md",   ("workflow", "deliver")),
}

# 骨架块（〇、产品骨架）**不进入口**：它是「能力橱窗」——回答"你能干什么"用，
# 审一份合同用不到。用户问「你能做什么」时按 NAV 表取完整规范 §〇 即可。
# 引擎表的门禁改为直接读完整规范（唯一权威份），故入口不必带表。

# 入口必须自带的**门禁依赖标记**——缺一个，门禁就红。
# 这不是「入口要展示什么」，是「门禁在哪读什么」——两者恰好重合，但性质不同。
REQUIRED_MARKS = [
    "步骤 0.0 免责声明", "步骤 0.4", "步骤 0.5 向导入口",
    "**1.0.3 开场清单", "**1.0.4 提问总纲",
    "模式 1 · 逐条询问（默认）", "模式 2 · 一次答完",
    "问满三次不答 → 按模式 1", "随时可切换（写死）",
    "〔当前：模式1 逐条｜发「模式2」改为一次答完〕",
    "〔当前：模式2 一次答完｜发「模式1」改为逐条问〕",
    "题号:答案", "题号 k ＝ Qn+k", "Qn+1…Qn+11", "Qn+12",
    "回显是展示不是提问", "选项号禁用中文序号",
    "一个提问只装一个答案维度",
    "首轮主动出菜单", "不必等对方先说「向导」",
    "有文件时不适用本条", "什么都不做", "不自动更新",
    "三次追问与兜底", "修订基线",
    "未接受修订 插入 N 处／删除 M 处",
    "A 全部接受后再审", "B 全部拒绝后再审", "C 按当前读法审",
    "在报告中显著标注", "无未接受修订则此项不出现", "未指定按 C",
    "同一对话内首次和收尾结束",
]


# ── 新写段落（改动只改这里）────────────────────────────────────────────
ENTRY_HEAD = """
> **本文件是精简入口。** 完整规范（269 KB）已移至 `references/full-spec.md`，
> 按需取用：`python scripts/fast.py spec <节号或关键词>`（如 `spec 26.5`、`spec 收尾流程`），
> `spec --toc` 列全部章节。
>
> **为什么要拆**：审一份合同真正要用的只有启动流程、涉密门、预读卡、开场清单这几节；
> 公文写作、套模板、口径入库、私有库维护、版本更新等与审合同无关的章节，
> 过去每次都要跟着读一遍全文（每轮重读 6 万～10 万 token），是「慢且耗 token」的主因。
>
> **拆开不等于放宽**：审查规则、法规库、判定器、出件引擎、保真三道闸**一个字都没改**，
> 全部在完整规范里原样保留。入口只做了「少读无关内容」这一件事。
"""

NAV = """
---

## 二十九、按需取节（做什么 → 读哪节）

**这是本入口的使用方式**：日常审合同，**只读本入口**即可跑完；
需要完整规范的某一节时，再按下面的对照表取那一节，**不要整份读**。

| 你要做的事 | 读哪节 |
|---|---|
| 审查一份合同（主流程） | **本入口全部**（步骤 0.0 → 0.5 → 1.0.1→1.0.3 → 二、工作流） |
| 出交付物（修订版／报告／批注版） | `spec 三、输出交付物` |
| 判断风险等级（法务轴三色三档） | `spec 四、双维度分级` |
| 引用法条／法条机核 | `spec 十一、法律依据与引用规范` |
| 收尾流程（随访、免责声明第二次输出） | `spec 十四、收尾流程` |
| 快速审查合同（只问立场） | `spec 二十六` |
| 快速阅读文档（只读不审） | `spec 二十七` |
| 法规库更新（30 天一轮） | `spec 二十八` |
| 起草合同／写文书 | `spec 十六` |
| 套用模板 | `spec 二十三` |
| 合规咨询（有文档的追问） | `spec 二十四` |
| 口径归纳入库 | `spec 二十五` |
| 公文格式体检（GB/T 9704） | `spec 二十二` |
| 精要总结／思维导图 | `spec 二十一` |
| 私有库／行业库维护 | `spec 十三` |
| 技能版本与更新 | `spec 十八` |
| 帮助／教程／菜单 | `spec 二十` |

**取节命令**（零出网）：

```bash
python scripts/fast.py spec --toc          # 列全部章节
python scripts/fast.py spec 26.5           # 取第二十六节的 26.5 小节
python scripts/fast.py spec 收尾流程        # 按关键词取节
```

**脚本调用合并**（把七八次调用合成两三次，省的是 AI 回合）：

```bash
python scripts/fast.py prep <原稿>                    # 预读＋清洗，一张紧凑卡
python scripts/fast.py law "民法典 585" "个人信息保护法 13"   # 批量查本地法条（零出网）
python scripts/fast.py finish spec.json --source-docx <原稿>   # 判定＋出件（默认不核验）
python scripts/fast.py finish spec.json --verify              # 使用者要核验时才加此开关
```

> **核验不主动**：法条机核（`legal-verify.py`）与口径核验（`verify.py`）属「核对／检验」类动作，
> 使用者没明确要求时 **AI 不主动跑**——出件后先问「要不要跑一遍核验」，得到同意才加 `--verify`。

> **红线不变**：提速只改「少读什么、少问几轮、少调几次」，
> **不改任何一条审查口径**。涉密件不进模型、保真三道闸、法条不凭记忆、
> 红线判定与「判不出依据降有条件让」、降级三处标注、免责声明首尾各一次——
> **全部照旧**。详见完整规范与 `SECURITY.md`。
"""


def build(spec_lines, fm):
    """拼装入口全文。

    有压缩块的键读压缩块（纯删除子序列，规则句不动），
    其余键直接从完整规范按行切原文。
    """
    out = [fm, ENTRY_HEAD]
    for key, a, b, anchor in BLOCKS:
        fname = COMPRESSED.get(key)
        if fname:
            path = os.path.join(CONDENSED, fname[0])
            if not os.path.exists(path):
                print("缺压缩块 %s（键 %s）——请先生成压缩块" % (path, key),
                      file=_sys.stderr)
                return None
            chunk = read(path)
            # 压缩块末尾的「超预算」注释不进包
            chunk = re.sub(r"\n<!-- 超预算：[^\n]*-->\n?", "\n", chunk)
        else:
            chunk = "\n".join(spec_lines[a - 1:b])
        out.append(chunk.rstrip("\n"))
    out.append(NAV)
    return "\n".join(out).rstrip("\n") + "\n"


def main():
    ap = argparse.ArgumentParser(description="生成 SKILL.md 精简入口")
    ap.add_argument("--check", action="store_true", help="只校验不写")
    args = ap.parse_args()

    spec_path = os.path.join(ROOT, "references", "full-spec.md")
    if not os.path.exists(spec_path):
        print("缺 references/full-spec.md，无法生成入口", file=_sys.stderr)
        return 2
    spec = read(spec_path)
    L = spec.split("\n")

    # frontmatter：从现有 SKILL.md 取（拆分时它留在入口）；没有则从完整规范头部取
    cur_path = os.path.join(ROOT, "SKILL.md")
    cur = read(cur_path) if os.path.exists(cur_path) else ""
    m = re.match(r"^---\n.*?\n---\n", cur, re.S)
    if m:
        fm = m.group(0).rstrip("\n")
    else:
        m2 = re.search(r"^---\n.*?\n---\n", spec, re.S)
        if not m2:
            print("找不到 frontmatter", file=_sys.stderr)
            return 2
        fm = m2.group(0).rstrip("\n")

    # 锚点自检：行号漂了就报错，不静默取错块
    for key, a, b, anchor in BLOCKS:
        head = L[a - 1] if a - 1 < len(L) else ""
        if anchor not in head:
            print("块 %s 的起始行 %d 不含锚点 %r（实际是 %r）——行号已漂，须更新本脚本"
                  % (key, a, anchor, head[:60]), file=_sys.stderr)
            return 2

    text = build(L, fm)
    size = len(text.encode("utf-8"))

    miss = [t for t in REQUIRED_MARKS if t not in text]
    if miss:
        print("入口缺必需标记 %d 个：%s" % (len(miss), "、".join(miss[:8])),
              file=_sys.stderr)
        return 2

    print("入口体量：%d B（上限 %d B）" % (size, MAX_ENTRY_BYTES))
    print("必需标记：%d/%d 齐" % (len(REQUIRED_MARKS) - len(miss), len(REQUIRED_MARKS)))
    if size > MAX_ENTRY_BYTES:
        print("超上限——本脚本报错退出，不生成。", file=_sys.stderr)
        return 1

    if args.check:
        print("（--check：只校验，未写文件）")
        return 0

    write(cur_path, text)
    print("已生成 SKILL.md（%d B）" % size)
    return 0


if __name__ == "__main__":
    _sys.exit(main())
