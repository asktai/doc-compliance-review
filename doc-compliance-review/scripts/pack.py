#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# net-tier: E0  接触文档内容 → 绝对离线，不得引入任何网络库
import sys as _sys

# 输出编码保护：非 UTF-8 终端（Windows GBK 控制台、重定向到文件时）print 中文会抛
# UnicodeEncodeError 直接崩；统一按 UTF-8 输出，无法编码的字符替换而非崩溃。
try:
    _sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    _sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass
_sys.dont_write_bytecode = True
"""
文档合规审查助手AI合同 · 发布包打包脚本（UTF-8 文件名）
===============================================================
用 Python zipfile 生成**唯一的发布 zip** —— 以开放平台（open.workbuddy.cn）的上架规范为准。

**只有一个包**：`doc-compliance-review-<版本>.zip`，解压后**第一层是技能目录**
`doc-compliance-review/`，进去才是 `SKILL.md`、`core/`、`scripts/`…。

    doc-compliance-review-V3.7.0.zip
      └─ doc-compliance-review/        ← 第一层即技能目录（平台要求，否则无法解析）
           ├─ SKILL.md               ← 每次会话都加载的主口径（刻意瘦身，只留常驻部分）
           ├─ permissions-and-libraries.md／drafting-guide.md／template-guide.md   ← 按需加载，命中入口才读
            ├─ README.md / 安装使用教程.md / LICENSE.md（VERSION.md 沿革不随包）
            ├─ 文档合规审查助手AI合同提示词版.md / SECURITY.md
            ├─ core/  industries/  scripts/（含 TONE.md）  assets/  samples/
           └─ …

一份源、一次打包、一个产物，不存在两处内容漂移的可能。纯提示词版也**不单独打包**，
它是包内的单个文件「文档合规审查助手AI合同提示词版.md」，复制粘贴即可用（少一个包就少一处不一致）。

**平台硬约束**：技能包内**至多两级目录**（`技能目录/二级目录/文件`）。
三级（如 `industries/<slug>/rules.md`）会被判「目录层级超限」直接拒收——故行业库平铺为
`industries/<slug>-rules.md`、自检样本直接放 `samples/` 顶层；`check.py` 与本脚本的出包
自检都会守住这条。

安全要点：
  **private/ 的内控口径默认不打入发布包**。私有库是企业内控口径（审批流、风控底线、商业底线条款），
  一旦随发布包外泄即无法收回，故与 README「对外发布前务必剔除 private/」的要求保持一致：
  由脚本强制排除，而非依赖人工记得删。
  确需连同私有库一起打包（如企业内部留档）时，须显式加 --include-private，脚本会打印醒目警告，
  并在打包后复查包内是否混入内控口径文件。

  **例外只有一类：`private/_template-*.md` 样板随包**（v3.47.10 起）。样板是"照着填"的格式示范
  （含一条打样规则），不含任何企业口径；不随包则 SKILL 与 README 里"模板见 private/_template-…"
  就是空承诺，使用者装完照着找不到。**样板入包、口径不入包**，二者由文件名前缀区分，
  不靠人记：`private/` 下只有 `_template-` 打头的文件进包，其余一律排除。

**作者本机路径不出包**：`scripts/config.json` 的 `tools` 段若填的是开发机绝对路径
（如 `D:\\Tools\\tesseract\\tesseract.exe`），随包分发会让每个新装使用者一跑 `check.py`
就吃一条「工具路径在本机不存在」的警告，跑全量档冒烟时 OCR/PDF 相关项还会失败。
故**出包时只清空包内副本的 tools 段**（磁盘上的文件一字不动），留空即按内置默认值与 PATH
回退——使用者要固化本机路径，跑一次 `detect-tools.py --write` 即可。
确需带本机路径出包（如给自己的另一台机器留档）时用 `--keep-tools`。

**文件名四段式**：`中文产品名_版本号_日期_(技能ID).封装格式`，例如

    广告合规审查_v1.7.0_20260928_(advertising-compliance-review).zip

四段定式：**版本号带小写 v**、**日期紧凑 8 位**、**技能 ID 用半角括号包裹置末**、
**分隔符一律下划线**；封装格式**默认同时出 `.skill` 与 `.zip` 两种**。

各段均**自动读取，不靠手填**，避免"版本升了文件名还写着旧号"：
产品名取 `SKILL.md` frontmatter 的 `name`（**中文技能名**，平台面板显示用的也是它），
版本号取 `version`（统一补小写 `v`），
日期为**打包当天**（紧凑写 `%Y%m%d`），括号段取 `slug`（**ASCII 标识**，小写字母/数字/`.`/`_`/`-`）。
`display_name` 是 `name` 的同值兼容位，`display_name_en`（英文可读名）仍属出包必填字段
——平台展示要用，但**不进文件名**。

> 注：文件名含成对半角括号，属合法文件名；在终端里操作记得加引号或用转义。
> `.skill` 全小写（V3.11.9 起；此前为大写 `.Skill`，因部分系统扩展名匹配大小写敏感，
> 统一小写更稳妥）。脚本内以 `FMT_EXT` 为准，勿另行硬拼。
- `.zip` ＝纯 ZIP，与开放平台（open.workbuddy.cn）实测口径一致（**平台官方收 zip、≤3 MB**）。

用法：
  python pack.py <技能根目录> --out <发布包目录>
                             [--include-private] [--tag <版本标签，默认读 SKILL.md>]
                             [--keep-tools] [--format skill|zip|both]

`--out` **必填，且必须在技能根之外**（这两个条件都不设默认、不做兜底）：
技能目录只放技能本体，发布件出到根外。历史教训——`--out` 曾默认为 `<根>/_发布包`，
于是每打一次包就在技能目录里多一份产物，实测在两处各堆到 20 余 MB 而无人察觉，
直到装环境时才发现「技能目录 32 MB，其中 28 MB 是历史发布件」。
静默给默认值的失败方式太安静：它不报错，只是让目录慢慢变胖。
"""
import os, re, sys, json, hashlib, zipfile, argparse, datetime

# SECURITY.md 必须随包：README 目录树、SKILL 第十二节、提示词版边界条款均指向它，
# 漏掉会变成「包内文档指向包外不存在的文件」。
# 注：`scripts/TONE.md`（感谢语参考）**不在此列**——scripts/ 由 FULL_DIRS 整体递归打包，
# 再列一次会写出同名重复条目（zipfile 会告警且条目数虚增）。它随 scripts/ 进包即达目的。
FULL_FILES = ["SKILL.md", "README.md", "安装使用教程.md", "LICENSE.md",
              "文档合规审查助手AI合同提示词版.md", "SECURITY.md",
              # 注：`VERSION.md`（版本沿革）**不随包**（v3.26.2 定）。
              # 沿革是发布侧演进记录，对外只给「当前是哪版、这版改了什么」（version.json
              # 的 latest），不给历史版本清单——包内既不塞 history，也不塞这份 130 行沿革表。
              # 源侧仍保留 VERSION.md（开发维护用），缺了会被 check.py 拦。
              # 按需加载的三份专项口径：SKILL 里只留索引段，命中对应入口时才读这几份，
              # 以此压住 SKILL 的常驻体积。必须随包，否则索引指向包外不存在的文件。
              "permissions-and-libraries.md", "drafting-guide.md", "template-guide.md",
              # 对外版本清单（供在线检查更新）。随包是为了让使用者能**离线核对**
              # "本包自称是哪一版、官方最新是哪一版"；也是发布时随包上传到仓库的那一份。
              # 版本一致性由 check.py 的 check_manifest_version() 守卫（铁律 19.3）。
              "version.json"]
