#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# net-tier: E0  接触文档内容 → 绝对离线，不得引入任何网络库
#   · v3.28.0 起「HTML 在线增强版」（--html-online）只把白名单 CDN（HTML_CDN_ALLOW）的
#     <script src>/<link href> **写进产物 HTML 字符串**，本脚本自身不发起任何请求，故档位仍为 E0。
#     E0 的红线是「脚本不出网」，不是「产物不许含 http 字样」——二者不可混为一谈；
#     白名单域守卫见 check.py::check_html_online_guard。
"""
文档合规审查助手AI合同 · 交付物产出脚本（10 类型 × WORD/MD，统一命名）
===============================================================================
交付物类型（勾选框 · 多选，**一次全部显示供勾选**，产出前询问用户）：
  1) 修订版（首选）        2) 审查意见批注版      3) 审查意见报告
  4) 清洁版                5) 红线标记修订版      6) 原文脱敏版
  7) 原文照录版            8) 文件比对报告        9) 新旧比对       10) 模板版
  · 编号排序＝修订版 1 置前，其余按使用者指定顺位（2 批注／3 报告／4 清洁／5 红线／6 脱敏／7 照录／8-10 新建）；
    编号一经发布不再变动，新增取下一个空号（设计文档 §2.4）；本次 B–E 顺位重排系使用者明确指定，为唯一例外。
  · 未勾选时默认只产出 1 一类（修订版；--types 可显式指定，亦可用中文类型名）。
  · 类型 1（修订版）：Word 原生修订痕迹（w:ins/w:del），可逐条接受/拒绝；
    **只标到改动的最小范围**——句读对齐后对改写块再做字符级细分，差异过大才整段替换。
    **给 --source-docx 时走原稿级修订**：在原稿既有 run 之间插痕迹，版式沿用原稿。
  · 类型 5（红线标记修订版）：粒度同 1，痕迹改用灰色删除线／红色下划线，不依赖 Word 修订功能。
    **给 --source-docx 时同样以原稿为底**（同一套定位逻辑，痕迹换成纯格式标记）。
  · 类型 2（批注版）：**原稿就地批注**——给 `--source-docx` 时以原稿为底，正文一字不改，
    每条意见以 Word 批注锚定到原稿对应段落；无原稿时才回退「重建清单」形态，
    并在文件名与文档属性标注「非原稿批注」（与 1 修订版同一条硬性要求）。
    需 python-docx>=1.2，低版本回退重建形态并标注。`--comments` 为兼容保留的等价开关。
  · **不人为增加抬头（保持原版观感）**：1、4、5、6、7 五类＝还原原文的交付物，
    标题即原文标题（**不加「（修订模式）」等类型后缀**）、正文**不加「说明：…」段**；
    类型／审查人／轮次／时间写入 **docx 核心属性**（资源管理器右键「属性」即见）与文件名。
    1、5 另在标题上挂 **1 条「这是什么文件」批注 ＋ 每处修改 1 条意见批注**；
    4、6、7 **零批注**（可能对外发出或纯原文转录，不夹带内部审查意见）。
    2 批注版走原稿路线时正文即原稿，同样不加抬头；只有降级重建形态才是新写文书。
    报告类（2、8、9、10）是本技能新写的文书，标题与报告免责声明属文书固有内容，不适用此节。
  · 类型 8（文件比对报告）：比对**两份文件 / 两个版本**（如对方回稿 ↔ 我方上版），
    输入 spec.compare{a_text,b_text,a_label,b_label}，或命令行 --cmp-a/--cmp-b 指定文本文件；
    未提供两份全文时，自动降级为「条款级变更台账」（原文 ↔ 修改后）。
  · 类型 9（新旧比对）：同一份文档的改前/改后条款级左右对照表。
  · 类型 10（模板版）：由「撰写合同模板」与「转模板」两条链路产出——
    占位符说明表 ＋ 模板正文 ＋ 可选条款区（逐条挂批注）＋ 使用须知；spec.template 见下方字段说明。
    占位符一旦填实即成为具体合同，须经执业律师复核。

文件格式（--formats，逗号分隔）：
  docx   —— Word
  md     —— Markdown
  excel  —— Excel（openpyxl；比对/报告/照录/脱敏/清洁均有对应工作面）
  pdf    —— PDF（由已生成的 docx 经 LibreOffice 无头转换；`render.pdf_export=false` 可关闭）
  html   —— 网页浏览版（**单文件、零外部资源**：CSS/JS 全内联，断网可开、可直接转发）
           · 顶部固定目录导航（锚点服务端生成，禁用 JS 也能跳）、点击标题折叠/展开条款、
             右上角「打印 / 存 PDF」（@media print 已排 A4 版心并隐藏导航与按钮）；
           · 由 md 转换；**优先用 markdown 库**，未安装则自动降级内置转换器（不报错、不阻断）；
           · 评级 ★/★★/★★★ 着色为三色标签（高红／中橙／低绿，与三色分级同一套色值）。

排版样式档位（--style，或 spec.style、config.json 的 render.style）：
  default  —— 不改动版式（保持既有的不居中、不缩进）
  contract —— 合同风（**默认**）：文档标题居中、条款标题加粗不缩进、正文首行缩进 2 字符、行距 1.5
  official —— 公文风：标题居中二号、正文三号首行缩进
  · 只对 **1、3、4、6、7** 五类（要还原原文观感的交付物）生效；报告类 2、5、8、9、10 本就是新写文档，不套用。
  · 说明：10 类 docx 均按 spec 重建、不读原文档格式（扫描件/OCR/粘贴文本亦无格式可继承），
    故以「按文本特征推断段落角色 ＋ 样式档位」补齐版式，而非还原原稿。

审查人：**由使用者自己填**，AI 不得替填、不得沿用上一位。写入文件名 `<审查人>` 字段，并作为 Word 真实修订的修订者（w:author）。读取顺序：--reviewer > spec.reviewer > 环境变量 REVIEWER；
仍为空时交互终端现场追问**最多三次**（每次附一条署名理由），三次皆空即按兜底署名「LAWYER」出件，
**不静默、不退出**——兜底名会同时写进终端提示与产物，收件人一眼能看出这份意见没有自然人署名。
非交互环境（无 tty，由 AI 调用）不问，直接兜底并打印提示：**兜底是最后防线，不是省掉询问的捷径**，
AI 侧必须先按 SKILL.md 1.0.2 第 10 项问满三次。

工具路径与默认工作目录由 `scripts/config.json` 提供（见 `_config.py`）；命令行参数优先。

用法：
  python make-docx.py spec.json --reviewer <审查人姓名> [--out D:\某目录] [--subdir 采购合同A] [--types ...] [--formats docx,md,excel,pdf,html] [--cmp-a 旧版.txt --cmp-b 新版.txt] [--ts ...]
  默认输出目录：<工作根目录>\输出（工作根目录按候选链自动探测，见 set-workdir.py；
                可用 --out 覆盖；--subdir 建子文件夹）
  （--ts 建议由 AI 传入准确时间，勿依赖本机时钟）
  --types 可用 slug（tracked/reportc/report/clean/redline/masked/original/diff/compare/template）或中文类型名。
  --source-docx <原稿.docx>：半档C 排版保真，对 1修订版/2批注版/4清洁版/5红线版/6脱敏版/7照录版 生效；
                            1、5 在原稿既有 run 之间插修订痕迹（w:ins/w:del 或红线格式），
                            2 只挂批注、正文一字不改，4、6、7 只做段落级替换文字；均保留原稿版式。
                             **格式预读**：按文件头判断真实格式（不看扩展名）——.docx 直接用；
                             Word 97-2003 二进制（.doc 及改过扩展名的）用 LibreOffice 转成 .docx 后使用；
                             转换不可用或条款定位不到则自动回退样式档位，并按降级口径标注。
spec.json 关键字段：
  name / source / report_title / disclaimer / reviewer / round
  clauses[]: heading / original / revised / rating / basis / comment
             （报告各节还会读 against_me/bool、dim/str——失衡画像用；缺则降级不误出件）
  original_text（可选）：原文照录版/原文脱敏版 需要（全文文本）
  compare{a_label,a_text,b_label,b_text}（可选）：文件比对报告 需要（两份全文）
  template{name,placeholders[],body,optional[],notes}（可选）：模板版 需要（转模板 / 撰写模板）
  —— 报告类（type 3）各节（v3.55.0，报告各节交脚本算＋填，见 doc-ir.report_sections）——
  items[]（可选）：判定器输入（clause/text/risk/concession_hint…）。给了就算让步分布／签否／判定留痕，
           不给这三节写明「按 4.1-4.6 人工判」的降级原因，不静默省略。
  side（可选）：我方立场（甲方／乙方）。给了且有 clauses 星级就算失衡画像；
           立场未定时该节明确「不印偏向判断」（同一份合同甲乙结论相反）。
  sections{}（可选）：只能 AI 写的叙述节，脚本不代笔——
           overall 总体评估 / structure 结构完整性 / legal_index 法律依据索引 /
           concession 让步策略与底线清单 / pre_sign 上签前置清单。
           能算的节（风险分布／让步分布／失衡画像／签否／判定留痕）由脚本调 decision/imbalance 出，
           不占 sections 字段。docx/md/html 三端共用同一套节，消除「意见写两遍」。
依赖：python-docx（>=1.2，支持批注）；openpyxl（Excel 导出）；LibreOffice（PDF 导出，可选；
      亦用于把 .doc/.wps/.rtf 转成 .docx 供原稿做底，缺失时这几类老格式降级并标注）；
      markdown（HTML 导出，可选——缺失时自动降级内置转换器，HTML 照样出）。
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
import os, re, sys, json, argparse, datetime, random, difflib, copy, unicodedata, tempfile
from docx import Document
from docx.shared import RGBColor, Pt, Cm
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import parse_xml, OxmlElement
from docx.oxml.ns import nsdecls, qn
from docx.text.run import Run
from lxml import etree

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import desensitize as _d
except Exception:
    _d = None
try:
    import _config as _cfgmod
    _CFG = _cfgmod.load()
except Exception:
    _cfgmod = None
    _CFG = {}

# ---- 引擎加载（v3.31.0）：内容层 / 风格引擎 / 格式引擎 三个独立脚本 ----
#
# 为什么不能一句 `from doc_ir import …`：本项目的脚本名沿用连字符（make-docx.py、
# doc-ir.py、format-engine.py），而 **import 语句无法导入带连字符的模块名**——
# `import doc_ir` 直接 ModuleNotFoundError（实测）。故须先把文件按「下划线名」注册进
# sys.modules，之后那句 import 才成立。
#
# 三个坑（都实测踩过，别再踩）：
#   ① 不能直接用 importlib.util.spec_from_file_location("doc-ir", path)：模块 __name__
#      会带连字符，随后 `from doc_ir import …` 仍 ImportError——同一个坑换个入口。
#   ② 不能拿 FileFinder 找到的 loader 直接 exec：它绑定的名字是 'doc-ir'，会报
#      「loader for doc-ir cannot handle doc_ir」。
#   ③ 必须用**裸名导入**（from doc_ir import func），不能 `import doc_ir as X` 后调
#      X.func()：check.py 的「导图单一真源」守卫按 ast.Name 认调用点，属性调用会让守卫变瞎。
import importlib.util
from importlib.machinery import FileFinder, SourceFileLoader   # noqa: E402

_HERE = os.path.dirname(os.path.abspath(__file__))
_FINDER = FileFinder(_HERE, (SourceFileLoader, [".py"]))


def _load_engine(dashed, plain):
    """把 <dashed>.py 以 <plain> 之名载入 sys.modules；缺文件即报错（不许静默降级）。"""
    sp = _FINDER.find_spec(dashed)
    if sp is None:
        raise ImportError("引擎脚本 %s.py 缺失——本脚本无法完成任何产出" % dashed)
    lob = SourceFileLoader(plain, sp.origin)      # 名字相符的装载器（坑②）
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(plain, lob))
    _sys.modules[plain] = mod
    lob.exec_module(mod)
    return mod


_load_engine("revision-engine", "revision_engine")  # 保真修订引擎（v3.47.15，能力 11 真源）
                                                   #   ——细粒度 diff＋原稿级修订注入＋保真审计
                                                   #   单一真源；须在 doc-ir 之前载入（doc-ir 引用它）
_load_engine("doc-ir", "doc_ir")                  # 第 17 号引擎：内容层
_load_engine("style-engine", "style_engine")      # 第 19 号引擎：风格
_load_engine("format-engine", "format_engine")    # 第 18 号引擎：格式

_load_engine("rev-humanize", "rev_humanize")       # 第 36 号脚本：修订痕迹拟真层（时间轴）
from rev_humanize import humanize_file as _rh_humanize

from doc_ir import (clauses, title, template_spec, template_name, original_text,
                    diff_rows,
                    DIFF_HEADERS, DIFF_KEYS, mm_tree,
                    report_sections, _PRE_CLAUSE_KEYS)
# 保真修订引擎：细粒度 diff＋原稿级修订注入＋保真审计的真源（v3.47.15 起归集，
# doc-ir/make-docx 原有实现已逐字迁入，此处只引用不再各养一份）。
from revision_engine import (inline_diff, md_diff_text,               # noqa: F401
                            _rev_norm, _rev_para_text, _rev_plain_runs, _rev_merge_runs,
                            _rev_rpr, _rev_make_run, _rev_existing_ids, _rev_next_id,
                            _rev_write_para, _rev_all_paras, _rev_locate, _rev_find_span,
                            _rev_splice,
                            meta_leak_violations, meta_leak_marks, ops_identity_ok,
                            snapshot_texts, verify_trackchanges, verify_redline,
                            whole_block_violations, accept_view, accept_view_violations,
                            spec_truncation_violations,
                            _REV_IDS)
# 风格引擎：样式档位 ＋ 段落角色推断 ＋ 版式套用（只认 python-docx 的段落对象；
# md/html/pptx/svg 各有自己的版式真源，不走这里）。
from style_engine import (STYLE_ORDER, STYLE_PRESETS, set_style, para_role, apply_role,
                          add_title, add_report_title, add_clause_title, apply_text)
import style_engine as _stylemod   # 读当前档位（STYLE 是可变全局，import 名字会固化旧值）
# 格式引擎：excel/md/html/pptx/svg/png/pdf 的写出与渲染＋格式家族真源
# （FORMAT_ALL / FORMAT_LABEL / HTML_CDN_ALLOW / PPT_TYPES / MINDMAP_TYPES 都在那边，
#   本脚本与 check.py 都从它读——格式真源只有一处，文档与守卫才不会各说各话）。
from doc_ir import RenderCtx, Artifact
from format_engine import (FORMAT_FALLBACK, FORMAT_ALL, FORMAT_LABEL, HTML_CDN_ALLOW,
                           PPT_TYPES, MINDMAP_TYPES, DOC_EXCEL_GEN, MD_GEN, PPT_GEN,
                           MINDMAP_GEN, IMAGE_TYPES, IMAGE_DEFAULT, IMG_TYPES,
                           export_pdf, export_pptx, export_mindmap,
                           export_image, export_image_mindmap,
                           summary_dir, export_summary_mindmap, html_page, md_to_html,
                           md_meta_line)
BASE_DIR = (_cfgmod.workdir(_CFG, "base_dir") if _cfgmod
            else os.path.join(os.path.expanduser("~"), "文档合规审查报告"))
IN_DIR   = os.path.join(BASE_DIR, "输入")
OUT_DIR  = (_cfgmod.workdir(_CFG, "out_dir") if _cfgmod else "") or os.path.join(BASE_DIR, "输出")
SOFFICE  = (_cfgmod.tool(_CFG, "soffice") if _cfgmod else "soffice")
PDF_EXPORT = (bool(_cfgmod.render_opt(_CFG, "pdf_export")) if _cfgmod else True)
PDF_TIMEOUT = (int(_cfgmod.render_opt(_CFG, "pdf_timeout_sec") or 180) if _cfgmod else 180)
BRAND_LOGO_DEFAULT = (_cfgmod.render_opt(_CFG, "brand_logo") if _cfgmod else False)
BRAND_IMG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "assets", "brand-header.png")
BRAND_RED = "9E2318"

# ── 审查人署名 ────────────────────────────────────────────────────────────────
# 署名不是格式问题：文书上写谁，谁就是这份意见的责任主体；Word 修订痕迹里的
# w:author 也是这个名字，对方逐条接受/拒绝时看到的就是它。所以名字必须由使用者
# 自己给——AI 猜一个、或沿用上一位，等于替人担责。
REVIEWER_FALLBACK = "LAWYER"
_REVIEWER_TRIES = 3
_REVIEWER_ASKS = (
    "请输入审查人姓名（写入文件名与 Word 修订者，收件人凭它确认这份意见由谁负责）：",
    "这份意见书上会印审查人署名，修订痕迹里的修订者也显示这个名字——"
    "对方逐条接受／拒绝修改时看到的就是它。请填姓名：",
    "最后一次：仍不填将按「%s」署名。署名缺位意味着这份文书没有自然人担责主体，"
    "对外发出后难以追溯是谁的意见。请填姓名，或回复「兜底」直接采用：" % REVIEWER_FALLBACK,
)
_REVIEWER_TAKE_FALLBACK = ("兜底", "默认", "无", "不填", "-")


def _ask_reviewer():
    """交互终端问满三次；拿到名字或三次皆空即返回 (姓名, 实际问了几次)。

    为什么是三次而不是问到填为止：第一次多半是没注意，第二次是没意识到要紧，
    第三次之后就是明确不填了——再问下去是替使用者做决定，不是帮他。三次一过
    按兜底名出件，并把「没有自然人署名」这件事明说出来，收件人自会判断。
    """
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return REVIEWER_FALLBACK, 0
    for i, q in enumerate(_REVIEWER_ASKS, 1):
        try:
            v = input("[make-docx] %s" % q).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            v = ""
        if v in _REVIEWER_TAKE_FALLBACK:
            return REVIEWER_FALLBACK, i
        if v:
            return v, i
        if i < _REVIEWER_TRIES:
            print("[make-docx] 审查人未填（第 %d/%d 次）。" % (i, _REVIEWER_TRIES))
    return REVIEWER_FALLBACK, _REVIEWER_TRIES


def _as_bool(v):
    """配置值转布尔：`bool("false")` 是真——手改 config 写 `"false"` 会把品牌页眉静默打开。"""
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes", "on")
    return bool(v)


def apply_brand_header(doc, height_cm=1.2):
    """页眉品牌标识（`--brand` 或 `render.brand_logo` 打开时）。

    **只在「重建档位」用**：原稿做底时页眉是客户的信头，覆盖它等于毁稿。
    互斥拦截在 main() 里做，这里只管画，不再判该不该画——判据只有一处。

    分隔线用**段落底边框**而不是图片横线：图片线随缩放变粗变细，
    且换纸型时宽度对不上版心；边框永远跟着段落走。
    """
    for sec in doc.sections:
        sec.header.is_linked_to_previous = False
        p = sec.header.paragraphs[0] if sec.header.paragraphs else sec.header.add_paragraph()
        for r in list(p.runs):                     # 清掉模板残留文字，避免与标识并排
            r._element.getparent().remove(r._element)
        p.alignment = WD_ALIGN_PARAGRAPH.LEFT
        p.add_run().add_picture(BRAND_IMG, height=Cm(height_cm))
        pPr = p._p.get_or_add_pPr()
        for old in pPr.findall(qn("w:pBdr")):
            pPr.remove(old)
        bdr = OxmlElement("w:pBdr"); bot = OxmlElement("w:bottom")
        bot.set(qn("w:val"), "single"); bot.set(qn("w:sz"), "6")
        bot.set(qn("w:space"), "4");    bot.set(qn("w:color"), BRAND_RED)
        bdr.append(bot)
        # OOXML 对 pPr 子元素有schema 顺序：pBdr 必须排在 shd/tabs/spacing/jc 之前。
        # 直接 append 会排到 jc 之后，Word 严格校验时报「文件有问题需修复」——门禁查不出这种错。
        pPr.insert_element_before(bdr, *(
            "w:shd", "w:tabs", "w:suppressAutoHyphens", "w:kinsoku", "w:wordWrap",
            "w:overflowPunct", "w:topLinePunct", "w:autoSpaceDE", "w:autoSpaceDN",
            "w:bidi", "w:adjustRightInd", "w:snapToGrid", "w:spacing", "w:ind",
            "w:contextualSpacing", "w:mirrorIndents", "w:suppressOverlap", "w:jc",
            "w:textDirection", "w:textAlignment", "w:textboxTightWrap", "w:outlineLvl",
            "w:divId", "w:cnfStyle", "w:rPr", "w:sectPr", "w:pPrChange"))
        # 正文给标识让位：页眉内容底 ≈ header_distance + 标识高，正文若仍从上边距起步，
        # 红色分隔线会紧贴标题（实测仅 0.7mm，肉眼就是"线压在标题上"）。
        # 差额补进上边距——信头本来就该吃版心，公文标准的上边距也是 3.7cm。
        _need = sec.header_distance.cm + height_cm + 0.8
        if sec.top_margin.cm < _need:
            sec.top_margin = Cm(round(_need, 2))
    return len(doc.sections)

REVIEWER = ""; ROUND = "1"; TS = ""; SOURCE = "contract"
SLUGS = {
    "tracked":  "修订版",
    "reportc":  "审查意见批注版",
    "report":   "审查意见报告",
    "clean":    "清洁版",
    "redline":  "红线标记修订版",
    "masked":   "原文脱敏版",
    "original": "原文照录版",
    "diff":     "文件比对报告",
    "compare":  "新旧比对",
    "template": "模板版",
}
# 10 类交付物（勾选框 · 多选，一次全部显示供勾选；顺序即清单排列顺序）
# 编号排序规则（v3.27.0 定稿，本次按使用者指定重排 B–E）：修订版 1 置前，其余按指定顺位
# （保真类 2批注/4清洁/5红线/6脱敏 → 照录类 7 → 新建类 8/9/10）。
# **编号一经发布不再变动**：新增交付物取下一个空号，不得插队重排（设计文档 §2.4）；
# 本次 B–E 顺位重排系使用者明确指定，为唯一例外。
TYPE_ORDER = ["tracked", "reportc", "report", "clean", "redline",
              "masked", "original", "diff", "compare", "template"]
# 用户未勾选时的默认产出：仅 1 修订版（使用者指定，默认只这一类）
DEFAULT_TYPES = ["tracked"]

# ---- 保真档位体系（设计文档：maint/design/保真档位体系-设计说明-v3.1-定稿.md）----
# 第 1 步（立体系，行为不变）：仅登记要求类型真源与解析器，生成流程暂不消费；
# 第 2 步（切档位）起由 resolve_tier() 统一判定并四处外显（文件名/属性/报告注记/终端汇总）。
# 键序必须与 TYPE_ORDER 完全一致（含顺序），由 check.py::check_tier_requirement 守卫。
TIER_REQUIREMENT = {
    "tracked":  "ORIGINAL_STRICT",       # 1 修订版：任何情况都必须原稿级
    "reportc":  "ORIGINAL_STRICT",       # 2 审查意见批注版
    "report":   "CITE_FIDELITY",         # 3 审查意见报告：版式 NEWDOC，引文须逐字取自原稿
    "clean":    "ORIGINAL_STRICT",       # 4 清洁版
    "redline":  "ORIGINAL_STRICT",       # 5 红线标记修订版
    "masked":   "CONTENT_ONLY",          # 6 原文脱敏版：只管内容，不管版式
    "original": "ORIGINAL_IF_AVAILABLE", # 7 原文照录版：有原稿必须原稿级，无原稿降级即合规
    "diff":     "NEWDOC_ONLY",           # 8 文件比对报告
    "compare":  "NEWDOC_ONLY",           # 9 新旧比对
    "template": "NEWDOC_ONLY",           # 10 模板版
}
# 五种要求类型（互斥）。新增取值须先过 check.py::check_tier_requirement 第 3 条。
TIER_LEVELS = ("ORIGINAL_STRICT", "ORIGINAL_IF_AVAILABLE",
               "CITE_FIDELITY", "CONTENT_ONLY", "NEWDOC_ONLY")
# 档位落点（运行时实际到达的档）：ORIGINAL / QUASI_A / QUASI_B / CONTENT_ONLY / NEWDOC
TIER_TIERS = ("ORIGINAL", "QUASI_A", "QUASI_B", "CONTENT_ONLY", "NEWDOC")
# 要求类型 → 允许落点（相容矩阵；check.py 第 4 条据此校验运行时产物）
TIER_ALLOWED = {
    "ORIGINAL_STRICT":       ("ORIGINAL", "QUASI_A", "QUASI_B"),
    "ORIGINAL_IF_AVAILABLE": ("ORIGINAL", "QUASI_A", "QUASI_B"),
    "CITE_FIDELITY":         ("NEWDOC",),
    "CONTENT_ONLY":          ("ORIGINAL", "QUASI_A", "QUASI_B", "NEWDOC"),
    "NEWDOC_ONLY":           ("NEWDOC",),
}


def resolve_tier(slug, src_probe, produced_state):
    """单一档位解析器（设计 §4.1）。第 1 步暂无消费者，行为不变。

    参数：
      slug            交付物代号（TYPE_ORDER 之一）
      src_probe       prepare_source 产出的探测结果（kind/reason/layout_hints）
      produced_state  {slug: "ok" | "fallback:<原因>"}，生成函数回填
    返回：
      (tier, reason, source_kind)——tier ∈ TIER_TIERS。
    """
    req = TIER_REQUIREMENT.get(slug, "NEWDOC_ONLY")
    state = produced_state.get(slug, "ok")
    if req == "NEWDOC_ONLY":
        return ("NEWDOC", "", src_probe.get("kind", "none"))
    if req == "CITE_FIDELITY":
        return ("NEWDOC", "", src_probe.get("kind", "none"))
    if req == "CONTENT_ONLY":
        return ("CONTENT_ONLY", "", src_probe.get("kind", "none"))
    # ORIGINAL_STRICT / ORIGINAL_IF_AVAILABLE：看是否拿到可用原稿
    kind = src_probe.get("kind", "missing")
    usable = kind in ("word", "ole2") and state in ("ok", "partial")
    if usable:
        # partial＝已在原稿上改/批、部分条款没落位——仍是原稿做底（ORIGINAL），
        # 部分落位详情由文档属性承担（set_meta fallback 段），文件名不打档位标记
        return ("ORIGINAL", ("部分条款未在原稿落位" if state == "partial" else ""), kind)
    # 无可用原稿
    if req == "ORIGINAL_IF_AVAILABLE":
        hints = src_probe.get("layout_hints")
        return (("QUASI_A", "无可用原稿，按可用版式线索重建", kind) if hints
                else ("QUASI_B", "无可用原稿且无版式线索，按模板重建", kind))
    return ("QUASI_B" if not src_probe.get("layout_hints") else "QUASI_A",
            "未达到原稿级（原稿不可用或做底失败）", kind)


def esc(s): return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
def now(): return datetime.datetime.now().isoformat(timespec="seconds")
def _rid(): return str(random.randint(100000, 999999))

HUMANIZE = True          # 拟真默认开：修订/批注版的时间轴与属性按审阅节奏重排（--no-humanize 关）
LOCAL_TZ_H = int(datetime.datetime.now().astimezone().utcoffset().total_seconds() // 3600)


def ts_clock():
    """把 TS（20261127-1400）转成「YYYY-MM-DD HH:MM」钟面时间；不可解析则 None。

    拟真以它作终点：末条修订落在文件名标注的产出时刻之前。否则会出现
    「文件名 20261127-1400，修订记录却排到 15:41」——文件比自己的修改还早。
    """
    try:
        return datetime.datetime.strptime(TS, "%Y%m%d-%H%M").strftime("%Y-%m-%d %H:%M")
    except Exception:
        return None


def humanize_docx(path):
    """就地重排一份修订/批注版的痕迹时间轴。失败只提示，不影响已产出的文件。"""
    if not HUMANIZE:
        return
    try:
        r = _rh_humanize(path, out=path, author=REVIEWER or None,
                         end=ts_clock(), tz=LOCAL_TZ_H)
    except Exception as e:                                   # noqa: BLE001
        print("[make-docx] 提示：修订拟真未生效（%s）——痕迹时间仍为生成时刻" % e)
        return
    print("[make-docx] 修订拟真：%d 条痕迹排入 %s–%s（%d 分钟 / %d 段会话 / 首读 %d 分）"
          % (r["marks"], r["t0"].strftime("%H:%M"), r["t1"].strftime("%H:%M"),
             int(r["span_min"]), len(r["sessions"]), r["first_read"] // 60))
    if r["flat"]:
        print("[make-docx] 提示：%d 处段内偏移越段已压平（该段 diff 碎片偏多）" % r["flat"])


def sanitize(name):
    s = re.sub(r"[\s]+", "-", (name or "contract").strip())
    s = re.sub(r"[\\/:*?\"<>|（）()【】\[\]·、,，]+", "", s)
    return s[:40] or "contract"

# 走原稿做底判定链的要求类型（v3.27.0：SRC_SLUGS 三类白名单废除，改由 TIER_REQUIREMENT 驱动，
# 避免新增保真类时漏登记白名单——clean/masked/original 正是漏在外面的那三类）
_SRC_REQ = ("ORIGINAL_STRICT", "ORIGINAL_IF_AVAILABLE")
# （v3.27.0）REV_DEGRADED 已废除：档位由 resolve_tier 统一判（fallback 状态直接传参），不再经全局中转


def outname(slug, ext="docx", tier=""):
    """文件名＝源_类型[_档位标记]_审查人_r轮次_时间.ext（v3.27.0 档位体系）。

    档位标记是保真档位「四处外显」之一（另三处：文档属性、报告注记、终端汇总）：
      ORIGINAL / NEWDOC / CONTENT_ONLY 不加标记（本就达标或本就不保版式）；
      QUASI_A → 「-准原稿A」（有版式线索，已尽量贴近原稿版式重建）；
      QUASI_B → 「-准原稿B」（无版式线索，纯模板重建）。
    旧的「-降级／-降级-部分」弃用——「降级」降到了哪里说不清，新标记直接说出档位；
    「-降级-部分」的部分落位信息改由文档属性承担（set_meta 的 fallback 段）。
    """
    tag = ""
    if tier in ("QUASI_A", "QUASI_B"):
        tag = "-准原稿" + tier[-1]
    return f"{SOURCE}_{SLUGS[slug]}{tag}_{REVIEWER}_r{ROUND}_{TS}.{ext}"

def tracked_ins(p, text):
    p._p.append(parse_xml(f'<w:ins {nsdecls("w")} w:id="{_rid()}" w:author="{esc(REVIEWER)}" w:date="{now()}"><w:r><w:t xml:space="preserve">{esc(text)}</w:t></w:r></w:ins>'))

def tracked_del(p, text):
    p._p.append(parse_xml(f'<w:del {nsdecls("w")} w:id="{_rid()}" w:author="{esc(REVIEWER)}" w:date="{now()}"><w:r><w:delText xml:space="preserve">{esc(text)}</w:delText></w:r></w:del>'))

# 原文脱敏版默认 **12 类全脱**（含信用代码/金额/地址/人名；比例不脱）。
# 真源＝desensitize.py 的 ALL_TYPES，此处直接取用，避免两处各写一份而漂移。
MASK_TYPES = (_d.ALL_TYPES.split(",") if _d is not None
              else ["idcard", "phone", "bank", "email", "postcode", "im",
                    "uscc", "amount", "addr", "name"])

# 细粒度修订（句读对齐＋字符级细分）、差异台账、模板 spec 已抽到 doc-ir.py（v3.31.0）


# ---------- 交付物说明：写进文档属性／批注，不占正文版面 ----------
# 当前正在写入的档位（主流程在生成前设置，set_meta 写入文档属性；不属于档位体系的类保持空串）
CURRENT_TIER, CURRENT_TIER_REASON, CURRENT_SRC_KIND = "", "", ""
# 全轮档位台账：slug → (tier, reason)；3 审查意见报告的保真注记（§3.3）由此读取。
# report 在主流程中被挪到最后生成，正是为了保证台账到报告生成时已完整。
TIER_LEDGER = {}

def set_meta(doc, spec, slug, fallback=""):
    """类型／审查人／轮次／时间 → docx 核心属性（资源管理器右键属性即见，正文不留痕）。

    10 类一律写入（报告类的标准 applicable 对象不同，但同样不该在正文里重复元数据）。
    fallback 非空＝本件属「原稿底稿硬性要求」的降级产出，降级原因一并写进属性
    （文件名与报告"总体评估"两处由调用方负责，三处缺一不可）。
    """
    try:
        cp = doc.core_properties
        if slug in ("report", "reportc"):
            t = spec.get("report_title") or "文档合规审查意见报告"
        elif slug == "template":
            t = template_spec(spec).get("name") or (title(spec) + "（模板版）")
        elif slug in ("compare", "diff"):
            t = "%s（%s）" % (title(spec), SLUGS.get(slug, slug))
        else:
            t = title(spec)
        cp.title = t
        cp.author = REVIEWER or "AI 文档合规审查助手"
        cp.category = SLUGS.get(slug, slug)
        cp.keywords = "%s; %s; r%s" % (SLUGS.get(slug, slug), REVIEWER, ROUND)
        cp.comments = ("交付物类型：%s ｜ 审查人：%s ｜ 轮次：r%s ｜ 生成时间：%s"
                       % (SLUGS.get(slug, slug), REVIEWER, ROUND, TS))
        if CURRENT_TIER:
            # v3.27.0 档位体系「四处外显」之二：文档属性（文件名/报告注记/终端汇总为另三处）。
            # 写进 docProps/custom.xml：资源管理器不直接显示，但程序可读、审计可查。
            cp.comments += ("\n保真档位：%s%s" % (CURRENT_TIER,
                            ("（%s）" % CURRENT_TIER_REASON) if CURRENT_TIER_REASON else ""))
            cp.keywords += "; 档位:%s" % CURRENT_TIER
            doc.custom_properties["dcr-fidelity-tier"] = CURRENT_TIER
            if CURRENT_TIER_REASON:
                doc.custom_properties["dcr-fidelity-reason"] = CURRENT_TIER_REASON
            if CURRENT_SRC_KIND:
                doc.custom_properties["dcr-source-kind"] = CURRENT_SRC_KIND
        if fallback:
            # 两种降级不能混为一谈：完全没落到原稿（重建）vs 部分条款没落位（仍是原稿件）
            # 2 批注版的落位与否看 COMMENT_FALLBACK（tracked/redline 用 REV_FALLBACK），
            # 措辞也随类型变：批注版「没落位」＝这条意见没挂上，不是正文没改。
            _is_cm = (slug == "reportc")
            _st = COMMENT_FALLBACK if _is_cm else REV_FALLBACK
            _act = "批注" if _is_cm else "改"
            if _st.get("hit"):
                cp.comments += ("\n⚠ 降级（部分）：本件已在原稿上%s，但%s——补全原稿或核对条款标题后可重跑"
                                % (_act, fallback))
            else:
                cp.comments += ("\n⚠ 降级：%s（原因：%s）——补交可编辑原稿 .docx 后可重跑获得%s"
                                % ("非原稿批注" if _is_cm else "非原稿修改", fallback,
                                   "原稿就地批注" if _is_cm else "原稿级修改"))
    except Exception:
        pass
    return doc


DELIVERY_NOTE = {
    "tracked": "本文件为《{t}》的修订版：删除线是原文、下划线是修改后文本，可在 Word/WPS「审阅」中逐条接受或拒绝。",
    "redline": "本文件为《{t}》的红线标记修订版：灰色删除线是原文、红色下划线是修改后文本，不依赖 Word 修订功能（修订版在无可用 .docx 原稿时降级而来）。",
    "template": "本文件为《{t}》的模板版：{{ }} 占位符须逐项填写，可选条款区按本次交易情形取舍；"
                "占位符一旦填实即成为具体合同，须经执业律师复核后方可使用。",
}


def can_comment(doc):
    return hasattr(doc, "add_comment") and hasattr(doc, "comments")


def add_delivery_note(doc, runs, slug, spec=None):
    """标题上挂 1 条「这是什么文件」批注；批注不可用则静默跳过（不落到正文）。"""
    tpl = DELIVERY_NOTE.get(slug)
    if not tpl or not runs or not can_comment(doc):
        return False
    txt = tpl.format(t=title(spec)) + "\n审查人：%s ｜ 轮次：r%s" % (REVIEWER, ROUND)
    try:
        doc.add_comment(runs, text=txt, author=REVIEWER or "AI 文档合规审查助手",
                        initials=(REVIEWER or "AI")[:3])
        return True
    except Exception:
        return False


def _note_fields(c):
    """一条审查意见的四个字段，**统一顺序**：评级→风险描述→修改建议→法律依据（v3.36.0 定稿）。

    2 批注版、修订版/红线版条款批注、原稿就地批注、报告正文、Excel 审查意见表共用此顺序，
    避免同一条意见在不同交付物里长得不一样。
    """
    if not (c.get("rating") or c.get("comment") or c.get("basis") or c.get("revised")):
        return []
    return [("【评级】", c.get("rating") or "—"),
            ("【风险描述】", c.get("comment") or "—"),
            ("【修改建议】", c.get("revised") or "—"),
            ("【法律依据】", c.get("basis") or "—")]


def _note_text(c):
    """一条审查意见的批注正文（纯文本形态，供不支持富文本批注的降级路径使用）。"""
    return "\n".join("%s%s" % (k, v) for k, v in _note_fields(c))


RATE_COLOR = RGBColor(0xFF, 0x00, 0x00)   # 星级红色（与报告标题星级同一套色值）

# ---------- v3.47.14：非正文提示性文字统一红字 ----------
# 口径：所有非正文提示性文字（免责声明、起草说明与免责、使用须知、编制说明、
#       交付说明、保真/溯源说明、降级提示、以及可选的提示语固定句）在 docx 里
#       一律红字；正文条款保持原色。提示语可缺省，一旦出现必须是 NOTICE_HINT 这句、
#       且单独一行（文案约束写在 SKILL.md，脚本只管上色与兜底）。
NOTICE_RED = RGBColor(0xFF, 0x00, 0x00)   # 提示性文字专用红（与星级同色值，语义不同）
NOTICE_HINT = "仅为提示语，正式版须删除本段提示语！"

# 提示段标题：命中后整段红，并向后延伸覆盖紧随的说明正文（遇到下一个标题段停）。
# 这是给 AI 现场写进文书正文的「起草说明与免责」留的落点——脚本本不认识它是提示。
NOTICE_TITLES = (
    "起草说明与免责", "免责声明", "使用须知", "编制说明", "交付说明",
    "保真说明", "溯源说明", "版本留痕", "要素确认与待定清单",
)
# 提示正文引导词：命中即整段红（不再延伸）。
NOTICE_LEADS = (
    "本报告仅基于", "本件不是原稿", "本附件为草稿", "说明：本表由",
    "提示：", "源文件：", "来源：", "⚠",
)


def _notice_is_title(p):
    """标题段判定：Heading/Title 样式，或 run 带粗体（条款标题走 add_clause_title）。"""
    st = getattr(p.style, "name", "") or ""
    if "Heading" in st or "Title" in st or "标题" in st:
        return True
    return any(r.bold for r in p.runs)


# 正文条款标题的形态（未加粗也要能认出来）：第X条/章/节、一、、1.1 等。
# 作用只有一个——提示段的红字延伸到此为止，别把合同正文染红。
_BODY_HEAD = re.compile(
    r"^\s*(第\s*[〇零一二三四五六七八九十百千0-9]+\s*[条章节款项]"
    r"|[一二三四五六七八九十]+\s*、"
    r"|\d+(?:\.\d+)*\s*[、.．)）])")


def _looks_like_body_heading(t):
    return bool(_BODY_HEAD.match(t or ""))


def _notice_redden(p, bold=False):
    for r in p.runs:
        r.font.color.rgb = NOTICE_RED
        if bold:
            r.bold = True      # v3.47.17：免责声明段红＋粗（其余提示段只红不粗）


def paint_notice_red(doc):
    """v3.47.14：把非正文提示性文字统一刷成红字，正文条款不动。

    在 docobj.save 之前对所有 docx 类型统一调用。识别靠文本特征（标题白名单＋
    引导词白名单＋提示语固定句），命中标题段时向后延伸一段或数段说明正文，直到
    遇到下一个标题段——这样 AI 现场塞进正文的「起草说明与免责」整段都能变红。

    v3.47.17：**免责声明段整段红＋粗**（对话免责「免责声明：…」与报告免责
    「本报告仅基于…」两条入口都算），其余提示段仍只红不粗。理由：使用者截图
    要求免责声明"红色加黑加粗"，而免责是唯一需要第一眼压住风险边界的提示；
    若全篇提示段都加粗，正文的重音体系会被压平，反而看不出哪里该停。
    """
    paras = list(doc.paragraphs)
    n, i = len(paras), 0
    while i < n:
        t = (paras[i].text or "").strip()
        title_hit = any(t.startswith(h) for h in NOTICE_TITLES)
        lead_hit = (NOTICE_HINT in t) or any(t.startswith(h) for h in NOTICE_LEADS)
        # 免责段两条入口：标题「免责声明…」与固定引导句「本报告仅基于…」
        _disclaim = t.startswith("免责声明") or t.startswith("本报告仅基于")
        if title_hit or lead_hit:
            _notice_redden(paras[i], bold=_disclaim)
            if title_hit:
                j = i + 1
                # 延伸段遇到「下一个提示标题」即停：不能只看 _notice_is_title（粗体/标题样式），
                # 因为 AI 现场写的「起草说明与免责」常是普通段落——v3.47.17 加粗时发现
                # 免责段会一路吞到下一组提示段并把它们也加粗。
                while (j < n and (paras[j].text or "").strip()
                       and not _notice_is_title(paras[j])
                       and not _looks_like_body_heading((paras[j].text or "").strip())
                       and not any((paras[j].text or "").strip().startswith(h) for h in NOTICE_TITLES)):
                    _notice_redden(paras[j], bold=_disclaim)
                    j += 1
                i = j
                continue
        i += 1
    return doc


# ---------- v3.47.20：模板占位符统一蓝＋粗 ----------
# 口径（使用者 2026-12-02 定，写死）：凡**带变量名**的 {{占位符}}——模板版正文、套用前的
#   骨架、占位符说明表的对照列——在 docx 里一律**蓝色加粗**；正文条款、提示段保持原样。
#   不染三类：原文空白（＿＿＿）、脱敏中间态（[[NAME-1]]，不随模板外发）、说明句里的
#   空占位符写法（{{ }}，无变量名）。MD 上不了色，改用 **{{…}}** 兜底；HTML 走 .ph 类上蓝。
PLACEHOLDER_BLUE = RGBColor(0x00, 0x00, 0xFF)
_PH_RE = re.compile(r"\{\{(?![#/^])\s*([^{}\s][^{}]{0,60}?)\s*\}\}")


def _iter_paras(doc):
    """段落遍历：正文 ＋ 表格单元格（占位符说明表在表格里，漏了它说明表就上不了色）。"""
    for p in doc.paragraphs:
        yield p
    for tb in getattr(doc, "tables", []) or []:
        for row in tb.rows:
            for cell in row.cells:
                for p in cell.paragraphs:
                    yield p
                for inner in cell.tables:
                    for row2 in inner.rows:
                        for cell2 in row2.cells:
                            for p in cell2.paragraphs:
                                yield p


def _split_run_ph(p, r):
    """把含 {{x}} 的 run 原地拆成「前文／占位符／后文」，只给占位符段上蓝加粗。

    为什么必须拆 run：AI 写进 spec 的正文常是一整句一个 run——「本合同总价为
    {{合同金额}}，含税」整 run 刷蓝会把「含税」也染蓝，占位符就失去了「这是待填」
    的区分意义。所以按正则切开，逐段克隆原 run 的格式（字号/字体原样继承），
    只给命中段换色加粗。
    """
    txt = r.text or ""
    parts, pos, hit = [], 0, False
    for m in _PH_RE.finditer(txt):
        if m.start() > pos:
            parts.append((txt[pos:m.start()], False))
        parts.append((m.group(0), True))
        pos, hit = m.end(), True
    if not hit:
        return 0
    if pos < len(txt):
        parts.append((txt[pos:], False))
    el = r._element
    for seg, is_ph in parts:
        new = copy.deepcopy(el)
        ts = new.findall(qn("w:t"))
        if not ts:
            t = OxmlElement("w:t"); new.append(t); ts = [t]
        for extra in ts[1:]:
            new.remove(extra)
        ts[0].text = seg
        ts[0].set(qn("xml:space"), "preserve")
        # 原 run 里的换行/图片不复制到每一段，否则拆开后每段都带一个换行
        for child in list(new):
            if child.tag not in (qn("w:rPr"), qn("w:t")):
                new.remove(child)
        nr = Run(new, p)
        if is_ph:
            nr.font.color.rgb = PLACEHOLDER_BLUE
            nr.bold = True
        el.addprevious(new)
    el.getparent().remove(el)
    return 1


def paint_placeholder_blue(doc):
    """v3.47.20：把模板占位符 {{…}} 刷成蓝色加粗，正文与提示段不动。

    在 docobj.save 之前调用，**排在 paint_notice_red 之后**：提示段里若嵌了占位符
    （如「使用须知：{{甲方全称}} 须填全称」），先红后蓝，占位符最终显蓝——
    红是"这段是提示、要删"，蓝是"这里待填"，两件事不能混成一种颜色。
    """
    n = 0
    for p in _iter_paras(doc):
        for r in list(p.runs):
            if "{{" in (r.text or ""):
                n += _split_run_ph(p, r)
    return n


def mark_placeholder_md(s):
    """v3.47.20：MD 出件里把 {{…}} 包成 **{{…}}**（Markdown 上不了色，用粗体兜底）。

    已包过的不重复包（`(?<!\\*)` 与 `(?!\\*)` 两道负向断言）；`{{#开关}}`／`{{/开关}}`
    这类控制语法不包——它们不是给人填的，是模板引擎的取舍标记。
    """
    if not s or "{{" not in s:
        return s
    return re.sub(r"(?<!\*)\{\{(?![#/^])\s*([^{}\s][^{}]{0,60}?)\s*\}\}(?!\*)",
                  lambda m: "**%s**" % m.group(0), s)


def _attach_note_comment(doc, runs, c):
    """挂审查意见批注（富文本形态）：一行一字段，评级 ★★ 红色显示。

    修订版/红线版/批注版/原稿就地批注四处共用；Word 原生修订版里批注同样上色
    （颜色写在批注 run 的 w:color 上，与正文修订痕迹无关）。
    返回 False 表示未挂上（由调用方记 miss，不静默吞掉）。
    """
    fields = _note_fields(c)
    if not fields or not runs or not can_comment(doc):
        return False
    try:
        cm = doc.add_comment(runs, text="", author=REVIEWER or "AI 文档合规审查助手",
                             initials=(REVIEWER or "AI")[:3])
        for label, val in fields:
            p = cm.add_paragraph()
            p.add_run(label)
            r = p.add_run(val)
            if label == "【评级】":
                r.font.color.rgb = RATE_COLOR          # ★★ 红色
        return True
    except Exception as e:
        print("[make-docx] 富文本批注挂载失败：%s" % str(e)[:80])
        return False


def _attach_comment(doc, runs, text):
    """把批注挂到 runs 上；失败返回 False（由调用方记 miss，不静默吞掉）。"""
    try:
        doc.add_comment(runs, text=text, author=REVIEWER or "AI 文档合规审查助手",
                        initials=(REVIEWER or "AI")[:3])
        return True
    except Exception as e:
        print("[make-docx] 批注挂载失败：%s" % str(e)[:80])
        return False


def add_clause_note(doc, runs, c):
    """条款标题上挂 1 条审查意见批注；无实质意见时不挂。

    锚点只能取条款标题：修订版的正文文字都在 w:ins／w:del 里，取不到可锚定的 run。
    措辞与 2 批注版共用 _note_fields（同一份「评级／风险描述／修改建议／法律依据」口径），
    避免同一条意见在两类交付物里长得不一样。富文本挂载失败时降级纯文本批注。
    """
    if not runs or not can_comment(doc):
        return False
    if not _note_fields(c):
        return False
    if _attach_note_comment(doc, runs, c):
        return True
    return _attach_comment(doc, runs, _note_text(c))


def render_diff_runs(p, o, v, kind):
    """把差异序列渲到一个段落：tracked=Word 原生修订，redline=删除线/下划线。"""
    _ops = inline_diff(o, v)
    # 保真审计②（硬阻断，重建路径同查）：恒等破缺＝引擎自身 bug，不出件。
    if not ops_identity_ok(_ops, o or "", v or ""):
        print("[make-docx] 保真审计②失败：diff 恒等破缺"
              "（equal+delete≠原文 或 equal+insert≠改后）——修订拒绝出件（退码 2）。",
              file=sys.stderr)
        sys.exit(2)
    for tag, txt in _ops:
        if tag == "equal":
            p.add_run(txt)
        elif tag == "delete":
            if kind == "tracked":
                tracked_del(p, txt)
            else:
                r = p.add_run(txt); r.font.strike = True; r.font.color.rgb = RGBColor(0x80, 0x80, 0x80)
        else:
            if kind == "tracked":
                tracked_ins(p, txt)
            else:
                r = p.add_run(txt); r.font.underline = True; r.font.color.rgb = RGBColor(0xC0, 0x00, 0x00)
    return p

DISCLAIMER_REPORT = ("本报告仅基于所提供文档之文本字面表述和当事人表述以及需求，进行理解与风险提示，"
                     "不代表对交易背景、履约事实或商业安排的确认，所引法条、判例、法院名称、标准号、示范文本及链接"
                     "请以现行有效版本为准，使用者应自行核验其真实性与现行有效性。")
DISCLAIMER_USAGE = ("免责声明：本技能为 AI 法律辅助工具，不替代人工、不应依赖；个人限学习、研究、交流、体验等非商业自用，商业使用须作者书面授权；输出不构成法律意见、不得作为决策依据，须人工复核；"
                    "条文检索与要件呈现仅为法律信息，不预测结果、不判断个案成立；"
                    "风险自负，使用即视为接受，作者不担责，否则勿用。")


def add_disclaimer(doc, spec):
    """报告头部固定免责声明：**报告专属段 ＋ 使用免责声明全文**（两段并存，缺一不可）。

    报告段可用 spec.disclaimer 覆盖；使用免责声明为固定全文，不可按调用方覆盖。
    """
    d = spec.get("disclaimer") or DISCLAIMER_REPORT
    r = doc.add_paragraph().add_run("免责声明：" + d); r.italic = True; r.font.size = Pt(9)
    r2 = doc.add_paragraph().add_run(DISCLAIMER_USAGE); r2.italic = True; r2.font.size = Pt(9)

# ---------- 第 10 类「模板版」：撰写合同模板（见 drafting-guide.md）与 转模板（第十七节）两条链路共用 ----------
# spec.template 结构（全部可选，缺哪一项就少哪一节，不会报错）：
#   {"name": "模板名称",
#    "placeholders": [{"name": "{{甲方全称}}", "meaning": "…", "example": "…", "required": true}],
#    "body": "模板正文全文（含占位符）",
#    "optional": [{"name": "竞业限制", "scene": "…", "advice": "…"}],
#    "notes": "使用须知"}
def add_template_note(doc, runs, text):
    """模板版专用批注：可选条款上挂「适用场景／取舍建议」，正文不留痕。"""
    if not runs or not can_comment(doc):
        return False
    try:
        doc.add_comment(runs, text=text, author=REVIEWER or "AI 文档合规审查助手",
                        initials=(REVIEWER or "AI")[:3])
        return True
    except Exception:
        return False

# ---------- docx 生成 ----------
def doc_trackchanges(spec):
    """1 修订版：标题保持原文标题，说明进文档属性＋批注，修订只标到改动的最小范围。

    有原稿 .docx 时走**原稿级修订**（在既有 run 之间插 w:ins/w:del，版式沿用原稿）；
    做不到则回退样式档位重建，并按「原稿底稿硬性要求」显式降级标注。
    """
    _sd = from_source_docx_rev(spec, "tracked")
    if _sd is not None:
        return set_meta(_sd, spec, "tracked", fallback=REV_FALLBACK["reason"])
    doc = Document(); h0 = add_title(doc, title(spec))
    set_meta(doc, spec, "tracked", fallback=REV_FALLBACK["reason"])
    add_delivery_note(doc, h0.runs[:1], "tracked", spec)
    for c in clauses(spec):
        h = add_clause_title(doc, c.get("heading", ""))
        o = c.get("original", ""); v = c.get("revised", "")
        changed = bool(v) and v != o
        p = apply_role(doc.add_paragraph(), "body")
        if changed:
            render_diff_runs(p, o, v, "tracked")
        else:
            p.add_run(o or v)
        add_clause_note(doc, h.runs, c)
    return doc

def doc_redline(spec):
    """5 红线标记修订版：同 tracked 的呈现口径，痕迹用删除线/下划线而非 Word 修订。

    有原稿 .docx 时同样走原稿级修订（痕迹是格式标记，不依赖 Word 修订功能）。
    """
    _sd = from_source_docx_rev(spec, "redline")
    if _sd is not None:
        return set_meta(_sd, spec, "redline", fallback=REV_FALLBACK["reason"])
    doc = Document(); h0 = add_title(doc, title(spec))
    set_meta(doc, spec, "redline", fallback=REV_FALLBACK["reason"])
    add_delivery_note(doc, h0.runs[:1], "redline", spec)
    for c in clauses(spec):
        h = add_clause_title(doc, c.get("heading", ""))
        o = c.get("original", ""); v = c.get("revised", "")
        changed = bool(v) and v != o
        p = apply_role(doc.add_paragraph(), "body")
        if changed:
            render_diff_runs(p, o, v, "redline")
        else:
            p.add_run(o or v)
        add_clause_note(doc, h.runs, c)
    return doc

def doc_clean(spec):
    """4 清洁版：零批注（可能发对方），类型信息只进文档属性与文件名。"""
    _sd = from_source_docx(spec, "clean")
    if _sd is not None:
        return set_meta(_sd, spec, "clean")
    doc = Document(); add_title(doc, title(spec))
    set_meta(doc, spec, "clean")
    for c in clauses(spec):
        add_clause_title(doc, c.get("heading", ""))
        apply_role(doc.add_paragraph(c.get("revised") or c.get("original") or ""), "body")
    return doc

def _report_section_block(doc, sec):
    """把一节 (key, 标题, 正文) 写进 docx——标题二级、正文按行分段（保留换行）。"""
    _key, heading, body = sec
    doc.add_heading(heading, level=2)
    for line in (body or "").split("\n"):
        doc.add_paragraph(line)


def doc_report(spec):
    doc = Document(); add_report_title(doc, spec.get("report_title", "文档合规审查意见报告"))
    set_meta(doc, spec, "report")
    add_disclaimer(doc, spec); doc.add_paragraph("源文件：" + title(spec) + "　审查人：" + REVIEWER + "　轮次：r" + ROUND)

    # v3.55.0：报告各节交脚本渲染（能算的调 decision/imbalance，叙述的读 spec.sections）。
    # 按规范第八节顺序：前五节（总体评估/风险分布/让步分布/失衡画像/结构完整性）
    # 在逐条分析之前，后五节＋固定声明在逐条分析之后。四字段意见表逐字不动。
    _secs = report_sections(spec)
    for sec in _secs:
        if sec[0] in _PRE_CLAUSE_KEYS:
            _report_section_block(doc, sec)

    # 逐条分析（法务视图）——四字段意见表，逐字不动
    doc.add_heading("逐条分析（法务视图）", level=2)
    for i, c in enumerate(clauses(spec), 1):
        h = doc.add_heading(f"{i}. {c.get('heading','')}", level=2)
        rt = c.get("rating", "")
        if rt:
            r = h.add_run("  " + rt); r.font.color.rgb = RGBColor(0xFF, 0x00, 0x00)  # 星级红色
        doc.add_paragraph("风险描述：" + (c.get("comment", "") or "—"))
        doc.add_paragraph("修改建议（可直接采用的条款文本）：" + (c.get("revised", "") or "—"))
        doc.add_paragraph("法律依据：" + (c.get("basis", "") or "—"))

    for sec in _secs:
        if sec[0] not in _PRE_CLAUSE_KEYS:
            _report_section_block(doc, sec)

    # v3.27.0 保真注记（§3.3）：列全轮实际产出类型的贴合度，含 CONTENT_ONLY/NEWDOC 项
    # （不列＝默认"它没问题"，使用者无从判断）。report 挪到最后生成，台账此刻已完整。
    if TIER_LEDGER:
        _TIER_CN = {"ORIGINAL": "原稿级（以原稿为底，版式未动）",
                    "QUASI_A": "准原稿A（有版式线索，已尽量贴近原稿版式重建）",
                    "QUASI_B": "准原稿B（无版式线索，按模板重建）",
                    "CONTENT_ONLY": "内容保真（内容已处理，版式不保证）",
                    "NEWDOC": "新建文书（不适用版式保真）"}
        doc.add_heading("附：本次交付物保真说明", level=2)
        for _slug in TYPE_ORDER:
            if _slug not in TIER_LEDGER:
                continue
            _tier, _reason = TIER_LEDGER[_slug]
            _line = "%s %s — %s" % (TYPE_ORDER.index(_slug) + 1, SLUGS[_slug], _TIER_CN.get(_tier, _tier))
            if _reason:
                _line += "；%s" % _reason
            doc.add_paragraph(_line)
        doc.add_paragraph("本报告引用的原文均逐字取自原稿，未经模型改写。")
    return doc

def doc_report_comments(spec):
    """2 审查意见批注版：**原稿就地批注**——正文保持原稿一字不改，意见以 Word 批注锚定到对应条款。

    有可读原稿时走 from_source_docx_comment（原稿做底，段落／run 格式／版式全不动）；
    无原稿、原稿打不开或一条都定位不到时，才回退下面「重建清单」形态——它是**新写文书**，
    不是原稿，因此必须在文件名（`-准原稿B` 档位标记）与文档属性两处标注「非原稿批注」。
    这与 1 修订版同一条硬性要求：**不得脱离原稿凭空重建正文再冒充原稿**。
    """
    _sd = from_source_docx_comment(spec)
    if _sd is not None:
        return set_meta(_sd, spec, "reportc", fallback=COMMENT_FALLBACK["reason"])
    doc = Document()
    add_report_title(doc, spec.get("report_title", "文档合规审查意见报告") + "（批注版·非原稿）")
    set_meta(doc, spec, "reportc",
             fallback=COMMENT_FALLBACK["reason"] or "未提供可编辑的 .docx 原稿")
    add_disclaimer(doc, spec)
    doc.add_paragraph("源文件：" + title(spec) + "　审查人：" + REVIEWER + "　轮次：r" + ROUND)
    doc.add_paragraph("⚠ 本件不是原稿：未拿到可编辑原稿（或原稿中一条意见都定位不到），"
                      "正文为按审查规格重建的清单，仅供阅读；意见未落在使用者上传的那份文件上。"
                      "补交原稿 .docx 后重跑即可获得原稿就地批注版。")
    _ok_cm = can_comment(doc)   # 注意：局部变量不得叫 can_comment（会遮蔽同名函数）
    if not _ok_cm:
        doc.add_paragraph("提示：当前 python-docx 版本不支持批注（需 >=1.2），已降级为「意见附于条款之后」的呈现方式。")
    for i, c in enumerate(clauses(spec), 1):
        # 条款标题（批注锚点）
        h = doc.add_heading(f"{i}. {c.get('heading','')}", level=2)
        if c.get("rating"):
            r = h.add_run("  " + c.get("rating")); r.font.color.rgb = RGBColor(0xFF, 0x00, 0x00)
        if c.get("original"):
            p = doc.add_paragraph(); p.add_run("原文：").bold = True; p.add_run(c.get("original", ""))
        if c.get("revised"):
            p = doc.add_paragraph(); p.add_run("修改后：").bold = True; p.add_run(c.get("revised", ""))
        note = _note_text(c) or "（本条款无实质意见）"
        _attached = _ok_cm and (_attach_note_comment(doc, h.runs, c)
                                or _attach_comment(doc, h.runs, note))
        if not _attached:
            doc.add_paragraph("批注内容：" + note.replace("\n", " "))
    return doc


def doc_compare(spec):
    doc = Document(); add_report_title(doc, title(spec) + "（新旧比对）")
    set_meta(doc, spec, "compare")
    t = doc.add_table(rows=1, cols=3); t.style = "Table Grid"
    h = t.rows[0].cells; h[0].text = "条款"; h[1].text = "原文"; h[2].text = "修改后"
    for c in clauses(spec):
        r = t.add_row().cells; r[0].text = c.get("heading", ""); r[1].text = c.get("original", ""); r[2].text = c.get("revised", "")
    return doc

# ---------- 文件比对报告（两份文件 / 两个版本的差异台账） ----------
def doc_diff(spec):
    rows, note = diff_rows(spec)
    doc = Document(); add_report_title(doc, title(spec) + "（文件比对报告）")
    set_meta(doc, spec, "diff")
    doc.add_paragraph(note)   # 数据来源与差异计数（实质信息；类型解释由文件名承担）
    t = doc.add_table(rows=1, cols=len(DIFF_HEADERS)); t.style = "Table Grid"
    for i, h in enumerate(DIFF_HEADERS):
        t.rows[0].cells[i].text = h
    for r in rows:
        cells = t.add_row().cells
        for i, k in enumerate(DIFF_KEYS):
            cells[i].text = r[k]
    return doc

# ---------- 半档 C：以原稿 docx 做底 ＋ 段落级替换（排版保真） ----------
# 只换文字、不增删段落：字体/字号/对齐/缩进/行距/页边距/页眉页脚/表格/图片全部沿用原稿。
# 适用于"不改段落数、只换文字"的三类：4清洁版 / 6脱敏版 / 7照录版。
SOURCE_DOCX = ""   # 预读后**可用**的原稿路径（.doc 已转换）；为空时走 B 档（样式档位重建）
RAW_SOURCE_DOCX = ""   # 使用者原样给的路径（可能是 .doc/.wps，也可能路径根本不存在）


# ---------- 原稿格式预读（docx 直接用 ／ 老格式转换 ／ 转不了降级并说清原因） ----------
# **为什么按文件头判断而不按扩展名**：使用者交上来的「合同.docx」有相当一部分其实是
# Word 97-2003 二进制（改过扩展名），也可能是 WPS 的 .wps、或干脆是个加密 zip。按扩展名
# 放行，失败会发生在 Document(path) 里抛「Package not found」这类内部异常——报出来是
# python-docx 的锅，与真实原因（这是 .doc，本机没装 LibreOffice）对不上，使用者无从下手。
# 按文件头判断，才能把话说成「这是 Word 97-2003 格式，转不了」。
_OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
SRC_PROBE = {"raw": "", "path": "", "note": "", "reason": "", "done": False,
             "kind": "none", "layout_hints": None}   # kind/layout_hints 供 resolve_tier 判档
_CONV_TMP = ""          # 转换产物所在临时目录（进程退出时清掉，不在使用者目录留垃圾）


def _zip_is_word(path):
    """zip 包是否为 Word 文档：看包内有没有 word/document.xml。"""
    try:
        import zipfile
        with zipfile.ZipFile(path) as z:
            if "word/document.xml" in z.namelist():
                return True
            ct = z.read("[Content_Types].xml").decode("utf-8", "replace")
            return "wordprocessingml" in ct
    except Exception:
        return False


def _file_kind(path):
    """读文件头判断真实承载：word（OOXML Word）／zip（非 Word 的压缩包）／ole2（97-2003 二进制）／other／missing。"""
    if not path or not os.path.exists(path):
        return "missing"
    try:
        with open(path, "rb") as f:
            head = f.read(8)
    except OSError:
        return "other"
    if head[:4] == b"PK\x03\x04":
        return "word" if _zip_is_word(path) else "zip"
    if head[:8] == _OLE2_MAGIC:
        return "ole2"
    return "other"


def _convert_to_docx(path):
    """LibreOffice 无头模式把 .doc/.wps/.rtf/.odt 转成 .docx；返回 (新路径, 失败原因)。"""
    global _CONV_TMP
    import subprocess, tempfile
    if _cfgmod and not _cfgmod.tool_available(_CFG, "soffice"):
        return "", "未检测到 LibreOffice"
    outdir = _CONV_TMP or tempfile.mkdtemp(prefix="dcc-src-")
    _CONV_TMP = outdir
    try:
        os.makedirs(outdir, exist_ok=True)
    except OSError as e:
        return "", "临时目录不可写（%s）" % str(e)[:60]
    target = os.path.join(outdir, os.path.splitext(os.path.basename(path))[0] + ".docx")
    # 先删旧件：同名残留会让「本次转换失败」被上一次的产物冒充成成功
    try:
        if os.path.exists(target):
            os.remove(target)
    except OSError:
        pass
    cmd = [SOFFICE, "-env:UserInstallation=file://" + os.path.join(outdir, "lo-profile"),
           "--headless", "--convert-to", "docx", "--outdir", outdir, path]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=PDF_TIMEOUT)
    except Exception as e:
        return "", "转换进程失败（%s）" % str(e)[:60]
    if os.path.exists(target) and os.path.getsize(target) > 0:
        return target, ""
    tail = ((r.stderr or "") + (r.stdout or "")).strip().replace("\n", " ")[:80]
    return "", "LibreOffice 未产出 .docx（返回码 %s%s）" % (r.returncode, "：" + tail if tail else "")


def prepare_source(path):
    """原稿格式预读：按文件头定格式 → .docx 直接用／老格式转 .docx／不行给出人话原因。

    返回可用 `.docx` 路径（不可用返回空串）；过程与原因记在 SRC_PROBE，供各处降级标注引用。
    **同一路径只做一次**：转一次 Word 要几秒，六类交付物各转一遍纯属浪费。
    """
    path = (path or "").strip().strip('"')
    if SRC_PROBE["done"] and SRC_PROBE["raw"] == path:
        return SRC_PROBE["path"]
    SRC_PROBE.update({"raw": path, "path": "", "note": "", "reason": "", "done": True,
                      "kind": "none", "layout_hints": None})
    if not path:
        SRC_PROBE["reason"] = "未提供原稿文件"
        SRC_PROBE["kind"] = "missing"
        return ""
    ext = os.path.splitext(path)[1].lower()
    kind = _file_kind(path)
    SRC_PROBE["kind"] = kind
    if kind == "missing":
        SRC_PROBE["reason"] = "原稿路径不存在：%s" % path
        return ""
    if kind == "word":
        SRC_PROBE["path"] = path
        if ext not in ("", ".docx"):
            SRC_PROBE["note"] = ("文件头判定为 Word 文档（扩展名是 %s、实际是 .docx），已按 .docx 使用"
                                 % ext)
        return path
    if kind == "zip":
        SRC_PROBE["reason"] = ("文件是压缩包但不是 Word 文档（可能是 .xlsx/.pptx、加密包，"
                               "或扩展名标错）")
        return ""
    if kind == "ole2":
        conv, why = _convert_to_docx(path)
        if conv:
            SRC_PROBE["path"] = conv
            SRC_PROBE["note"] = ("原稿是 Word 97-2003 二进制格式（%s），已用 LibreOffice 转成 .docx 做底"
                                 "——转换只换容器不改文字，表格/图片/页眉页脚一并带来；"
                                 "若版式异常复杂，建议使用者另存为 .docx 后重跑" % (ext or ".doc"))
            return conv
        SRC_PROBE["reason"] = ("原稿是 Word 97-2003 二进制格式（%s），本机转不成 .docx：%s"
                               % (ext or ".doc", why))
        return ""
    SRC_PROBE["reason"] = "无法识别的文件格式（既不是 .docx 也不是 .doc）%s" % (("：" + ext) if ext else "")
    return ""


def _ensure_src(spec=None):
    """取已预读的原稿路径；尚未预读时按 SOURCE_DOCX → spec.source_docx 顺序补做一次。"""
    if SRC_PROBE["done"]:
        return SRC_PROBE["path"]
    return prepare_source(SOURCE_DOCX or ((spec or {}).get("source_docx") or ""))


def _cleanup_conv():
    """清掉转换用临时目录（只在进程内转过东西时才有）；失败无关紧要。"""
    if not _CONV_TMP:
        return
    try:
        import shutil
        shutil.rmtree(_CONV_TMP, ignore_errors=True)
    except Exception:
        pass


import atexit as _atexit
_atexit.register(_cleanup_conv)


def _has_drawing(run):
    """run 内是否含图形（图片/对象）——含图形的 run 不参与文字替换，避免丢图。"""
    try:
        from docx.oxml.ns import qn as _qn
        el = run._element
        for t in ("w:drawing", "w:pict", "w:object"):
            if el.findall(".//" + _qn(t)):
                return True
    except Exception:
        return False
    return False


def _replace_para_text(p, text):
    """替换段落文字但保留版式：段落属性不动，首个纯文本 run 的字符格式沿用。"""
    runs = [r for r in p.runs if not _has_drawing(r)]
    if not runs:
        p.add_run(text or "")
        return
    head = runs[0]
    for r in runs[1:]:
        r.text = ""
    head.text = text or ""


def _source_lines(spec, kind):
    """三类交付物的目标文本行：clean=改后条文、original=原文、masked=原文脱敏。"""
    if kind == "clean":
        lines = []
        for c in clauses(spec):
            h = (c.get("heading") or "").strip()
            if h:
                lines.append(h)
            lines.append((c.get("revised") or c.get("original") or "").strip())
        lines = [x for x in lines if x]
        return lines or [x for x in original_text(spec).splitlines() if x.strip()]
    text = original_text(spec)
    if kind == "masked" and _d is not None:
        text, _, _ = _d.mask_text(text, MASK_TYPES, True)
    return [x for x in text.splitlines() if x.strip()]


def from_source_docx(spec, kind):
    """以原稿 docx 为底产出三类交付物；不可用（无原稿/打不开）时返回 None 走 B 档。

    原稿格式由 prepare_source 预读：.docx 直接用，Word 97-2003 先转 .docx 再做底。
    """
    path = _ensure_src(spec)
    if not path:
        return None
    try:
        doc = Document(path)
    except Exception as e:
        print("[make-docx] 半档C 回退：原稿打开失败（%s）" % e)
        return None
    lines = _source_lines(spec, kind)
    targets = list(doc.paragraphs)
    if not targets or not lines:
        return None
    n = min(len(lines), len(targets))
    for i in range(n):
        _replace_para_text(targets[i], lines[i])
    if len(lines) > len(targets):
        # 文本行多于原稿段落：余下并入末段（不新增段落 XML）
        tail = "\n".join(lines[len(targets):])
        _replace_para_text(targets[-1], lines[len(targets) - 1] + "\n" + tail)
    else:
        # 原稿段落多于文本行：多出的段落清空文字，保留结构
        for i in range(len(lines), len(targets)):
            _replace_para_text(targets[i], "")
        if len(lines) * 3 < len(targets):
            print("[make-docx] 半档C 提示：文本 %d 行远少于原稿 %d 段，末段起已留空——"
                  "请确认 spec 含全文条款（clauses）或 original_text，否则请去掉 --source-docx 走样式档位。"
                  % (len(lines), len(targets)))
    print("[make-docx] 半档C：以原稿做底替换 %d 段（文本 %d 行），版式沿用原稿 [%s]"
          % (len(targets), len(lines), os.path.basename(path)))
    return doc


# ---------- 半档 C 结束 ----------

# ---------- 半档 C·修订：以原稿做底注入修订痕迹（1 修订版 / 5 红线版） ----------
# 与上面「半档 C」的区别：那一档是**整段换字**（供 5/6/7），这一档是**在既有 run 之间插痕迹**
# （供 1/4）。前提是原稿段落与条款对得上：按 heading／原文片段定位；定位不到的逐处跳过，
# **绝不猜** —— 猜错会把修订痕迹打到不相干的条款上，比降级严重得多。
REV_FALLBACK = {"reason": "", "hit": 0, "miss": 0}   # 供主流程读取并在三处标注降级


# _rev_norm / _rev_para_text / _rev_plain_runs / _rev_merge_runs / _rev_rpr /
# _rev_make_run / _rev_existing_ids / _rev_next_id / _rev_write_para / _rev_rpr_key /
# _rev_style_mark / _rev_all_paras / _rev_locate / _rev_find_span 已逐字迁入
# scripts/revision-engine.py（第 37 号引擎：保真修订，v3.47.15）——算法一字未动，
# 保真机制单一真源；上方 from revision_engine import 处引用。


def from_source_docx_rev(spec, kind):
    """原稿级修订：以原稿 docx 为底，把 clauses 的修订注入为痕迹。

    kind=tracked（1 修订版）／redline（5 红线版）。
    原稿格式由 prepare_source 预读（.doc 会先转 .docx）。
    成功返回 doc；返回 None 表示降级（原因已写入 REV_FALLBACK["reason"]）。
    """
    path = _ensure_src(spec)
    REV_FALLBACK.update({"reason": "", "hit": 0, "miss": 0})
    if not path:
        REV_FALLBACK["reason"] = SRC_PROBE["reason"] or "未提供可编辑的 .docx 原稿"
        return None
    try:
        doc = Document(path)
    except Exception as e:
        REV_FALLBACK["reason"] = "原稿打开失败（%s）" % str(e)[:60]
        print("[make-docx] 原稿级修订回退：%s" % REV_FALLBACK["reason"])
        return None
    cs = clauses(spec)
    if not cs:
        REV_FALLBACK["reason"] = "审查规格缺条款（clauses），无法定位修改位置"
        return None

    paras = _rev_all_paras(doc)
    for p in paras:                       # run 合并预处理
        _rev_merge_runs(p)
    snaps = snapshot_texts(paras)         # 保真审计③基准线：注入前原稿逐段快照

    author = (REVIEWER or "AI 文档合规审查助手").replace('"', "")
    date = datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%SZ")
    _REV_IDS[0] = _rev_existing_ids(doc)

    hit, miss, cursor, _streams = 0, [], 0, {}   # _streams: 段序→期望字符流（审计③红线版口径）
    for c in cs:
        o = (c.get("original") or "").strip()
        v = (c.get("revised") or "").strip()
        if not v or _rev_norm(v) == _rev_norm(o):
            continue                        # 无修改项，原稿一个字都不动
        idx, mode = _rev_locate(paras, c, cursor)
        if idx < 0:
            miss.append(c.get("heading") or o[:16] or "（无标题条款）")
            continue
        cursor = idx
        p = paras[idx]
        cur = _rev_para_text(p)
        newtext = v
        if _rev_norm(cur) != _rev_norm(v):
            # 原稿段落与 spec 的 original 可能只是"包含"关系（AI 截取了片段）→ 局部替换
            s, e = _rev_find_span(cur, o)
            if s < 0:
                if _rev_norm(v) and _rev_norm(v) in _rev_norm(cur):
                    continue                # 原稿已是改后文字，无需痕迹
                miss.append(c.get("heading") or o[:16] or cur[:16])
                continue
            newtext = _rev_splice(cur, v, s, e)
        ops = inline_diff(cur, newtext)
        if not ops or [t for t in ops if t[0] != "equal"] == []:
            continue
        # 保真审计②（硬阻断）：diff 恒等破缺＝引擎自身 bug，宁可不出也不能错改一字。
        if not ops_identity_ok(ops, cur, newtext):
            print("[make-docx] 保真审计②失败：条款「%s」的 diff 恒等破缺"
                  "（equal+delete≠原文 或 equal+insert≠改后）——修订拒绝出件（退码 2）。"
                  % (c.get("heading") or o[:16]), file=sys.stderr)
            sys.exit(2)
        _cname = c.get("heading") or o[:16] or "（无标题条款）"
        # 保真审计④形态闸（硬阻断，写入痕迹前拦）：整段 del＋ins 且两段高度相似
        # ＝「把没改的内容标成了改动」。2026-12-04 使用者实证截图的形态：条款正文一字
        # 未改、只是序号变了，却出现整段删除气泡＋整段插入。
        _wb = whole_block_violations([(_cname, ops)])
        if _wb:
            print("[make-docx] 保真审计④失败（形态闸）：条款「%s」%s——修订拒绝出件（退码 2）。"
                  % (_wb[0][0], _wb[0][1]), file=sys.stderr)
            print("[make-docx] 常见原因：spec 的 revised 只写了「新序号＋条标题」而没写改后整段，"
                  "导致正文被当成被改内容。revised 必须给**改后整段**（含序号、含未改动的原句）。",
                  file=sys.stderr)
            sys.exit(2)
        # 保真审计⑤接受视图不变量（硬阻断，写入痕迹前拦）：两道口径——
        # 口径一：接受全部修订后的文本必须**包含** spec.revised 的全部内容；
        # 口径二：接受视图里相对 revised 多出来的那部分，必须逐字来自原稿段落
        #         （凭空多字、或痕迹落错段落，都会被这两道口径抓住）。
        # 前四闸查的都是痕迹自身的数值自洽（reject 视图回原样），恒等式成立与否跟
        # 「改对了没有」无关；本闸直接对着「改后定稿长什么样」。
        # 口径一是「包含」而非「逐字相等」：revised 可能是区间改后版（只改条款里一段），
        # 此时接受视图＝原前缀＋revised＋原尾部，本就与 revised 不相等。
        _av = accept_view_violations([(_cname, ops, v, cur)])
        if _av:
            print("[make-docx] 保真审计⑤失败（接受视图不变量）：条款「%s」%s——修订拒绝出件（退码 2）。"
                  % (_av[0][0], _av[0][3]), file=sys.stderr)
            print("[make-docx]   期望：%s" % _av[0][1][:120], file=sys.stderr)
            print("[make-docx]   实得：%s" % _av[0][2][:120], file=sys.stderr)
            sys.exit(2)
        n = _rev_write_para(p, ops, kind, author, date)
        _streams[idx] = "".join(t for _, t in ops)
        if not n:
            miss.append(c.get("heading") or o[:16])
            continue
        hit += 1
        if c.get("heading"):
            tail = [r for r in p.runs if r.text and r.text.strip()]
            add_clause_note(doc, (tail or p.runs)[-1:], c)
    REV_FALLBACK["hit"], REV_FALLBACK["miss"] = hit, len(miss)
    if miss:
        REV_FALLBACK["reason"] = ("%d 处修改无法在原稿中定位对应条款（%s），该部分未能落到原稿"
                                  % (len(miss), "、".join(miss[:3])))
        print("[make-docx] 原稿级修订（部分）：%s" % REV_FALLBACK["reason"])
    if hit == 0:
        REV_FALLBACK["reason"] = REV_FALLBACK["reason"] or "原稿中未能定位任何待修改条款"
        return None
    # 保真审计③（硬阻断）：tracked＝逐段「拒绝全部修订」重建须逐字等于注入前原稿——
    # "未改动内容零丢失零改写"的物理证明（WPS/MS Office 修订规则的机器可验形态）；
    # redline＝字符流恒等（红线版痕迹是纯格式、无 w:ins/w:del 元素，「拒绝全部」
    # 语义不存在——首跑冒烟实测：套 reject_all 口径会把插入文字也算进"原文"，假红）。
    if kind == "tracked":
        _bad = verify_trackchanges(paras, snaps)
    else:
        _bad = verify_redline(paras, _streams)
    if _bad:
        print("[make-docx] 保真审计③失败：%d 个段落自检不等（首处段序 %d：%s → %s）"
              "——修订拒绝出件（退码 2）。" % (len(_bad), _bad[0][0], _bad[0][1], _bad[0][2]),
              file=sys.stderr)
        sys.exit(2)
    print("[make-docx] 原稿级修订：以原稿做底注入 %d 处%s痕迹（%s）"
          % (hit, "修订" if kind == "tracked" else "红线", os.path.basename(path)))
    return doc


# ---------- 半档 C·批注：以原稿做底挂批注（2 审查意见批注版） ----------
# 与「原稿级修订」同一套定位逻辑，区别只在**不写痕迹**：段落文字、run 格式、版式一律不动，
# 只把 note 绑到定位段落的 run 上。**不做 run 合并**——合并会重写原稿的 run 切分（同一处
# 文字被拆成多个 run 往往是因为局部加粗/下划线），批注版正文必须与原稿逐段一致，格式也不例外。
COMMENT_FALLBACK = {"reason": "", "hit": 0, "miss": 0}   # 供主流程读取并在两处标注降级


def from_source_docx_comment(spec):
    """2 批注版·原稿就地批注：以原稿为底，**正文一字不改**，每条意见挂成 Word 批注。

    成功返回 doc（原稿件，段落序列与原稿完全一致）；返回 None 表示降级，原因写入
    COMMENT_FALLBACK["reason"]，调用方回退「重建清单」形态并显式标注「非原稿批注」。

    定位**不前进 cursor**：clauses 常按风险高低排序、而非原稿顺序，前进式定位会漏掉
    排在前面的条款；批注多条挂同一段只影响观感，漏挂则等于意见没提。
    """
    COMMENT_FALLBACK.update({"reason": "", "hit": 0, "miss": 0})
    path = _ensure_src(spec)
    if not path:
        COMMENT_FALLBACK["reason"] = SRC_PROBE["reason"] or "未提供可编辑的 .docx 原稿"
        return None
    cs = clauses(spec)
    if not cs:
        COMMENT_FALLBACK["reason"] = "审查规格缺条款（clauses），无法定位批注位置"
        return None
    try:
        doc = Document(path)
    except Exception as e:
        COMMENT_FALLBACK["reason"] = "原稿打开失败（%s）" % str(e)[:60]
        print("[make-docx] 原稿就地批注回退：%s" % COMMENT_FALLBACK["reason"])
        return None
    if not can_comment(doc):
        COMMENT_FALLBACK["reason"] = "当前 python-docx 不支持批注（需 >=1.2）"
        return None

    paras = _rev_all_paras(doc)
    hit, miss = 0, []
    for c in cs:
        txt = _note_text(c)
        if not txt:
            continue                        # 无实质意见，原稿不动（与 1／4 同一口径）
        idx, mode = _rev_locate(paras, c, 0)
        if idx < 0:
            miss.append(c.get("heading") or (c.get("original") or "")[:16] or "（无标题条款）")
            continue
        p = paras[idx]
        runs = [r for r in p.runs if (r.text or "").strip()] or list(p.runs)
        if not runs:
            miss.append(c.get("heading") or (c.get("original") or "")[:16] or "（空段落）")
            continue
        if _attach_note_comment(doc, runs, c) or _attach_comment(doc, runs, txt):
            hit += 1
        else:
            miss.append(c.get("heading") or (c.get("original") or "")[:16])
    COMMENT_FALLBACK["hit"], COMMENT_FALLBACK["miss"] = hit, len(miss)
    if hit == 0:
        # 一条都没挂上就不叫「部分」：说成部分会让日志读起来像「大部分已挂上」，
        # 而实际交付的是重建件。此处直说回退，原因带上没对上的条款名。
        _names = "、".join(miss[:3])
        COMMENT_FALLBACK["reason"] = ("原稿中未能定位任何待批注条款%s"
                                      % (("（%s）" % _names) if _names else ""))
        print("[make-docx] 原稿就地批注回退：%s" % COMMENT_FALLBACK["reason"])
        return None
    if miss:
        COMMENT_FALLBACK["reason"] = ("%d 条意见无法在原稿中定位对应段落（%s），该部分未挂上"
                                      % (len(miss), "、".join(miss[:3])))
        print("[make-docx] 原稿就地批注（部分）：%s" % COMMENT_FALLBACK["reason"])
    print("[make-docx] 原稿就地批注：以原稿做底挂 %d 条批注、正文一字未改（%s）"
          % (hit, os.path.basename(path)))
    return doc


# ---------- 原稿级修订结束 ----------


def doc_original(spec):
    """7 原文照录版：零批注，标题保持原文标题；"内部留存、勿对外"由文件名与文档属性承担。"""
    _sd = from_source_docx(spec, "original")
    if _sd is not None:
        return set_meta(_sd, spec, "original")
    doc = Document(); add_title(doc, title(spec))
    set_meta(doc, spec, "original")
    first = True
    for line in original_text(spec).splitlines():
        role = para_role(line, first)
        if line.strip():
            first = False
        apply_role(doc.add_paragraph(line), role)
    return doc

def doc_masked(spec):
    """6 原文脱敏版：零批注（可能对外或上传平台），脱敏口径由文档属性与文件名承担。"""
    _sd = from_source_docx(spec, "masked")
    if _sd is not None:
        return set_meta(_sd, spec, "masked")
    doc = Document(); add_title(doc, title(spec))
    set_meta(doc, spec, "masked")
    text = original_text(spec)
    if _d is not None:
        text, _, _ = _d.mask_text(text, MASK_TYPES, True)
    first = True
    for line in text.splitlines():
        role = para_role(line, first)
        if line.strip():
            first = False
        apply_role(doc.add_paragraph(line), role)
    return doc

_TPL_MOD = None


def _tpl_engine():
    """惰性加载同目录的 tpl-engine.py（文件名带短横，不能直接 import）。失败返回 None。"""
    global _TPL_MOD
    if _TPL_MOD is not False and _TPL_MOD is None:
        try:
            import importlib.util as _ilu
            _p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tpl-engine.py")
            _s = _ilu.spec_from_file_location("_tpl_engine", _p)
            _m = _ilu.module_from_spec(_s)
            _s.loader.exec_module(_m)
            _TPL_MOD = _m
        except Exception:
            _TPL_MOD = False
    return _TPL_MOD or None


def _tpl_switches(spec):
    t = spec.get("template") if isinstance(spec.get("template"), dict) else {}
    raw = t.get("switches")
    sw = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            sw[str(k)] = bool(v)
    elif isinstance(raw, list):
        for k in raw:
            sw[str(k)] = True
    return sw


def tpl_gate(spec):
    """模板版出件前的硬闸：占位符登记是否齐、必填是否填实、条件段是否定案、版本是否有留痕。

    走 tpl-engine（纯标准库，不联网）。**不过就拦住不出件**——模板缺版本号或必填没填，
    带病出件的后果是使用者拿着半成品签合同，比不出件坏得多。
    返回 (ok, info, errors, warnings)。
    """
    mod = _tpl_engine()
    if mod is None:
        # 引擎自身不可用时不拦出件，但要明说——静默降级等于没有这道闸
        return True, {}, [], ["模板引擎未加载，本次未做占位符与版本校验"]
    try:
        r = mod.check(spec, _tpl_switches(spec), filling=True)
    except Exception as ex:
        return False, {}, ["模板校验异常：%s" % ex], []
    return (not r["errors"]), r.get("info") or {}, r["errors"], r["warnings"]


def tpl_body(spec):
    """渲染后的模板正文：条件段已按开关取舍，占位符保持原样（模板本就该带占位符）。"""
    mod = _tpl_engine()
    if mod is None:
        return template_spec(spec)["body"]
    try:
        body, _ = mod.render(spec, _tpl_switches(spec))
        return body
    except Exception:
        return template_spec(spec)["body"]


def doc_template(spec):
    """10 模板版：占位符说明表 ＋ 模板正文（条件段已取舍）＋ 可选条款区 ＋ 使用须知 ＋ 版本留痕。

    报告型文书（本技能新写），故标题居中并带报告免责声明；可选条款逐条挂批注（正文不留痕）。
    """
    t = template_spec(spec)
    _ok, _info, _errs, _warns = tpl_gate(spec)
    if not _ok:
        raise SystemExit("[E] 模板版校验未通过，已拦下不出件：\n  - "
                         + "\n  - ".join(_errs)
                         + "\n  改好 spec.template 后重跑；只体检不出件可用："
                           "python scripts/tpl-engine.py check <spec.json>")
    _meta = (_info.get("meta") or {})
    doc = Document()
    h0 = add_report_title(doc, template_name(spec))
    set_meta(doc, spec, "template")
    # 模板版本写进文档属性（资源管理器右键即见），报告归档后可反查用的是哪版模板
    if _meta.get("version"):
        try:
            cp = doc.core_properties
            cp.subject = "模板版本 %s（%s）" % (_meta.get("version"), _meta.get("date") or "日期未记")
            cp.comments = (cp.comments or "") + "\n模板：%s ｜ 版本 %s ｜ %s ｜ 变更：%s" % (
                _meta.get("name") or template_name(spec), _meta.get("version"),
                _meta.get("date") or "—", _meta.get("change") or "—")
        except Exception:
            pass
    add_disclaimer(doc, spec)
    doc.add_paragraph("来源：" + title(spec) + "　审查人：" + REVIEWER + "　轮次：r" + ROUND)
    if _meta.get("version"):
        r = doc.add_paragraph().add_run(
            "模板版本：%s（%s）　变更：%s"
            % (_meta.get("version"), _meta.get("date") or "—", _meta.get("change") or "—"))
        r.font.size = Pt(9)
    add_delivery_note(doc, h0.runs[:1], "template", spec)
    if t["placeholders"]:
        doc.add_heading("一、占位符说明表", level=2)
        for i, p in enumerate(t["placeholders"], 1):
            doc.add_paragraph("%d. %s　含义：%s｜填写示例：%s｜%s"
                              % (i, p.get("name") or "—", p.get("meaning") or "—",
                                 p.get("example") or "—", "必填" if p.get("required") else "选填"))
    _body = tpl_body(spec)
    if _body:
        doc.add_heading("二、模板正文", level=2)
        for line in _body.splitlines():
            doc.add_paragraph(line)
    if t["optional"]:
        doc.add_heading("三、可选条款区", level=2)
        _ok_cm = can_comment(doc)   # 局部变量不得叫 can_comment（会遮蔽同名函数）
        for o in t["optional"]:
            p = doc.add_paragraph()
            r = p.add_run(o.get("name") or "可选条款"); r.bold = True
            doc.add_paragraph("适用场景：" + (o.get("scene") or "—")
                              + "　取舍建议：" + (o.get("advice") or "—"))
            if _ok_cm:
                add_template_note(doc, [r], "【可选条款】%s\n适用场景：%s\n取舍建议：%s"
                                  % (o.get("name") or "—", o.get("scene") or "—", o.get("advice") or "—"))
    if t["notes"]:
        doc.add_heading("四、使用须知", level=2)
        for line in t["notes"].splitlines():
            doc.add_paragraph(line)
    if _meta.get("version"):
        doc.add_heading("五、模板版本留痕", level=2)
        doc.add_paragraph("模板名称：%s" % (_meta.get("name") or template_name(spec)))
        doc.add_paragraph("版本：%s　定稿日期：%s" % (_meta.get("version"), _meta.get("date") or "—"))
        doc.add_paragraph("本次变更：%s" % (_meta.get("change") or "—"))
        doc.add_paragraph("留痕来源：%s"
                          % ("模板正文首行 <!-- tpl: … --> 注释" if _meta.get("source") == "body"
                             else "spec.template.meta"))
    # v3.34.0：兑现 template-guide.md 第 5 步与 SKILL 第十七节的承诺——出件附《转模板溯源说明》。
    # 只在有 provenance 时出（撰写模板链路无源件，硬造一节等于编造来源）；逐项照录，不补写、不推断。
    pr = t.get("provenance") or {}
    if pr:
        doc.add_heading("六、转模板溯源说明", level=2)
        doc.add_paragraph("源件名称：%s　源件日期：%s"
                          % (pr.get("source_name") or "—", pr.get("source_date") or "—"))
        doc.add_paragraph("占位符对照来源：%s" % (pr.get("placeholder_map_from") or "—"))
        for label, key in (("剔除的本案一次性条款", "removed"),
                           ("按标准立场改写的条款（改了什么／为什么）", "rewritten"),
                           ("补齐的必备条款", "added")):
            items = pr.get(key) or []
            doc.add_paragraph("%s：" % label)
            if isinstance(items, list) and items:
                for x in items:
                    doc.add_paragraph("· %s" % (x if isinstance(x, str) else str(x)))
            else:
                doc.add_paragraph("· 无（或本次未登记）")
        doc.add_paragraph("说明：本表由转模板流程据实填写，供下次复用时反查来源；"
                          "模板不替代个案审查，占位符填实后须经执业律师复核。")
    return doc


DOC_GEN = {
    "tracked": doc_trackchanges, "redline": doc_redline, "clean": doc_clean,
    "report": doc_report, "reportc": doc_report_comments, "compare": doc_compare,
    "original": doc_original, "masked": doc_masked, "diff": doc_diff,
    "template": doc_template,
}







def main():
    global REVIEWER, ROUND, TS, SOURCE, SOURCE_DOCX, RAW_SOURCE_DOCX
    global CURRENT_TIER, CURRENT_TIER_REASON, CURRENT_SRC_KIND, TIER_LEDGER
    ap = argparse.ArgumentParser(description="文档合规审查交付物产出（10 类型，审查人由使用者填、三次不填落兜底署名；类型以勾选框多选、一次全部显示供用户勾选）")
    ap.add_argument("spec")
    ap.add_argument("--out", default=None, help="输出目录（默认 D:\\文档合规审查报告\\输出）")
    ap.add_argument("--subdir", default=None, help="输出目录下再建子文件夹（按合同归档用）")
    ap.add_argument("--reviewer", default=None, help="审查人名称（由使用者填；未提供时交互追问三次，仍空则署「%s」）" % REVIEWER_FALLBACK)
    ap.add_argument("--round", default=None); ap.add_argument("--ts", default=None)
    ap.add_argument("--types", default=None,
                    help="逗号分隔：tracked,reportc,report,clean,redline,masked,original,diff,compare,template（默认 1 一类（修订版）；全部 10 类请显式列出；亦可写中文类型名）")
    # v3.25.7：默认值改哨兵 None，为的是能区分「用户没指定」与「用户显式写了 docx」。
    # 二者结果相同（都只出 WORD），但前者必须留一句提示——缺省不许不声不响。
    # 真正的兜底值在 FORMAT_FALLBACK 常量，门禁按它而不是按 default 守文档一致性。
    ap.add_argument("--formats", default=None,
                    help="逗号分隔：docx,md,excel,pdf,html,pptx,mindmap,image（不写则仅 docx；PDF 由 docx 转换；HTML 由 md 转换，加 --html-online 出在线增强版；PPT 仅 3/8/9 报告讲解类；思维导图默认出 SVG，加 --mindmap-html/--mindmap-png 追加折叠树/PNG，覆盖 3/8/9/10 四类；图片 6 种见 --image-formats，覆盖 3/8/9/10 四类）")
    # v3.32.0 image 家族的子格式开关。**必须排在 --formats 之后**：
    # check.py 的数字口径守卫用 `'"--formats".*?help="逗号分隔：([a-z,]+)'` 惰性匹配，
    # 且跨行（re.S）——若把本参数插在 --formats 之上，help 串里的 "png,jpg,..." 会被
    # 抢先匹配成格式清单，格式数守卫当场把 8 读成 6。这条注释是给下一位改参数顺序的人看的。
    ap.add_argument("--image-formats", default=None,
                    help="逗号分隔：png,jpg,webp,gif,svg,ico（仅当 --formats 含 image 时生效；不写则仅 png；"
                         "png/jpg/webp 出长图，gif 因 256 色只出概览卡，svg 零依赖，ico 按 256×256 单尺寸；"
                         "缺 Pillow 时位图跳过、svg 照出）")
    ap.add_argument("--html-online", action="store_true",
                    help="HTML 出在线增强版（渲染脚本/字体走 CDN 白名单，文件更小、需联网；默认离线单文件、零外部资源）。仅当 --formats 含 html 时生效；涉密/内网件请勿开启")
    ap.add_argument("--mindmap-html", action="store_true",
                    help="思维导图追加交互折叠树 HTML（点节点折叠/展开，断网可开）。仅当 --formats 含 mindmap 时生效")
    ap.add_argument("--mindmap-png", action="store_true",
                    help="思维导图追加 PNG 位图（老环境兜底：Office 2013 等不支持插 SVG 的场景；依赖 matplotlib＋中文字体，缺失自动跳过）。仅当 --formats 含 mindmap 时生效")
    ap.add_argument("--mindmap-pdf", action="store_true",
                    help="思维导图追加 PDF（SVG 经 LibreOffice 无头转换；依赖 soffice，缺失自动跳过）。仅当 --formats 含 mindmap 时生效")
    ap.add_argument("--mindmap-opml", action="store_true",
                    help="思维导图追加 OPML 大纲（幕布/WorkFlowy/OmniOutliner 通用交换格式，可直接导入）。仅当 --formats 含 mindmap 时生效")
    ap.add_argument("--mindmap-md", action="store_true",
                    help="思维导图追加 Markdown 大纲（H1/H2/列表，任何编辑器可读）。仅当 --formats 含 mindmap 时生效")
    ap.add_argument("--no-humanize", action="store_true",
                    help="关闭修订痕迹拟真（默认开：修订/批注版的时间轴与文档属性按审阅节奏重排）")
    ap.add_argument("--comments", action="store_true", help="兼容保留：等价于在 --types 中追加 reportc（审查意见批注版）")
    ap.add_argument("--brand", action="store_true",
                    help="页眉加品牌标识（assets/brand-header.png，1.2cm 高，下沿红色细线）。"
                         "默认关闭；config.json 的 render.brand_logo 可设常开。"
                         "**与 --source-docx 互斥**：原稿做底时页眉属于客户信头，覆盖即毁稿，同给直接报错")
    ap.add_argument("--style", default=None,
                    help="排版样式档位：default（不改动）/contract（合同风，默认）/official（公文风）；亦可写 spec.style 或 config.json 的 render.style；只对 1、4、5、6、7 五类生效（修订版/清洁版/红线/脱敏/照录）")
    ap.add_argument("--source-docx", default=None,
                    help="半档C 排版保真：原稿路径。指定后 1修订版/5红线版 在原稿 run 之间插修订痕迹、"
                         "2批注版 只在原稿上挂批注（正文一字不改）、4清洁版/6脱敏版/7照录版 只替换段落文字"
                         "（均保留字体/对齐/缩进/页边距/页眉页脚/表格）。**按文件头预读真实格式**："
                         ".docx 直接用；Word 97-2003 二进制（.doc 或改过扩展名的）自动用 LibreOffice 转 .docx；"
                         "转不了或条款定位不到则回退并按档位口径标注（文件名＋文档属性＋报告注记＋终端汇总四处）")
    ap.add_argument("--strict-fidelity-exit", action="store_true",
                    help="严格档位退出码：硬性原稿级类（1/3/4/5）落到准原稿档、或 7 有原稿却未达原稿级时，"
                         "进程退出码返回 3（默认关闭——默认只在终端汇总显式列出，不影响自动化退出码）")
    ap.add_argument("--cmp-a", default=None, help="文件比对报告：旧版文本文件（.txt/.md；亦可用 spec.compare.a_text）")
    ap.add_argument("--cmp-b", default=None, help="文件比对报告：新版文本文件（.txt/.md；亦可用 spec.compare.b_text）")
    a = ap.parse_args()
    if _cfgmod and bool(_cfgmod.privacy_opt(_CFG, "warn_before_context")):
        print("[make-docx] 数据出域提示：审查模式需将文档全文读入模型上下文。涉密/敏感文档请改用 "
              "`python local-only.py <文件>`（纯本地提取+脱敏，全程不联网、不进模型）。")
    spec = json.load(open(a.spec, encoding="utf-8-sig"))
    if a.cmp_a or a.cmp_b:
        # 文件比对报告：允许直接用两个文本文件覆盖/补充 spec.compare.*
        cmpmap = dict(spec.get("compare") or {})
        if a.cmp_a:
            cmpmap["a_text"] = open(a.cmp_a, encoding="utf-8-sig", errors="ignore").read()
            cmpmap.setdefault("a_label", os.path.basename(a.cmp_a))
        if a.cmp_b:
            cmpmap["b_text"] = open(a.cmp_b, encoding="utf-8-sig", errors="ignore").read()
            cmpmap.setdefault("b_label", os.path.basename(a.cmp_b))
        spec["compare"] = cmpmap
        print("[make-docx] 文件比对报告：已读取比对文本（%s ↔ %s）"
              % (cmpmap.get("a_label") or "旧版", cmpmap.get("b_label") or "新版"))
    REVIEWER = (a.reviewer or spec.get("reviewer") or os.environ.get("REVIEWER") or "").strip()
    if not REVIEWER:
        REVIEWER, _r_tries = _ask_reviewer()
        if REVIEWER == REVIEWER_FALLBACK:
            if _r_tries:
                print("[make-docx] 提示：审查人未提供（已问满 %d 次），本次按兜底署名「%s」出件——"
                      "文书上没有自然人署名，对外发出前建议补署真实姓名后重出。"
                      % (_r_tries, REVIEWER_FALLBACK))
            else:
                print("[make-docx] 提示：非交互环境，审查人未提供，本次按兜底署名「%s」出件——"
                      "AI 侧应先按 SKILL.md 1.0.2 第 10 项问满三次再产出；此处兜底是最后防线。"
                      % REVIEWER_FALLBACK)
    global HUMANIZE
    HUMANIZE = not a.no_humanize
    ROUND = str(a.round or spec.get("round") or "1")
    if a.ts:
        TS = a.ts
    else:
        TS = datetime.datetime.now().strftime("%Y%m%d-%H%M")
        print("[make-docx] 提示：未提供 --ts，时间戳取本机时钟（可能不准确）；建议由 AI 传入准确时间 --ts YYYYMMDD-HHMM。")
    SOURCE = sanitize(spec.get("source") or spec.get("name") or "contract")
    # 原稿格式预读：.docx 直接用，Word 97-2003 转 .docx，转不了就说清为什么——
    # 这一步在**取类型之前**做，六类交付物共用同一次预读结果（否则 .doc 会被转六遍）。
    RAW_SOURCE_DOCX = (a.source_docx or spec.get("source_docx") or "")
    SOURCE_DOCX = prepare_source(RAW_SOURCE_DOCX)
    if RAW_SOURCE_DOCX and not SOURCE_DOCX:
        print("[make-docx] 提示：原稿不可用，原稿级修订/批注类回退（降级件会标注）：%s"
              % SRC_PROBE["reason"])
    elif SRC_PROBE["note"]:
        print("[make-docx] 原稿预读：%s" % SRC_PROBE["note"])
    # 品牌页眉：与「原稿做底」互斥。原稿的页眉是客户信头，覆盖它等于毁稿。
    # 显式 `--brand` 撞上原稿 → 硬退出（使用者明确要了两件互斥的事，必须自己选）；
    # 配置常开撞上原稿 → 本次跳过并说明（否则设过一次常开，以后每碰客户原件都像"程序坏了"）。
    BRAND_ON = bool(a.brand) or _as_bool(BRAND_LOGO_DEFAULT)
    if BRAND_ON and (RAW_SOURCE_DOCX or SOURCE_DOCX):
        if a.brand:
            print("[make-docx] 错误：--brand 与 --source-docx 不能同时使用——"
                  "原稿做底时页眉沿用客户信头，加品牌会把它覆盖掉。"
                  "要品牌页眉请去掉 --source-docx（走样式档位重建）。", file=sys.stderr)
            sys.exit(2)
        print("[make-docx] 提示：本次以原稿做底，页眉沿用客户信头，"
              "已按 render.brand_logo 的常开设置**跳过**品牌标识（要品牌请去掉 --source-docx）。")
        BRAND_ON = False
    if BRAND_ON and not os.path.exists(BRAND_IMG):
        print("[make-docx] 错误：已开启品牌页眉，但缺 assets/brand-header.png。"
              "补回该资产，或用 --brand 关闭本次品牌页眉。", file=sys.stderr)
        sys.exit(2)
    set_style(a.style or spec.get("style")
              or (_cfgmod.render_opt(_CFG, "style") if _cfgmod else None) or "contract")
    if _stylemod.STYLE != "default":
        print("[make-docx] 排版档位：%s（--style default 可关闭；仅对 1、3、4、6、7 五类生效）" % _stylemod.STYLE)
    outdir = a.out or OUT_DIR
    if a.subdir:
        outdir = os.path.join(outdir, a.subdir)
    elif not a.out and _cfgmod and bool(_cfgmod.output_opt(_CFG, "per_source_subdir")):
        # 低危-2：未显式指定 --out/--subdir 时，自动按文档名建子目录，
        # 避免多客户文档在输出目录平铺混放、被整体打包外泄。
        outdir = os.path.join(outdir, SOURCE)
        print("[make-docx] 输出隔离：已自动建立文档专属子目录 %s（可用 --out/--subdir 覆盖，config.json output.per_source_subdir=false 可关闭）" % SOURCE)
    try:
        os.makedirs(outdir, exist_ok=True)
        os.makedirs(IN_DIR, exist_ok=True)
    except Exception:
        outdir = os.path.join(os.getcwd(), "文档合规审查报告", "输出")
        os.makedirs(outdir, exist_ok=True)
        print("[make-docx] 提示：默认目录不可用，已改用", outdir)
    a.out = outdir
    NAME2SLUG = {v: k for k, v in SLUGS.items()}
    raw = [t.strip() for t in (a.types or ",".join(DEFAULT_TYPES)).split(",") if t.strip()]
    types, unknown = [], []
    for t in raw:
        s = t if t in SLUGS else NAME2SLUG.get(t)
        (types if s else unknown).append(s or t)
    if unknown:
        print("[make-docx] 提示：忽略无法识别的类型名 %s（可用 slug：%s）" % (",".join(unknown), ",".join(TYPE_ORDER)))
    if not types:
        print("[make-docx] 错误：--types 未包含任何有效类型。"); sys.exit(2)
    # 修订版→红线标记修订版 降级链（仅「未提供可用 .docx 原稿」触发，详见 SKILL.md「修订类两种形态」）：
    # 选了 1 修订版但本次未提供可用 .docx 原稿时，1 自动降级为 5 红线标记修订版，
    # 差异在干净文本上以删除线/下划线标出；降级须显式提示，不静默。
    if "tracked" in types and not RAW_SOURCE_DOCX:
        _has_redline = "redline" in types
        types = [t for t in types if t != "tracked"]
        if not _has_redline:
            types.append("redline")
        print("[make-docx] 降级：修订版（1）未提供可用 .docx 原稿，自动降级为红线标记修订版（5）；"
              "审查意见报告等其余类型不受影响")
    # v3.25.7：区分「没指定」与「显式写了 docx」——结果一样，但前者要留提示。
    fmt_explicit = a.formats is not None
    fmts = [f.strip().lower() for f in (a.formats or FORMAT_FALLBACK).split(",") if f.strip()]
    bad = [f for f in fmts if f not in FORMAT_ALL]
    if bad:
        print("[make-docx] 提示：忽略无法识别的格式名 %s（可用：%s）"
              % (",".join(bad), ",".join(FORMAT_ALL)))
        fmts = [f for f in fmts if f in FORMAT_ALL]
    if not fmts:
        print("[make-docx] 错误：--formats 至少包含 %s 之一。" % " / ".join(FORMAT_ALL)); sys.exit(2)
    # v3.28.0 在线版开关的前置提示：开关被忽略/涉密提醒——不许不声不响
    if a.html_online and "html" not in fmts:
        print("[make-docx] 提示：--html-online 已忽略——本次 --formats 未含 html。")
    elif a.html_online:
        print("[make-docx] 提示：HTML 将出在线增强版（外链域白名单 %s，需联网）；"
              "涉密/内网件请去掉 --html-online 改用默认离线版。" % "、".join(HTML_CDN_ALLOW))
    # 兼容：--comments 等价于选中 reportc（批注版＝正式交付物类型 2）
    if a.comments and "reportc" not in types:
        types.append("reportc")
    # 3 审查意见报告挪到最后生成：报告注记（§3.3）要引用**全轮**档位台账，
    # 而台账只有各类都生成完才完整——报告先出就会漏注其余类的档位。
    _rep_last = "report" in types
    if _rep_last:
        types = [t for t in types if t != "report"] + ["report"]
    # 预判档位（§4.2 数据流）：tier 只依赖原稿可用性与类型要求，生成前即可判；
    # 生成后再按 fallback 修正（有原稿但定位失败 → QUASI_B）。
    _probe = {"kind": SRC_PROBE.get("kind", "none"),
              "layout_hints": SRC_PROBE.get("layout_hints")}
    TIER_MAP = {}
    for _t in types:
        TIER_MAP[_t] = resolve_tier(_t, _probe, {})[0]   # 生成前按「生成成功」预判
    # 保真审计①（v3.47.15，硬阻断）：spec.original/revised 禁混入审查元语。
    # 元语混进条款文本，diff 会把它们当"要改的内容"整段删除重写（使用者实证截图的
    # 直接形态）——命中即逐处定位报错、退码 2、不出件；AI 侧须修正 spec（逐字照录
    # 原稿、意见只写进批注/报告字段）后重跑。
    if any(t in types for t in ("tracked", "redline")):
        _viol = meta_leak_violations(spec)
        if _viol:
            for _h, _f, _m in _viol:
                print("[make-docx] 保真审计①：条款「%s」的 %s 字段混入审查元语（%s）——"
                      "original 须逐字照录原稿、revised 只写改后条款文本，意见只进批注/报告。"
                      % (_h, _f, _m), file=sys.stderr)
            print("[make-docx] 错误：%d 处元语混入，修订版/红线版拒绝出件（退码 2）。"
                  % len(_viol), file=sys.stderr)
            sys.exit(2)
        # 保真审计⑥（2026-12-04，硬阻断）：spec 口径——revised 相对 original 被截断。
        # 闸④⑤是事后判（痕迹算出来才发现不对），本闸是**事前**判：AI 若只给
        # 「新序号＋条标题」而不给改后整段，条款正文就不在 revised 里，
        # 引擎无从知道那些字没改，只能把它们整段标成删除——2026-12-04 截图的形态。
        # 本闸在生成前就指名道姓地拦下，并说清该怎么改。
        _tv = spec_truncation_violations(spec)
        if _tv:
            for _h, _m in _tv:
                print("[make-docx] 保真审计⑥：条款「%s」%s" % (_h, _m), file=sys.stderr)
            print("[make-docx] 错误：%d 处 revised 疑似截断，修订版/红线版拒绝出件（退码 2）。"
                  % len(_tv), file=sys.stderr)
            sys.exit(2)
    made, docx_paths, TIER_LEDGER = [], [], {}   # TIER_LEDGER: slug → (tier, reason)（§3.3 注记与 §3.5 汇总共用）
    for t in types:
        if t in ("original", "masked") and not original_text(spec):
            print(f"[make-docx] 跳过 {SLUGS[t]}：spec 缺少 original_text。"); continue
        if "docx" in fmts:
            # 先产对象再取名：档位只有生成完才知道（fallback 情形会把预判档修正为 QUASI_B）
            docobj = DOC_GEN[t](spec)
            _st = ((COMMENT_FALLBACK if t == "reportc" else REV_FALLBACK)
                   if t in ("tracked", "redline", "reportc") else None)
            if _st is None:
                _state = "ok"
            elif _st.get("hit"):
                _state = "partial"   # 部分落位：仍是原稿做底，详情进属性
            else:
                _state = "fallback:%s" % (_st.get("reason") or "")
            _tier, _reason, _skind = resolve_tier(t, _probe, {t: _state})
            TIER_MAP[t] = _tier
            TIER_LEDGER[t] = (_tier, _reason)
            CURRENT_TIER, CURRENT_TIER_REASON, CURRENT_SRC_KIND = _tier, _reason, _skind
            name = outname(t, "docx", tier=_tier); p = os.path.join(a.out, name)
            if BRAND_ON:
                apply_brand_header(docobj)
            paint_notice_red(docobj)   # v3.47.14：非正文提示文字统一红字（正文条款不动）
            paint_placeholder_blue(docobj)  # v3.47.20：模板占位符蓝＋粗（排在红字之后，蓝压红）
            docobj.save(p); made.append(name); docx_paths.append(p)
            if t in ("tracked", "reportc"):
                humanize_docx(p)          # 就地重排痕迹时间轴（默认开，--no-humanize 关）
            CURRENT_TIER, CURRENT_TIER_REASON, CURRENT_SRC_KIND = "", "", ""
        # 渲染上下文（v3.31.0）：格式/风格引擎不再直读模块全局，改为显式入参。
        # 档位台账随件累积，report 类挪到最后生成正是为了让台账到此已填满。
        _ctx = RenderCtx(reviewer=REVIEWER, round=ROUND, ts=TS, source=SOURCE,
                         tier=CURRENT_TIER, tier_reason=CURRENT_TIER_REASON,
                         src_kind=CURRENT_SRC_KIND, tier_ledger=dict(TIER_LEDGER))
        if "md" in fmts and t in MD_GEN:
            name = outname(t, "md", tier=TIER_MAP.get(t, ""))
            open(os.path.join(a.out, name), "w", encoding="utf-8").write(
                mark_placeholder_md(MD_GEN[t](spec, _ctx))); made.append(name)
        if "html" in fmts and t in MD_GEN:
            name = outname(t, "html", tier=TIER_MAP.get(t, ""))
            open(os.path.join(a.out, name), "w", encoding="utf-8").write(
                html_page(t, spec, md_to_html(mark_placeholder_md(MD_GEN[t](spec, _ctx))), _ctx,
                          online=a.html_online)); made.append(name)
        if "excel" in fmts:
            wb = DOC_EXCEL_GEN[t](spec)
            if wb is None:
                print("[make-docx] 提示：未安装 openpyxl，跳过 Excel 导出（pip install openpyxl 后重跑）。")
            else:
                name = outname(t, "xlsx", tier=TIER_MAP.get(t, "")); wb.save(os.path.join(a.out, name)); made.append(name)
    # 出循环后再算一次 ctx（档位台账此时才完整，供 docx 之外的家族使用）
    ctx = RenderCtx(reviewer=REVIEWER, round=ROUND, ts=TS, source=SOURCE,
                    tier_ledger=dict(TIER_LEDGER))
    if "pdf" in fmts:
        if "docx" not in fmts:
            print("[make-docx] 提示：PDF 由 docx 转换，请在 --formats 中一并包含 docx；本次跳过 PDF。")
        else:
            made += export_pdf(docx_paths, a.out)
    # v3.28.0：思维导图（一物两件）与 PPT 讲解版——覆盖集外的类型跳过并汇总提示，不许静默
    _pairs = [(t, TIER_MAP.get(t, "")) for t in types]
    if "mindmap" in fmts:
        _miss = [SLUGS[t] for t in types if t not in MINDMAP_TYPES]
        if _miss:
            print("[make-docx] 提示：思维导图仅覆盖 %s（2/8/9/10），%s 不在其列、未产出。"
                  % ("、".join(SLUGS[t] for t in MINDMAP_TYPES), "、".join(_miss)))
        made += export_mindmap([(t, TIER_MAP.get(t, "")) for t in types if t in MINDMAP_TYPES],
                               spec, a.out, ctx, want_html=a.mindmap_html, want_png=a.mindmap_png,
                               want_pdf=a.mindmap_pdf, want_opml=a.mindmap_opml, want_md=a.mindmap_md)
    if "pptx" in fmts:
        _miss = [SLUGS[t] for t in types if t not in PPT_TYPES]
        if _miss:
            print("[make-docx] 提示：PPT 讲解版仅覆盖 %s（2/8/9），%s 不在其列、未产出。"
                  % ("、".join(SLUGS[t] for t in PPT_TYPES), "、".join(_miss)))
        made += export_pptx([(t, TIER_MAP.get(t, "")) for t in types if t in PPT_TYPES], spec, a.out, ctx) or []
    if "image" in fmts:
        # v3.32.0：图片家族。子格式走 --image-formats（不写则 png 一种）。
        # 覆盖集外的类型跳过并汇总提示——与 PPT/导图同一口径，不许静默。
        _imf = [x.strip().lower() for x in (a.image_formats or IMAGE_DEFAULT).split(",") if x.strip()]
        _bad = [x for x in _imf if x not in IMAGE_TYPES]
        if _bad:
            print("[make-docx] 提示：忽略无法识别的图片子格式 %s（可用：%s）"
                  % (",".join(_bad), ",".join(IMAGE_TYPES)))
            _imf = [x for x in _imf if x in IMAGE_TYPES]
        if not _imf:
            print("[make-docx] 提示：--image-formats 无有效值，本次不出图片。")
        else:
            _hit = [t for t in types if t in IMG_TYPES]
            _miss = [SLUGS[t] for t in types if t not in IMG_TYPES]
            if _miss:
                print("[make-docx] 提示：图片仅覆盖 %s（2/8/9/10），%s 不在其列、未产出。"
                      % ("、".join(SLUGS[t] for t in IMG_TYPES), "、".join(_miss)))
            _im, _sk = export_image([(t, TIER_MAP.get(t, "")) for t in _hit], spec, a.out, ctx,
                                    want=_imf, want_long=True)
            made += _im
            for _t, _f, _why in _sk:
                print("[make-docx] 提示：图片 %s／%s 跳过（%s）。" % (SLUGS.get(_t, _t), _f, _why))
    print(f"[make-docx] 审查人={REVIEWER} 轮次=r{ROUND} 产出 {len(made)} 个文件于", os.path.abspath(a.out))
    for m in made: print("  -", m)
    # ---- v3.27.0 保真档位终端汇总（§3.5；第四外显渠道，无需选 2 也存在）----
    _TIER_CN = {"ORIGINAL": "原稿级", "QUASI_A": "准原稿A", "QUASI_B": "准原稿B",
                "CONTENT_ONLY": "内容保真", "NEWDOC": "新建"}
    _REQ3 = ("ORIGINAL_STRICT", "ORIGINAL_IF_AVAILABLE")
    _below = []   # (slug, tier, 有原稿可用)——硬性项未达原稿级
    if TIER_LEDGER:
        for _t in types:
            if _t not in TIER_LEDGER:
                continue
            _tier, _reason = TIER_LEDGER[_t]
            print("[保真汇总] %s %-14s %-11s %s"
                  % (_t, SLUGS[_t], _TIER_CN.get(_tier, _tier), _reason or ""))
            req = TIER_REQUIREMENT.get(_t, "NEWDOC_ONLY")
            if req in _REQ3 and _tier in ("QUASI_A", "QUASI_B"):
                # ORIGINAL_IF_AVAILABLE（7）：无原稿时降级即合规，不计未达标
                _orig_available = bool(SOURCE_DOCX)
                if req == "ORIGINAL_IF_AVAILABLE" and not _orig_available:
                    continue
                _below.append((_t, _tier, _orig_available))
        if _below:
            print("[保真汇总] 未达标 %d 项%s" % (len(_below),
                  ("（受 --strict-fidelity-exit 控制，本次退出码 %d）" % (3 if a.strict_fidelity_exit else 0))))
        # §3.5.2 解释行：仅当「存在未达标项 且 7 因无原稿走了准原稿档」时打印
        if _below and TIER_MAP.get("original") in ("QUASI_A", "QUASI_B") and not SOURCE_DOCX \
                and TIER_REQUIREMENT.get("original") == "ORIGINAL_IF_AVAILABLE" and "original" in TIER_MAP:
            print("[保真汇总] 说明：原文照录版（7）在无原稿时允许降级，故不计入未达标；"
                  "其余修订版/红线/批注/清洁版必须原稿级。")
    # ---- 退出码（§3.4：开关控制，默认兼容）----
    if _below and a.strict_fidelity_exit:
        sys.exit(3)
    # v3.25.7：格式缺省不许不声不响。SKILL 要求「产出前必须问一次」，但模型若不问，
    # 用户拿到手的仍只有 WORD 且毫不知情——这道尾注是那句承诺的兜底，不是替它问。
    if not fmt_explicit:
        rest = [FORMAT_LABEL[f] for f in FORMAT_ALL if f not in fmts]
        if rest:
            print("[make-docx] 提示：本次未指定 --formats，按默认只出了 %s；"
                  "另有 %s 共 %d 种可勾选获得（--formats %s），需要请说明。"
                  % (FORMAT_LABEL.get(fmts[0], fmts[0]), "／".join(rest), len(rest), ",".join(FORMAT_ALL)))

if __name__ == "__main__":
    try:
        main()
    except (FileNotFoundError, IsADirectoryError, UnicodeDecodeError,
            json.JSONDecodeError, OSError) as e:
        # ⚠ 2026-10-20 全量质检修（独立复核实测坐实）：spec 文件不存在/非 JSON
        #   原来直接抛裸 traceback。统一：用法/输入故障 exit 2。
        print("[make-docx] 输入错误：%s —— 请核对 spec 路径与 JSON 格式" % e,
              file=sys.stderr)
        sys.exit(2)