# assets/ 必须随包（README/SKILL 顶部引用了头标，缺了就是裂图）；private/ 仍默认排除
# samples/ 下**只带顶层文件**（即自检样本）；samples/输出样例、公开范本、通用样例属
# 开发侧素材，一律不随包。
# **平台约束（V3.3.0 实测）**：开放平台解析技能包时只接受「根目录/二级目录/文件」两级，
# 三级（如 industries/<slug>/rules.md）直接报「目录层级超限」而拒收——故自检样本也**不再
# 放子目录**，行业库改平铺（industries/<slug>-rules.md），scripts/ 校验会守住这条。
# smoke-test 的「真实文件链路」与「比对链路」用它们验证 Word 提取、扫描型 PDF 与图片
# 合同的 OCR、真实敏感信息脱敏、以及 A/B 两版比对。
# 若使用者自行删掉这些样本（例如只留提示词版），smoke-test 相关项一律 SKIP 而非 FAIL。
SELFTEST_DIR = "samples"
# templates/ 内置模板库（v3.34.0）：只读示范件＋清单＋指纹基线，随包分发。
# 与 samples/ 一样只放顶层文件（平台两级目录约束），不放子目录。
TPL_DIR = "templates"
# docs/ 随包说明书（v3.47.26）：流程说明 .md、流程图 .html、思维导图 .html ＋同名 .png。
# 讲「进来之后怎么走」，不含任何审查规则判据（规则在 core/／industries/／private/），
# 故不进 guard.py view 的五项可查看清单。与 samples/ 同理只放顶层文件（平台两级目录约束）。
# ⚠ 在它进 FULL_DIRS 之前，publish 的整树同步是成功的、包却少这四件——白名单只认这里，
#   别以为「放进技能目录就会自己进包」（v3.47.26 实测踩到：同步 104 个文件，包仍 101 条目）。
DOC_DIR = "docs"
# 三件必须齐（png 是导图的渲染产物，可有可无，不作硬断言——换了 HTML 没重生成图片不该拦出包）。
DOC_FILES = ("文档合规审查助手_工作流程说明.md",
             "文档合规审查助手_工作流程图.html",
             "文档合规审查助手_工作流程思维导图.html")
# v3.54.0 入口瘦身：`references/full-spec.md` 是完整规范的逐字副本，
# 精简 SKILL.md 里的 190 处口径断言全靠 check.py 读「入口＋完整规范」合并体才能成立。
# references/ 若不进包，装好的副本会缺完整规范 → 门禁 79 项「查无此文」假红。
# 同 v3.47.26 的 docs/ 教训：白名单只认这里，放进技能目录不会自己进包。
# 注意：**必须保持单行**——check.py 的模板库登记守卫用单行正则读本行，
# 拆行会让 TPL_DIR 匹配不到而假红（v3.54.0 实测踩过）。
FULL_DIRS = ["assets", "core", "industries", "references", "scripts", SELFTEST_DIR, TPL_DIR, DOC_DIR]
NONREC_DIRS = {"samples"}   # 只带该目录下的文件，不递归其子目录（子目录为开发侧素材）
PRIVATE_DIR = "private"
# private/ 下唯一随包的文件前缀：`_template-*.md` 样板（格式示范，不含企业口径）。
# 其余（rules.md / meta.md / deidentify-words.txt / 自建规则文件）一律排除——
# 判断靠**文件名前缀**，不靠人记，也不靠目录白名单（后者漏一个就是一次外泄）。
PRIVATE_KEEP_PREFIX = "_template-"
# 私有库样板两件（v3.47.10）：必须随包，缺一即出包自检失败。
PRIVATE_TEMPLATES = ("_template-rules.md", "_template-meta.md", "_template-decision-profile.md")
EXCLUDE_DIRS = {"_归档", "_分发包", "_发布包", "测试合同", "__pycache__"}
EXCLUDE_FILES = {"regression-report-V2.0.0.md",
                 # 本机跑冒烟的产物：随包会把**作者机器**的冒烟结果带给使用者，
                 # check.py 的 check_smoke_count() 读到的是别人的基线，判自己机器的项数必错。
                 # 注：`_rules-baseline.json`（规则台账）与 `.integrity.json`（脚本指纹）**有意随包**，
                 # 前者供 rule-baseline.py 比对改动，后者供 check.py --verify 校验脚本未被改。
                 "_smoke-baseline.json",
                 # 本机工具路径覆盖层：由 detect-tools.py --write 生成，只对当前这台机器有意义，
                 # 随包会把作者的本机路径带给使用者，在新机器上必然失效并触发 PATH 回退告警。
                 "config.local.json"}

# 技能目录名 —— 必须与 SKILL.md frontmatter 的 name 一致，平台据此识别技能；
# 上架版要求解压后第一层就是它。
SKILL_DIR = "doc-compliance-review"
# 平台上限（2026-09-20 实测口径）；超出会被拒收，故打包后自检会拦
PLATFORM_MAX_MB = 3
# 平台只解析两级（技能目录/二级目录/文件）
PLATFORM_MAX_DEPTH = 2

# 出包时需清空的配置文件（相对技能根）——只清 tools 段，其余段（隐私/输出策略）保持原样
CONFIG_REL = "scripts/config.json"

# 对外版本清单：包内只留 latest（供「检查更新」用），**history 与 VERSION.md 都不随包**。
# 为什么：沿革（历史各版改了什么）属发布侧记录，动辄几十条、每条数百字；使用者只需要知道
# 「最新是哪版、改了什么、去哪下」。v3.25.8 起剥离 history，v3.26.2 起 VERSION.md 也移出包
# （只裁 JSON 不够——130 行沿革表才是最容易被翻到的那份），两处同一条口径：历史不给看。
VERSION_REL = "version.json"

# zip 条目**固定时间戳**（可复现构建）：
#   zf.write() 默认写源文件 mtime，而发布链 sync() 是 rmtree＋copytree 全量重建，
#   重建后全部文件 mtime 都是同步时刻 → 同一版本每次重跑，包内容未变、字节却全变。
# 统一用固定时间戳，内容相同则包字节必相同，包哈希可复现、可用于校验与缓存。
# 取 1980-01-01 00:00:00（zip 格式可表示的最小合法值，避免各平台对 0 值的兼容差异）。
ZIP_EPOCH = (1980, 1, 1, 0, 0, 0)


def neutralise_config(text):
    """把 config.json 的 tools 段清成空串，返回新文本；无需改动则返回 None。

    只动 tools：workdir/privacy/output 是策略项，留着才对（workdir 本就是 auto）。
    解析失败一律返回 None（宁可原样打包，也不写出一个坏掉的 config）。
    """
    try:
        d = json.loads(text)
    except Exception:
        return None
    tools = d.get("tools")
    if not isinstance(tools, dict) or not any((v or "").strip() for v in tools.values()):
        return None
    for k in tools:
        tools[k] = ""
    return json.dumps(d, ensure_ascii=False, indent=2) + "\n"


def strip_version_history(text):
    """把 version.json 的 history 数组整体移除，返回新文本；无 history 则返回 None。

    包内只留 latest＋元信息：检查更新只用得上最新一版。history 属发布侧演进记录，
    与源侧沿革重复维护必分家（v3.25.7 实测：history 断档、latest 说明没改，
    对外清单显示「新版本号配旧说明」）。解析失败一律返回 None（宁原样打包，不出坏文件）。

    同时写入 `"_分发副本": true`（v3.26.2）：让装好的副本**自证身份**——「我是分包副本，
    history 已按设计剥离，本副本不提供历史版本信息」。没有这个标记，门禁 check.py
    看到「无 history」只能二选一：要么误报（千问办公实测 v3.25.8–v3.26.1 装完即红），
    要么放宽成永远不查（开发源把 history 删了也无人知）。标记把这两种情况分开。
    """
    try:
        d = json.loads(text)
    except Exception:
        return None
    if not isinstance(d, dict) or "history" not in d:
        return None
    d.pop("history", None)
    d["_分发副本"] = True
    return json.dumps(d, ensure_ascii=False, indent=2) + "\n"


def verify_source_manifest(base):
    """出包前**源侧**断言：开发源 version.json 必须带非空 history，否则拒包（v3.26.2）。

    为什么必须在出包口守：包内 history 会被 strip 掉（设计如此，不随包分发），所以
    「源里到底有没有」只有此刻还看得见。源若被删，check.py 的版本链校验（首条＝本版／
    条目去重／链接指向自身）会全部空转成假绿，且清单与源侧沿革从此各说各话。
    包内不带 history 与「源里必须有 history」是两件事，本函数只管后者，不改包内容。

    返回错误列表（空＝通过）。
    """
    fp = os.path.join(base, VERSION_REL)
    if not os.path.exists(fp):
        return ["源缺 %s（检查更新与沿革清单都靠它）" % VERSION_REL]
    try:
        with open(fp, encoding="utf-8") as f:
            d = json.load(f)
    except Exception as e:
        return ["源 %s 无法解析：%s" % (VERSION_REL, e)]
    if not isinstance(d, dict):
        return ["源 %s 顶层不是对象" % VERSION_REL]
    hist = d.get("history")
    if not isinstance(hist, list) or not hist:
        return ["源 %s 的 history 缺失或为空——它是开发侧的版本链真源（包内会自动剥离，"
                "**无需手删**）；删了源侧就无从校验「首条＝本版／条目去重／链接指向自身」" % VERSION_REL]
    return []


INTEGRITY_REL = os.path.join("scripts", ".integrity.json")


def verify_integrity_fresh(base):
    """出包前断言：**源侧脚本指纹台账与源侧脚本逐条自洽**，否则拒包（v3.26.3）。

    为什么要在出包口守（这是 v3.26.2 漏掉的一环）：指纹台账 `scripts/.integrity.json`
    会**随包分发**，使用者装完后 `check.py --verify` 就拿它比对脚本。而"重建生成物"
    这一步（publish.py 的 refresh）只发生在**运行实例**侧，**出包源是开发侧**——两棵
    不同的树。开发侧台账一旦陈旧（改完脚本忘了 `--sign`），陈旧台账就原样打进包：
    包内 check.py 报一条"脚本已被修改"的警告，**退出码仍是 0**，产物验收于是照样打钩
    （假绿）。v3.26.2 的包就是这么出去的：包里 29 个脚本，台账里 smoke-test.py 一行
    是旧哈希——包能用，但每个装它的人都会先看到一条来路不明的警告。

    为什么拒包而不是自动重签：台账是"作者声明这份包里的脚本是什么"的凭据。自动重签
    会把任何改动（含误改、误删）一律合法化，等于取消这条防线（12.5.4 防假绿）。
    改了脚本就显式跑一次 `check.py --sign`，让"我认可这一版"成为一次动作。

    返回错误列表（空＝通过）。
    """
    ip = os.path.join(base, INTEGRITY_REL)
    if not os.path.exists(ip):
        return ["源缺 %s——它随包分发，使用者靠它验脚本没被改（先跑 check.py --sign）"
                % INTEGRITY_REL]
    try:
        with open(ip, encoding="utf-8") as f:
            rec = json.load(f)
    except Exception as e:
        return ["源 %s 无法解析：%s" % (INTEGRITY_REL, e)]
    want = (rec or {}).get("sha256")
    if not isinstance(want, dict) or not want:
        return ["源 %s 缺 sha256 表（先跑 check.py --sign）" % INTEGRITY_REL]
    sdir = os.path.join(base, "scripts")
    stale, missing, unlisted = [], [], []
    for name in sorted(want):
        fp = os.path.join(sdir, name)
        if not os.path.exists(fp):
            missing.append(name)
            continue
        got = hashlib.sha256(open(fp, "rb").read()).hexdigest()
        if got != want[name]:
            stale.append(name)
    for name in sorted(os.listdir(sdir)):
        if name.endswith(".py") and name != "check.py" and name not in want:
            unlisted.append(name)
    errs = []
    if stale:
        errs.append("源侧台账陈旧：%s 的哈希与文件不符（改完脚本要跑 check.py --sign；"
                    "陈旧台账会随包发出，装包的人会先看到一条指纹警告）" % "、".join(stale))
    if missing:
        errs.append("源侧台账记着但文件已不在：%s（删脚本也要 --sign 重签）"
                    % "、".join(missing))
    if unlisted:
        errs.append("源侧有脚本未入台账：%s（新增脚本要 --sign 重签）" % "、".join(unlisted))
    return errs


def _zip_write(zf, fp, arc, blank_tools=False, strip_history=False, report=None):
    """把单个文件写入 zip，**条目时间戳固定**，保证可复现构建。

    为什么要固定：`zf.write()` 默认把**源文件 mtime** 写进 zip 条目，而发布链的
    `sync()` 是 `rmtree ＋ copytree` 全量重建，重建后所有文件 mtime 都变成同步时刻——
    于是同一版本每次重跑，包内容一字未改、**字节却全变**，包哈希不可复现。
    这里统一用固定时间戳（`ZIP_EPOCH`），内容相同则包字节必相同。

    config.json 的"清空工具路径"分支走 `writestr`，此处一并统一时间戳。
    """
    if blank_tools and arc in (CONFIG_REL, SKILL_DIR + "/" + CONFIG_REL):
        try:
            with open(fp, encoding="utf-8") as cf:
                got = neutralise_config(cf.read())
        except Exception:
            got = None
        if got:
            zi = zipfile.ZipInfo(arc, date_time=ZIP_EPOCH)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o644 << 16
            zf.writestr(zi, got)
            if report is not None:
                report.append(arc)
            return
    if strip_history and arc in (VERSION_REL, SKILL_DIR + "/" + VERSION_REL):
        try:
            with open(fp, encoding="utf-8") as vf:
                got = strip_version_history(vf.read())
        except Exception:
            got = None
        if got:
            zi = zipfile.ZipInfo(arc, date_time=ZIP_EPOCH)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o644 << 16
            zf.writestr(zi, got)
            # 不写入 report：report 是「tools 段已清空」名单，version.json 裁 history
            # 另有独立结果行（见 build 里「包内 version.json 只带 latest」），混进来会串味。
            return
    zi = zipfile.ZipInfo(arc, date_time=ZIP_EPOCH)
    zi.compress_type = zipfile.ZIP_DEFLATED
    zi.external_attr = 0o644 << 16
    with open(fp, "rb") as f:
        zf.writestr(zi, f.read())


def add_tree(zf, base, relpath, recurse=True, prefix="", blank_tools=True,
             strip_history=True, report=None, private_templates_only=False):
    src = os.path.join(base, relpath)
    for root, dirs, files in os.walk(src):
        if recurse:
            dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
        else:
            dirs[:] = []   # 不进入子目录：非随包目录（如 samples/公开范本）不得混入
        for f in sorted(files):
            if f in EXCLUDE_FILES:
                continue
            if f.startswith("_") and f.endswith(".log.txt"):
                continue   # 本地测试日志（如 _testrb.log.txt）不得混入发布包
            if private_templates_only and not f.startswith(PRIVATE_KEEP_PREFIX):
                continue   # private/ 只见样板：内控口径（rules/meta/词表）一律不进包
            fp = os.path.join(root, f)
            arc = os.path.relpath(fp, base).replace("\\", "/")
            _zip_write(zf, fp, prefix + arc if prefix else arc,
                       blank_tools=blank_tools, strip_history=strip_history, report=report)

def verify_zip(zp):
    """出包自检：把上次被平台拒收的硬伤，做成**出包即拦**的守门（退码非 0 即视为打包失败）。

    校验项均来自开放平台的实测口径：
      1. 顶层只有技能目录一个条目（第一层须是 SKILL_DIR）→ 否则平台解析不到技能
      2. SKILL.md 恰 1 份且在技能目录下          → 多份或缺份都会 400
      3. 目录层级 ≤ 2（技能目录/二级目录/文件）    → 三级直接判「目录层级超限」拒收
      4. 体积 ≤ 3 MB                              → 平台上传上限
      5. private/ 只许样板、且样板必须齐          → 企业内控口径不得外泄；样板缺失即空承诺
    """
    bad = []
    with zipfile.ZipFile(zp) as zf:
        names = [n for n in zf.namelist() if not n.endswith("/")]
    tops = sorted(set(n.split("/")[0] for n in names))
    if tops != [SKILL_DIR]:
        bad.append("顶层条目 %s —— 第一层须是技能目录 %s，且只有它" % (tops, SKILL_DIR))
    n_skill = sum(1 for n in names if n == SKILL_DIR + "/SKILL.md")
    if n_skill != 1:
        bad.append("SKILL.md 计数 %d（须恰为 1，且在技能目录下）" % n_skill)
    # 两级目录 ＝ 技能目录/二级目录/文件 ⇒ 相对 zip 根最多 2 个斜杠
    deep = sorted(set(n for n in names if n.count("/") > PLATFORM_MAX_DEPTH))
    if deep:
        bad.append("目录层级超限（>%d 级）共 %d 条，例如：%s"
                   % (PLATFORM_MAX_DEPTH, len(deep), deep[0]))
    mb = os.path.getsize(zp) / 1048576.0
    if mb > PLATFORM_MAX_MB:
        bad.append("体积 %.2f MB > 平台上限 %d MB" % (mb, PLATFORM_MAX_MB))
    leaked = [n for n in names if n.startswith(SKILL_DIR + "/" + PRIVATE_DIR + "/")
              and not os.path.basename(n).startswith(PRIVATE_KEEP_PREFIX)]
    if leaked:
        bad.append("private/ 混入了 %d 个内控口径文件（企业内控口径，不得外发），例如 %s"
                   % (len(leaked), leaked[0]))
    for _tpl in PRIVATE_TEMPLATES:
        if (SKILL_DIR + "/" + PRIVATE_DIR + "/" + _tpl) not in names:
            bad.append("包内缺私有库样板 private/%s——SKILL 与 README 都指向它，"
                       "缺了使用者无从照着建库（样板不含任何企业口径，应当随包）" % _tpl)
    # docs/ 流程说明三件必须齐（v3.47.26 纳入随包）：
    # README 第 13 条与教程第十四节都写明了「包内 docs/ 附三件」，包里没有就是空承诺；
    # 缺件比漏字更糟——使用者会以为是下载不全，反复重下。缺一即出包失败。
    for _doc in DOC_FILES:
        if (SKILL_DIR + "/" + DOC_DIR + "/" + _doc) not in names:
            bad.append("包内缺流程说明 docs/%s——README 与教程都写着「包内 docs/ 附三件」，"
                       "缺了就是空承诺（检查 FULL_DIRS 是否漏了 %s，或源目录被删）"
                       % (_doc, DOC_DIR))
    # VERSION.md（版本沿革，130 行历史版本表）**不得随包**（v3.26.2 定）：
    # 对外只给「当前是哪版、这版改了什么」，不给历史版本清单。与 history 剥离同一条口径，
    # 一个管 JSON、一个管文档——两处都得拦，否则「沿革不给看」只做到一半。
    if (SKILL_DIR + "/VERSION.md") in names:
        bad.append("包内混入 VERSION.md（版本沿革）——沿革不随技能分发，"
                   "对外只提供最新一版信息；FULL_FILES 里漏删或手工塞入")
    # version.json：包内只许带 latest，history 不得随包（v3.25.8 起）。
    # 双向判：history 漏裁即拦；latest 丢失同拦（否则使用者查不到最新版）。
    vj = SKILL_DIR + "/" + VERSION_REL
    if vj in names:
        try:
            with zipfile.ZipFile(zp) as zf2:
                vd = json.loads(zf2.read(vj).decode("utf-8"))
        except Exception as e:
            bad.append("包内 %s 无法解析：%s" % (VERSION_REL, e))
        else:
            if "history" in vd:
                bad.append("包内 %s 仍含 history（%d 条）——history 不随技能分发，"
                           "沿革不随包；strip_history 分支未生效"
                           % (VERSION_REL, len(vd.get("history") or [])))
            if vd.get("_分发副本") is not True:
                bad.append("包内 %s 缺 `_分发副本: true` 标记——装好的副本将无法自证"
                           "「本副本不提供历史版本信息」，门禁会把「无 history」误判为缺陷"
                           "（千问办公实测：v3.25.8–v3.26.1 装完跑 check.py 即报错）"
                           % VERSION_REL)
            if not ((vd.get("latest") or {}).get("version") or "").strip():
                bad.append("包内 %s 缺 latest.version——使用者将查不到最新版本" % VERSION_REL)
    else:
        bad.append("包内缺 %s（检查更新要靠它）" % VERSION_REL)
    return bad


def verify_artifacts(paths):
    """**产物验收**（铁律 13.2）：解真实产物、在解出来的副本上跑门禁，跑不过即删包。

    为什么非此不可：本脚本对源目录做了**有损变换**（剥 history、删 VERSION.md、清空 tools、
    按清单裁剪条目）。源侧一切正常证明不了"变换没出错"——少拷一个文件、清空后 JSON 坏了、
    剥离分支没进，源目录里都看不出来。唯一能证明的是：把产物解开，在解出来的东西上跑。
    本项目实证：v3.25.8–v3.26.1 四个版本的包，**装完跑 check.py 必红**（history 被剥而门禁
    要求它有），而发布链一路绿——因为它只验源与运行实例，**从没验过产物**。

    只对第一个产物跑完整门禁（含 GBK 环境）；其余（.skill）只验形态与头部自洽——
    其负载与 zip 字节一致已由头部 sha256 证明，重复跑一遍门禁只是耗时，不增证据。
    """
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "verify-dist.py")
    if not os.path.exists(p):
        return ["缺 scripts/verify-dist.py——产物验收无从执行（不许绕过：补回脚本再出包）"]
    import importlib.util
    spec = importlib.util.spec_from_file_location("_dcr_verify_dist", p)
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    except Exception as e:
        return ["scripts/verify-dist.py 无法加载：%r" % (e,)]
    bad = []
    for i, path in enumerate(paths):
        if not os.path.exists(path):
            continue
        print("  [i] 产物验收：%s（%s）" % (os.path.basename(path),
                                          "解包后跑门禁" if i == 0 else "只验形态，负载已证同源"))
        for e in mod.verify_artifact(path, gate=(i == 0), quiet=True):
            bad.append("%s：%s" % (os.path.basename(path), e))
    return bad


# ------------------------------------------------------------------ 封装格式与四段式命名
# `.skill`＝自定义头部 ＋ zip 负载（**自描述格式**，非平台公开规范）。
# 头部布局（小端）：
#   0   4B   magic = b"SKLP"
#   4   1B   头部格式版本（当前 1）
#   5   4B   meta_len：元数据 JSON 字节数
#   9   nB   元数据 JSON（UTF-8）
#   9+n 32B  负载（zip 字节）的 SHA-256
#   41+n …   负载：标准 ZIP 数据，与同名 `.zip` **字节完全一致**
# 这样安排的好处：负载是裸 zip，Python zipfile 与 unzip 都能直接解开
# （unzip 会提示"前面多了若干字节"但仍能处理），不需要专用工具也能取内容。
SKILL_MAGIC = b"SKLP"
SKILL_FMT_VER = 1
# 文件名四段式：`中文产品名_版本号_日期_(技能ID).封装格式`
#   例：广告合规审查_v1.7.0_20260928_(advertising-compliance-review).zip
# 四段定式（2026-09-29 定，V3.11.6 起生效）：
#   · 版本号 **带小写 v** 前缀（`v1.7.0`，不是 `V1.7.0`、也不是裸 `1.7.0`）
#     ——2026-10-14（v1.32.0）由大写 V 统一改为小写 v，与铁律 19.2／15.2 同步。
#   · 日期 **紧凑 8 位**（`%Y%m%d`，如 20260928）
#   · 技能 ID 用 **半角括号**包裹，内容为 **slug**（`slug` 字段，ASCII 小写字母/数字/`.`/`_`/`-`）
#     ——2026-10-30 起 `name` 改承担中文显示名，slug 独立成字段；旧包括号段仍取 name（当时是 slug）
#   · 分隔符一律 **下划线**
#   · 封装格式默认同时出 `.skill` 与 `.zip` 两种（见 `--format`，默认 both）
# 段序、分隔符与大小写一律以本常量为准，**不要在别处另行拼装文件名**。
FMT_EXT = {"zip": "zip", "skill": "skill"}


def _fm_field(base, key):
    """从 SKILL.md frontmatter 取一个标量字段（够用即可，不引第三方 yaml）。"""
    try:
        with open(os.path.join(base, "SKILL.md"), encoding="utf-8-sig", errors="ignore") as f:
            head = f.read(4000)
    except OSError:
        return ""
    m = re.search(r"(?m)^%s:\s*(.+)$" % re.escape(key), head)
    return m.group(1).strip().strip('"').strip("'") if m else ""


def package_stem(base, tag, date=None):
    """四段式文件名主干：**中文产品名_版本号_日期_(技能ID)**。返回 (主干, 产品名, 技能ID, 日期, 英文名)。

    对照规范（示例见文档）：

        广告合规审查_v1.7.0_20260928_(advertising-compliance-review).zip
        └─产品名─┘ └版本号┘ └─日期─┘ └────技能ID（slug）────┘ └封装┘

    各段取值：
      · 产品名 ← frontmatter 的 `name`（**中文技能名**，去引号、去文件名非法字符）；
                 `display_name` 仅作同值兼容位，`name` 缺时才回退到它
      · 版本号 ← tag（`read_skill_version` 自动读 `version`，**统一补小写 v**，不靠手填）
      · 日期   ← 打包当天，**紧凑写**（`%Y%m%d`，如 20260928）；
                 可用 `date` 参数（命令行 `--date`）覆盖，供复现某日包或 CI 固定日期
      · 技能ID ← frontmatter 的 `slug`（ASCII，小写字母/数字/`.`/`_`/`-`），**配半角括号置末**
                 ——2026-10-30 起 `name` 改承担**中文显示名**（平台面板读它），
                 slug 独立成字段承担目录名与包内标识，二者分工见铁律第 21 条
      · 英文名 `display_name_en` **仍读取**但**不进文件名**（平台展示用；保留在 pack.py 的
                 `_fm_field` 调用里，`check.py` 的出包必填字段守卫仍会校验它，守卫不削弱）
    四段一并返回，供 .skill 头部元数据复用——**不要从文件名反解**：
    产品名可能含空格、中点或与分隔符同形的字符，按 `_` 切会错位，
    一律以本函数的返回值为准（slug 段本身不含空格，可安全切）。
    """
    product = _fm_field(base, "name") or _fm_field(base, "display_name") or SKILL_DIR
    sid = _fm_field(base, "slug") or SKILL_DIR
    en = _fm_field(base, "display_name_en") or sid
    product = _safe_name(product) or SKILL_DIR
    en = _safe_name(en) or sid
    sid = _safe_name(sid) or SKILL_DIR
    date = date or datetime.date.today().strftime("%Y%m%d")
    return "%s_%s_%s_(%s)" % (product, tag, date, sid), product, sid, date, en


def _safe_name(s):
    """文件名安全化：去掉 Windows/Linux 非法字符与首尾空白，保留空格与中点。"""
    return re.sub(r'[\\/:*?"<>|]+', "", s).strip()


# 四段式文件名正则：`中文产品名_版本号_日期_(技能ID).封装格式`
#   · 版本号段 **必须**带小写 v（大写 V、裸数字一律不合规）
#   · 日期段紧凑 8 位（合法性另由 verify_filename 用 strptime 复核）
#   · 技能 ID 段由**半角括号**包裹，内容为 slug（字母/数字/`.`/`_`/`-`，**不含空格**）
#     旧版此处放英文可读名（含空格与中点），改 slug 后此正则即能把它挡住，防旧形态回流。
STEM_RE = re.compile(r"^.+_v\d+(?:\.\d+)*_\d{8}_\([A-Za-z0-9][A-Za-z0-9._-]*\)$")


def verify_filename(stem):
    """出包前自测文件名是否符合四段式规范。返回错误列表（空＝合规）。

    规范只是一段文档的话，改代码的人很容易忘（或按旧习惯拼出一个看似合理的名字）。
    这里把它做成**每次出包都会跑**的断言，格式漂移当场拦下。
    """
    bad = []
    if not STEM_RE.match(stem):
        bad.append("文件名不合四段式「产品名_版本号(带小写v)_日期8位_(技能ID slug)」：%s" % stem)
    # 逐段再核一遍，报错指向具体哪一段（比只报"不合格式"更好排查）
    m = re.match(r"^(?P<p>.+?)_(?P<v>[Vv]?\d+(?:\.\d+)*)_(?P<d>\d{8})_(?P<i>\(.+\))$", stem)
    if m:
        v, d, i = m.group("v"), m.group("d"), m.group("i")
        if not v.startswith("v"):
            bad.append("版本号段应以小写 v 开头（如 v1.7.0）：%s" % v)
        if len(d) != 8:
            bad.append("日期段应为 8 位紧凑写（%%Y%%m%%d）：%s" % d)
        else:
            try:
                datetime.datetime.strptime(d, "%Y%m%d")
            except ValueError:
                bad.append("日期段不是合法日期（%%Y%%m%%d）：%s" % d)
        if not (i.startswith("(") and i.endswith(")")):
            bad.append("技能ID 段应由半角括号包裹：%s" % i)
        elif " " in i or "（" in i or "）" in i:
            bad.append("技能ID 段应为 slug（半角括号、无空格、不用全角括号）：%s" % i)
    return bad


def write_skill(zp, out, product, sid, version, date):
    """把打好的 zip 封装成 .skill（头部 ＋ zip 负载）。返回 (元数据, 头部字节数)。"""
    raw = open(zp, "rb").read()
    with zipfile.ZipFile(zp) as zf:
        n_entry = len([n for n in zf.namelist() if not n.endswith("/")])
    meta = {
        "format": "dcr-skill-package/%d" % SKILL_FMT_VER,
        "product": product,
        "id": sid,
        "version": version,
        "date": date,
        "payload": "application/zip",
        "payload_bytes": len(raw),
        "payload_sha256": hashlib.sha256(raw).hexdigest(),
        "entries": n_entry,
    }
    mj = json.dumps(meta, ensure_ascii=False).encode("utf-8")
    head = (SKILL_MAGIC + bytes([SKILL_FMT_VER]) + len(mj).to_bytes(4, "little")
            + mj + hashlib.sha256(raw).digest())
    with open(out, "wb") as f:
        f.write(head + raw)
    return meta, len(head)


def verify_admission_manifest(base):
    """素材准入硬拒（铁律第 9.4 条）：**默认拒绝随包**，未登记即**拒绝出包**。

    背景：FULL_DIRS 是**整体递归打包**，`samples/` 里多出来的东西会被**照单全收**。
    更早以前是"白名单外的顶层条目静默丢弃"——于是"忘了登记"的失败方向是
    **包静默少一个样本**，使用者那边冒烟只会 SKIP、不会报错，**无人知晓**。
    准入制把这方向反过来：**多出来的东西 → 出包直接失败**，逼你先登记。

    准入清单在**开发侧** `maint/samples-manifest.json`（不随包，属工程管理凭据）。
    核验两个方向：
      · 包内有、册上无 → 拒绝（未许可即随包，违反默认拒绝）；
      · 册上有、包内无 → 拒绝（使用者会缺样本）。
    清单缺失时**不拒绝**（旧包/无清单项目的兼容），但打醒目警告。

    返回 (list_of_errors, list_of_warnings)。
    """
    bad, warns = [], []
    # 清单在**开发侧** `dev/maint/`，而 base 是 `dev/doc-compliance-review`
    # （也可能是运行实例 ~/.codebuddy/skills/…）。故：向上找到含 maint/ 的那一级。
    # ⚠ 早期版本用 `dirname(dirname(base))` —— 多算一层，路径永远错，
    #   于是每次都走"清单缺失 → 仅警告"分支，**静默放行**（负测试当场暴露）。
    manifest = None
    cur = os.path.abspath(base)
    for _ in range(3):
        cur = os.path.dirname(cur)
        cand = os.path.join(cur, "maint", "samples-manifest.json")
        if os.path.exists(cand):
            manifest = cand
            break
    sdir = os.path.join(base, SELFTEST_DIR)
    if not os.path.isdir(sdir):
        return bad, warns
    if manifest is None:
        warns.append("未找到素材准入清单（在 %s 上溯 3 级未命中 maint/samples-manifest.json）"
                     "——无法核验 samples/ 的随包许可（铁律 9.4 准入制）" % base)
        return bad, warns
    try:
        man = json.load(open(manifest, encoding="utf-8"))
    except Exception as e:
        bad.append("素材准入清单解析失败：%s（%s）" % (e, manifest))
        return bad, warns
    reg = {e.get("file") for e in (man.get("entries") or [])}
    actual = {f for f in os.listdir(sdir)
              if os.path.isfile(os.path.join(sdir, f))}
    for fn in sorted(actual - reg):
        bad.append("samples/ 内含未登记素材「%s」——准入制为默认拒绝，"
                   "须先在 maint/samples-manifest.json 登记「许可随包 ＋ 理由」" % fn)
    for fn in sorted(reg - actual):
        bad.append("准入清单登记了「%s」，但 samples/ 内没有此文件"
                   "——使用者将缺该样本（冒烟相关项会 SKIP 而非 FAIL）" % fn)
    return bad, warns


def build(base, outdir, include_private=False, tag=None, keep_tools=False, fmt="both",
          date=None):
    # tag 默认 None ＝ 现读 SKILL.md 的版本。**不再默认写死 "v3.0.0"**：写死的失败方式是
    # 静默的——程序化调用（不走 CLI）会打出一个版本号错误的包，而版本号恰恰是使用者判断
    # "该不该更新"的唯一依据（v3.25.3 记过同类事故：默认 v0.0.0 的包真出过）。
    tag = tag or read_skill_version(base)
    os.makedirs(outdir, exist_ok=True)
    priv_path = os.path.join(base, PRIVATE_DIR)
    prefix = SKILL_DIR + "/"   # 上架版结构：所有条目都套一层技能目录
    blanked = []               # 本次包内被清空工具路径的配置文件（用于收尾提示）
    stem, product, sid, _date = package_stem(base, tag, date)[:4]
    _bad = verify_filename(stem)
    if _bad:
        for b in _bad:
            print("  [FAIL] " + b)
        print("  [x] 文件名不合四段式规范，已中止出包（勿手工改名绕过，去修 package_stem）。")
        return False
    # 素材准入硬拒（铁律 9.4）：未登记即拒绝出包，杜绝"包静默少一个样本"
    _adm_bad, _adm_warn = verify_admission_manifest(base)
    if _adm_bad:
        for b in _adm_bad:
            print("  [FAIL] " + b)
        print("  [x] 素材准入核验未通过，已中止出包"
              "（登记后重跑；勿删样本绕过，去补 maint/samples-manifest.json）。")
        # **清理本次目标文件**：留下上一次的旧包会被误当成"本次已生成"
        for _ext in set(FMT_EXT.values()):
            _stale = os.path.join(outdir, "%s.%s" % (stem, _ext))
            if os.path.exists(_stale):
                os.remove(_stale)
                print("  [i] 已删除上次残留的 %s（避免误当成新产物）"
                      % os.path.basename(_stale))
        return False
    for w in _adm_warn:
        print("  [警告] " + w)
    # 源侧沿革断言（v3.26.2）：包内不带 history（设计），但**源里必须有**——
    # 否则 check.py 的版本链校验全成空转，清单与源侧沿革各说各话也无人察觉。
    _src_bad = verify_source_manifest(base)
    if _src_bad:
        for b in _src_bad:
            print("  [FAIL] " + b)
        print("  [x] 源侧版本清单未通过，已中止出包"
              "（在源 version.json 里补回 history 后重跑；包内仍会自动剥离，不必手删）。")
        for _ext in set(FMT_EXT.values()):
            _stale = os.path.join(outdir, "%s.%s" % (stem, _ext))
            if os.path.exists(_stale):
                os.remove(_stale)
                print("  [i] 已删除上次残留的 %s（避免误当成新产物）"
                      % os.path.basename(_stale))
        return False
    # 源侧指纹台账自洽断言（v3.26.3）：陈旧台账会随包发出，装包的人先看到一条指纹警告
    _int_bad = verify_integrity_fresh(base)
    if _int_bad:
        for b in _int_bad:
            print("  [FAIL] " + b)
        print("  [x] 源侧脚本指纹台账与脚本不自洽，已中止出包"
              "（在出包源上跑一次 `python scripts/check.py --sign` 后重跑；"
              "**不要把它改成自动重签**——自动签会把误改一律合法化）。")
        for _ext in set(FMT_EXT.values()):
            _stale = os.path.join(outdir, "%s.%s" % (stem, _ext))
            if os.path.exists(_stale):
                os.remove(_stale)
                print("  [i] 已删除上次残留的 %s（避免误当成新产物）"
                      % os.path.basename(_stale))
        return False
    for files, dirs, name in [
        (FULL_FILES, list(FULL_DIRS), "%s.%s" % (stem, FMT_EXT["zip"])),
    ]:
        dirs = list(dirs)
        with_private = include_private and os.path.isdir(priv_path)
        # private/ 恒进打包树：默认只让样板（_template-*.md）过筛，口径一律挡在外面；
        # --include-private 时才全量。区别只在下面的 private_templates_only 开关。
        if os.path.isdir(priv_path):
            dirs.append(PRIVATE_DIR)
        zp = os.path.join(outdir, name)
        if os.path.exists(zp):
            os.remove(zp)
        with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as zf:
            for f in files:
                fp = os.path.join(base, f)
                if os.path.exists(fp):
                    _zip_write(zf, fp, prefix + f, blank_tools=keep_tools is False,
                               strip_history=True, report=blanked)
            for d in dirs:
                if os.path.isdir(os.path.join(base, d)):
                    add_tree(zf, base, d, recurse=(d not in NONREC_DIRS), prefix=prefix,
                             blank_tools=not keep_tools, strip_history=True, report=blanked,
                             private_templates_only=(d == PRIVATE_DIR and not with_private))
        with zipfile.ZipFile(zp) as zf:
            entries = zf.namelist()
        n_entry = len([n for n in entries if not n.endswith("/")])
        print("built", zp, "entries", len(entries))
        print("  [i] 结构：第一层 %s/（上架版规范），共 %d 个文件条目" % (SKILL_DIR, n_entry))
        leaked_hit = [n for n in entries if n.startswith(SKILL_DIR + "/" + PRIVATE_DIR + "/")
                      and not os.path.basename(n).startswith(PRIVATE_KEEP_PREFIX)]
        tpl_hit = [n for n in entries if n.startswith(SKILL_DIR + "/" + PRIVATE_DIR + "/")]
        if leaked_hit:
            print("  [警告] 本包内含 private/ 内控口径共 %d 个文件——请确认发布对象，勿对外发布！"
                  % len(leaked_hit))
        elif tpl_hit:
            print("  [OK] private/ 仅随包 %d 份样板（企业内控口径未入包）" % len(tpl_hit))
        else:
            print("  [OK] 已排除 private/（企业内控口径未入包）")
        if blanked:
            print("  [OK] 已清空包内 %s 的 tools 段（作者本机路径不随包；使用者跑 "
                  "detect-tools.py --write 写入本机路径）" % "、".join(blanked))
        elif not keep_tools:
            print("  [i] 包内 config.json 的 tools 段本就为空，无需清空")
        bad = verify_zip(zp)
        if bad:
            for b in bad:
                print("  [FAIL] " + b)
            print("  [x] 出包自检未通过：请勿发布，修正后重打。")
            return False
        print("  [OK] 出包自检通过：顶层／SKILL.md 计数／层级（≤%d 级）／体积（≤%d MB）／private 仅样板 五项全过"
              % (PLATFORM_MAX_DEPTH, PLATFORM_MAX_MB))
        print("  [OK] 包内 version.json 只带 latest（history 与 VERSION.md 都不随包：历史不给看）")

        # ---- 封装为 .skill（头部 ＋ 同一个 zip 负载）
        sp = os.path.join(outdir, "%s.%s" % (stem, FMT_EXT["skill"]))
        if fmt in ("both", "skill"):
            meta, nhead = write_skill(zp, sp, product, sid, tag, _date)
            with zipfile.ZipFile(sp) as zf2:
                n2 = len([n for n in zf2.namelist() if not n.endswith("/")])
            same = hashlib.sha256(open(zp, "rb").read()).hexdigest() == meta["payload_sha256"]
            print("built", sp, "（头部 %d B ＋ zip 负载 %d B）" % (nhead, meta["payload_bytes"]))
            print("  [i] 头部元数据：%s ｜ %s ｜ %s ｜ %s ｜ 条目 %d ｜ sha256 %s…"
                  % (meta["product"], meta["id"], meta["version"], meta["date"], meta["entries"],
                     meta["payload_sha256"][:16]))
            print("  [%s] .skill 解开即 %d 条目，负载与 .zip 字节一致"
                  % ("OK" if (n2 == n_entry and same) else "FAIL", n2))
        if fmt == "skill" and os.path.exists(zp):
            os.remove(zp)   # 只要 .skill 时，中间的 zip 不留
        if fmt == "zip" and os.path.exists(sp):
            os.remove(sp)
        # ---- 产物验收（铁律 13.2）：**必须验交付物本身，不验产地**
        # 上面所有自检都只看"包里的字节对不对"，只有这一步是"把包解开、在解出来的东西上真跑"。
        # 失败即删产物：留着半个坏包，早晚被人当成能用的发出去。
        _arts = [x for x in (zp, sp) if os.path.exists(x)]
        _vd_bad = verify_artifacts(_arts)
        if _vd_bad:
            for b in _vd_bad:
                print("  [FAIL] " + b)
            for _x in _arts:
                if os.path.exists(_x):
                    os.remove(_x)
            print("  [x] 产物验收未通过：已删除本次产物，请勿发布（修完重打）。")
            return False
        print("  [OK] 产物验收通过：包解开后在副本里跑 check.py，UTF-8 与 GBK 双环境均 0 错 0 警")
    return True

def read_skill_version(base):
    """从 SKILL.md frontmatter 读取版本串作为发布包标签（同时也是 zip 文件名的一部分）。

    不用写死的默认值：否则版本升级后忘记传 --tag，会静默打出旧版本标签的包。
    """
    try:
        with open(os.path.join(base, "SKILL.md"), encoding="utf-8-sig") as f:
            # 曾经的写法是「读前 4000 字符再匹配」——这是一处隐患：description 会
            # 随版本变长（确实出过 1200 字符时读不到 version 行、静默退化成 v0.0.0
            # 包的事故），4000 只是把窗口往后推，**迟早还会被顶破**。而一旦顶破，
            # 失败方式是静默的：不报错，直接打出 v0.0.0 的包。
            # 改为**读到 frontmatter 结束为止**（第二个 --- 行），与长度彻底解耦。
            buf, delim, n = [], 0, 0
            for ln in f:
                if ln.strip() == "---":
                    delim += 1
                    if delim == 2:
                        break
                    continue
                if delim == 1:
                    buf.append(ln)
                n += 1
                if n > 2000:      # 兜底：frontmatter 异常时不无限读
                    break
        head = "".join(buf)
        m = re.search(r"(?m)^version:\s*([0-9][0-9A-Za-z.\-]*)", head)
        if m:
            v = m.group(1).strip()
            # 四段式要求版本号**带小写 v**：frontmatter 里写 `3.11.5` 或 `V3.11.5` 都统一成 `v3.11.5`
            return "v" + re.sub(r"^[Vv]", "", v)
    except OSError:
        pass
    return "v0.0.0"


if __name__ == "__main__":
    ap = argparse.ArgumentParser(
        description="生成唯一的发布 zip（上架版结构：第一层为技能目录 %s）" % SKILL_DIR)
    ap.add_argument("base", help="技能根目录（含 SKILL.md）")
    ap.add_argument("--out", required=True,
                    help="输出目录（**必填**，且必须在技能根之外）。不设默认值："
                         "旧默认 `<根>/_发布包` 会让发布件在技能目录里越堆越多，"
                         "且不报错、只是目录慢慢变胖。"
                         "规范分发目录恒为 /workspace/dist；落在 /workspace/dev 开发树内会被拦截。")
    ap.add_argument("--include-private", action="store_true",
                    help="将 private/ 一并打入包内（默认排除；内含企业内控口径，慎用）")
    ap.add_argument("--tag", default=None, help="版本标签（默认自动读 SKILL.md frontmatter）")
    ap.add_argument("--keep-tools", action="store_true",
                    help="保留 config.json 里填好的工具路径（默认清空，避免作者本机路径随包外发）")
    ap.add_argument("--format", choices=["skill", "zip", "both"], default="both",
                    help="封装格式（默认 both＝两种都出，主格式为 .skill）："
                         "skill＝只出 .skill；zip＝只出 .zip（平台上传多认这个）")
    ap.add_argument("--date", default=None, metavar="YYYYMMDD",
                    help="文件名日期段（默认打包当天）。需复现某日包或 CI 固定日期时指定；"
                         "此参数**只影响文件名与 .skill 头部**，不改变包内容")
    a = ap.parse_args()
    if a.include_private:
        print("[警告] --include-private 已启用，private/（企业内控口径）将被打入发布包，"
              "请确认发布对象，勿对外发布。")
    if a.keep_tools:
        print("[注意] --keep-tools 已启用：config.json 的工具路径将**原样入包**，"
              "确认这些路径对接收方有效。")
    # `--out` 必填之外还有一道：**不许落在技能根之内**。
    # 只把默认值删掉是不够的——有人手填 `--out .` 或 `--out _发布包` 照样会堆回去，
    # 而堆回去的失败方式极安静（不报错、只让目录变胖）。故按路径实算判定，不按字面。
    _base = os.path.realpath(a.base)
    _out = os.path.realpath(a.out)
    try:
        _inside = os.path.commonpath([_base, _out]) == _base
    except ValueError:          # 不同盘符等无从比较的情形，按「不在根内」处理
        _inside = False
    if _inside:
        print("[错误] --out 不得位于技能根之内：%s" % _out)
        print("       技能根：%s" % _base)
        print("       技能目录只放技能本体；发布件出到根外（如单独的 dist/ 目录）。")
        print("       此限制不是洁癖：发布件堆进技能目录后不报错、只让目录变胖，")
        print("       实测曾堆到「技能目录 32 MB，其中 28 MB 是历史发布件」才被发现。")
        sys.exit(1)
    # 第二道护栏：**不许落在开发工作树 /workspace/dev 之内**（v3.26.19 加）。
    # 真实踩坑：曾手跑 `pack.py ... --out /workspace/dev/dist`，把发布包丢进开发侧深目录，
    # 使用者只在规范分发目录 /workspace/dist 里找——于是"包出了却找不到"。
    # 规范分发目录恒为 /workspace/dist（与 publish.py 的 DIST 一致）；凡经 `publish.py --pack`
    # 出包，--out 本就传 /workspace/dist，不受此限制影响。此处只拦"手填到 dev 树内"的情形，
    # 让错误在出包口当场响亮报出，而不是静默产出一个没人会去翻的包。
    _dev_tree = os.path.realpath("/workspace/dev")
    try:
        _in_dev = os.path.commonpath([_dev_tree, _out]) == _dev_tree
    except ValueError:          # 不同盘符等无从比较的情形，按「不在 dev 树内」处理
        _in_dev = False
    if _in_dev:
        print("[错误] --out 不得位于开发工作树之内：%s" % _out)
        print("       发布包应落到规范分发目录：%s" % os.path.realpath("/workspace/dist"))
        print("       开发工作树（%s）里的包使用者不会去翻，等于\"出了却找不到\"。" % _dev_tree)
        print("       正确做法：直接 `python3 /workspace/dev/publish.py --pack`")
        print("       （它会把包出到 %s 并自动刷台账），或显式 `--out %s`。"
              % (os.path.realpath("/workspace/dist"), os.path.realpath("/workspace/dist")))
        sys.exit(1)
    ok = build(a.base, a.out, a.include_private,
               a.tag or read_skill_version(a.base), a.keep_tools, a.format, a.date)
    sys.exit(0 if ok else 1)
